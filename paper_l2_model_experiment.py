"""Run the pinned, isolated T3-C2 model comparison and export analysis-only reports."""
import argparse
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, replace
from decimal import Decimal
import html
import json
import logging
import os
from pathlib import Path
import random
import re
from statistics import median
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
import time

from openai import APIError, DefaultHttpxClient, OpenAI

from paper_analysis_scheduler import ScheduleConfig, analysis_key, empty_analysis_state, record_attempt
from paper_fulltext_experiment import attach_pinned_abstracts, prepare_fixed_plan
from paper_fulltext_fetch import FetchConfig, acquire, private_cache
from paper_fulltext_parse_experiment import parse_acquisition, parser_sample
from paper_l2_analysis import (CONCISE_PROMPT, VERSION, inspect_response, prepare_l2, protocol_metadata, record_l2_completion, run_l2,
                               unique_json_object)
from paper_l2_content import (NORMALIZED_V3, OPTIONAL_SECTIONS, RESULT_METADATA, SECTIONS, V3, reading_report, report_lengths,
                              task_io_counts)
from paper_l2_dashscope import (BASE_URLS, BEIJING_BUSY_HOURS, FINAL_MODELS, MODELS, DashScopeL2Backend, RunBudget,
                                load_profiles, price)
from paper_l2_protocol import MISSING_SECTIONS, V2
from paper_l3_selection import select_l3
from paper_signal_history import sha

SMOKE = frozenset({"2612.09138v1", "2612.11656v1"})
REGRESSION = frozenset({"2612.10741v1", "2612.09794v1", "2612.11656v1"})
FINAL_SELECTION = "final_selection"
CONTENT_VALIDATION = "content_validation"
CONCISE = "concise_validation"
CONCISE_COMPARISON = "concise_comparison"
CONCISE_MODES = {CONCISE, CONCISE_COMPARISON}
CONCISE_SAMPLE = frozenset({"2612.11656v1"})
FLASH = "qwen3.8-flash"
FLASH_BASELINE = {
    "run_id": "48983555140-2", "artifact_id": 16621256725, "model": FLASH,
    "input_sha256": "f93e0d2664b4c82530a7a069ef457845cf5c57cc87f9be9106aabeaaf5a37ac0",
    "prompt_sha256": "e3be8fc3bf4d199ab9d34e9f1903bc735d2fd4fcb6ed6074977540f55f99cdf1",
    "max_output_tokens": 32768,
    # Snapshot from the validated control. Never add these figures to the current run's totals.
    "schema_valid": True, "reported_sections": 13, "task_entries": 3, "tasks_with_both": 3,
    "visible_body_characters": 4701, "methods_characters": 1055, "other_sections_characters": 3646,
    "methods_share_of_visible_body": 1055 / 4701,
    "usage": {"input_tokens": 82296, "output_tokens": 18627, "reasoning_tokens": 12977, "cached_tokens": 79872},
    "estimated_cost_cny": "0.0602193", "request_seconds_sum": 148.764246,
}
FOUR_MODEL_MODES = {FINAL_SELECTION, CONTENT_VALIDATION}
EDITOR = "editor_validation"
EDITOR_BUDGET = "editor_budget_validation"
EDITOR_RESILIENT = "editor_resilient_validation"
EDITOR_POLISH = "editor_polish_validation"
BUDGET_EDITOR_MODES = {EDITOR_BUDGET, EDITOR_RESILIENT, EDITOR_POLISH}
EDITOR_MODES = {EDITOR} | BUDGET_EDITOR_MODES
BEIJING_MODES = FOUR_MODEL_MODES | CONCISE_MODES | EDITOR_MODES
FINAL_SAMPLE = frozenset({"2612.11656v1", "2612.10741v1", "2612.11069v1"})
PRODUCTION_VALIDATION = "production_validation"
# Internal mode of the separate two-stage runner, never a model comparison choice.
PIPELINE = "l2_end_to_end"
# Run 48957829829 l2_results.json, comma-joined versioned IDs in plan order.
PIPELINE_DIGEST = "cd4330ad8ec7e923b9e3cb41fd722360fa231a16cfd4b2a50e76ec9a1d1e21be"
COHORTS = {"smoke": SMOKE, "full": None, "regression": REGRESSION, PRODUCTION_VALIDATION: None,
           FINAL_SELECTION: FINAL_SAMPLE, CONTENT_VALIDATION: FINAL_SAMPLE,
           CONCISE: CONCISE_SAMPLE, CONCISE_COMPARISON: CONCISE_SAMPLE}
RETRY_POOL = {"smoke": 2, "full": 3, "regression": 3, PRODUCTION_VALIDATION: 3, FINAL_SELECTION: 3, CONTENT_VALIDATION: 3,
              CONCISE: 1, CONCISE_COMPARISON: 1}
EXPERIMENT_PROTOCOL = V2
MAX_OUTPUT_TOKENS = 32_768
DEFAULT_CONCURRENCY = 2
FLASH_MAX_CONCURRENCY = 6
PRODUCTION_VALIDATION_PAPERS = 30
REPORT_NAMES = ("experiment_summary.json", "model_metrics.json", "l2_results.json",
                "reassessment_comparison.json", "l3_selection_comparison.json")
CHECKPOINT_NAME = "experiment_checkpoint.json"
ROOT = Path(__file__).resolve().parent
DEFAULT_PROFILE = ROOT / "configs/dashscope-l2-cn-beijing.json"
FINAL_PROFILE = ROOT / "configs/dashscope-l2-final-selection-cn-beijing.json"


