"""Public library metadata, C6 admission and persistent work queue. No network I/O."""
from collections import defaultdict
from datetime import date
import json
from pathlib import Path
import re

from arxiv_collector import ordered_candidates, read_json
from paper_document import PARSER_VERSION
from paper_l2_analysis import V3, canonical_json, protocol_metadata
from paper_l2_model_experiment import atomic_json, key
from paper_l2_resilient import POLISH_PROMPT, POLISH_VERSION
from paper_l2_stage1 import MODEL, VERSION
from paper_priority import prioritize, screening_status
from paper_signal_history import sha
from scripts.l2_daily_validation import CAPS

SCHEMA = "paper-library-v1"
FIRST = {**protocol_metadata(V3), "parser": PARSER_VERSION, "adapter": VERSION,
         "model": MODEL, "cap": CAPS["stage1"], "thinking": "default"}
SECOND = {"prompt": POLISH_VERSION, "sha256": sha(POLISH_PROMPT.encode()), "model": MODEL,
          "cap": CAPS["stage2"], "thinking": "off"}


def digest(value):
    return sha(canonical_json(value).encode())


def hashes(paper):
    return {k + "_sha256": sha(paper[k].encode()) for k in ("title", "abstract")}


def admission(priority):
    s = priority["screening"]
    if screening_status(s) != "valid" or s["category"] not in ("A", "B"):
        return None
    r, t = s["relevance"], s["inspiration"]
    if max(r, t) == 5:
        return "max_score"
    if r == t == 4:
        return "double_four"
    if max(r, t) == 4 and priority["attention_level"] == 2 and priority["signal_match"] == "matched":
        return "strong_signal"


