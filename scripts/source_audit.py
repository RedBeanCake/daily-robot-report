"""Read-only daily reconciliation of prepared public data and local external ledgers."""
from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path
import sys


def read(path):
    return json.loads(path.read_bytes())


def radar_overlap(upstream, archive, days):
    for day in sorted(days):
        path = upstream / "data/arxiv" / day[:4] / (day[5:] + ".json")
        local = archive / (day + ".json")
        if path.exists() and local.exists():
            feed, ours = ({r["id"].split("v")[0] for r in read(f)["papers"]} for f in (path, local))
            print(day, "Radar daily", len(feed), "missing from archive", len(feed - ours))


def audit(site, external):
    root = site / "library"
    index = read(root / "index.json")
    days = {d["date"]: {r["id"]: r for r in read(root / "days" / (d["date"]+".json"))}
            for d in index["days"]}
    library = {pid: r for group in days.values() for pid, r in group.items()}
    papers = read(external / "discovery.json")["papers"]
    ledger = read(external / "ledger.json")
    events = defaultdict(lambda: defaultdict(set))
    observed = defaultdict(lambda: defaultdict(set))
    seen = defaultdict(set)
    for pid, paper in papers.items():
        seen[paper["first_discovered_at"][:10]].add(pid)
        for name, history in paper["sources"].items():
            for event in history.values():
                observed[event["at"][:10]][name].add(pid)
    briefs, conflicts = set(), set()
    for day in index["external_days"]:
        for item in read(root / "external" / (day + ".json")):
            pid, event = item["id"], item["event"]
            if item.get("brief"):
                briefs.add(pid)
            if item.get("checkVersion"):
                conflicts.add(pid)
            if event:
                stamp = index.get("source_checks", {}).get(day, {}).get("hotAt")
                if event["source"] == "hot" and stamp and stamp != event["at"]:
                    continue
                events[day][event["source"]].add(pid)
    reports = {pid for pid, r in library.items() if r.get("report")}
    print("Day | all arxiv fresh hf hot radar-added radar-window (L2/total/brief) | observed hf/hot/radar | external-only / multi-source / new-only | ledger")
    for day in sorted(set(days) | set(events) | set(seen)):
        base = set(days.get(day, {}))
        hf, hot, radar = (events[day][k] for k in ("hf", "hot", "radar"))
        rolling = set(radar)
        for d, sources in events.items():
            if 0 < (date.fromisoformat(day)-date.fromisoformat(d)).days < 7:
                rolling.update(pid for pid in sources["radar"] if any(
                    e["at"][:10] <= day and e["source_day"] == d
                    for e in papers[pid]["sources"]["radar"].values()))
        external_ids = hf | hot | radar | seen[day]
        union = base | external_ids
        freq = Counter(pid for ids in (base, hf, hot, radar) for pid in ids)
        counts = []
        for ids in (union, base, seen[day], hf, hot, radar, rolling):
            valid = ids - conflicts
            if ids is union or ids is base:
                valid |= base
            counts.append(f"{len(valid & reports)}/{len(ids)}/{len(ids & briefs)}")
        print(day, *counts, "|", *(len(observed[day][s]) if s in observed[day] else "-"
              for s in ("hf", "hot", "radar")), "|", len(external_ids-library.keys()),
              sum(n > 1 for n in freq.values()), len(seen[day]-library.keys()), "|",
              dict(Counter(v["status"] for v in ledger.get(day, {}).values())))
    attempts = {pid: row["status"] for d in sorted(ledger) for pid, row in ledger[d].items()}
    print("External remaining:", Counter("previous_generation" if attempts.get(pid) == "generated" else attempts.get(pid, "untouched")
          for pid in papers.keys()-reports-briefs-conflicts), "check_version", len(conflicts))
    print("Main:", {day: dict(Counter(p.get("status") for p in rows.values())) for day, rows in days.items()})


if __name__ == "__main__":
    audit(Path(sys.argv[1]), Path("data/external"))
    if len(sys.argv) > 2:
        radar_overlap(Path(sys.argv[2]), Path("data/arxiv"),
                      [d["date"] for d in read(Path(sys.argv[1]) / "library/index.json")["days"]])
