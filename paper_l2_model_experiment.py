"""Run the pinned, isolated T3-C2 model comparison and export analysis-only reports."""
import argparse
from collections import Counter
from dataclasses import asdict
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
from tempfile import TemporaryDirectory
import time

from openai import APIError, DefaultHttpxClient, OpenAI

from paper_analysis_scheduler import ScheduleConfig, analysis_key, empty_analysis_state, record_attempt
from paper_fulltext_experiment import attach_pinned_abstracts, prepare_fixed_plan
from paper_fulltext_fetch import FetchConfig, acquire, private_cache
from paper_fulltext_parse_experiment import parse_acquisition, parser_sample
from paper_l2_analysis import (SYSTEM_PROMPT_SHA256, VALIDATOR, canonical_json, evidence_lists, prepare_l2,
                               record_l2_completion, run_l2, unique_json_object)
from paper_l2_dashscope import BASE_URLS, MODELS, DashScopeL2Backend, RunBudget, load_profiles, price
from paper_l3_selection import select_l3
from paper_signal_history import sha

SMOKE = frozenset({"2612.09138v1", "2612.11656v1"})
RETRY_POOL = {"smoke": 2, "full": 3}
MAX_OUTPUT_TOKENS = 32_768
REPORT_NAMES = ("experiment_summary.json", "model_metrics.json", "l2_results.json",
                "reassessment_comparison.json", "l3_selection_comparison.json")
ROOT = Path(__file__).resolve().parent
DEFAULT_PROFILE = ROOT / "configs/dashscope-l2-cn-beijing.json"


def selected_papers(plan, mode):
    targets = parser_sample(plan)
    return [row for row in targets if key(row) in SMOKE] if mode == "smoke" else targets


def key(row):
    return analysis_key(row["id"], row["version"])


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
    json_file(cache / "prepared.json", {"plan": plan, "mode": args.mode, "run_id": args.run_id, "parsed": parsed,
                                        "arxiv_budget": response["budget"]})


def load_prepared(args):
    cache = private_cache(args.cache_dir)
    prepared = json.loads((cache / "prepared.json").read_bytes())
    if prepared["mode"] != args.mode or prepared["run_id"] != args.run_id:
        raise ValueError("Prepared input belongs to another comparison")
    plan = prepared["plan"]
    targets = selected_papers(plan, args.mode)
    diagnostics = {key(row): row for row in prepared["parsed"]["papers"]}
    if set(diagnostics) != {key(row) for row in targets}:
        raise ValueError("Prepared parse diagnostics disagree with the fixed sample")
    entries, incomplete = [], []
    for row in targets:
        diag = diagnostics[key(row)]
        if diag["status"] != "parsed":
            incomplete.append({"id": row["id"], "version": row["version"], "reason": diag["status"]})
            continue
        folder = cache / f"parse-{args.run_id}" / key(row)
        document = (folder / "paper_document.json").read_bytes()
        markdown = (folder / "paper.md").read_bytes()
        if sha(document) != diag["paper_document_sha256"] or sha(markdown) != diag["markdown_sha256"]:
            raise ValueError("Private parse output no longer matches its diagnostic SHA-256")
        request = prepare_l2(json.loads(document), row, markdown=markdown.decode())
        if request.parse_hashes != {"body_sha256": diag["source_sha256"],
                                    "paper_document_sha256": diag["paper_document_sha256"],
                                    "markdown_sha256": diag["markdown_sha256"]}:
            raise ValueError("Private paper identity no longer matches the fixed parse")
        entries.append((row, request, folded(markdown.decode())))
    return {**plan, "l2": targets}, entries, incomplete, prepared["arxiv_budget"]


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
        for name in MODELS:
            estimates.append(profiles[name].request_estimate(request.messages(), max_tokens))
    fees = [item.cost_cny for item in estimates]
    primary = sum(fees, Decimal(0))
    with_retries = primary + max(fees, default=Decimal(0)) * extra_requests
    return {"status": "ready" if primary <= limit_cny else "cost_preflight_refused",
            "input_tokens_projected_total": sum(item.input_tokens for item in estimates),
            "input_projection_counts": dict(Counter(item.input_basis for item in estimates)),
            "primary_cost_estimate_cny": str(primary), "cost_estimate_with_retry_pool_cny": str(with_retries),
            "strict_cost_upper_bound": False}


def observed_validation(content, block_ids):
    if content is None:
        return {"schema_valid": None, "citation_total": None, "citation_valid": None}
    try:
        parsed = json.loads(content, object_pairs_hook=unique_json_object)
        canonical_json(parsed)
    except (ValueError, RecursionError):
        return {"schema_valid": False, "citation_total": None, "citation_valid": None}
    references = [item for items in evidence_lists(parsed) if isinstance(items, list) for item in items]
    return {"schema_valid": VALIDATOR.is_valid(parsed), "citation_total": len(references),
            "citation_valid": sum(isinstance(item, str) and item in block_ids for item in references)}