def queue_key(row, today):
    age = (date.fromisoformat(today) - date.fromisoformat(row.get("last_attempt", row["waiting_since"]))).days
    # Rotate repeatedly failing items behind untried peers without expiring them.
    return (-(age // 7), row.get("attempt_days", 0), row["l1"]["category"],
            *(-n for n in row["rank"][:4]), row["date"], row["rank"][4], row["id"])


def summary_row(row):
    s = row.get("l1", {})
    result = {k: row[k] for k in ("id", "version", "date", "archive", "title", "tags", "heat", "code",
                                 "signals", "status", "report", "stage1", "stage2", "reason") if k in row}
    result.update(r=s.get("relevance"), t=s.get("inspiration"), category=s.get("category"),
                  topic=s.get("topic"), title_zh=s.get("title_zh"))
    return result


def write_index(root, rows):
    days = defaultdict(list)
    for row in rows:
        days[row["date"]].append(summary_row(row))
    (root / "days").mkdir(parents=True, exist_ok=True)
    for day, items in days.items():
        path = root / "days" / f"{day}.json"
        if read_json(path, None) != items:
            atomic_json(path, items)
    atomic_json(root / "index.json", {"schema_version": SCHEMA,
                "days": [{"date": d, "count": len(days[d])} for d in sorted(days, reverse=True)]})


class Library:
    """One current record per base ID. Immutable versioned analysis files survive revisions."""
    def __init__(self, root, today):
        self.root, self.today = Path(root), date.fromisoformat(today).isoformat()
        for folder in ("records", "reports", "runs"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        self.rows = {}
        for path in sorted((self.root / "records").glob("*.json")):
            for row in json.loads(path.read_bytes()):
                self.rows[row["id"]] = row
        self.run_path = self.root / "runs" / (self.today + ".json")
        self.run = read_json(self.run_path, {"date": today, "selected": [], "sent": False, "new": []})

    def save(self, row=None):
        days = {row["date"]} if row else {r["date"] for r in self.rows.values()}
        groups = defaultdict(list)
        for r in self.rows.values():
            if r["date"] in days:
                groups[r["date"]].append(r)
        for day, items in groups.items():
            path = self.root / "records" / f"{day}.json"
            if read_json(path, None) != items:
                atomic_json(path, items)
        atomic_json(self.run_path, self.run)

    def ingest(self, collection, delivery):
        # Do not rescreen the legacy delivery history on first activation.
        candidates = ordered_candidates(collection["papers"], first_date=delivery["first_date"],
                                        processed=set(delivery["ids"]) - self.rows.keys(), include_metadata=True)
        revisions = [p for p in collection["papers"] if p["id"] in self.rows and p.get("version")]
        for p in candidates + revisions:
            pid = p["id"]
            if not re.fullmatch(r"\d{4}\.\d{4,5}", pid):
                continue
            old = self.rows.get(pid)
            v = p.get("version")
            if old and (v or 0) < (old["version"] or 0):
                continue
            content = hashes(p)
            if old and v == old["version"] and (content == old["content_hashes"] or
                                               p["announcement_date"] < old["archive"]):
                continue
            self.rows[pid] = {"id": pid, "version": v, "title": p["title"], "content_hashes": content,
                              "date": old["date"] if old else p["announcement_date"],
                              "archive": p["announcement_date"], "tags": [], "status": "screen_pending"}

    def accept(self, ratings):
        inputs = {i["id"]: i for i in ratings["inputs"]}
        for s in ratings["papers"]:
            row = self.rows.get(s["id"])
            if not row or screening_status(s) != "valid" or "l1" in row:
                continue
            if not all(inputs[s["id"]].get(k) == v for k, v in row["content_hashes"].items()):
                raise ValueError("Screening input changed")
            row.update(l1=s, status="l1", tags=[s["topic"]] if s.get("topic") else [])
            self.run["new"].append(s["id"])

    def rank(self, state, summary, now):
        active = [r for r in self.rows.values() if "l1" in r and (
            (r.get("reason") and not r.get("second_key")) or (date.fromisoformat(self.today) - date.fromisoformat(r["date"])).days <= 30)]
        ratings = {"inputs": [{"id": r["id"], **r["content_hashes"]} for r in active],
                   "papers": [r["l1"] for r in active]}
        ranked = prioritize(ratings, state, summary, now)
        for p in ranked["paper_priorities"]:
            row = self.rows[p["id"]]
            facts = {k: {"value": f["value"], "observed_at": f.get("observed_at")}
                     for k, f in p["signals"].items() if f["validity"] in ("observed", "carried_forward")
                     and type(f["value"]) in (float, int, bool)}
            snapshot = [p["attention_level"], p["resource_level"]]
            if row.get("history", [{}])[-1].get("levels") != snapshot:
                row.setdefault("history", []).append({"date": self.today, "levels": snapshot})
            row.update(heat=p["attention_level"], signals=facts, code=bool(p["resource_level"]),
                       rank=p["ranking_key"])
            if reason := admission(p):
                row.setdefault("reason", reason)
                row.setdefault("waiting_since", self.today)
                row.setdefault("triggers", p["trigger_signals"])
            if p["screening_status"] != "valid" or row["l1"]["category"] not in ("A", "B"):
                row.pop("reason", None)
        return ranked["matching_diagnostics"]

    def select(self, limit):
        pending = []
        for row in self.rows.values():
            if not row.get("reason"):
                continue
            if not row["version"]:
                row["status"] = "version_unresolved"
                continue
            first = digest([key(row), row["content_hashes"], FIRST])
            report = row.get("report")
            missing = report and not (self.root / "reports" / report).is_file()
            if row.get("first_key") != first:
                for field in ("stage1", "stage2", "report", "second_key", "source_hash", "parse_hashes",
                              "input_sha256", "anchors", "references_valid", "reassessment_valid"):
                    row.pop(field, None)
                row.update(first_key=first, status="pending")
            elif row.get("source_hash"):
                if not missing and row.get("second_key") == digest([row["source_hash"], SECOND]):
                    continue
                row.pop("second_key", None)
                row.update(status="edit_pending", stage2="pending")
            pending.append(row)
        jobs = []
        selected = self.run["selected"]
        for row in sorted(pending, key=lambda r: queue_key(r, self.today)):
            if key(row) not in selected:
                if len(selected) >= limit:
                    continue
                selected.append(key(row))
                row["last_attempt"] = self.today
                row["attempt_days"] = row.get("attempt_days", 0) + 1
            jobs.append(row)
        self.save()
        return jobs

    def publish(self):
        self.run["pending"] = sum(r["status"] not in ("l1", "complete", "partial") for r in self.rows.values())
        self.run["readable"] = sum(bool(r.get("report")) and key(r) in self.run["selected"]
                                   for r in self.rows.values())
        self.save()
        write_index(self.root, self.rows.values())
