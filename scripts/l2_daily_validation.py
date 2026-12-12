"""Manual, isolated full-cohort reading experiment. No production state or L3 dispatch."""
import argparse
from collections import Counter
from dataclasses import replace
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import time

from paper_l2_analysis import V3, canonical_json
from paper_l2_content import reading_report
from paper_l2_dashscope import DashScopeL2Backend, RunBudget, load_profiles
from paper_l2_editor import escape
from paper_l2_model_experiment import (FINAL_PROFILE, PIPELINE, PIPELINE_DIGEST, atomic_json, dispatch,
                                       estimated_cost, key, known_total, load_prepared, model_client,
                                       output_directory, prepare, ratio, safe_to_publish, verify_model_catalog)
from paper_l2_resilient import POLISH_PROMPT, POLISH_VERSION, original_items, render
from paper_l2_stage1 import MODEL, VERSION, analyze, editor_request
from paper_signal_history import sha
from scripts.l2_editor_experiment import edit

CAPS = {"stage1": 32768, "stage2": 8192}
RETRIES = 3
CORE = ("task", "core_idea", "difference", "methods", "training_set", "benchmark", "results")
TOKENS = ("input_tokens", "output_tokens", "reasoning_tokens", "cached_tokens")


def usage(attempts):
    cost, unknown = estimated_cost(attempts, "cost_cny")
    return {"requests": len(attempts), "retries": sum(a["attempt"] > 1 for a in attempts),
            "api_successes": sum(a["api_success"] for a in attempts),
            "thinking_mismatches": sum(a["thinking_config_mismatch"] is True for a in attempts),
            "projected_cny": estimated_cost(attempts, "projected_cost_cny")[0],
            "api_seconds_sum": round(sum(a["elapsed_seconds"] for a in attempts), 6),
            "estimated_cny": cost, "unknown_cost_requests": unknown,
            "thinking": dict(Counter(a["observed_thinking_mode"] for a in attempts)),
            "cache_hits": sum((a["usage"]["cached_tokens"] or 0) > 0 for a in attempts),
            "tokens": {k: known_total([a["usage"][k] for a in attempts]) for k in TOKENS}}


def distribution(values, states):
    counts = Counter(values)
    return {state: {"count": counts[state], "rate": ratio(counts[state], len(values))} for state in states}


def summarize(rows, attempts, budget):
    eligible = [r for r in rows if r["editor_eligible"]]
    return {
        **budget.snapshot(), "planned": len(rows),
        "stage1": distribution([r["stage1"] for r in rows],
                               ("complete", "repaired", "partial", "unusable", "not_executed")),
        "editor_eligible": len(eligible),
        "issues": dict(Counter(r["reason"] for r in rows if "reason" in r)),
        "stage1_repair_count": sum(len(r.get("repairs", [])) for r in rows),
        "quarantined_items": sum(r.get("quarantined_items", 0) for r in rows),
        "stage2": distribution([r["stage2"] for r in eligible], ("edited", "partial", "fallback", "pending")),
        "readable": sum(r["readable"] for r in rows),
        "readable_rate": ratio(sum(r["readable"] for r in rows), len(rows)),
        "core_coverage": {k: distribution([r.get("coverage", {}).get(k, "unknown") for r in rows],
                                          ("present", "not_applicable", "unknown")) for k in CORE},
        "papers_with_reference_errors": sum(r.get("references_valid") is False for r in rows),
        "editor_warnings": dict(sum((Counter(r.get("editor_warnings", {})) for r in rows), Counter())),
        "usage": {**{stage: usage(items) for stage, items in attempts.items()},
                  "total": usage(attempts["stage1"] + attempts["stage2"])},
    }


def reading(source, edited, target):
    # Link only recorded anchors from the verified local DOM, never model-generated URLs.
    title = target["title"]
    original = reading_report(source, escape)
    body, lengths = render(edited or original_items(source), source, polished=True, title=title)
    anchors = target["anchors"]
    links = []
    for section in ("methods", "results"):
        for number, entry in enumerate(source["analysis"][section], 1):
            refs = [f"[{ref}](https://arxiv.org/html/{key(target)}#{anchors[ref]})"
                    for ref in entry["block_ids"] if ref in anchors]
            if refs:
                links.append(f"- {section.title()} {number} · " + " ".join(refs))
    if links:
        body.extend(["", "<details>", "<summary>方法与实验原文抽查（按 Stage 1 编号）</summary>",
                     "", *links, "", "</details>"])
    return "\n".join([original[0], *body, "", "<details>",
                      "<summary>Stage 1 完整分析、译文、实验明细、评分与证据</summary>",
                      "", *original, "", "</details>"]), lengths