def selected_papers(plan, mode):
    if mode in (PRODUCTION_VALIDATION, PIPELINE):
        rows = plan["l2"]
        if mode == PIPELINE and sha(",".join(map(key, rows)).encode()) != PIPELINE_DIGEST:
            raise ValueError("Plan differs from the fixed 30 versioned papers")
        if len(rows) != PRODUCTION_VALIDATION_PAPERS or len({row["id"] for row in rows}) != len(rows):
            raise ValueError("Production validation requires the fixed 30-paper L2 plan")
        preview = {key(row) for row in plan["l3"]}
        return [{**row, "planned_l3": key(row) in preview, "parse_selection_reason": "fixed_daily_l2_plan"} for row in rows]
    targets = parser_sample(plan)
    cohort = COHORTS[mode]
    return [row for row in targets if key(row) in cohort] if cohort is not None else targets


def key(row):
    return analysis_key(row["id"], row["version"])


def selected_models(mode):
    if mode == CONCISE_COMPARISON:
        return tuple(model for model in FINAL_MODELS if model != FLASH)
    if mode in FOUR_MODEL_MODES:
        return FINAL_MODELS
    return (FLASH,) if mode in {PRODUCTION_VALIDATION, CONCISE, *EDITOR_MODES} else MODELS


def check_region(mode, region):
    if mode in BEIJING_MODES and region != "cn-beijing":
        raise ValueError(f"{mode} requires the Beijing DashScope endpoint")


def experiment_protocol(mode):
    return V3 if mode in (CONTENT_VALIDATION, PIPELINE) or mode in CONCISE_MODES else EXPERIMENT_PROTOCOL


def experiment_prompt(mode):
    return CONCISE_PROMPT if mode in CONCISE_MODES else experiment_protocol(mode)


def experiment_concurrency(mode, requested):
    flash_only = mode == PRODUCTION_VALIDATION
    maximum = FLASH_MAX_CONCURRENCY if flash_only else 3
    if requested is None:
        if mode == CONCISE_COMPARISON:
            return 1
        return FLASH_MAX_CONCURRENCY if flash_only else DEFAULT_CONCURRENCY
    if type(requested) is not int or not 1 <= requested <= maximum:
        raise ValueError(f"concurrency_per_model must be in [1, {maximum}] for {mode}")
    return requested


def json_file(path, content):
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def prepare(args):
    """Run arXiv acquisition and parsing without a DashScope credential in this step."""
    cache = private_cache(args.cache_dir)
    code_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    args.sample, args.previous_state, args.manual = "daily", None, None
    for name, default in asdict(ScheduleConfig()).items():
        setattr(args, name, default)
    plan, _, provenance = prepare_fixed_plan(args, code_sha)
    selected = selected_papers(plan, args.mode)
    targets = attach_pinned_abstracts(selected, args.archive_dir, provenance["archive_files"])
    started = time.monotonic()
    response = acquire(targets, cache_dir=cache, config=FetchConfig(max_papers=len(targets)), require_local_body=True)
    parsed = parse_acquisition(targets, {key(row): row for row in response["results"]}, cache_dir=cache, run_id=args.run_id,
                               acquisition_seconds=time.monotonic() - started, provenance=provenance)
    prepared = {"plan": plan, "mode": args.mode, "run_id": args.run_id, "parsed": parsed, "arxiv_budget": response["budget"]}
    if args.mode == PIPELINE:
        for diag, result in zip(parsed["papers"], response["results"], strict=True):
            diag["html_cache_hit"] = (result.get("html") or {}).get("reused") == "cache"
    if experiment_protocol(args.mode) == V3:
        prepared["archive_abstracts"] = {key(row): row["expected_abstract"] for row in targets}
    json_file(cache / "prepared.json", prepared)


def load_prepared(args):
    cache = private_cache(args.cache_dir)
    prepared = json.loads((cache / "prepared.json").read_bytes())
    if prepared["mode"] != args.mode or prepared["run_id"] != args.run_id:
        raise ValueError("Prepared input belongs to another comparison")
    plan = prepared["plan"]
    targets = selected_papers(plan, args.mode)
    parsed = prepared["parsed"]
    diagnostics = {key(row): row for row in parsed["papers"]}
    if set(diagnostics) != {key(row) for row in targets}:
        raise ValueError("Prepared parse diagnostics disagree with the fixed sample")
    protocol = experiment_protocol(args.mode)
    abstracts = prepared.get("archive_abstracts", {}) if protocol == V3 else {}
    entries, incomplete = [], []
    for row in targets:
        diag = diagnostics[key(row)]
        if diag["status"] != "parsed":
            incomplete.append({"id": row["id"], "version": row["version"],
                               "reason": diag.get("failure_reason") or diag["status"]})
            continue
        try:
            folder = cache / f"parse-{args.run_id}" / key(row)
            document = (folder / "paper_document.json").read_bytes()
            markdown = (folder / "paper.md").read_bytes()
            if sha(document) != diag["paper_document_sha256"] or sha(markdown) != diag["markdown_sha256"]:
                raise ValueError("Private parse output no longer matches its diagnostic SHA-256")
            abstract, markdown_text = abstracts.get(key(row)), markdown.decode()
            parsed_document = json.loads(document)
            request = prepare_l2(parsed_document, row, markdown=markdown_text, protocol=protocol,
                                 archive_abstract=abstract, prompt_version=experiment_prompt(args.mode))
            if args.mode == PIPELINE:
                anchors = {b["block_id"]: b["source_anchor"] for b in parsed_document["blocks"]
                           if re.fullmatch(r"[A-Za-z0-9.:-]{1,80}", b.get("source_anchor", ""))}
                row = dict(row, anchors=anchors)
            if request.parse_hashes != {"body_sha256": diag["source_sha256"],
                                        "paper_document_sha256": diag["paper_document_sha256"],
                                        "markdown_sha256": diag["markdown_sha256"]}:
                raise ValueError("Private paper identity no longer matches the fixed parse")
            entries.append((row, request, folded(markdown_text + ("\n\n" + abstract if abstract is not None else ""))))
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            if args.mode != PIPELINE:
                raise
            incomplete.append({"id": row["id"], "version": row["version"], "reason": "private_input_invalid"})
    summary_fields = ("planned", "acquired", "admitted", "parsed", "acquisition_seconds", "parse_seconds", "failure_reasons")
    parse_stats = {name: parsed[name] for name in summary_fields if name in parsed}
    if args.mode == PIPELINE:
        parse_stats["html_cache_hits"] = sum(bool(row.get("html_cache_hit")) for row in diagnostics.values())
    return {**plan, "l2": targets}, entries, incomplete, prepared["arxiv_budget"], parse_stats


