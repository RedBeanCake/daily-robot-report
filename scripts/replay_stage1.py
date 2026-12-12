"""Audit pinned technical ZIPs offline. Only normalized V3 responses can round-trip."""
import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
from zipfile import ZipFile

from paper_l2_analysis import canonical_json
from paper_l2_content import V3
from paper_l2_protocol import iter_evidence
from paper_l2_resilient import ResilientRequest, original_items, render
from paper_l2_stage1 import recover_v3
from scripts.fulltext_experiment_inputs import verify_file

ARCHIVES = {
    "48957829829": "28d4671061a843483d390a8037883eeb47f9fa232720104d3e421a6bf1cbce99",
    "48972016991": "d293d112e17efcc016f032a7bb368d5876bdabce4066ad235f5caff599ce34ad",
}


def round_trip(row):
    source = row["response"]
    if source["paper"] != row["paper"] or not row["first_output"]["full_validation_passed"]:
        raise ValueError("Inconsistent saved validation")
    wire = deepcopy(source)
    del wire["paper"], wire["schema_version"]
    for key, values in wire["analysis"].items():
        for item in [values] if key == "core_idea" else values:
            del item["kind"]
    for key in ("exclusion", "uncertainty"):
        if wire["reassessment"][key]:
            del wire["reassessment"][key]["kind"]
    wire["missing_information"] = {k: v for k, v in wire["missing_information"].items()
                                   if v["status"] != "unknown"}
    # Neither the original wire response nor the full document allowlist was archived.
    # Compare associations only. This cannot independently validate citations.
    recorded = frozenset(ref for _, ref in iter_evidence(source))
    result = recover_v3(canonical_json(wire), row["paper"], recorded)
    recovered = result["response"]
    if canonical_json(recovered) != canonical_json(source):
        raise ValueError("Normalized V3 report changed")
    ResilientRequest(recovered, polished=True).messages()
    render(original_items(recovered), recovered, polished=True)


def audit(run, path):
    verify_file(path, ARCHIVES[run])
    with ZipFile(path) as archive:
        rows = json.loads(archive.read("l2_results.json"))
        if json.loads(archive.read("experiment_checkpoint.json"))["l2_results"] != rows:
            raise ValueError("Checkpoint differs from final records")
    stats = Counter()
    for row in rows:
        stats[row["status"]] += 1
        if row["status"] != "validated":
            stats["failed_without_response"] += int(row["response"] is None)
            for issue in {e["constraint"] for e in row["first_output"]["errors"]}:
                stats[issue] += 1
        elif row["model_output_schema_version"] == V3:
            round_trip(row)
            stats["unchanged_v3"] += 1
    return dict(stats)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("run", choices=ARCHIVES)
    cli.add_argument("zip", type=Path)
    args = cli.parse_args()
    print(json.dumps(audit(args.run, args.zip), sort_keys=True))