def report_text(rows, reports):
    lines = ["# 全文阅读报告", "", "按固定计划排序。R/T 为全文复评，未知表示未采用复评判断。",
             "抽查时请对照原文的方法步骤、实验条件与数值。Block ID 仅用于定位，不能证明事实准确。"]
    labels = {"complete": "完整", "repaired": "格式修复", "partial": "局部可用",
              "fallback": "原稿回退", "edited": "已编辑", "pending": "待编辑", "skipped": "未编辑"}
    for i, row in enumerate(rows, 1):
        pid = row["paper"]
        lines.extend(["", f"## {i}. [{escape(row['title'])}](https://arxiv.org/abs/{pid})", "",
                      f"[{pid} 原文](https://arxiv.org/html/{pid})"])
        if pid in reports:
            rating = "全文复评" if row.get("reassessment_valid") else "复评不完整"
            lines.extend(["", f"{labels[row['stage1']]} · {labels[row['stage2']]} · {rating}", "", reports[pid]])
        else:
            lines.extend(["", "暂无可公开阅读的分析。"])
    return "\n".join(lines) + "\n"


def process(stage, entry, backend, private, secret, source):
    target, request, folded = entry
    pid = key(target)
    if stage == "stage1":
        data = analyze(request, backend)
        result = data.get("response")
        fields = ("references_valid", "unknown_sections", "invalid_reference_paths", "reassessment_valid",
                  "repairs", "losses", "prompt_sha256", "response_sha256", "execution")
        updates = {k: data[k] for k in fields if k in data}
        updates.update(stage1=data["content_status"], quarantined_items=len(data.get("unverified", [])))
    else:
        data = edit(request, backend, secret)
        result = data["edited"]
        checks = data["validation"]
        updates = {"stage2": data["status"], "editor_format_repairs": len(checks.get("format_repairs", [])), "editor_warnings": dict(Counter(
            w["reason"] for w in checks.get("warnings", []))),
            "unsupported_numbers": checks.get("unsupported_numbers"), "link_validity": checks["link_validity"]}
    # Private only. Never pass the entire backend/result object to a public writer.
    atomic_json(private / f"{pid}-{stage}.json", {"answer": backend.answer, "record": data})
    if result is None:
        updates["reason"] = data.get("error") or "invalid_response"
        return updates, None, None
    title = target["title"]
    if stage == "stage1":
        source = result
        updates["coverage"] = {
            k: "present" if source["analysis"][k] else "not_applicable"
            if source["missing_information"][k]["status"] == "not_applicable" else "unknown" for k in CORE}
        updates["editor_eligible"] = editor_request(source, title) is not None
        updates["stage2"] = "pending" if updates["editor_eligible"] else "skipped"
    text, lengths = reading(source, result if stage == "stage2" else None, target)
    if secret in text or secret in canonical_json(result) or not safe_to_publish(result, folded):
        updates["reason"] = "publication_withheld"
        if stage == "stage1":
            updates.update(editor_eligible=False, stage2="skipped")
        else:
            updates["stage2"] = "fallback"
        return updates, None, None
    updates.update(visible_characters=lengths, body_characters=sum(lengths.values()),
                   readable=updates.get("editor_eligible", True))
    return updates, text, source