def folded(text):
    return " ".join(html.unescape(text).casefold().split())


def safe_to_publish(value, paper):
    """Withhold output containing long verbatim slices of the source projection."""
    if isinstance(value, dict):
        return all(safe_to_publish(item, paper) for item in value.values())
    if isinstance(value, list):
        return all(safe_to_publish(item, paper) for item in value)
    if not isinstance(value, str):
        return True
    text = folded(value)
    width = 128
    return not any(text[start:start + width] in paper for start in range(0, len(text) - width + 1, 16))


def preflight(entries, profiles, max_tokens, extra_requests, limit_cny):
    estimates = []
    for _, request, _ in entries:
        for profile in profiles.values():
            estimates.append(profile.request_estimate(request.messages(), max_tokens))
    fees = [item.cost_cny for item in estimates]
    primary = sum(fees, Decimal(0))
    with_retries = primary + max(fees, default=Decimal(0)) * extra_requests
    return {"status": "ready" if primary <= limit_cny else "cost_preflight_refused",
            "input_tokens_projected_total": sum(item.input_tokens for item in estimates),
            "input_projection_counts": dict(Counter(item.input_basis for item in estimates)),
            "primary_cost_estimate_cny": str(primary), "cost_estimate_with_retry_pool_cny": str(with_retries),
            "budget_rate_basis_by_model": {name: profile.budget_rate_basis for name, profile in profiles.items()},
            "strict_cost_upper_bound": False}


def observed_validation(content, block_ids, protocol=VERSION):
    return inspect_response(content, block_ids, protocol)[2]


def pending_result(row, name, alias, protocol, prompt_version):
    return {"paper": {"id": row["id"], "version": row["version"]}, "model": name, "alias": alias,
            **protocol_metadata(protocol, prompt_version),
            "task_state": "not_executed", "status": "not_executed", "reason": None, "response": None, "attempts": [],
            "kind_normalization_count": 0, "kind_normalizations": [],
            "first_output": observed_validation(None, (), protocol)}


def analyze_task(client, profile, entry, alias, budget, max_tokens, api_key):
    row, request, private_text = entry
    backend = DashScopeL2Backend(client, profile, budget, max_tokens)
    started = time.monotonic()
    selection = None
    try:
        result = run_l2(request, backend)
        outcome = result.to_dict()
        analysis = outcome["response"]
        for change in outcome["kind_normalizations"]:
            before = change["before"]
            if api_key in before or not safe_to_publish(before, private_text):
                change.update(before=None, before_withheld=True)
        # Only validated and publishable generated analysis enters public results or later selection.
        if (result.status == "validated" and api_key not in result.response_json
                and safe_to_publish(analysis, private_text)):
            selection = result
        elif result.status == "validated":
            outcome.update(status="publication_withheld", reason="private_content_detected", response=None)
        elif backend.failure:
            outcome["reason"] = backend.failure
        first = result.validation or observed_validation(backend.answer, request.block_ids, request.protocol)
        first["full_validation_passed"] = result.status == "validated" if backend.answer is not None else None
        if request.protocol == V2 and first["full_validation_passed"]:
            missing = analysis["missing_information"]
            first["unknown_sections"] = [name for name in MISSING_SECTIONS if missing.get(name, {}).get("status") == "unknown"]
        if request.protocol == V3 and first["full_validation_passed"]:
            first["missing_sections"] = {name: gap["status"] for name, gap in analysis["missing_information"].items()}
            first["unknown_sections"] = [name for name, status in first["missing_sections"].items() if status == "unknown"]
            first["task_io"] = task_io_counts(analysis["analysis"]["task"])
            first["missing_result_metadata"] = {name: sum(row.get(name) is None for row in analysis["analysis"]["results"])
                                                for name in RESULT_METADATA}
            if selection is not None:
                outcome["content_lengths"] = report_lengths(analysis)
        outcome.update(first_output=first, task_state="failed" if result.status == "failed" else "completed")
        if result.status == "failed" and not backend.attempts and budget.stop_reason:
            outcome.update(status="not_executed", task_state="not_executed")
    except Exception:
        # SDK errors or local processing exceptions can contain the private payload.
        outcome = pending_result(row, profile.requested, alias, request.protocol, request.prompt_version)
        outcome.update(task_state="failed", status="failed", reason="task_exception")
        selection = None
    return ({**outcome, "alias": alias, "attempts": backend.attempts,
             "elapsed_seconds": round(time.monotonic() - started, 6)}, selection)


def compare_models(client, profiles, entries, aliases, config, budget, results, checkpoint, on_completion, *, api_key):
    def worker(name, entry):
        return analyze_task(client, profiles[name], entry, aliases[name], budget, config["max_output_tokens"], api_key)

    return dispatch(entries, profiles, config["concurrency_per_model"], budget, results, checkpoint, on_completion, worker)