def compare_models(client, profiles, entries, plan, aliases, config, budget, *, api_key):
    per_model = {name: [] for name in MODELS}
    states = {name: empty_analysis_state() for name in MODELS}
    results = []
    for row, request, private_text in entries:
        for name in MODELS:
            backend = DashScopeL2Backend(client, profiles[name], budget, config["max_output_tokens"])
            result = run_l2(request, backend)
            outcome = result.to_dict()
            for change in outcome["kind_normalizations"]:
                before = change["before"]
                if api_key in before or not safe_to_publish(before, private_text):
                    change.update(before=None, before_withheld=True)
            # Only validated and publishable generated analysis may enter public reports and comparison selection.
            if (result.status == "validated" and api_key not in result.response_json
                    and safe_to_publish(outcome["response"], private_text)):
                record_attempt(states[name], row, "parsed", details=request.parse_hashes)
                record_l2_completion(states[name], result)
                per_model[name].append(result)
            elif result.status == "validated":
                outcome.update(status="publication_withheld", reason="private_content_detected", response=None)
            elif backend.failure:
                outcome["reason"] = backend.failure
            first = observed_validation(backend.answer, request.block_ids)
            first["full_validation_passed"] = result.status == "validated" if backend.answer is not None else None
            results.append({"alias": aliases[name], **outcome, "attempts": backend.attempts,
                            "first_output": first})
    decisions = {aliases[name]: select_l3(plan, per_model[name], state=states[name]) for name in MODELS}
    return results, decisions


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def known_total(numbers):
    available = [number for number in numbers if number is not None]
    return {"known_total": sum(available) if available else None,
            "known_attempts": len(available), "unknown_attempts": len(numbers) - len(available)}


def model_metrics(results, decisions, aliases, target_count):
    metrics = {}
    for alias in sorted(aliases.values()):
        rows = [row for row in results if row["alias"] == alias]
        attempts = [attempt for row in rows for attempt in row["attempts"]]
        outputs = [row["first_output"] for row in rows if row["first_output"]["schema_valid"] is not None]
        citation_total = sum(item["citation_total"] or 0 for item in outputs)
        citation_valid = sum(item["citation_valid"] or 0 for item in outputs)
        api_ok = sum(row["api_success"] for row in attempts)
        schema_ok = sum(row["schema_valid"] for row in outputs)
        full_ok = sum(row["full_validation_passed"] is True for row in outputs)
        review = list(decisions.get(alias, {}).get("reassessments", {}).values())
        fees = [Decimal(row["cost_cny"]) for row in attempts if row["cost_cny"] is not None]
        latencies = [row["elapsed_seconds"] for row in attempts]
        metrics[alias] = {"planned_papers": target_count, "started_papers": sum(bool(row["attempts"]) for row in rows),
                          "api_attempts": len(attempts), "api_successes": api_ok, "api_success_rate": ratio(api_ok, len(attempts)),
                          "first_outputs": len(outputs), "first_schema_passes": schema_ok,
                          "first_schema_pass_rate": ratio(schema_ok, len(outputs)),
                          "first_schema_pass_rate_of_planned": ratio(schema_ok, target_count),
                          "first_full_validation_pass_rate": ratio(full_ok, len(outputs)),
                          "post_normalization_full_validation_pass_rate": ratio(full_ok, len(outputs)),
                          "kind_normalization_count": sum(row["kind_normalization_count"] for row in rows),
                          "fully_validated": sum(row["status"] in {"validated", "publication_withheld"} for row in rows),
                          "published": len(review), "citations_total": citation_total, "citations_valid": citation_valid,
                          "citation_valid_rate": ratio(citation_valid, citation_total),
                          "usage": {metric: known_total([row["usage"][metric] for row in attempts])
                                    for metric in ("input_tokens", "output_tokens", "reasoning_tokens", "cached_tokens")},
                          "estimated_cost_cny": str(sum(fees)) if fees else None,
                          "attempts_with_unknown_cost": len(attempts) - len(fees),
                          "request_seconds_sum": round(sum(latencies), 6) if latencies else None,
                          "request_seconds_median": median(latencies) if latencies else None,
                          "outcomes": dict(Counter(row["status"] for row in rows)),
                          "scores": {axis: {score: sum(row["l2"][axis]["score"] == score for row in review)
                                            for score in range(6)} for axis in ("relevance", "inspiration")},
                          "score_delta": {axis: dict(sorted(Counter(row["score_delta"][axis] for row in review
                                                    if row["score_delta"][axis] is not None).items()))
                                          for axis in ("relevance", "inspiration")}}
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
        return [f"- {status} · {review_text(value['reason'], names)}"]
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
    lines = ["# L2 盲评", "",
             "核心方法 30% · 训练与实验事实 25% · 信息密度与阅读体验 20% · 科研启发 15% · R/T 合理性 10%", "",
             "证据引用仅校验 Block ID 的存在。请以原文核对语义和数值。", ""]
    by_id = {(row["paper"]["id"], row["paper"]["version"], row["alias"]): row for row in results}
    for paper in targets:
        lines.extend([f"## {key(paper)} · {review_text(paper['title'], names)}", ""])
        for alias in ("M1", "M2", "M3"):
            row = by_id.get((paper["id"], paper["version"], alias))
            lines.extend([f"### {alias}", ""])
            if not row or not row["response"]:
                lines.extend(["没有通过校验且可公开的结果。", ""])
                continue
            analysis = row["response"]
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
            for section, title in limitations.items():
                lines.extend(["", f"**{title}**", *section_text(analysis["analysis"]["evidence_and_limitations"][section], names)])
            lines.append("")
    return "\n".join(lines) + "\n"


