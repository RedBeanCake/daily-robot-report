"""Run the pinned fulltext experiment and publish diagnostics without document bytes."""
import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from zipfile import BadZipFile

from paper_analysis_scheduler import (ScheduleConfig, analysis_key, build_plan, empty_analysis_state, load_archives,
                                      normalize_archive_row, record_attempt, validate_analysis_state)
from paper_fulltext_fetch import FetchConfig, accepted_document, acquire, pdf_repair_planned, summarize_acquisition
from paper_fulltext_parse_experiment import parse_acquisition, parser_sample
from paper_priority import load_filter, load_signals, prioritize
from paper_signal_history import COMMIT, STATE_LIMIT, sha
from scripts.fulltext_experiment_inputs import (ANALYSIS_DATE, ARCHIVE_REF, EVALUATION_AT, EXPERIMENT_SCHEMA,
                                               FILTER_SHA256, SIGNALS_SHA256)

ROOT = Path(__file__).resolve().parent
MAX_BATCH = 30
PDF_SAMPLE_CAP = 5
MODES = ("plan-only", "html-only", "pdf-fallback", "html-parse")


def read_json(path):
    if path.stat().st_size > STATE_LIMIT:
        raise ValueError(f"JSON input is too large: {path}")
    return json.loads(path.read_bytes())


def stamp():
    return datetime.now(timezone.utc).isoformat()


def check_destinations(args):
    output = args.output_dir.resolve()
    if output.exists():
        raise ValueError("Output directory already exists")
    if output.is_relative_to(ROOT):
        raise ValueError("Experiment output must be outside the repository")
    input_dirs = [args.archive_dir.resolve()]
    if args.signals.is_dir():
        input_dirs.append(args.signals.resolve())
    if any(output.is_relative_to(directory) for directory in input_dirs):
        raise ValueError("Experiment output cannot be inside an input directory")
    if args.mode != "plan-only":
        if not args.cache_dir:
            raise ValueError("Online acquisition requires an explicit private cache directory")
        cache = args.cache_dir.resolve()
        if (cache.is_relative_to(ROOT) or cache.is_relative_to(output) or output.is_relative_to(cache)
                or any(cache.is_relative_to(directory) or directory.is_relative_to(cache) for directory in input_dirs)):
            raise ValueError("Private cache must be separate from the repository, inputs and public output")


def save_public(output, documents, provenance, code_sha, run_id):
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temporary:
        stage = Path(temporary) / "result"
        stage.mkdir()
        files = {}
        for name, data in documents.items():
            raw = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
            (stage / name).write_bytes(raw)
            files[name] = sha(raw)
        manifest = {"schema_version": EXPERIMENT_SCHEMA, "code_sha": code_sha, "run_id": run_id,
                    "provenance": provenance, "files": files}
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        if output.exists():
            raise ValueError("Output directory already exists")
        stage.rename(output)


def prepare_fixed_plan(args, code_sha):
    ratings, filter_source = load_filter(args.filter, FILTER_SHA256)
    rolling, summary, signal_source = load_signals(args.signals, SIGNALS_SHA256)
    if summary["archive_ref"] != ARCHIVE_REF or summary["finished_at"] != EVALUATION_AT:
        raise ValueError("Unexpected fixed rolling inputs")
    archive_hashes = {row["date"]: row["sha256"] for row in summary["archive"]["files"]}
    archives = load_archives(args.archive_dir, archive_hashes)
    c6 = prioritize(ratings, rolling, summary, EVALUATION_AT,
                    provenance={"filter": filter_source, "signals": signal_source})
    diagnostics = c6["matching_diagnostics"]
    if (diagnostics["matched"] != 263 or diagnostics["history_without_screening_count"] != 214
            or len(c6["core_reading_queue"]) != 126 or len(c6["inspiration_queue"]) != 8
            or len(c6["supplementary_review_queue"]) != 5):
        raise ValueError("Unexpected H2/S4-B matching or C6 population")
    provenance = {"archive_ref": ARCHIVE_REF, "archive_sha256": archive_hashes[ANALYSIS_DATE],
                  "archive_files": archive_hashes, "filter_sha256": filter_source["artifact_sha256"],
                  "signals_sha256": signal_source["artifact_sha256"], "filter_run_id": filter_source["run_id"],
                  "signals_run_id": signal_source["run_id"], "evaluation_at": EVALUATION_AT,
                  "analysis_date": ANALYSIS_DATE}
    state = read_json(args.previous_state) if args.previous_state else empty_analysis_state()
    validate_analysis_state(state)
    previous = state.get("provenance")
    if previous and any(previous.get(key) != value for key, value in provenance.items()):
        raise ValueError("Previous experiment state does not match the fixed inputs")
    state["provenance"] = provenance
    manual = read_json(args.manual) if args.manual else []
    if not isinstance(manual, list):
        raise ValueError("Manual selections must be a JSON list")
    scheduling = ScheduleConfig(**{key: getattr(args, key) for key in asdict(ScheduleConfig())})
    if args.mode == "html-parse" and (manual or scheduling != ScheduleConfig()):
        raise ValueError("HTML parse uses the original daily plan without scheduling overrides")
    plan = build_plan([c6], archives, rolling, ANALYSIS_DATE, prior_state=state, manual=manual, config=scheduling,
                      priority_inputs=[ratings["inputs"]], extended=args.sample == "extended",
                      signal_evaluation_at=EVALUATION_AT)
    plan.update(provenance=provenance, code_sha=code_sha)
    return plan, state, provenance


