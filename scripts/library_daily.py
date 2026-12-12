"""Opt-in daily library pipeline. No notification until the public checkpoint is deployed."""
from collections import Counter
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import requests

from arxiv_collector import ARCHIVE, ArxivClient, collect, read_json, save_collection, write_json
from paper_filter import FilterConfig, filter_papers, calculate_budget
from paper_fulltext_fetch import acquire, private_cache
from paper_fulltext_parse_experiment import parse_outcome
from paper_l2_analysis import V3, canonical_json, prepare_l2
from paper_l2_dashscope import DashScopeL2Backend, RunBudget, load_profiles, token_usage
from paper_l2_model_experiment import (FINAL_PROFILE, atomic_json, dispatch, folded, key, model_client,
                                       safe_to_publish, verify_model_catalog)
from paper_l2_stage1 import MODEL, analyze, editor_request
from paper_library import FIRST, SECOND, Library, digest, hashes
from paper_signal_history import empty_state, load_state, sha
from paper_signal_refresh import refresh
from scripts.l2_daily_validation import CAPS, reading
from scripts.l2_editor_experiment import edit

FILTER = FilterConfig(strategy="v3.0", batch_size=10, enable_thinking="false", max_workers=5)
SCREEN_CAP = 8192


def ledger(saved, cost, calls, tokens, retries=0):
    budget = RunBudget(max_requests=calls, max_output_tokens=tokens, max_retry_requests=retries,
                       limit_cny=cost)
    budget.requests = saved.get("paid_requests_attempted", 0)
    budget.output_charged = saved.get("outputs_charged_or_reserved", 0)
    budget.charged = Decimal(saved.get("cost_charged_or_reserved_cny", "0"))
    budget.retry_requests = saved.get("retry_requests", 0)
    if saved.get("known_estimated_cost_cny"):
        budget.known_cost = Decimal(saved["known_estimated_cost_cny"])
    return budget


class MeteredScreen:
    """Use the existing parallel filter with operator-confirmed ceiling rates per million."""
    def __init__(self, client, budget, rates):
        self.create_completion = client.with_options(max_retries=0).chat.completions.create
        self.budget = budget
        self.rates = rates
        self.api_key = client.api_key

    def with_options(self, **kwargs):
        return SimpleNamespace(chat=SimpleNamespace(completions=self))

    def fee(self, inputs, outputs):
        return (self.rates[0] * inputs + self.rates[1] * outputs) / 1_000_000

    def create(self, **kwargs):
        size = len(canonical_json(kwargs["messages"]).encode()) + 256
        ticket = self.budget.reserve(SCREEN_CAP, self.fee(size, SCREEN_CAP))
        fee = output = None
        try:
            result = self.create_completion(**kwargs, max_completion_tokens=SCREEN_CAP)
            usage = token_usage(result)
            output = usage["output_tokens"]
            if output is not None and usage["input_tokens"] is not None:
                fee = self.fee(usage["input_tokens"], output)
            return result
        finally:
            self.budget.settle(ticket, actual_output=output, fee=fee)


@lru_cache(maxsize=8)
def archive_day(directory, day):
    return {(p["id"], p["version"]): p for p in read_json(directory / f"{day}.json", {"papers": []})["papers"]}


def metadata(row, directory):
    p = archive_day(directory, row["archive"]).get((row["id"], row["version"]))
    if p and hashes(p) == row["content_hashes"]:
        return p


def screen(lib, client, archive, cost, rates):
    pending = [p for r in lib.rows.values() if "l1" not in r and (p := metadata(r, archive))]
    if not pending:
        return
    calls = lib.run.setdefault("l1_request_limit", calculate_budget(len(pending), FILTER).max_api_requests)
    budget = ledger(lib.run.get("l1", {}), cost, calls, calls * SCREEN_CAP)
    remaining = calls - budget.requests
    if remaining <= 0 or budget.charged >= cost:
        return
    result = filter_papers(pending, MeteredScreen(client, budget, rates), replace(FILTER, max_api_requests=remaining))
    lib.run["l1"] = budget.snapshot()
    if client.api_key in canonical_json(result["papers"]):
        raise ValueError("Withheld screening output")
    lib.accept(result)
    lib.save()


def prepare(target, result, private):
    """Trust cached parses only with the checked body, archive identity and parser binding."""
    html = result.get("html") or {}
    path = private / (digest([key(target), target["content_hashes"], html.get("sha256"), FIRST["parser"]]) + ".parse")
    try:
        cached = read_json(path, {})
    except ValueError:
        cached = {}
    if (html.get("local_file_available") and html.get("sha256") and isinstance(cached, dict) and "document" in cached
            and digest(cached["document"]) == cached.get("digest")):
        document = cached["document"]
    else:
        with TemporaryDirectory(dir=private) as directory:
            diag = parse_outcome(target, result, private, Path(directory))
            if diag["status"] != "parsed":
                return None
            document = json.loads((Path(directory) / key(target) / "paper_document.json").read_bytes())
            atomic_json(path, {"document": document, "digest": digest(document)})
    request = prepare_l2(document, target, protocol=V3, archive_abstract=target["expected_abstract"])
    if request.source_sha256 != html["sha256"]:
        raise ValueError("Parse/body mismatch")
    target["anchors"] = {b["block_id"]: b["source_anchor"] for b in document["blocks"]
                         if re.fullmatch(r"[A-Za-z0-9.:-]{1,80}", b.get("source_anchor", ""))}
    return request


