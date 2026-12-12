"""Select the pinned R1 parsing sample and report private parsing outcomes."""

from collections import Counter
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
from urllib.parse import quote

from paper_analysis_scheduler import analysis_key
from paper_document import PARSER_VERSION, SCHEMA_VERSION, document_bytes, to_markdown
from paper_fulltext_fetch import FetchError, accepted_document, private_cache, read_local_html
from paper_html_parser import parse_html
from paper_signal_history import sha
from scripts.fulltext_experiment_inputs import PARSE_SUMMARY_SCHEMA

R1_ARTIFACT = {"run_id": "48925581969", "artifact_id": 16595108946,
               "sha256": "055964e8ccc61d8f76c9766e3079b16cf3e99f938ebda0e52a704502e16405f3"}
PARSE_L3 = frozenset({"2612.10944v1", "2612.11656v1", "2612.11069v1", "2612.10741v1", "2612.11710v1"})
PARSE_SAMPLE = (
    ("2612.10944v1", "planned_l3"),
    ("2612.11656v1", "planned_l3"),
    ("2612.11069v1", "planned_l3"),
    ("2612.10741v1", "planned_l3"),
    ("2612.09925v1", "high_priority_q1_and_abstract_mismatch"),
    ("2612.09794v1", "q1_unknown_conversion_severity"),
    ("2612.09653v1", "q1_table_dense"),
    ("2612.09138v1", "highest_ranked_q3_control"),
    ("2612.11710v1", "planned_l3"),
    ("2612.10255v1", "table_dense_with_accepted_r1_identity"),
)


def parser_sample(plan):
    reasons = dict(PARSE_SAMPLE)
    planned_l3 = {analysis_key(row["id"], row["version"]) for row in plan["l3"]}
    selected = []
    for row in plan["l2"]:
        key = analysis_key(row["id"], row["version"])
        if key in reasons:
            selected.append({**row, "parse_selection_reason": reasons[key], "planned_l3": key in PARSE_L3})
    if (planned_l3 != PARSE_L3
            or tuple(analysis_key(row["id"], row["version"]) for row in selected) != tuple(reasons)):
        raise ValueError("The verified analysis plan does not match the fixed R1 parse sample")
    return selected


def write_private_document(directory, identifier, document, markdown):
    with TemporaryDirectory(dir=directory) as temp:
        staged = Path(temp) / "paper"
        staged.mkdir(mode=0o700)
        for name, content in (("paper_document.json", document), ("paper.md", markdown)):
            with (staged / name).open("xb") as handle:
                handle.write(content)
        staged.rename(directory / quote(identifier, safe=""))


def parse_outcome(target, result, cache, private_output):
    started = time.monotonic()
    html = result.get("html") or {}
    source_hash = html.get("sha256")
    admitted = accepted_document(html)
    row = {"id": target["id"], "version": target["version"], "planned_l3": target["planned_l3"],
           "selection_reason": target["parse_selection_reason"], "source_sha256": source_hash,
           "body_acquired": html.get("has_paper_body") is True, "admitted": admitted,
           "body_characters": html.get("structure", {}).get("body_characters"),
           "analysis_status": html.get("analysis_status", "unusable"),
           "acquisition_status": result["status"], "status": "skipped", "elapsed_seconds": None}
    if not admitted:
        row["failure_reason"] = html.get("reason") or result.get("reason") or result["status"]
        return row
    phase = "read"
    try:
        body = read_local_html(cache, target, html)
        phase = "parse"
        paper = parse_html(body, arxiv_id=target["id"], arxiv_version=target["version"], title=target["title"],
                           source_url=html["final_url"], source_sha256=source_hash,
                           verification_basis=html["verification_basis"], diagnostics=html["diagnostics"])
        doc_bytes = document_bytes(paper)
        markdown = to_markdown(paper)
        md_bytes = markdown.encode()
        phase = "write"
        write_private_document(private_output, analysis_key(target["id"], target["version"]), doc_bytes, md_bytes)
    except (FetchError, OSError, ValueError, RecursionError):
        row.update(status="failed", failure_reason={"read": "local_html_validation_failed",
                                                   "parse": "paper_document_validation_or_parse_failed",
                                                   "write": "private_output_write_failed"}[phase])
    else:
        blocks = Counter(block["type"] for block in paper["blocks"])
        warnings = Counter(item["code"] for item in paper["warnings"])
        warning_locations = []
        for warning in paper["warnings"]:
            if re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", warning.get("source_anchor", "")):
                warning_locations.append({"code": warning["code"], "source_anchor": warning["source_anchor"]})
        row.update(status="parsed", paper_document_sha256=sha(doc_bytes), markdown_sha256=sha(md_bytes),
                   block_counts=dict(sorted(blocks.items())), warning_counts=dict(sorted(warnings.items())),
                   warning_locations=warning_locations[:80], markdown_bytes=len(md_bytes),
                   markdown_characters=len(markdown), parsed_body_characters=sum(
                       len(block["content"]) for block in paper["blocks"] if block["type"] in {"paragraph", "list"}),
                   equations_extracted=sum(
                       eq["format"] != "missing" for block in paper["blocks"] for eq in block.get("inline_equations", ())
                   ) + sum(fmt != "missing" for block in paper["blocks"] for fmt in block.get("formats", ())),
                   tables_extracted=blocks["table"], figure_captions_extracted=sum(
                       block["type"] == "figure_caption" and bool(block["content"]) for block in paper["blocks"]))
    row["elapsed_seconds"] = round(time.monotonic() - started, 6)
    return row


def parse_acquisition(targets, results, *, cache_dir, run_id, acquisition_seconds, provenance):
    started = time.monotonic()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", run_id):
        raise ValueError("Invalid parse run ID")
    cache = private_cache(cache_dir)
    private_output = cache / f"parse-{run_id}"
    private_output.mkdir(mode=0o700)
    rows = [parse_outcome(target, results[analysis_key(target["id"], target["version"])], cache, private_output)
            for target in targets]
    return {"schema_version": PARSE_SUMMARY_SCHEMA, "paper_document_schema": SCHEMA_VERSION, "parser_version": PARSER_VERSION,
            "run_id": run_id, "provenance": provenance, "r1_sample_source": R1_ARTIFACT,
            "planned": len(rows), "acquired": sum(row["body_acquired"] for row in rows),
            "admitted": sum(row["admitted"] for row in rows), "parsed": sum(row["status"] == "parsed" for row in rows),
            "planned_l3": sum(row["planned_l3"] for row in rows),
            "parsed_l3": sum(row["planned_l3"] and row["status"] == "parsed" for row in rows),
            "acquisition_seconds": round(acquisition_seconds, 6),
            "parse_seconds": round(time.monotonic() - started, 6),
            "failure_reasons": dict(Counter(row["failure_reason"] for row in rows if "failure_reason" in row)),
            "papers": rows}
