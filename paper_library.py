"""Public library metadata, C6 admission and persistent work queue. No network I/O."""
from collections import defaultdict
from datetime import date
import json
from pathlib import Path
import re

from arxiv_collector import ordered_candidates, read_json
import paper_l2_v61 as single
from paper_document import PARSER_VERSION, PDF_PARSER_VERSION
from paper_l2_analysis import V3, canonical_json, protocol_metadata
from paper_l2_model_experiment import atomic_json, key
from paper_l2_resilient import POLISH_PROMPT, POLISH_VERSION
from paper_l2_content import V3_SCHEMA, v3_issues
from paper_l2_stage1 import MODEL, VERSION
from paper_priority import prioritize, screening_status
from paper_signal_history import sha
from scripts.l2_daily_validation import CAPS, reading

SCHEMA = "paper-library-v1"
FIRST = {**protocol_metadata(V3), "parser": PARSER_VERSION, "adapter": VERSION,
         "model": MODEL, "cap": CAPS["stage1"], "thinking": "default"}
SINGLE = {"prompt_version": single.VERSION, "prompt_sha256": sha(single.SYSTEM.encode()),
          "parser": PARSER_VERSION, "model": MODEL, "cap": CAPS["stage1"], "thinking": "default"}
SECOND = {"prompt": POLISH_VERSION, "sha256": sha(POLISH_PROMPT.encode()), "model": MODEL,
          "cap": CAPS["stage2"], "thinking": "off"}


def digest(value):
    return sha(canonical_json(value).encode())


def analysis_key_for_row(row, single_stage):
    config = SINGLE if single_stage else FIRST
    if single_stage and row.get("parser_version", "").startswith("pdf-text-"):
        config = dict(config, parser=PDF_PARSER_VERSION)
    return digest([key(row), row["content_hashes"], config])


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


def core_incomplete(source):
    # Check retained research sections independently of edit, translation and scoring status.
    required = V3_SCHEMA["properties"]["analysis"]["required"]
    # The adapter inserts "unknown" for omitted sections. Only explicit gaps count as addressed.
    gaps = {k: gap for k, gap in source.get("missing_information", {}).items() if gap.get("status") != "unknown"}
    covered, _ = v3_issues(dict(source, missing_information=gaps), [])
    return not (all(source["analysis"].get(k) for k in required) and covered)


def reader_title(row):
    # Display metadata belongs to the current version. _upsert drops it on input changes.
    return row.get("display_title_zh") or row.get("l1", {}).get("title_zh")


def summary_row(row):
    s = row.get("l1", {})
    result = {k: row[k] for k in ("id", "version", "date", "archive", "title", "tags", "heat", "code",
                                 "signals", "status", "report", "stage1", "stage2", "reason", "fulltext_rt", "protocol") if k in row}
    result.update(r=s.get("relevance"), t=s.get("inspiration"), category=s.get("category"),
                  topic=s.get("topic"), title_zh=reader_title(row))
    if row.get("report") and row.get("core_incomplete"):
        result["core_incomplete"] = True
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


def source_path(lib, row):
    return lib.root / "reports" / f"{key(row)}-{row['first_key'][:16]}.json"


def source_binding(row):
    return digest([row["first_key"], row["input_sha256"], row["parse_hashes"], row["source_hash"]])


def valid_source(lib, row):
    try:
        path = source_path(lib, row)
        if path.is_symlink() or row.get("binding") != source_binding(row):
            return None
        source = json.loads(path.read_bytes())
        if (digest(source) == row["source_hash"] and source["paper"] == {
                "id": row["id"], "version": row["version"], "input_sha256": row["input_sha256"]}):
            return source
    except (KeyError, ValueError, TypeError, OSError, RecursionError):
        return None


def editor_key(row):
    return digest([row["binding"], SECOND])


def edit_path(lib, row):
    return lib.root / "reports" / f"{key(row)}-{editor_key(row)[:16]}.edit.json"


def report_name(row, checksum):
    return f"{key(row)}-{checksum[:16]}.md"


def save_report(lib, row, text):
    checksum = sha(text.encode())
    name = report_name(row, checksum)
    path = lib.root / "reports" / name
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(text.encode())
    tmp.replace(path)
    row.update(report=name, report_sha256=checksum,
               report_binding=digest([row["binding"], row.get("second_key"), checksum]))


def report_valid(lib, row):
    checksum = row.get("report_sha256")
    if not checksum or row.get("report") != report_name(row, checksum):
        return False
    path = lib.root / "reports" / row["report"]
    try:
        return (not path.is_symlink() and sha(path.read_bytes()) == checksum and
                row.get("report_binding") == digest([row["binding"], row.get("second_key"), checksum]))
    except (OSError, KeyError):
        return False


