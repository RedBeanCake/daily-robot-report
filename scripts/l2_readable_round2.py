"""Read-only five-paper L2 model comparison, with an estimated USD reservation cap."""
import json
import os
import random
import secrets
import time
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

from openai import OpenAI
from arxiv_collector import ARCHIVE
from paper_fulltext_fetch import acquire, private_cache
from paper_l2_analysis import canonical_json
from paper_l2_model_experiment import folded, key, safe_to_publish, model_client, FINAL_PROFILE
from paper_l2_dashscope import DashScopeL2Backend, RunBudget, load_profiles
from paper_library import SINGLE, digest, report_valid, valid_source
from scripts.library_daily import metadata, prepare
import paper_l2_v61 as single

IDS = ("2612.31345", "2612.30283", "2612.30630", "2612.29867", "2612.30834")
RATES = {"gpt-6-luna": (D("0.10"), D("0.50")), "gpt-6.2-sol": (D("2"), D("10"))}
CAP = 32768
LIMIT = D("1.50")
MILLION = D(1000000)


def cost(model, input_tokens, output_tokens):
    a, b = RATES[model]
    # Short-context rates; the caller rejects >272K conservative input projection.
    return (a * input_tokens + b * output_tokens) / MILLION


def run():
    tmp = Path(os.environ["RUNNER_TEMP"])
    out = tmp / "ohana-l2-round2"
    out.mkdir(exist_ok=False)
    private = private_cache(tmp / "library-private")
    root = Path("library")
    lib = SimpleNamespace(root=root)
    rows = {r["id"]: r for r in json.loads((root / "records/2026-12-21.json").read_bytes())}
    targets = []
    for pid in IDS:
        r = rows[pid]
        if r["status"] != "complete" or r["version"] != 1 or not report_valid(lib, r) or not valid_source(lib, r):
            raise ValueError("Historical control invalid")
        p = metadata(r, ARCHIVE)
        if not p:
            raise ValueError("Archive mismatch")
        targets.append({**r, "expected_abstract": p["abstract"], "parse_selection_reason": r["reason"], "planned_l3": False})
    # The current and original Qwen prompt digest are verified per paper.
    acquired = acquire(targets, cache_dir=private, require_local_body=True)
    rng = random.Random(secrets.randbits(128))
    mapping = {}
    metrics = []
    review = ["# Ohana L2 盲测第二轮：新版提示词（五篇论文）", ""]
    spent = D(0)
    qbudget = RunBudget(max_requests=5, max_output_tokens=5*CAP, limit_cny=D("3"), max_retry_requests=0)

    def checkpoint():
        (out / "review.md").write_text("\n".join(review), encoding="utf-8")
        (out / "metrics.json").write_text(json.dumps({"estimated_usd": str(spent), "limit_usd": str(LIMIT), "qwen_estimated_or_reserved_cny": str(qbudget.charged), "prompt_sha256": SINGLE["prompt_sha256"], "trials": metrics}, ensure_ascii=False, indent=2), encoding="utf-8")
        (out / "mapping.json").write_text(json.dumps(mapping, indent=2), encoding="utf-8")

    checkpoint()
    secret = os.environ["OPENAI_API_KEY"]
    qsecret = os.environ["DASHSCOPE_API_KEY"]
    region, _, profiles = load_profiles(json.loads(FINAL_PROFILE.read_bytes()), models=("qwen3.8-flash",))
    qclient = model_client(region, qsecret)
    if SINGLE["prompt_sha256"] != "f8cf47bb373bc74e1aa69db730e72a8af2bb6d12f78dfcd55b4191c1669c5a9f":
        raise ValueError("Unexpected revised prompt")
    client = OpenAI(api_key=secret, max_retries=0, timeout=420)
    for idx, (target, item) in enumerate(zip(targets, acquired["results"], strict=True)):
        pid = target["id"]
        r = rows[pid]
        try:
            request = prepare(target, item, private)
        except (ValueError, KeyError, TypeError, OSError, RecursionError):
            request = None
        if request is None:
            metrics.append({"id": pid, "status": "input_unavailable"})
            checkpoint()
            if idx == 0:
                break
            continue
        matched = (request.input_sha256 == r["input_sha256"] and request.parse_hashes == r["parse_hashes"]
                   and r["first_key"] == digest([key(r), r["content_hashes"], dict(SINGLE, prompt_sha256="1920b2d9c8b4764cb25d5493925d154c4ee1b690bbb6cf2b462643c451571903")]))
        if not matched:
            metrics.append({"id": pid, "status": "historical_input_mismatch"})
            checkpoint()
            if idx == 0:
                break
            continue
        # Never imply strict historical parity if either prompt or input changed.
        messages = request.messages()
        messages[0]["content"] = single.SYSTEM
        size_bound = len(canonical_json(messages).encode("utf-8")) + 256
        versions = []
        if size_bound > 272000:
            metrics.append({"id": pid, "status": "input_bound_too_large"})
            checkpoint()
            if idx == 0:
                break
            continue
        failed = False
        qbackend = DashScopeL2Backend(qclient, profiles["qwen3.8-flash"], qbudget, CAP, retries=0)
        try:
            qreply = qbackend.generate(messages)
            qrecord = single.inspect(qreply.content, request)
            qsource = qrecord.get("response")
            qtext = None
            inputs = json.loads(request.user_message)
            if qsource and all(k not in canonical_json(qsource) for k in (secret, qsecret)) and safe_to_publish(qsource, folded(inputs["paper_markdown"] + "\n\n" + inputs["archive_abstract"])):
                rendered = single.render(qsource, target)
                if all(k not in rendered for k in (secret, qsecret)):
                    qtext = rendered
            qa = qbackend.attempts[-1]
            metrics.append({"id": pid, "model": "qwen3.8-flash", "returned_model": qa["actual_model"], "same_historical_input": matched,
                            "status": qrecord["content_status"] if qtext else "unusable", "seconds": qa["elapsed_seconds"],
                            "input_tokens": qa["usage"]["input_tokens"], "output_tokens": qa["usage"]["output_tokens"],
                            "estimated_cny": qa["cost_cny"], "finish": qa["finish_reason"], "references_valid": qrecord.get("references_valid"),
                            "diagnostics": qrecord["diagnostics"][:20]})
            if qtext:
                versions.append(("qwen3.8-flash", qtext))
            else:
                failed = True
        except Exception as exc:
            metrics.append({"id": pid, "model": "qwen3.8-flash", "status": "request_failed", "error_type": type(exc).__name__, "reason": qbackend.failure})
            failed = True
        for model in RATES:
            reservation = cost(model, size_bound, CAP)
            if spent + reservation > LIMIT:
                metrics.append({"id": pid, "model": model, "status": "budget_deferred"})
                failed = True
                break
            started = time.monotonic()
            # Charge reservation on unknown response. No retry or fallback.
            try:
                response = client.chat.completions.create(
                    model=model, messages=messages, response_format={"type": "json_object"},
                    max_completion_tokens=CAP, reasoning_effort="low")
            except Exception as exc:
                spent += reservation
                metrics.append({"id": pid, "model": model, "status": "request_failed", "error_type": type(exc).__name__})
                failed = True
                break
            elapsed = round(time.monotonic() - started, 2)
            u = response.usage
            fee = cost(model, u.prompt_tokens, u.completion_tokens) if u else reservation
            spent += fee
            content = response.choices[0].message.content if (response.model == model or response.model.startswith(model + "-")) and response.choices[0].finish_reason == "stop" else None
            record = single.inspect(content, request)
            source = record.get("response")
            text = None
            if source and all(k not in canonical_json(source) for k in (secret, qsecret)):
                inputs = json.loads(request.user_message)
                if safe_to_publish(source, folded(inputs["paper_markdown"] + "\n\n" + inputs["archive_abstract"])):
                    rendered = single.render(source, target)
                    if all(k not in rendered for k in (secret, qsecret)):
                        text = rendered
            metrics.append({"id": pid, "model": model, "returned_model": response.model, "same_historical_input": matched,
                            "status": record["content_status"] if text else "unusable", "seconds": elapsed,
                            "input_tokens": u.prompt_tokens if u else None, "output_tokens": u.completion_tokens if u else None,
                            "estimated_usd": str(fee), "finish": response.choices[0].finish_reason,
                            "references_valid": record.get("references_valid"), "diagnostics": record["diagnostics"][:20]})
            if text is not None:
                versions.append((model, text))
            else:
                failed = True
        rng.shuffle(versions)
        review.extend(["", f"## {pid} · {r['title']}", "", "三种模型使用相同新版提示词，全文输入与第一轮匹配。"])
        mapping[pid] = {}
        for number, (model, text) in enumerate(versions, 1):
            label = chr(64 + number)
            mapping[pid][label] = model
            review.extend(["", f"### 版本 {label}", "", text, ""])
        checkpoint()
        if failed and idx == 0:
            break
    print("Round 2 finished; estimated USD:", spent, "Qwen estimated or reserved CNY:", qbudget.charged, "recorded trials:", len(metrics))


if __name__ == "__main__":
    run()