def matching_results(state, targets):
    previous = state.get("acquisition_results", {})
    compatible = []
    for target in targets:
        key = analysis_key(target["id"], target["version"])
        row = previous.get(key)
        if row is not None and row.get("content_hashes") == target["content_hashes"]:
            compatible.append(row)
    return compatible


def select_targets(plan, state, args):
    if args.mode == "html-parse":
        if args.sample != "daily" or args.batch != 1 or args.batch_size != MAX_BATCH:
            raise ValueError("HTML parse uses the fixed ten-paper daily sample in batch one")
        selected = parser_sample(plan)
        return selected, len(selected)
    pool = plan["extended_targets"] if args.sample == "extended" else plan["l2"]
    total = len(pool)
    if args.batch < 1 or not 1 <= args.batch_size <= MAX_BATCH:
        raise ValueError(f"Batch starts at 1 and batch size must be between 1 and {MAX_BATCH}")
    start = (args.batch - 1) * args.batch_size
    if start >= total and (total or args.batch != 1):
        raise ValueError("Batch selection exceeds the available targets")
    selected = pool[start:start + args.batch_size]
    if args.sample == "extended" and args.mode != "plan-only":
        if not args.first_batch_reviewed or not state.get("daily_a1_reviewable"):
            raise ValueError("Extended acquisition requires the reviewed first daily HTML experiment state")
    if args.mode == "pdf-fallback":
        if not args.first_batch_reviewed:
            raise ValueError("PDF fallback requires review of the HTML diagnostics")
        if not 1 <= args.pdf_limit <= PDF_SAMPLE_CAP:
            raise ValueError(f"PDF fallback is limited to {PDF_SAMPLE_CAP} targets")
        prior = {analysis_key(row["id"], row["version"]): row for row in matching_results(state, selected)}
        l3 = {(target["id"], target["version"]) for target in plan.get("l3", ())}

        def needs_pdf(target):
            result = prior.get(analysis_key(target["id"], target["version"]), {})
            html = result.get("html") or {}
            pdf = result.get("pdf") or {}
            depth_key = "needs_pdf_l3" if (target["id"], target["version"]) in l3 else "needs_pdf_l2"
            return pdf_repair_planned(html) and html[depth_key] and not accepted_document(pdf)

        selected = [target for target in selected if needs_pdf(target)][:args.pdf_limit]
        if not selected:
            raise ValueError("PDF fallback requires prior HTML diagnostics for the selected batch")
    return selected, total


def attach_pinned_abstracts(targets, directory, archive_files):
    """Attach verified abstract text only to the private fetch input."""
    abstracts = {}
    for archive_day in {target["announcement_date"] for target in targets}:
        source = (directory / f"{archive_day}.json").read_bytes()
        if sha(source) != archive_files[archive_day]:
            raise ValueError(f"Archive SHA-256 mismatch for {archive_day}")
        for raw in json.loads(source)["papers"]:
            row = normalize_archive_row(raw, archive_day)
            hashes = row["content_hashes"]
            key = (archive_day, row["id"], hashes["title_sha256"], hashes["abstract_sha256"])
            abstracts[key] = raw["abstract"]
    return [{**target, "expected_abstract": abstracts[
        (target["announcement_date"], target["id"], target["content_hashes"]["title_sha256"],
         target["content_hashes"]["abstract_sha256"])
    ]} for target in targets]