def stage1_jobs(lib, rows, archive, private):
    targets = []
    for row in rows:
        if row.get("source_hash"):
            continue
        if not (p := metadata(row, archive)):
            row["status"] = "archive_mismatch"
            continue
        targets.append({**row, "expected_abstract": p["abstract"], "parse_selection_reason": row["reason"],
                        "planned_l3": False})
    for offset in range(0, len(targets), 30):
        previous = lib.run.get("acquisition", [])
        if len(previous) >= 4 or any(s["stop_reason"] or s["exhausted"] or s.get("restricted") for s in previous):
            break
        batch = targets[offset:offset + 30]
        result = acquire(batch, cache_dir=private, require_local_body=True)
        stats = result["budget"]
        stats["restricted"] = any(r["status"] in ("rate_limited", "access_denied") for r in result["results"])
        lib.run.setdefault("acquisition", []).append(stats)
        entries = []
        for target, item in zip(batch, result["results"], strict=True):
            row = lib.rows[target["id"]]
            try:
                request = prepare(target, item, private)
                if request:
                    row.update(status="parsed", input_sha256=request.input_sha256, parse_hashes=request.parse_hashes)
                    entries.append((target, request))
                else:
                    row.update(status="fetch_pending", acquisition=item["status"])
            except (ValueError, KeyError, TypeError, OSError, RecursionError):
                row["status"] = "parse_failed"
        lib.save()
        yield entries



def source_path(lib, row):
    return lib.root / "reports" / f"{key(row)}-{row['first_key'][:16]}.json"


def editor_jobs(lib, rows):
    for row in rows:
        if not row.get("source_hash") or row.get("second_key"):
            continue
        try:
            source = json.loads(source_path(lib, row).read_bytes())
            if digest(source) != row["source_hash"] or source["paper"] != {
                    "id": row["id"], "version": row["version"], "input_sha256": row["input_sha256"]}:
                raise ValueError("Invalid source")
            request = editor_request(source, row["title"])
            if request:
                yield row, request
        except (ValueError, OSError, KeyError, TypeError):
            row["status"] = "source_invalid"


def generate(stage, target, request, backend, secret):
    if stage == "stage1":
        result = analyze(request, backend)
        source = result.get("response")
        if not source or not editor_request(source, target["title"]):
            return None
        inputs = json.loads(request.user_message)
        if not safe_to_publish(source, folded(inputs["paper_markdown"] + "\n\n" + inputs["archive_abstract"])):
            return None
        changes = {"stage1": result["content_status"], "source_hash": digest(source),
                   "references_valid": result["references_valid"], "reassessment_valid": result["reassessment_valid"],
                   "tags": source.get("research_types") or target["tags"], "status": "edit_pending",
                   "anchors": target["anchors"]}
        edited = None
    else:
        source = request.source
        result = edit(request, backend, secret)
        edited = result["edited"]
        if not edited:
            return None
        changes = {"stage2": result["status"], "second_key": digest([target["source_hash"], SECOND]),
                   "status": "partial" if "partial" in (result["status"], target["stage1"]) else "complete"}
    text, _ = reading(source, edited, target)
    if secret in text or secret in canonical_json([source, changes]):
        return None
    return changes, text, source