def profile_metadata(profile):
    return {"requested_model": profile.requested, "documented_snapshots": sorted(profile.allowed_versions - {profile.requested}),
            "context_tokens": profile.context_tokens, "max_input_tokens": profile.max_input_tokens,
            "max_output_tokens": profile.max_output_tokens, "thinking_requested": profile.thinking,
            "temperature": "provider_default", "json_mode": "json_object", "stream": profile.stream,
            "search": False, "tools": False,
            "capability_source": profile.capability_source, "pricing_source": profile.pricing_source,
            "tariff_cny_per_million_tokens": [{"max_input_tokens": tier.max_input_tokens, "input": str(tier.input_rate),
                                            "output": str(tier.output_rate),
                                            "cached_input": str(tier.cache_rate) if tier.cache_rate is not None else None}
                                           for tier in profile.tiers]}


def output_directory(cache, destination):
    if (destination.exists() or destination.is_relative_to(ROOT) or destination.is_relative_to(cache)
            or cache.is_relative_to(destination)):
        raise ValueError("Reports require a new directory separate from the repository and private cache")


def write_reports(destination, report, results, decisions, targets, model_mapping, names):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temporary:
        stage = Path(temporary) / "reports"
        stage.mkdir(mode=0o700)
        metrics = (report, model_metrics(results, decisions, model_mapping, len(targets)), results,
                   {alias: value["reassessments"] for alias, value in decisions.items()},
                   {alias: {name: value[name] for name in ("automatic", "automatic_unused", "not_eligible")}
                    for alias, value in decisions.items()})
        for name, payload in zip(REPORT_NAMES, metrics, strict=True):
            json_file(stage / name, payload)
        (stage / "review.md").write_text(render_review(targets, results, names), encoding="utf-8")
        json_file(stage / "model_mapping.json", {alias: name for name, alias in model_mapping.items()})
        stage.rename(destination)


def model_client(region, api_key):
    # Never enable verbose request logging in this experiment.
    logging.getLogger("openai").setLevel(logging.CRITICAL)
    logging.getLogger("httpx").setLevel(logging.CRITICAL)
    logging.getLogger("httpx2").setLevel(logging.CRITICAL)
    return OpenAI(api_key=api_key, base_url=BASE_URLS[region], timeout=120, max_retries=0,
                  http_client=DefaultHttpxClient(follow_redirects=False, trust_env=False))


def verify_model_catalog(client):
    """One non-generation request. Refuse runs that cannot confirm all exact IDs in this region."""
    data = client.models.list().data
    return set(MODELS) <= {item.id for item in data}