def dispatch(entries, models, slots, budget, results, checkpoint, on_completion, worker):
    """Bound submitted work and keep checkpoint callbacks on the coordinating thread."""
    queues = {name: deque(entries) for name in models}
    active = Counter()
    futures = {}
    selections = {}
    with ThreadPoolExecutor(max_workers=len(queues) * slots) as pool:
        while futures or (not budget.stop_reason and any(queues.values())):
            submitted = False
            for name in queues:
                while queues[name] and active[name] < slots and not budget.stop_reason:
                    entry = queues[name].popleft()
                    task = (key(entry[0]), name)
                    future = pool.submit(worker, name, entry)
                    futures[future] = task
                    active[name] += 1
                    results[task]["task_state"] = "running"
                    submitted = True
            if submitted:
                checkpoint("running")
            if not futures:
                break
            try:
                done, _ = wait(futures, return_when=FIRST_COMPLETED)
            except KeyboardInterrupt:
                budget.stop("comparison_interrupted")
                continue
            for future in done:
                task = futures.pop(future)
                active[task[1]] -= 1
                try:
                    outcome, selection = future.result()
                except Exception:
                    outcome = {**results[task], "task_state": "failed", "status": "failed",
                               "reason": "task_exception", "elapsed_seconds": None}
                    selection = None
                results[task] = outcome
                if selection is not None:
                    selections[task] = selection
                on_completion(task, outcome)
    return selections


def selection_results(plan, models, aliases, selections):
    decisions = {}
    for name in models:
        state = empty_analysis_state()
        selected = []
        for row in plan["l2"]:
            if result := selections.get((key(row), name)):
                record_attempt(state, row, "parsed", details=result.request.parse_hashes)
                record_l2_completion(state, result)
                selected.append(result)
        decisions[aliases[name]] = select_l3(plan, selected, state=state)
    return decisions


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def known_total(numbers):
    available = [number for number in numbers if number is not None]
    return {"known_total": sum(available) if available else None,
            "known_attempts": len(available), "unknown_attempts": len(numbers) - len(available)}


def validation_metrics(results, planned):
    outputs = [row["first_output"] for row in results if row["first_output"]["json_valid"] is not None]
    count = len(outputs)
    json_ok = sum(row["json_valid"] is True for row in outputs)
    schema_ok = sum(row["schema_valid"] is True for row in outputs)
    full_ok = sum(row["full_validation_passed"] is True for row in outputs)
    core_ok = sum(row["core_content_complete"] is True for row in outputs)
    cited = sum(row["citation_total"] or 0 for row in outputs)
    valid = sum(row["citation_valid"] or 0 for row in outputs)
    errors = Counter(error["constraint"] for row in outputs if row["full_validation_passed"] is False
                     for error in row["errors"])
    with_unknowns = [row["unknown_sections"] for row in outputs if "unknown_sections" in row]
    unknowns = Counter(name for sections in with_unknowns for name in sections)
    section_names = OPTIONAL_SECTIONS if any(row.get("schema_version") == NORMALIZED_V3 for row in results) else MISSING_SECTIONS
    return {"first_outputs": count, "first_json_parse_passes": json_ok, "first_json_parse_pass_rate": ratio(json_ok, count),
            "first_schema_passes": schema_ok, "first_schema_pass_rate": ratio(schema_ok, count),
            "first_schema_pass_rate_of_planned": ratio(schema_ok, planned),
            "first_full_validation_pass_rate": ratio(full_ok, count),
            "post_normalization_full_validation_pass_rate": ratio(full_ok, count),
            "full_validation_pass_rate_of_planned": ratio(full_ok, planned),
            "core_content_complete_count": core_ok, "core_content_complete_rate": ratio(core_ok, count),
            "core_content_complete_rate_of_planned": ratio(core_ok, planned),
            "citations_total": cited, "citations_valid": valid, "citation_valid_rate": ratio(valid, cited),
            "unknown_sections": {"validated_outputs_measured": len(with_unknowns),
                                 "outputs_with_unknown_sections": sum(bool(sections) for sections in with_unknowns),
                                 "counts_by_section": {name: unknowns[name] for name in section_names}},
            "validation_failure_counts": dict(sorted(errors.items()))}


def content_metrics(results):
    if not any(row.get("schema_version") == NORMALIZED_V3 for row in results):
        return {}
    outputs = [row["first_output"] for row in results if "missing_sections" in row["first_output"]]
    # Historical V3 rows predate the visible-body counters. Replay from the public response.
    lengths = [row["content_lengths"] if "visible_body_characters" in row["content_lengths"]
               else report_lengths(row["response"]) for row in results if "content_lengths" in row]
    missing_required = Counter(".".join(map(str, (*error["path"], field))) for row in results
                               for error in row["first_output"]["errors"] for field in error.get("missing_fields", ()))
    missing_by_section = {name: Counter(output["missing_sections"][name] for output in outputs
                                        if name in output["missing_sections"]) for name in SECTIONS}
    coverage = {}
    for name, missing in missing_by_section.items():
        unknown = missing["unknown"]
        missing_count = sum(missing.values())
        reported = len(outputs) - missing_count
        coverage[name] = {"reported": reported, "explained_missing": missing_count - unknown, "unknown": unknown,
                          "coverage_rate": ratio(reported, len(outputs))}
    task_io = {key: sum(output.get("task_io", {}).get(key, 0) for output in outputs)
               for key in ("task_entries", "with_input", "with_output", "with_both")}
    task_io.update({f"{name}_rate": ratio(task_io[f"with_{name}"], task_io["task_entries"])
                    for name in ("input", "output", "both")})
    return {"content_metrics": {
        "validated_outputs_measured": len(outputs),
        "published_lengths_measured": len(lengths),
        "mean_other_sections_characters": ratio(
            sum(row["visible_body_characters"] - row["methods_characters"] for row in lengths), len(lengths)),
        "task_io": task_io,
        "section_coverage": coverage,
        "missing_sections_by_status": {name: dict(missing) for name, missing in missing_by_section.items()},
        "missing_result_metadata": {name: sum(output["missing_result_metadata"][name] for output in outputs)
                                    for name in RESULT_METADATA},
        "missing_required_fields": dict(sorted(missing_required.items())),
        "mean_visible_section_characters": {
            name: ratio(sum(row["visible_section_characters"][name] for row in lengths), len(lengths))
            for name in SECTIONS},
        "mean_section_characters": {name: ratio(sum(row["section_characters"][name] for row in lengths), len(lengths))
                                    for name in SECTIONS},
        **{f"mean_{field}": ratio(sum(row[field] for row in lengths), len(lengths))
           for field in ("report_characters", "reading_body_characters", "abstract_characters", "methods_characters",
                         "methods_share_of_report", "methods_share_of_reading_body",
                         "visible_body_characters", "methods_share_of_visible_body")},
    }}