def compare_html(previous, current):
    """Summarize evidence changes in sample order without treating restored data as new requests."""
    prior = {(row["id"], row["version"]): row.get("html") for row in previous}
    fields = ("status", "version_status", "verification_basis", "version_evidence", "structure_status",
              "quality_grade", "analysis_status", "accepted_for_analysis", "needs_pdf", "needs_pdf_l2", "needs_pdf_l3", "fallback_scope",
              "fallback_reasons", "title_match_status", "title_match_basis", "abstract_status", "diagnostics")
    comparison = []
    for row in current:
        key = row["id"], row["version"]
        old, new = prior.get(key) or {}, row.get("html") or {}
        comparison.append({"id": row["id"], "version": row["version"],
                           "attempted_this_run": new.get("attempted_this_run", False), "reused": new.get("reused"),
                           "previous": {field: old.get(field) for field in fields} if old else None,
                           "current": {field: new.get(field) for field in fields} if new else None})
    return comparison


def run_experiment(args):
    started = time.monotonic()
    started_at = stamp()
    check_destinations(args)
    current_code = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    code_sha = args.code_sha or current_code
    if not COMMIT.fullmatch(code_sha) or code_sha.lower() != current_code:
        raise ValueError("code_sha must identify the current checkout")
    if not args.run_id or len(args.run_id) > 100 or not all(ch.isascii() and (ch.isalnum() or ch in "-_.") for ch in args.run_id):
        raise ValueError("Invalid experiment run_id")
    plan, state, provenance = prepare_fixed_plan(args, code_sha)
    selected, population = select_targets(plan, state, args)
    previous = matching_results(state, selected)
    parsing = args.mode == "html-parse"
    acquired, fetch_summary = [], {}
    fetch_targets = []
    acquisition_seconds = 0.0
    config = FetchConfig(**{key: getattr(args, key) for key in asdict(FetchConfig())})
    if args.mode != "plan-only" and selected:
        fetch_targets = attach_pinned_abstracts(selected, args.archive_dir, provenance["archive_files"])
        acquisition_started = time.monotonic()
        outcome = acquire(fetch_targets, cache_dir=args.cache_dir, config=config,
                          mode="html-only" if parsing else args.mode, require_local_body=parsing, previous_results=previous)
        acquisition_seconds = time.monotonic() - acquisition_started
        acquired = outcome["results"]
        fetch_summary = outcome["budget"]
    counts = summarize_acquisition(acquired)
    if len(acquired) != (len(selected) if args.mode != "plan-only" else 0):
        raise ValueError("Acquisition results do not cover the selected batch")
    current = state.setdefault("acquisition_results", {})
    results = {analysis_key(row["id"], row["version"]): row for row in acquired}
    if len(results) != len(acquired):
        raise ValueError("Duplicate acquisition results")
    if acquired and set(results) != {analysis_key(row["id"], row["version"]) for row in selected}:
        raise ValueError("Acquisition results include unexpected targets")
    parse_summary, parsed = None, {}
    if parsing:
        parse_summary = parse_acquisition(fetch_targets, results, cache_dir=args.cache_dir, run_id=args.run_id,
                                          acquisition_seconds=acquisition_seconds, provenance=provenance)
        parsed = {(row["id"], row["version"]): row for row in parse_summary["papers"] if row["status"] == "parsed"}
    for target in selected:
        key = analysis_key(target["id"], target["version"])
        if key not in state["records"]:
            record_attempt(state, target, "planned", observed_at=started_at)
        if key in results:
            row = results[key]
            older = current.get(key, {})
            if older.get("content_hashes") != target["content_hashes"]:
                older = {}
            if row["state"] != "planned" or not older:
                current[key] = {**row, "content_hashes": target["content_hashes"]}
                if older.get("pdf") and not row["pdf"]:
                    current[key]["pdf"] = older["pdf"]
            if row["state"] != "planned":
                record_attempt(state, target, row["state"], observed_at=stamp(),
                               details={"html_status": (row.get("html") or {}).get("status"),
                                        "pdf_status": (row.get("pdf") or {}).get("status")})
        if parsed_row := parsed.get((target["id"], target["version"])):
            record_attempt(state, target, "parsed", observed_at=stamp(), details={
                "body_sha256": parsed_row["source_sha256"],
                "paper_document_sha256": parsed_row["paper_document_sha256"],
                "markdown_sha256": parsed_row["markdown_sha256"],
            })
    if (args.mode == "html-only" and args.sample == "daily" and args.batch == 1 and args.batch_size == MAX_BATCH
            and len(selected) == 30 and counts["html_attempts_completed"] > 0):
        state["daily_a1_reviewable"] = True
    pool = selected if parsing else plan["extended_targets"] if args.sample == "extended" else plan["l2"]
    population_results = matching_results(state, pool)
    population_bodies = sum(doc.get("has_paper_body") is True and doc.get("version_status") != "mismatch"
                            for row in population_results if (doc := row.get("html")))
    if args.mode != "plan-only":
        counts["fixed_population"] = population
        counts["fixed_population_html_bodies"] = population_bodies
        counts["fixed_population_html_coverage"] = population_bodies / population if population else None
    validate_analysis_state(state)
    report = {
        "schema_version": EXPERIMENT_SCHEMA, "run_id": args.run_id, "code_sha": code_sha,
        "provenance": provenance, "started_at": started_at, "finished_at": stamp(),
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "config": {"mode": args.mode, "sample": args.sample, "batch": args.batch, "batch_size": args.batch_size,
                   "pdf_limit": args.pdf_limit, "first_batch_reviewed": args.first_batch_reviewed,
                   "acquisition": asdict(config)},
        "planned": {"l2": len(plan["l2"]), "l3": len(plan["l3"]), "population": population, "selected": len(selected)},
        "selected": [{"id": target["id"], "version": target["version"]} for target in selected],
        "acquisition": counts, "budget": fetch_summary, "results": acquired,
        "html_comparison": compare_html(previous, acquired) if args.previous_state else [],
        "previous_state_sha256": sha(args.previous_state.read_bytes()) if args.previous_state else None,
    }
    documents = {"analysis_plan.json": plan, "acquisition_state.json": state, "acquisition_summary.json": report}
    if parse_summary:
        report["parse"] = {key: parse_summary[key] for key in ("planned", "acquired", "admitted", "parsed",
                           "planned_l3", "parsed_l3", "acquisition_seconds", "parse_seconds", "failure_reasons")}
        documents["parse_summary.json"] = parse_summary
    save_public(args.output_dir.resolve(), documents, provenance, code_sha, args.run_id)
    return report