def compare(args, profile_data, *, client_factory=model_client):
    cache = private_cache(args.cache_dir)
    destination = args.output_dir.resolve()
    output_directory(cache, destination)
    region, verified_on, profiles = profile_data
    plan, entries, missing, arxiv_budget = load_prepared(args)
    targets = plan["l2"]
    extra_requests = RETRY_POOL[args.mode]
    max_requests = len(targets) * len(MODELS) + extra_requests
    budget = RunBudget(max_requests=max_requests, max_output_tokens=max_requests * args.max_output_tokens,
                       limit_cny=args.max_cost_cny, max_retry_requests=extra_requests)
    arbitrary_order = list(MODELS)
    random.SystemRandom().shuffle(arbitrary_order)
    aliases = {name: f"M{index}" for index, name in enumerate(arbitrary_order, 1)}
    config = {"mode": args.mode, "planned_analyses": len(targets) * len(MODELS), "max_requests": max_requests,
              "max_retries_per_paper_model": 1, "retry_request_pool": extra_requests,
              "max_output_tokens": args.max_output_tokens, "max_run_output_tokens": budget.max_output_tokens,
              "max_cost_cny": str(args.max_cost_cny), "region": region, "price_profile_verified_on": verified_on}
    report = {"schema_version": "paper-l2-model-comparison-v1", "scope": "isolated_experiment",
              "run_id": args.run_id, "code_sha": plan["code_sha"], "input_provenance": plan["provenance"],
              "prompt_sha256": SYSTEM_PROMPT_SHA256, "config": config,
              "profiles": {aliases[name]: profile_metadata(profile) for name, profile in profiles.items()},
              "inputs": [{"paper": request.paper, "parse_hashes": request.parse_hashes,
                          "parser_version": request.parser_version} for _, request, _ in entries],
              "arxiv_budget": arxiv_budget, "missing_parse": missing, "model_catalog_requests": 0}
    results, decisions = [], {}
    if missing:
        report["preflight"] = {"status": "fixed_cohort_incomplete"}
    else:
        try:
            report["preflight"] = preflight(entries, profiles, args.max_output_tokens, extra_requests, args.max_cost_cny)
        except ValueError as error:
            report["preflight"] = {"status": str(error)}
    started = time.monotonic()
    if report["preflight"]["status"] == "ready":
        api_key = os.environ.get("DASHSCOPE_API_KEY")
        if not api_key:
            report["preflight"]["status"] = "missing_dashscope_api_key"
        else:
            with client_factory(region, api_key) as client:
                report["model_catalog_requests"] += 1
                try:
                    listed = verify_model_catalog(client)
                except APIError as error:
                    report["preflight"]["status"] = "regional_model_catalog_unavailable"
                    report["model_catalog_http_status"] = getattr(error, "status_code", None)
                else:
                    if listed:
                        results, decisions = compare_models(client, profiles, entries, plan, aliases, config, budget,
                                                            api_key=api_key)
                    else:
                        report["preflight"]["status"] = "required_exact_model_not_in_region_catalog"
    report.update(paid_requests_attempted=budget.requests, retry_requests=budget.retry_requests,
                  outputs_charged_or_reserved=budget.output_charged,
                  cost_charged_or_reserved_cny=str(budget.charged), stop_reason=budget.stop_reason,
                  published_analyses=sum(row["status"] == "validated" for row in results),
                  comparison_seconds=round(time.monotonic() - started, 6))
    names = set(MODELS) | {attempt["actual_model"] for row in results for attempt in row["attempts"] if attempt["actual_model"]}
    write_reports(destination, report, results, decisions, targets, aliases, names)
    return report


def load_options(args):
    args.max_cost_cny = price(args.max_cost_cny, "max_cost_cny")
    if not Decimal("0.01") <= args.max_cost_cny <= 100:
        raise ValueError("max_cost_cny must be in [0.01, 100]")
    if not 1 <= args.max_output_tokens <= MAX_OUTPUT_TOKENS:
        raise ValueError(f"max_output_tokens must be in [1, {MAX_OUTPUT_TOKENS}]")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", args.run_id):
        raise ValueError("Invalid run ID")
    settings = os.environ.get("L2_DASHSCOPE_PROFILE") or DEFAULT_PROFILE.read_text(encoding="utf-8")
    try:
        raw = json.loads(settings, object_pairs_hook=unique_json_object)
        return load_profiles(raw)
    except (TypeError, AttributeError, KeyError):
        raise ValueError("Invalid L2_DASHSCOPE_PROFILE structure") from None


def main(argv=None):
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--mode", choices=("smoke", "full"), default="smoke")
    shared.add_argument("--run-id", required=True)
    shared.add_argument("--cache-dir", type=Path, required=True)
    shared.add_argument("--max-cost-cny", default="30")
    shared.add_argument("--max-output-tokens", type=int, default=MAX_OUTPUT_TOKENS)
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
        if args.command == "prepare":
            prepare(args)
            return 0
        report = compare(args, profile_data)
    except (OSError, ValueError, KeyError, APIError, TypeError, subprocess.CalledProcessError):
        cli.exit(1, "The comparison could not complete. No request or private paper details were logged.\n")
    print(f"Comparison preflight: {report['preflight']['status']}. "
          f"Requests: {report['paid_requests_attempted']}. Published: {report['published_analyses']}.")
    return 0 if report["preflight"]["status"] == "ready" and not report["stop_reason"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