def restore_report(lib, row, source):
    """Use only a previously approved projection for this source and editor."""
    if row.get("second_key") == editor_key(row):
        if report_valid(lib, row):
            return True
        try:
            path = edit_path(lib, row)
            edited = json.loads(path.read_bytes())
            if not path.is_symlink() and digest(edited) == row["edit_sha256"]:
                text, _ = reading(source, edited, row)
                if sha(text.encode()) == row["report_sha256"]:
                    save_report(lib, row, text)
                    lib.note("cache", "report_rebuilt")
                    return True
        except (OSError, KeyError, TypeError, ValueError, RecursionError):
            pass
        lib.note("cache", "editor_output_invalid")
    # The source remains readable while an edit is queued or the editor has changed.
    previous = row.pop("second_key", None)
    row.pop("edit_sha256", None)
    if previous or not report_valid(lib, row):
        save_report(lib, row, reading(source, None, row)[0])
    row.update(status="edit_pending", stage2="pending")
    return False


class Library:
    """One current record per base ID. Immutable versioned analysis files survive revisions."""
    def __init__(self, root, today, *, ledger_day=None):
        self.root, self.today = Path(root), date.fromisoformat(today).isoformat()
        for folder in ("records", "reports", "runs"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        self.single = False  # Explicitly enabled by the production workflow.
        self.editions = {}
        for path in (self.root / "editions").glob("*.json"):
            for item in json.loads(path.read_bytes()):
                saved = item["summary"]
                if saved.get("report"):
                    self.editions[saved["id"]] = item
        self.rows = {}
        for path in sorted((self.root / "records").glob("*.json")):
            for row in json.loads(path.read_bytes()):
                self.rows[row["id"]] = row
        ledger_day = date.fromisoformat(ledger_day or today).isoformat()
        self.ledger_day = ledger_day
        self.run_path = self.root / "runs" / (ledger_day + ".json")
        self.run = read_json(self.run_path, {"date": ledger_day, "selected": [], "sent": False, "new": []})

        # Shared daily ledger, separate delivery and selection summaries.
        self.batch = self.run
        self.backfill_ids = None

    def working_rows(self):
        if self.backfill_ids is not None:
            return [self.rows[pid] for pid in self.backfill_ids]
        return [row for row in self.rows.values() if not row.get("backfill_only")
                and row["archive"] <= self.ledger_day and row["date"] <= self.ledger_day]

    def note(self, stage, outcome, count=1):
        stats = self.batch.setdefault("events", {}).setdefault(stage, {})
        stats[outcome] = stats.get(outcome, 0) + count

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
        self._upsert(candidates + revisions)

    def backfill(self, day, papers, archive_hash):
        """Only bypass legacy delivery for eligible announcements in this archive."""
        candidates = ordered_candidates(papers, include_metadata=True)
        if not candidates:
            raise ValueError("No eligible announcements in backfill archive")
        self.batch = self.run.setdefault("backfills", {}).setdefault(day, {"new": [], "selected": []})
        self.batch.update(archive_sha256=archive_hash, candidates=len(candidates))
        self._upsert(candidates, historical=True)
        # Do not accidentally analyze a newer revision when an older archive is requested.
        self.backfill_ids = [p["id"] for p in candidates if (row := self.rows.get(p["id"]))
                             and row["version"] == p["version"] and row["content_hashes"] == hashes(p)]
        self.batch["matched"] = len(self.backfill_ids)
        matched = set(self.backfill_ids)
        return [p for p in candidates if p["id"] in matched]

    def _upsert(self, papers, *, historical=False):
        for p in papers:
            pid = p["id"]
            if not re.fullmatch(r"\d{4}\.\d{4,5}", pid):
                continue
            old = self.rows.get(pid)
            v = p.get("version")
            if old and (v or 0) < (old["version"] or 0):
                continue
            if old and (old["archive"] > self.ledger_day or
                        historical and old["archive"] > p["announcement_date"]):
                continue
            content = hashes(p)
            if old and v == old["version"] and (content == old["content_hashes"] or
                                               p["announcement_date"] < old["archive"]):
                continue
            if not old and self.edition_available({"id": pid, "version": v, "title": p["title"],
                                                   "date": p["announcement_date"], "content_hashes": content}):
                continue
            self.rows[pid] = {"id": pid, "version": v, "title": p["title"], "content_hashes": content,
                              "date": old["date"] if old else p["announcement_date"],
                              "archive": p["announcement_date"], "tags": [], "status": "screen_pending"}
            if historical:
                self.rows[pid]["backfill_only"] = True

    def accept(self, ratings):
        inputs = {i["id"]: i for i in ratings["inputs"]}
        for s in ratings["papers"]:
            row = self.rows.get(s["id"])
            if not row or screening_status(s) != "valid" or "l1" in row:
                continue
            if not all(inputs[s["id"]].get(k) == v for k, v in row["content_hashes"].items()):
                raise ValueError("Screening input changed")
            row.update(l1=s, status="l1", tags=[s["topic"]] if s.get("topic") else [])
            self.batch["new"].append(s["id"])

    def rank(self, state, summary, now):
        today = date.fromisoformat(self.today)
        active = [r for r in self.working_rows() if "l1" in r and (
            self.backfill_ids is not None or "rank" not in r or (r.get("reason") and not r.get("report"))
            or (today - date.fromisoformat(r["archive"])).days <= 30)]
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

    def edition_available(self, row):
        item = self.editions.get(row["id"])
        if not item:
            return False
        saved = item["summary"]
        if (saved["version"] != row["version"] or saved["date"] != row["date"]
                or saved["title"] != row["title"]
                or item["abstract_sha256"] != row["content_hashes"]["abstract_sha256"]):
            return False
        path = self.root / "reports" / saved["report"]
        return (path.is_file() and not path.is_symlink()
                and path.name == report_name(row, sha(path.read_bytes())))

    def select(self, limit):
        pending = []
        for row in self.working_rows():
            if not row.get("reason"):
                continue
            if not row["version"]:
                row["status"] = "version_unresolved"
                continue
            if self.edition_available(row):
                continue
            # A protocol switch alone never invalidates a paid historical report.
            existing_single = row.get("protocol") == single.VERSION
            if self.single != existing_single and report_valid(self, row):
                continue
            first = analysis_key_for_row(row, self.single)
            changed = row.get("first_key") != first
            # Preserve paid reports from supported older prompts; do not rescore or
            # re-analyze an already delivered version for a wording-only update.
            if changed and row.get("report"):
                config = SINGLE if self.single else FIRST
                prior_hashes = (
                    ("03d6006099a0adee60195330cd107e87ac9b429796e4eb5e8b375dcf814c712a",
                     "1920b2d9c8b4764cb25d5493925d154c4ee1b690bbb6cf2b462643c451571903")
                    if self.single else
                    ("1551614eaa06d8bec0d16de2342eff3689e833a197ca8a6e829520ef631641ca",)
                )
                prior_keys = {digest([key(row), row["content_hashes"], dict(config, prompt_sha256=h)])
                              for h in prior_hashes}
                if row.get("first_key") in prior_keys and report_valid(self, row):
                    continue
            if not changed and row.get("source_hash"):
                source = valid_source(self, row)
                if source is not None:
                    if self.single:
                        row["fulltext_rt"] = single.rating(source)
                        if not report_valid(self, row):
                            save_report(self, row, single.render(source, row))
                            self.note("cache", "report_rebuilt")
                        continue
                    if row.get("stage1") == "partial":
                        row["core_incomplete"] = core_incomplete(source)
                    if restore_report(self, row, source):
                        continue
                elif self.single and report_valid(self, row):
                    self.note("cache", "source_invalid_report_retained")
                    continue
                else:
                    # Reuse the edit after a rebuild only for an identical source binding.
                    if row.get("second_key"):
                        row["previous_edit"] = {k: row[k] for k in (
                            "second_key", "edit_sha256", "report_sha256", "stage2", "status") if k in row}
                    self.note("cache", "source_invalid")
                    changed = True
            if changed or (not row.get("source_hash") and (row.get("second_key") or row.get("report"))):
                for field in ("fulltext_rt", "protocol", "diagnostics", "repairs", "stage1", "stage2", "core_incomplete", "report", "second_key", "source_hash", "parse_hashes",
                              "input_sha256", "anchors", "references_valid", "reassessment_valid", "binding",
                              "report_sha256", "report_binding", "edit_sha256"):
                    row.pop(field, None)
                row.update(first_key=first, status="pending",
                           tags=[row["l1"]["topic"]] if row["l1"].get("topic") else [])
            pending.append(row)
        jobs = []
        selected = self.batch["selected"]
        used = set(self.run["selected"])
        for batch in self.run.get("backfills", {}).values():
            used.update(batch["selected"])
        for row in sorted(pending, key=lambda r: queue_key(r, self.today)):
            if len(jobs) >= limit:
                break
            if key(row) not in selected:
                if key(row) not in used and len(used) >= limit:
                    continue
                selected.append(key(row))
                used.add(key(row))
            jobs.append(row)
        self.save()
        return jobs

    def attempted(self, row):
        if row.get("last_attempt") != self.today:
            row["last_attempt"] = self.today
            row["attempt_days"] = row.get("attempt_days", 0) + 1

    def publish(self):
        rows = self.working_rows()
        self.batch["pending"] = sum(r["status"] not in ("l1", "complete", "partial")
                                    and not self.edition_available(r) for r in rows)
        self.batch["readable"] = sum(bool(r.get("report")) and key(r) in self.batch["selected"] for r in rows)
        self.save()
        write_index(self.root, self.rows.values())