def failure_metrics(results):
    return {"failed_analysis_reasons": dict(Counter(row["reason"] for row in results if row["task_state"] == "failed")),
            "not_executed_reasons": dict(Counter(row["reason"] for row in results
                                                if row["task_state"] == "not_executed" and row["reason"])),
            "request_failure_reasons": dict(Counter(attempt["failure_reason"] for row in results
                                                   for attempt in row["attempts"] if attempt["failure_reason"]))}


def estimated_cost(attempts, field):
    known = [Decimal(row[field]) for row in attempts if row.get(field) is not None]
    return (str(sum(known)) if known else None, len(attempts) - len(known))


def model_metrics(results, decisions, aliases, target_count):
    metrics = {}
    for alias in sorted(aliases.values()):
        rows = [row for row in results if row["alias"] == alias]
        attempts = [attempt for row in rows for attempt in row["attempts"]]
        api_ok = sum(row["api_success"] for row in attempts)
        cost, unknown_cost = estimated_cost(attempts, "cost_cny")
        budget_cost, _ = estimated_cost(attempts, "budget_cost_cny")
        latencies = [row["elapsed_seconds"] for row in attempts]
        metrics[alias] = {"planned_papers": target_count, "started_papers": sum(bool(row["attempts"]) for row in rows),
                          "api_attempts": len(attempts), "api_successes": api_ok, "api_success_rate": ratio(api_ok, len(attempts)),
                          **validation_metrics(rows, target_count),
                          **content_metrics(rows),
                          **failure_metrics(rows),
                          "kind_normalization_count": sum(row["kind_normalization_count"] for row in rows),
                          "fully_validated": sum(row["status"] in {"validated", "publication_withheld"} for row in rows),
                          "published": sum(row["status"] == "validated" for row in rows),
                          "task_counts": task_counts(rows),
                          "usage": {metric: known_total([row["usage"][metric] for row in attempts])
                                    for metric in ("input_tokens", "output_tokens", "reasoning_tokens", "cached_tokens")},
                          "estimated_cost_cny": cost, "attempts_with_unknown_cost": unknown_cost,
                          "known_budget_cost_cny": budget_cost,
                          "usage_rate_bases": dict(Counter(row["cost_rate_basis"] for row in attempts if row["cost_rate_basis"])),
                          "observed_thinking_modes": dict(Counter(row["observed_thinking_mode"] for row in attempts
                                                                  if row["api_success"])),
                          "request_seconds_sum": round(sum(latencies), 6) if latencies else None,
                          "request_seconds_median": median(latencies) if latencies else None,
                          "outcomes": dict(Counter(row["status"] for row in rows))}
        if alias in decisions:
            review = decisions[alias]["reassessments"].values()
            metrics[alias]["scores"] = {axis: {score: sum(row["l2"][axis]["score"] == score for row in review)
                                               for score in range(6)} for axis in ("relevance", "inspiration")}
            metrics[alias]["score_delta"] = {axis: dict(sorted(Counter(
                row["score_delta"][axis] for row in review if row["score_delta"][axis] is not None
            ).items())) for axis in ("relevance", "inspiration")}
    return metrics


def review_text(text, names):
    value = " ".join(str(text).split())
    for name in sorted(names, key=len, reverse=True):
        value = re.sub(re.escape(name), "[匿名模型]", value, flags=re.I)
    # Treat generated content as text, including Markdown links or headings.
    return re.sub(r"([\\`*_[\]()!|])", r"\\\1", html.escape(value))


def section_text(value, names):
    status = value["status"]
    if status != "reported":
        return [f"- {status} · {review_text(value['reason'], names)}" if "reason" in value else f"- {status}"]
    lines = []
    for group in ("items", "details", "protocols", "key_results"):
        for item in value.get(group, ()):
            text = item.get("text")
            if text is None:
                fields = {k: v for k, v in item.items() if k != "block_ids" and v is not None}
                text = json.dumps(fields, ensure_ascii=False)
            lines.append(f"- {review_text(text, names)} 〔{', '.join(item['block_ids'])}〕")
    return lines


