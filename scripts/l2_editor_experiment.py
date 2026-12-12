"""Pinned replay of validated Stage 1 reports. No arXiv or Stage 1 calls."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import time
from zipfile import ZipFile

import paper_l2_resilient as resilient
from paper_l2_analysis import ModelCallError, canonical_json
from paper_l2_content import NORMALIZED_V3, report_lengths
from paper_l2_dashscope import DashScopeL2Backend, RunBudget
from paper_l2_editor import (BUDGET_PROMPT, BUDGET_VERSION, EditRequest, InvalidEdit, PROMPT, VERSION,
                             comparison, render_edit, validate_edit)
from paper_l2_editor_budget import measure, summarize
from paper_l2_model_experiment import (EDITOR_BUDGET, EDITOR_POLISH, EDITOR_RESILIENT, FLASH, atomic_json, estimated_cost, known_total, model_client,
                                       output_directory, preflight, verify_model_catalog)
from paper_signal_history import sha
from scripts.fulltext_experiment_inputs import (checked_run, download_artifact, verify_file, verify_repository)

RUN = "48972016991"
ARTIFACT = 16616253017
DIGEST = "d293d112e17efcc016f032a7bb368d5876bdabce4066ad235f5caff599ce34ad"
# First validated response per paper in original artifact order, before inspecting lengths.
SOURCES = {
    "2612.11656v1": ("UniWAVE", "6bb6485f03b010fcc0374a3d6fa15e380392f51782330e649f67773c8392a97b"),
    "2612.11069v1": ("RoboWorld100", "d06f22828758112f2c95eff83b428f92f08afc3ede348c325082738e38287604"),
    "2612.10741v1": ("WE-Dream", "08cea17d23a4cd59f81bc0bca0ceb6feb29fda094d9ea41330800ef950225149"),
}


def download(repository, destination):
    verify_repository(repository)
    run = checked_run(repository, RUN, ".github/workflows/l2-model-comparison-experiment.yml", attempt=1)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    download_artifact(repository, ARTIFACT, f"l2-technical-results-{RUN}-1", run, destination, expected_sha=DIGEST)


def load_sources(path):
    verify_file(path, DIGEST)
    with ZipFile(path) as archive:
        results = json.loads(archive.read("l2_results.json"))
    selected = {}
    for result in results:
        paper = result["paper"]
        key = f"{paper['id']}v{paper['version']}"
        if key not in SOURCES or key in selected or result["status"] != "validated":
            continue
        title, digest = SOURCES[key]
        source = result["response"]
        if (not result["first_output"]["full_validation_passed"] or source["paper"] != paper
                or source["schema_version"] != NORMALIZED_V3 or sha(canonical_json(source).encode()) != digest):
            raise ValueError("Invalid pinned Stage 1 response")
        selected[key] = {"id": key, "title": title, "stage1": source, "stage1_sha256": digest,
                         "stage1_alias": result["alias"], "stage1_model": result["model"],
                         "stage1_prompt_sha256": result["prompt_sha256"],
                         "before": report_lengths(source)["visible_section_characters"],
                         "status": "pending", "edited": None, "attempts": []}
    return [selected[key] for key in SOURCES]


def before_lengths(source, polished):
    lengths = report_lengths(source)["visible_section_characters"]
    if polished:
        del lengths["limitations"]
    return lengths


def fallback_lengths(request):
    if request.polished:
        return resilient.render(resilient.original_items(request.source), request.source,
                                polished=True, title=request.title)[1]
    return before_lengths(request.source, False)


def edit(request, backend, secret):
    started = time.monotonic()
    tolerant = isinstance(request, resilient.ResilientRequest)
    polished = tolerant and request.polished
    checks = {"links_checked": 0, "valid_links": 0}
    data = {"status": "fallback", "edited": None, "validation": checks,
            "after": None, "reduction_fraction": None}
    try:
        reply = backend.generate(request.messages())
        if tolerant:
            edited = resilient.recover(reply.content, request.source, checks, polished=polished)
        else:
            edited = validate_edit(reply.content, request.source, checks, budgeted=request.budgeted)
        if secret in canonical_json(edited):
            raise InvalidEdit("publication_withheld")
        if tolerant:
            _, after = resilient.render(edited, request.source, polished=polished, title=request.title)
        else:
            _, after = render_edit(edited, request.source, budgeted=request.budgeted)
        if tolerant or request.budgeted:
            visible = edited
            if polished:
                visible = dict(edited, results=edited["results"][:resilient.VISIBLE_RESULTS])
                data["folded_results"] = len(edited["results"]) - len(visible["results"])
            data["budget_metrics"] = measure(visible, request.source, after)
        before = sum(before_lengths(request.source, polished).values())
        data.update(status="edited", edited=edited, after=after, after_characters=sum(after.values()),
                    retained_fraction=sum(after.values()) / before, reduction_fraction=1 - sum(after.values()) / before)
    except InvalidEdit as error:
        data["error"] = str(error)
    except ModelCallError:
        data["error"] = backend.failure or "request_failed"
    except Exception:
        # Never publish raw exceptions, messages or unvalidated model output.
        data["error"] = "editor_error"
    if tolerant:
        if data["edited"] and (checks["warnings"] or checks["format_repairs"]):
            data["status"] = "partial"
        if not data["edited"]:
            after = fallback_lengths(request)
            fraction = sum(after.values()) / sum(before_lengths(request.source, polished).values())
            data.update(after=after, after_characters=sum(after.values()),
                        retained_fraction=fraction, reduction_fraction=1 - fraction)
        data["methods_share"] = data["after"]["methods"] / data["after_characters"]
    checks["passed"] = data["status"] in {"edited", "partial"}
    checks["link_validity"] = (checks["valid_links"] / checks["links_checked"] if checks["links_checked"] else None)
    data.update(attempts=backend.attempts, elapsed_seconds=round(time.monotonic() - started, 6))
    return data


def run(args, profile_data, *, client_factory=model_client):
    source_path = args.cache_dir.resolve() / "stage1.zip"
    rows = load_sources(source_path)
    output = args.output_dir.resolve()
    output_directory(source_path.parent, output)
    output.mkdir(mode=0o700, parents=True)
    region, verified, profiles = profile_data
    polished = args.mode == EDITOR_POLISH
    tolerant = polished or args.mode == EDITOR_RESILIENT
    budgeted = args.mode == EDITOR_BUDGET
    version, prompt = (BUDGET_VERSION, BUDGET_PROMPT) if budgeted else (VERSION, PROMPT)
    if tolerant:
        version, prompt = resilient.VERSION, resilient.PROMPT
        if polished:
            version, prompt = resilient.POLISH_VERSION, resilient.POLISH_PROMPT
        requests = [resilient.ResilientRequest(row["stage1"], polished, row["title"]) for row in rows]
    else:
        requests = [EditRequest(row["stage1"], budgeted) for row in rows]
    for row, request in zip(rows, requests):
        if polished:
            row["before"] = before_lengths(request.source, True)
        row["before_characters"] = sum(row["before"].values())
        row["editor_input_sha256"] = sha(request.messages()[1]["content"].encode())
    tokens = args.max_output_tokens
    budget = RunBudget(max_requests=4, max_output_tokens=4 * tokens, limit_cny=args.max_cost_cny, max_retry_requests=1)
    report = {"schema_version": "l2-editor-validation-v1", "run_id": args.run_id, "mode": args.mode,
              "source_run": RUN, "source_artifact": ARTIFACT, "source_sha256": DIGEST,
              "prompt_version": version, "prompt_sha256": sha(prompt.encode()), "model": FLASH,
              "region": region, "price_profile_verified_on": verified, "max_cost_cny": str(args.max_cost_cny),
              "max_output_tokens": tokens, "max_requests": 4, "retry_pool": 1,
              "concurrency": args.concurrency_per_model, "planned": len(rows)}
    started = time.monotonic()

    def save():
        attempts = [a for row in rows for a in row["attempts"]]
        cost, unknown = estimated_cost(attempts, "cost_cny")
        report.update(**budget.snapshot(), elapsed_seconds=round(time.monotonic() - started, 6),
                      published_analyses=sum(row["status"] in {"edited", "partial"} for row in rows),
                      comparison_complete=all(row["status"] != "pending" for row in rows),
                      estimated_cost_cny=cost, unknown_cost_attempts=unknown,
                      usage={k: known_total([a["usage"][k] for a in attempts])
                             for k in ("input_tokens", "output_tokens", "reasoning_tokens", "cached_tokens")})
        if budgeted or tolerant:
            report.update(budget_metrics=summarize(rows, rows[0]["before"]), requested_thinking=profiles[FLASH].thinking,
                          observed_thinking_modes=dict(Counter(a["observed_thinking_mode"] for a in attempts)),
                          edit_success_rate=report["published_analyses"] / len(rows))
            # Completion usage already includes reasoning. Preserve unknown attempts.
            report["usage"]["total_tokens"] = known_total([
                u["input_tokens"] + u["output_tokens"]
                if u["input_tokens"] is not None and u["output_tokens"] is not None else None
                for u in (a["usage"] for a in attempts)])
        if tolerant:
            report.update(resilient.metrics(rows))
        atomic_json(output / "editor_results.json", rows)
        atomic_json(output / "experiment_summary.json", report)
        temporary = output / ".review.tmp"
        temporary.write_text(resilient.comparison(rows, polished=polished) if tolerant else comparison(rows), encoding="utf8")
        temporary.replace(output / "review.md")

    save()
    try:
        report["preflight"] = preflight([(None, req, None) for req in requests], profiles, tokens, 1, args.max_cost_cny)
        if report["preflight"]["status"] != "ready":
            return report
        secret = os.environ.get("DASHSCOPE_API_KEY")
        if not secret:
            report["preflight"]["status"] = "missing_dashscope_api_key"
            return report
        with client_factory(region, secret) as client:
            if verify_model_catalog(client, (FLASH,))["missing_models"]:
                report["preflight"]["status"] = "required_exact_model_not_in_region_catalog"
                return report
            with ThreadPoolExecutor(max_workers=args.concurrency_per_model) as pool:
                futures = {pool.submit(edit, req, DashScopeL2Backend(client, profiles[FLASH], budget, tokens), secret): row
                           for row, req in zip(rows, requests)}
                for future in as_completed(futures):
                    futures[future].update(future.result())
                    save()
    finally:
        for row, request in zip(rows, requests):
            if row["status"] == "pending":
                row.update(status="not_executed", error="editor_unavailable")
                if tolerant:
                    after = fallback_lengths(request)
                    row.update(after=after, after_characters=sum(after.values()),
                               methods_share=after["methods"] / sum(after.values()))
        save()
    return report