def validate(args, *, client_factory=model_client):
    started = time.monotonic()
    plan, entries, missing, arxiv, parsed = load_prepared(args)
    private, public = args.cache_dir.resolve(), args.output_dir.resolve()
    output_directory(private, public)
    public.mkdir(mode=0o700)
    region, verified, profiles = load_profiles(json.loads(FINAL_PROFILE.read_bytes()), models=(MODEL,))
    first = profiles[MODEL]
    count = len(plan["l2"])
    budget = RunBudget(max_requests=count * len(CAPS) + RETRIES, max_retry_requests=RETRIES,
                       max_output_tokens=count * sum(CAPS.values()) + RETRIES * max(CAPS.values()),
                       limit_cny=args.max_cost_cny)
    rows = {key(t): {"paper": key(t), "title": t["title"], "stage1": "not_executed", "stage2": "skipped",
                     "editor_eligible": False, "readable": False} for t in plan["l2"]}
    for item in missing:
        rows[key(item)]["reason"] = item["reason"]
    for target, request, _ in entries:
        rows[key(target)].update(input_sha256=request.input_sha256, parse_hashes=request.parse_hashes)
    summary = {"schema_version": "l2-daily-validation-v1", "run_id": args.run_id, "code_sha": plan["code_sha"],
               "provenance": plan["provenance"], "cohort_sha256": PIPELINE_DIGEST, "parse": parsed, "arxiv": arxiv,
               "acquired_rate": ratio(parsed["acquired"], len(rows)), "parsed_rate": ratio(parsed["parsed"], len(rows)),
               "model": MODEL, "region": region, "price_verified": verified, "max_cost_cny": str(args.max_cost_cny),
               "concurrency": args.workers, "output_caps": CAPS, "retry_pool": RETRIES, "prompt": V3,
               "adapter": VERSION, "editor": POLISH_VERSION, "editor_prompt_sha256": sha(POLISH_PROMPT.encode()),
               "requested_thinking": ["default", "off"], "max_requests": budget.max_requests,
               "max_output_tokens": budget.max_output_tokens, "strict_cost_upper_bound": False,
               "status": "preparing", "wall_seconds": {}}
    reports, sources = {}, {}
    attempts = {stage: [] for stage in CAPS}
    secret = os.environ.get("DASHSCOPE_API_KEY")

    def save():
        summary.update(summarize(list(rows.values()), attempts, budget))
        summary["checkpoint_complete"] = summary["status"] in ("finished", "stopped")
        summary["analysis_elapsed_seconds"] = round(time.monotonic() - started, 6)
        summary["pipeline_seconds"] = round(summary["analysis_elapsed_seconds"] + parsed["acquisition_seconds"]
                                            + parsed["parse_seconds"], 6)
        text = report_text(rows.values(), reports)
        if secret and (secret in text or secret in canonical_json([summary, list(rows.values())])):
            raise ValueError("Unsafe publication")
        summary["reading_sha256"] = sha(text.encode())
        tmp = public / ".reading.tmp"
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(public / "reading.md")
        atomic_json(public / "validation.json", {"summary": summary, "papers": list(rows.values())})

    def phase(client, stage, profile, jobs):
        phase_start = time.monotonic()
        summary["status"] = stage
        cap = CAPS[stage]
        tasks = {(key(t), MODEL): {} for t, _, _ in jobs}

        def worker(name, entry):
            pid = key(entry[0])
            backend = DashScopeL2Backend(client, profile, budget, cap)
            try:
                update, text, source = process(stage, entry, backend, private, secret, sources.get(pid))
            except Exception:
                update, text, source = {"reason": "task_exception"}, None, None
            return {"update": update, "text": text, "source": source, "attempts": backend.attempts}, None

        def complete(task, outcome):
            pid = task[0]
            calls = outcome.get("attempts", [])
            attempts[stage].extend(calls)
            row = rows[pid]
            row[stage] = "unusable" if stage == "stage1" else "fallback"
            row.update(outcome.get("update", {"reason": "task_exception"}))
            if stage == "stage1" and not calls:
                row[stage] = "not_executed"
            row[stage + "_usage"] = usage(calls)
            row[stage + "_execution"] = ("not_executed" if not calls else
                                           "received" if calls[-1]["api_success"] else "failed")
            if outcome.get("text"):
                reports[pid] = outcome["text"]
                sources[pid] = outcome["source"]
            summary["wall_seconds"][stage] = round(time.monotonic() - phase_start, 6)
            save()
            print(f"{stage} {pid} {row[stage]} | requests={budget.requests}", flush=True)

        dispatch(jobs, [MODEL], args.workers, budget, tasks, lambda _: None, complete, worker)
        summary["wall_seconds"][stage] = round(time.monotonic() - phase_start, 6)

    save()
    try:
        if not entries or not secret:
            summary["status"] = "no_valid_inputs" if not entries else "missing_key"
            return summary
        with client_factory(region, secret) as client:
            if verify_model_catalog(client, [MODEL])["missing_models"]:
                summary["status"] = "model_unavailable"
                return summary
            phase(client, "stage1", first, entries)
            editors = [(t, editor_request(sources[key(t)], t["title"]), text) for t, _, text in entries
                       if rows[key(t)]["editor_eligible"]]
            phase(client, "stage2", replace(first, thinking="off"), editors)
        summary["status"] = "stopped" if budget.stop_reason else "finished"
    except Exception:
        summary["status"] = "interrupted"
        raise
    finally:
        for row in rows.values():
            if row["stage2"] == "pending":
                row.update(stage2="fallback", reason=budget.stop_reason or "editor_not_executed")
            if row["stage1"] == "not_executed":
                row.setdefault("reason", budget.stop_reason or summary["status"])
        save()
    return summary


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=["prepare", "validate"])
    cli.add_argument("--root", type=Path, required=True)
    cli.add_argument("--run-id", required=True)
    cli.add_argument("--workers", type=int, choices=range(1, 7), default=6)
    cli.add_argument("--max-cost-cny", type=Decimal, default=Decimal(30))
    args = cli.parse_args()
    if (not re.fullmatch(r"[0-9]+-[0-9]+", args.run_id) or not args.max_cost_cny.is_finite()
            or not Decimal("0.01") <= args.max_cost_cny <= 30):
        cli.error("Invalid run ID or cost limit")
    args.mode = PIPELINE
    inputs = args.root / "inputs"
    args.cache_dir, args.output_dir = args.root / "private", args.root / "public"
    args.filter, args.signals, args.archive_dir = inputs / "h2.zip", inputs / "s4-b.zip", inputs / "archives"
    try:
        if args.command == "prepare":
            prepare(args)
            return 0
        result = validate(args)
        return 0 if result["status"] == "finished" and result["readable"] == result["planned"] else 1
    except Exception:
        cli.exit(1, "Validation interrupted. Check the last published checkpoint.\n")


if __name__ == "__main__":
    raise SystemExit(main())
