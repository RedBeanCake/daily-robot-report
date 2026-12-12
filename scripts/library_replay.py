"""Offline H2/S4-B dynamic admission and optional C14 public reading preview."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from paper_library import Library, key, sha
from paper_priority import load_filter, load_signals
from scripts.fulltext_experiment_inputs import FILTER_SHA256, SIGNALS_SHA256


def preview(lib, directory):
    raw = (directory / "reading.md").read_bytes()
    run = json.loads((directory / "validation.json").read_bytes())
    if (run["summary"]["run_id"] != "49004307789-1" or sha(raw) != run["summary"]["reading_sha256"]
            or sha(raw) != "e9deb70e8527c24e04da6fa89272ce782eed2199534c44a50beb7a6f84760eda"):
        raise ValueError("Unexpected C14 reading report")
    sections = re.split(r"(?m)^## \d+\. .*?\n", raw.decode())[1:]
    for record, section in zip(run["papers"], sections, strict=True):
        row = lib.rows[record["paper"].split("v")[0]]
        if key(row) != record["paper"] or f"/html/{key(row)})" not in section:
            raise ValueError("Mismatched version or order")
        body = section[section.index("**研究标签**"):]
        tags = body.split("  |", 1)[0].removeprefix("**研究标签** ").split(" · ")
        filename = f"{key(row)}-c14.md"
        (lib.root / "reports" / filename).write_text(body)
        row.update(report=filename, tags=tags, stage1=record["stage1"], stage2=record["stage2"],
                   status="partial" if "partial" in (record["stage1"], record["stage2"]) else "complete")
    lib.run["preview_only"] = True
    lib.publish()


def replay(inputs, output, c14=None):
    output.mkdir(parents=True, exist_ok=False)
    ratings, _ = load_filter(inputs / "h2.zip", FILTER_SHA256)
    signals, summary, _ = load_signals(inputs / "s4-b.zip", SIGNALS_SHA256)
    day = "2026-12-08"
    lib = Library(output, day)
    lib.ingest(json.loads((inputs / "archives" / (day + ".json")).read_bytes()), {"first_date": day, "ids": []})
    lib.accept(ratings)
    matches = lib.rank(signals, summary, summary["finished_at"])
    old = set(re.findall(r'arxiv.org/abs/(\d+\.\d+)', Path("archive/Tue_8_Dec_2026.html").read_text()))
    selected = {r["id"] for r in lib.select(100)}
    eligible = {p for p, r in lib.rows.items() if r.get("reason")}
    print(json.dumps({"input": len(ratings["papers"]), "matched": matches["matched"],
                      "eligible": len(eligible), "categories": Counter(lib.rows[p]["l1"]["category"] for p in eligible),
                      "rules": Counter(lib.rows[p]["reason"] for p in eligible), "selected": len(selected),
                      "queued": len(eligible - selected), "legacy": len(old), "covered": len(old & eligible),
                      "legacy_first_day": len(old & selected), "missed": sorted(old - eligible)}, indent=2))
    if c14:
        preview(lib, c14)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("inputs", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--c14", type=Path)
    replay(**vars(cli.parse_args()))