def markdown_summary(report):
    planned = report["planned"]
    lines = ["## Paper Fulltext Acquisition Experiment", "",
             f"Mode `{report['config']['mode']}`. Sample `{report['config']['sample']}`. Batch {report['config']['batch']}.",
             f"Planned {planned['l2']} L2 and {planned['l3']} L3. Selected {planned['selected']} of {planned['population']}.",
             f"Runtime {report['elapsed_seconds']} seconds.", ""]
    if report["budget"]:
        sections = [("Coverage and outcomes", report["acquisition"]), ("Requests and limits", report["budget"])]
        if report.get("parse"):
            sections.append(("HTML parsing", report["parse"]))
        for title, details in sections:
            lines.extend([f"### {title}", "", "| Measure | Value |", "| --- | --- |"])
            for key, value in details.items():
                rendered = json.dumps(value, ensure_ascii=False).replace("|", "&#124;")
                lines.append(f"| {key} | {rendered} |")
            lines.append("")
    else:
        lines.extend(["No document requests were made.", ""])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", type=Path, help="Render an existing acquisition summary")
    parser.add_argument("--filter", type=Path)
    parser.add_argument("--signals", type=Path)
    parser.add_argument("--archive-dir", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument("--previous-state", type=Path)
    parser.add_argument("--manual", type=Path)
    parser.add_argument("--mode", choices=MODES, default="plan-only")
    parser.add_argument("--sample", choices=("daily", "extended"), default="daily")
    parser.add_argument("--batch", type=int, default=1)
    parser.add_argument("--batch-size", type=int, default=MAX_BATCH)
    parser.add_argument("--pdf-limit", type=int, default=PDF_SAMPLE_CAP)
    parser.add_argument("--first-batch-reviewed", action="store_true")
    parser.add_argument("--code-sha")
    parser.add_argument("--run-id", default="local-fulltext")
    for key, default in asdict(ScheduleConfig()).items():
        parser.add_argument("--" + key.replace("_", "-"), type=int, default=default)
    for key, default in asdict(FetchConfig()).items():
        number = float if key.endswith("_seconds") else int
        parser.add_argument("--" + key.replace("_", "-"), type=number, default=default)
    args = parser.parse_args(argv)
    try:
        if args.summary:
            print(markdown_summary(read_json(args.summary)))
            return 0
        if not all((args.filter, args.signals, args.archive_dir, args.output_dir)):
            raise ValueError("--filter, --signals, --archive-dir and --output-dir are required for an experiment")
        report = run_experiment(args)
        print(markdown_summary(report))
    except (OSError, BadZipFile, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