def render_review(targets, results, names):
    headings = {"motivation": "研究动机", "method": "核心方法", "training": "训练设置",
                "experiments": "实验评估", "research_inspiration": "科研启发"}
    limitations = {"author_claims": "作者主张", "demonstrated": "证据支持", "unverified": "尚未验证",
                   "author_limitations": "作者局限", "analysis_limitations": "分析局限"}
    v3 = any(row.get("schema_version") == NORMALIZED_V3 for row in results)
    lines = ["# L2 盲评", "",
             "核心方法 30% · 训练与实验事实 25% · 信息密度与阅读体验 20% · 科研启发 15% · R/T 合理性 10%", "",
             "Block ID 存在性校验不代表语义正确。请以原文核对语义和数值。", ""]
    by_id = {(row["paper"]["id"], row["paper"]["version"], row["alias"]): row for row in results}
    aliases = sorted({row["alias"] for row in results})
    for paper in targets:
        lines.extend([f"## {key(paper)} · {review_text(paper['title'], names)}", ""])
        if v3:
            lines.extend([f"[原论文（arXiv）](https://arxiv.org/abs/{key(paper)})", ""])
        for alias in aliases:
            row = by_id.get((paper["id"], paper["version"], alias))
            lines.extend([f"### {alias}", ""])
            if not row or not row["response"]:
                lines.extend(["没有通过校验且可公开的结果。", ""])
                continue
            analysis = row["response"]
            if analysis["schema_version"] == NORMALIZED_V3:
                lines.extend(reading_report(analysis, lambda value: "<br>".join(
                    review_text(part, names) for part in str(value).split("\n"))))
                continue
            overview = analysis["overview"]
            lines.append("**贡献** " + review_text(overview["contribution"]["text"], names)
                         + f" 〔{', '.join(overview['contribution']['block_ids'])}〕")
            lines.append("**推荐理由** " + review_text(overview["recommendation"]["text"], names)
                         + f" 〔{', '.join(overview['recommendation']['block_ids'])}〕")
            for axis, axis_label in (("relevance", "R"), ("inspiration", "T")):
                score = analysis["reassessment"][axis]
                lines.append(f"**{axis_label} {score['score']}** " + review_text(score["reason"], names)
                             + f" 〔{', '.join(score['block_ids'])}〕")
            for section, title in headings.items():
                lines.extend(["", f"**{title}**", *section_text(analysis["analysis"][section], names)])
                if section == "experiments":
                    for field, label in (("protocols", "实验协议"), ("key_results", "主要实验结果")):
                        gap = analysis.get("missing_information", {}).get(f"experiments.{field}")
                        if gap:
                            lines.extend(f"{entry} · {label}" for entry in section_text(gap, names))
            for section, title in limitations.items():
                lines.extend(["", f"**{title}**", *section_text(analysis["analysis"]["evidence_and_limitations"][section], names)])
            lines.append("")
    return "\n".join(lines) + "\n"


def profile_metadata(profile):
    metadata = {"requested_model": profile.requested, "documented_snapshots": sorted(profile.allowed_versions - {profile.requested}),
            "context_tokens": profile.context_tokens, "max_input_tokens": profile.max_input_tokens,
            "max_output_tokens": profile.max_output_tokens, "thinking_requested": profile.thinking,
            "temperature": "provider_default", "json_mode": "json_object", "stream": profile.stream,
            "documented_default_reasoning_effort": profile.documented_reasoning_effort,
            "request_parameters": {"max_output_field": "max_completion_tokens", "n": 1,
                                   "enable_search": False if profile.send_search_flag else None,
                                   "enable_thinking": None if profile.thinking == "default" else profile.thinking == "on",
                                   "reasoning_effort": None, "thinking_budget": None, "temperature": None},
            "search": False, "tools": False, "budget_rate_basis": profile.budget_rate_basis,
            "capability_source": profile.capability_source, "pricing_source": profile.pricing_source,
            "tariff_cny_per_million_tokens": [{"max_input_tokens": tier.max_input_tokens, "input": str(tier.input_rate),
                                            "output": str(tier.output_rate),
                                            "cached_input": str(tier.cache_rate) if tier.cache_rate is not None else None}
                                           for tier in profile.tiers]}
    if profile.beijing_off_peak_multiplier is not None:
        metadata["off_peak_tariff"] = {"timezone": "Asia/Shanghai", "start_hour": BEIJING_BUSY_HOURS.stop,
                                       "end_hour": BEIJING_BUSY_HOURS.start, "multiplier": str(profile.beijing_off_peak_multiplier)}
    return metadata


def output_directory(cache, destination):
    if (destination.exists() or destination.is_relative_to(ROOT) or destination.is_relative_to(cache)
            or cache.is_relative_to(destination)):
        raise ValueError("Reports require a new directory separate from the repository and private cache")


def atomic_json(path, payload):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(payload, output, ensure_ascii=False, indent=2, allow_nan=False)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
            output.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def task_counts(results):
    counts = Counter(row["task_state"] for row in results)
    return {state: counts[state] for state in ("completed", "failed", "running", "not_executed")}


def update_summary(report, budget, results, started, status):
    attempts = [attempt for row in results for attempt in row["attempts"]]
    cost, unknown_cost = estimated_cost(attempts, "cost_cny")
    report.update(**budget.snapshot(), task_counts=task_counts(results), experiment_status=status,
                  comparison_complete=status == "complete",
                  published_analyses=sum(row["status"] == "validated" for row in results),
                  validation=validation_metrics(results, report["config"]["planned_analyses"]),
                  **content_metrics(results),
                  failures=failure_metrics(results),
                  known_applicable_cost_estimate_cny=cost, attempts_with_unknown_applicable_cost=unknown_cost,
                  comparison_seconds=round(time.monotonic() - started, 6))


def save_checkpoint(destination, report, results, decisions, aliases, target_count):
    # Keep results and their matching metrics in one atomic file for abrupt runner termination.
    atomic_json(destination / CHECKPOINT_NAME, {
        "experiment_summary": report, "l2_results": results,
        "model_metrics": model_metrics(results, decisions, aliases, target_count),
    })


def log_completion(task, outcome, report):
    if outcome["task_state"] == "not_executed":
        return
    attempts = outcome["attempts"]
    totals = {name: known_total([row["usage"][name] for row in attempts])
              for name in ("input_tokens", "output_tokens", "reasoning_tokens", "cached_tokens")}
    cost, unknown_cost = estimated_cost(attempts, "cost_cny")
    counts = report["task_counts"]
    finished = counts["completed"] + counts["failed"]
    planned = report["config"]["planned_analyses"]
    elapsed = outcome["elapsed_seconds"]
    print(f"L2 {finished}/{planned} | {task[1]} {task[0]} | {outcome['status']} "
          f"| elapsed_seconds={elapsed if elapsed is not None else 'unknown'} "
          f"| tokens={json.dumps(totals, separators=(',', ':'))} "
          f"| estimated_cny={cost if cost is not None else 'unknown'} (unknown_attempts={unknown_cost}) "
          f"| cumulative_estimated_cny={report['known_applicable_cost_estimate_cny']} "
          f"| charged_or_reserved_cny={report['cost_charged_or_reserved_cny']}", flush=True)