def run_l2(lib, client, profile, secret, archive, private, limit, cost):
    rows = lib.select(limit)
    if not rows:
        return
    retries = max(1, (limit + 9) // 10)
    budget = ledger(lib.run.get("l2", {}), cost, limit * 2 + retries,
                    limit * sum(CAPS.values()) + retries * max(CAPS.values()), retries)
    if budget.charged >= cost or budget.requests >= budget.max_requests:
        return
    private = private_cache(private)
    lib.run.update(stage1_config=FIRST, stage2_config=SECOND)

    def phase(stage, entries):
        def worker(name, entry):
            selected = profile if stage == "stage1" else replace(profile, thinking="off")
            backend = DashScopeL2Backend(client, selected, budget, CAPS[stage])
            return {"result": generate(stage, *entry, backend, secret)}, None

        def save(task, outcome):
            row = lib.rows[task[0].split("v")[0]]
            if outcome.get("result"):
                changes, text, source = outcome["result"]
                if stage == "stage1":
                    atomic_json(source_path(lib, row), source)
                filename = f"{key(row)}-{sha(text.encode())[:16]}.md"
                path = lib.root / "reports" / filename
                tmp = path.with_suffix(".tmp")
                tmp.write_text(text, encoding="utf-8")
                tmp.replace(path)
                previous = row.get("report")
                row.update(changes, report=filename)
                if previous and previous != filename and previous.startswith(key(row) + "-"):
                    (path.parent / previous).unlink(missing_ok=True)
            elif stage == "stage1":
                if not budget.stop_reason:
                    row["stage1"] = "unusable"
                row["status"] = "analysis_pending"
            else:
                row.update(stage2="fallback", status="edit_pending")
            lib.run["l2"] = budget.snapshot()
            lib.save(row)

        tasks = {(key(t), MODEL): {} for t, _ in entries}
        dispatch(entries, [MODEL], 6, budget, tasks, lambda _: None, save, worker)

    # All Stage 1 work precedes edits. Never keep more than one download batch in memory.
    for entries in stage1_jobs(lib, rows, archive, private):
        phase("stage1", entries)
        if budget.stop_reason:
            break
    phase("stage2", list(editor_jobs(lib, rows)))
    lib.run["l2"] = budget.snapshot()


def notify(lib, archive, webhook, url):
    if lib.run["sent"] or not (lib.run["new"] or lib.run["selected"]):
        return
    text = (f"科研论文更新 · {lib.today}\n新增筛选 {len(lib.run['new'])} 篇 · "
            f"本批可读 {lib.run['readable']} 篇 · 待处理 {lib.run['pending']} 篇\n{url}")
    response = requests.post(webhook, json={"msg_type": "text", "content": {"text": text}}, timeout=20,
                             allow_redirects=False)
    response.raise_for_status()
    body = response.json()
    if response.status_code != 200 or body.get("code", body.get("StatusCode")) != 0:
        raise RuntimeError("Unconfirmed delivery")
    path = archive / "delivery.json"
    delivery = read_json(path, {"first_date": lib.today, "ids": []})
    delivery["ids"] = sorted(set(delivery["ids"]) | {pid for pid, r in lib.rows.items() if "l1" in r})
    write_json(path, delivery)
    lib.run["sent"] = True
    lib.save()


def daily(lib, private):
    if not Path("library.js").exists() or lib.run.get("preview_only"):
        raise RuntimeError("Production requires the library reader and a non-preview directory")
    cost = Decimal(os.getenv("DAILY_CNY") or "30")
    limit = int(os.getenv("L2_LIMIT") or "100")
    rates = [Decimal(os.environ[k]) for k in ("L1_INPUT_CNY", "L1_OUTPUT_CNY")]
    if not 1 <= limit <= 100 or not all(x.is_finite() and x > 0 for x in [cost, *rates]):
        raise ValueError("Invalid daily resource limits")
    region, _, profiles = load_profiles(json.loads(FINAL_PROFILE.read_bytes()), models=(MODEL,))
    secret = os.environ["DASHSCOPE_API_KEY"]
    if not secret:
        raise ValueError("Missing credentials")
    try:
        result = collect(ArxivClient(), ARCHIVE)
        save_collection(ARCHIVE, result)
        lib.ingest(result, read_json(ARCHIVE / "delivery.json", {"first_date": result["dates"][-1], "ids": []}))
        lib.save()
    except (requests.RequestException, RuntimeError, ValueError):
        lib.run["collection_failed"] = True
    with model_client(region, secret) as client:
        previous = Decimal(lib.run.get("l2", {}).get("cost_charged_or_reserved_cny", "0"))
        screen(lib, client, ARCHIVE, cost - previous, rates)
        signal_path = private / "signals.json"
        previous_state = empty_state()
        if signal_path.exists():
            try:
                previous_state = load_state(signal_path)
            except ValueError:
                lib.run["signal_cache_invalid"] = True
        try:
            state, summary = refresh(ARCHIVE, datetime.fromisoformat(lib.today).date(),
                                     state=previous_state,
                                     github_token=os.getenv("GH_TOKEN"))
            atomic_json(signal_path, state)
        except Exception:
            state = previous_state
            summary = {"run_id": "offline", "started_at": datetime.now(timezone.utc).isoformat(), "status": "failed"}
        lib.run["signals"] = summary["status"]
        lib.rank(state, summary, datetime.now(timezone.utc).isoformat())
        lib.save()
        spent = Decimal(lib.run.get("l1", {}).get("cost_charged_or_reserved_cny", "0"))
        if spent < cost and not verify_model_catalog(client, [MODEL])["missing_models"]:
            run_l2(lib, client, profiles[MODEL], secret, ARCHIVE, private, limit, cost - spent)
        else:
            lib.select(limit)
    lib.run["states"] = dict(Counter(r["status"] for r in lib.rows.values()))


def main(command):
    today = os.environ["LIBRARY_DAY"]
    lib = Library(Path("library"), today)
    if command == "notify":
        owner, repo = os.environ["GITHUB_REPOSITORY"].split("/")
        notify(lib, ARCHIVE, os.environ["FEISHU_WEBHOOK"], f"https://{owner}.github.io/{repo}/")
    elif command == "update":
        try:
            daily(lib, private_cache(Path(os.environ["RUNNER_TEMP"]) / "library-private"))
        finally:
            lib.publish()
    else:
        raise ValueError("Invalid command")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception:
        sys.exit("Library operation failed. Private diagnostics suppressed.")