def write_reports(destination, report, results, decisions, targets, model_mapping, names):
    with TemporaryDirectory(dir=destination.parent) as temporary:
        stage = Path(temporary)
        contents = [report, model_metrics(results, decisions, model_mapping, len(targets)), results]
        if report["comparison_complete"]:
            contents.extend([
                {alias: value["reassessments"] for alias, value in decisions.items()},
                {alias: {name: value[name] for name in ("automatic", "automatic_unused", "not_eligible")}
                 for alias, value in decisions.items()},
            ])
            (stage / "review.md").write_text(render_review(targets, results, names), encoding="utf-8")
        for name, payload in zip(REPORT_NAMES, contents):
            json_file(stage / name, payload)
        for path in stage.iterdir():
            path.replace(destination / path.name)


def model_client(region, api_key):
    # Never enable verbose request logging in this experiment.
    logging.getLogger("openai").setLevel(logging.CRITICAL)
    logging.getLogger("httpx").setLevel(logging.CRITICAL)
    logging.getLogger("httpx2").setLevel(logging.CRITICAL)
    return OpenAI(api_key=api_key, base_url=BASE_URLS[region], timeout=120, max_retries=0,
                  http_client=DefaultHttpxClient(follow_redirects=False, trust_env=False))


def verify_model_catalog(client, models):
    """Check which exact requested IDs the account can list, without generating tokens."""
    available = {item.id for item in client.models.list().data}
    return {"listed_models": [model for model in models if model in available],
            "missing_models": [model for model in models if model not in available],
            "generation_permission_verified": False}


def compare(args, profile_data, *, client_factory=model_client):
    cache = private_cache(args.cache_dir)
    destination = args.output_dir.resolve()
    output_directory(cache, destination)
    region, verified_on, configured_profiles = profile_data
    check_region(args.mode, region)
    models = selected_models(args.mode)
    profiles = {name: configured_profiles[name] for name in models}
    concurrency = experiment_concurrency(args.mode, args.concurrency_per_model)
    plan, entries, missing, arxiv_budget, parse_stats = load_prepared(args)
    targets = plan["l2"]
    extra_requests = RETRY_POOL[args.mode]
    planned_analyses = len(targets) * len(models)
    max_requests = planned_analyses + extra_requests
    budget = RunBudget(max_requests=max_requests, max_output_tokens=max_requests * args.max_output_tokens,
                       limit_cny=args.max_cost_cny, max_retry_requests=extra_requests)
    arbitrary_order = list(models)
    random.SystemRandom().shuffle(arbitrary_order)
    aliases = {name: f"M{index}" for index, name in enumerate(arbitrary_order, 1)}
    config = {"mode": args.mode, "models": list(models), "planned_analyses": planned_analyses, "max_requests": max_requests,
              "max_retries_per_paper_model": 1, "retry_request_pool": extra_requests,
              "concurrency_per_model": concurrency, "max_concurrent_requests": concurrency * len(models),
              "max_output_tokens": args.max_output_tokens, "max_run_output_tokens": budget.max_output_tokens,
              "max_cost_cny": str(args.max_cost_cny), "region": region, "price_profile_verified_on": verified_on}
    protocol = experiment_protocol(args.mode)
    metadata = protocol_metadata(protocol, experiment_prompt(args.mode))
    report = {"schema_version": "paper-l2-model-comparison-v1", "scope": "isolated_experiment",
              "run_id": args.run_id, "code_sha": plan["code_sha"], "input_provenance": plan["provenance"],
              "prompt_sha256": metadata["prompt_sha256"], "analysis_protocol": metadata, "config": config,
              "profiles": {aliases[name]: profile_metadata(profile) for name, profile in profiles.items()},
              "inputs": [{"paper": request.paper, "parse_hashes": request.parse_hashes,
                          **({"archive_abstract_sha256": request.target_abstract_sha256} if protocol == V3 else {}),
                          "parser_version": request.parser_version} for _, request, _ in entries],
              "arxiv_budget": arxiv_budget, "parse_summary": parse_stats, "missing_parse": missing,
              "model_catalog_requests": 0, "model_catalog": None,
              "in_flight_usage_can_exceed_estimated_budget": True}
    results = {(key(row), name): pending_result(row, name, aliases[name], protocol, metadata["prompt_version"])
               for row in targets for name in models}
    if args.mode == CONCISE_COMPARISON:
        report["historical_control"] = FLASH_BASELINE
    decisions, selections = {}, {}
    if missing:
        report["preflight"] = {"status": "fixed_cohort_incomplete"}
    elif args.mode == CONCISE_COMPARISON and (
        len(entries) != 1 or entries[0][1].input_sha256 != FLASH_BASELINE["input_sha256"]
        or metadata["prompt_sha256"] != FLASH_BASELINE["prompt_sha256"]
        or args.max_output_tokens != FLASH_BASELINE["max_output_tokens"]
    ):
        report["preflight"] = {"status": "flash_baseline_mismatch"}
    else:
        try:
            report["preflight"] = preflight(entries, profiles, args.max_output_tokens, extra_requests, args.max_cost_cny)
        except ValueError as error:
            report["preflight"] = {"status": str(error)}
    started = time.monotonic()
    destination.mkdir(mode=0o700, parents=True)
    atomic_json(destination / "model_mapping.json", {alias: name for name, alias in aliases.items()})

    def checkpoint(status):
        rows = list(results.values())
        update_summary(report, budget, rows, started, status)
        try:
            save_checkpoint(destination, report, rows, decisions, aliases, len(targets))
        except OSError:
            budget.stop("checkpoint_write_failed")
            raise

    def on_completion(task, outcome):
        checkpoint("running")
        log_completion(task, outcome, report)

    checkpoint("running")
    if report["preflight"]["status"] == "ready":
        api_key = os.environ.get("DASHSCOPE_API_KEY")
        if not api_key:
            report["preflight"]["status"] = "missing_dashscope_api_key"
        else:
            with client_factory(region, api_key) as client:
                report["model_catalog_requests"] += 1
                try:
                    report["model_catalog"] = verify_model_catalog(client, models)
                except APIError as error:
                    report["preflight"]["status"] = "regional_model_catalog_unavailable"
                    report["model_catalog_http_status"] = getattr(error, "status_code", None)
                else:
                    if not report["model_catalog"]["missing_models"]:
                        selections = compare_models(client, profiles, entries, aliases, config, budget, results,
                                                    checkpoint, on_completion, api_key=api_key)
                    else:
                        report["preflight"]["status"] = "required_exact_model_not_in_region_catalog"
    for outcome in results.values():
        if outcome["task_state"] == "not_executed" and outcome["reason"] is None:
            outcome["reason"] = budget.stop_reason or report["preflight"]["status"]
    rows = list(results.values())
    complete = all(row["task_state"] in {"completed", "failed"} for row in rows)
    if complete:
        decisions = selection_results(plan, models, aliases, selections)
    names = set(models) | {attempt["actual_model"] for row in rows for attempt in row["attempts"] if attempt["actual_model"]}
    status = "complete" if complete else "incomplete"
    update_summary(report, budget, rows, started, status)
    write_reports(destination, report, rows, decisions, targets, aliases, names)
    checkpoint(status)
    return report


def load_options(args):
    args.max_cost_cny = price(args.max_cost_cny, "max_cost_cny")
    if not Decimal("0.01") <= args.max_cost_cny <= 100:
        raise ValueError("max_cost_cny must be in [0.01, 100]")
    if args.max_output_tokens is None:
        args.max_output_tokens = 8192 if args.mode in BUDGET_EDITOR_MODES else MAX_OUTPUT_TOKENS
    if not 1 <= args.max_output_tokens <= MAX_OUTPUT_TOKENS:
        raise ValueError(f"max_output_tokens must be in [1, {MAX_OUTPUT_TOKENS}]")
    if args.mode in {EDITOR_RESILIENT, EDITOR_POLISH} and args.max_output_tokens > 8192:
        raise ValueError(f"{args.mode} is limited to 8192 output tokens")
    if args.mode == CONCISE_COMPARISON and args.max_output_tokens != FLASH_BASELINE["max_output_tokens"]:
        raise ValueError("concise_comparison requires the historical Flash output limit")
    args.concurrency_per_model = experiment_concurrency(args.mode, args.concurrency_per_model)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", args.run_id):
        raise ValueError("Invalid run ID")
    profile_path = FINAL_PROFILE if args.mode in BEIJING_MODES else DEFAULT_PROFILE
    settings = os.environ.get("L2_DASHSCOPE_PROFILE") or profile_path.read_text(encoding="utf-8")
    try:
        raw = json.loads(settings, object_pairs_hook=unique_json_object)
        if isinstance(raw, dict):
            check_region(args.mode, raw.get("region"))
        region, verified, profiles = load_profiles(raw, models=selected_models(args.mode))
        if args.mode in BUDGET_EDITOR_MODES:
            profiles[FLASH] = replace(profiles[FLASH], thinking="off")
        return region, verified, profiles
    except (TypeError, AttributeError, KeyError):
        raise ValueError("Invalid L2_DASHSCOPE_PROFILE structure") from None


def main(argv=None):
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--mode", choices=[*COHORTS, *sorted(EDITOR_MODES)], default="smoke")
    shared.add_argument("--run-id", required=True)
    shared.add_argument("--cache-dir", type=Path, required=True)
    shared.add_argument("--max-cost-cny", default="30")
    shared.add_argument("--max-output-tokens", type=lambda raw: None if raw == "auto" else int(raw))
    shared.add_argument("--concurrency-per-model", type=lambda raw: None if raw == "auto" else int(raw),
                        help="auto uses 6 for production_validation, 1 for concise_comparison and 2 otherwise")
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("prepare", parents=[shared])
    stage.add_argument("--filter", type=Path, required=True)
    stage.add_argument("--signals", type=Path, required=True)
    stage.add_argument("--archive-dir", type=Path, required=True)
    run = commands.add_parser("compare", parents=[shared])
    run.add_argument("--output-dir", type=Path, required=True)
    args = cli.parse_args(argv)
    try:
        profile_data = load_options(args)
    except (OSError, ValueError, TypeError, ArithmeticError):
        cli.exit(2, "Comparison settings or the DashScope pricing profile are invalid. See the experiment guide.\n")
    try:
        if args.mode in EDITOR_MODES:
            if args.command != "compare":
                cli.error("Editor validation uses pinned Stage 1 results only")
            from scripts.l2_editor_experiment import run
            report = run(args, profile_data)
            print(f"Validated edits: {report['published_analyses']}/{report['planned']}")
            return 0 if report["published_analyses"] == report["planned"] else 1
        if args.command == "prepare":
            prepare(args)
            return 0
        report = compare(args, profile_data)
    except (OSError, ValueError, KeyError, APIError, TypeError, subprocess.CalledProcessError):
        cli.exit(1, "The comparison could not complete. No request or private paper details were logged.\n")
    print(f"Comparison preflight: {report['preflight']['status']}. "
          f"Requests: {report['paid_requests_attempted']}. Published: {report['published_analyses']}.")
    return 0 if report["comparison_complete"] and not report["stop_reason"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
