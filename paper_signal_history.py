"""Filesystem state and observation semantics for the rolling signal experiment."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from arxiv_collector import NEW, normalize_id, ordered_candidates
from paper_signal_sources.resources import arxiv_identity, combine_links, github_key

SCHEMA = "rolling-paper-signals-v1"
METRICS = ("github_stars", "hf_upvotes", "alphaxiv_rank")
FILES = ("state.json", "refresh_summary.json")
STATE_LIMIT = 100_000_000
DAY_FILE = re.compile(r"\d{4}-\d{2}-\d{2}\.json")
COMMIT = re.compile(r"[0-9a-fA-F]{40}")


def utc_time(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Observation time must include a UTC offset")
    return parsed.astimezone(timezone.utc)


def canonical_time(value):
    return utc_time(value).isoformat(timespec="microseconds")


def sha(content):
    return sha256(content).hexdigest()


def archive_window(directory, as_of, days):
    """Scan earlier files too, so a later cross-list cannot reset a known age."""
    all_rows, eligible, archive_dates = {}, [], []
    for path in sorted(Path(directory).glob("*.json")):
        if not DAY_FILE.fullmatch(path.name):
            continue
        day = date.fromisoformat(path.stem)
        if day > as_of:
            continue
        content = path.read_bytes()
        document = json.loads(content)
        if document["announcement_date"] != path.stem or not isinstance(document["papers"], list):
            raise ValueError(f"Invalid archive: {path.name}")
        archive_dates.append({"date": path.stem, "sha256": sha(content)})
        for row in document["papers"]:
            if (row.get("announcement_date") or path.stem) != path.stem:
                raise ValueError(f"Invalid announcement in {path.name}")
            pid, embedded = normalize_id(row["id"])
            version = row.get("version") or embedded
            if version is not None and (type(version) is not int or version < 1):
                raise ValueError(f"Invalid paper version in {path.name}")
            current = all_rows.setdefault(pid, {"latest_announcement_date": path.stem, "latest_archive_version": None})
            current["latest_announcement_date"] = path.stem
            current["latest_archive_version"] = max(current["latest_archive_version"] or 0, version or 0) or None
            if row["announcement_type"] in NEW:
                current.setdefault("first_eligible_date", path.stem)
                eligible.append({**row, "announcement_date": path.stem})
    if not archive_dates:
        raise ValueError("No dated archive files at or before as_of_date")
    start = as_of - timedelta(days=days - 1)
    chosen = ordered_candidates(eligible, include_metadata=True)
    rows = {p["id"]: p for p in chosen}
    catalog = {}
    for pid, paper in rows.items():
        catalog[pid] = {
            **all_rows[pid],
            "first_eligible_date_lower_bound": None,
            "latest_eligible_date": paper["announcement_date"],
            "archive_version": paper["version"],
            "title": paper["title"],
            "title_sha256": sha(paper["title"].encode()),
            "abstract_sha256": sha(paper["abstract"].encode()),
        }
    # Replacement-only rows never enroll a paper, but can update previously admitted papers.
    replacements = {pid: meta for pid, meta in all_rows.items() if pid not in rows}
    scanned = {row["date"] for row in archive_dates}
    provenance = {
        "as_of_date": as_of.isoformat(), "window_start": start.isoformat(), "files": archive_dates,
        "first_scanned_date": archive_dates[0]["date"], "last_scanned_date": archive_dates[-1]["date"],
        "window_dates_without_files": [(start + timedelta(days=i)).isoformat() for i in range(days)
                                       if (start + timedelta(days=i)).isoformat() not in scanned],
        "eligible_rows_before_dedup": sum(p["announcement_date"] >= start.isoformat() for p in eligible),
        "eligible_ids_after_dedup_in_window": sum(p["announcement_date"] >= start.isoformat() for p in chosen),
    }
    return rows, catalog, replacements, provenance


def empty_state():
    return {"schema_version": SCHEMA, "last_run_id": None, "runs": {}, "papers": {}, "repositories": {},
            "repository_aliases": {}, "events": [], "heat_history": {metric: {} for metric in METRICS}}


def load_state(path):
    """Reject incompatible or damaged state, including a malformed nested observation."""
    path = Path(path)
    try:
        if path.stat().st_size > STATE_LIMIT:
            raise ValueError("state exceeds size limit")
        state = json.loads(path.read_bytes())
        if state["schema_version"] != SCHEMA:
            raise ValueError("incompatible state schema")
        for field in ("runs", "papers", "repositories", "repository_aliases", "heat_history"):
            if not isinstance(state[field], dict):
                raise ValueError(f"{field} must be an object")
        if set(state["heat_history"]) != set(METRICS) or not isinstance(state["events"], list):
            raise ValueError("invalid history or event structure")
        if state["last_run_id"] is not None and state["last_run_id"] not in state["runs"]:
            raise ValueError("missing run provenance")
        for run in state["runs"].values():
            date.fromisoformat(run["archive"]["as_of_date"])
            utc_time(run["started_at"])
        for pid, row in state["papers"].items():
            if arxiv_identity(pid) != (pid, None) or type(row["active"]) is not bool:
                raise ValueError("invalid paper identity")
            for key in ("first_eligible_date", "latest_eligible_date", "latest_announcement_date"):
                date.fromisoformat(row["archive"][key])
            for key in ("providers", "project_pages", "associations"):
                if not isinstance(row[key], dict):
                    raise ValueError(f"invalid paper {key}")
            if not isinstance(row["resource_links"], list):
                raise ValueError("invalid resources")
            for link in row["resource_links"]:
                if not isinstance(link["evidence"], list) or not isinstance(link["sources"], list):
                    raise ValueError("invalid link evidence")
                if not all(isinstance(link[key], str) for key in ("url", "normalized_url", "type")):
                    raise ValueError("invalid resource link")
                if not all(isinstance(item, dict) and isinstance(item.get("source"), str) for item in link["evidence"]):
                    raise ValueError("invalid source evidence")
            for slot in (*row["providers"].values(), *row["project_pages"].values()):
                validate_slot(slot)
            if any(identity not in state["repositories"] or not isinstance(association, dict)
                   for identity, association in row["associations"].items()):
                raise ValueError("invalid repository association")
        for key, rid in state["repository_aliases"].items():
            if github_key(f"https://github.com/{key}") != key or rid not in state["repositories"]:
                raise ValueError("invalid repository alias")
        for row in state["repositories"].values():
            if github_key(f"https://github.com/{row['key']}") != row["key"]:
                raise ValueError("invalid repository key")
            validate_slot(row["metadata"])
            validate_slot(row["readme"])
        for history in state["heat_history"].values():
            for snapshots in history.values():
                for day, sample in snapshots.items():
                    if utc_time(sample["observed_at"]).date() != date.fromisoformat(day) or type(sample["value"]) is not int:
                        raise ValueError("invalid heat sample")
        event_ids = set()
        for event in state["events"]:
            utc_time(event["observed_at"])
            if event["run_id"] not in state["runs"] or event["event_id"] in event_ids:
                raise ValueError("invalid or duplicate event")
            event_ids.add(event["event_id"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
        raise ValueError(f"Cannot restore rolling signals state: {error}") from error
    return state


def validate_slot(slot):
    if not isinstance(slot["last_known_value"], dict) or not isinstance(slot["field_observed_at"], dict):
        raise ValueError("invalid observation values")
    for timestamp in (slot["last_attempt_at"], slot["last_successful_observation_at"],
                      *slot["field_observed_at"].values()):
        if timestamp is not None:
            utc_time(timestamp)


def new_slot():
    return {"last_successful_observation_at": None, "last_attempt_at": None, "last_attempt_status": None,
            "field_observed_at": {}, "last_known_value": {}}


def attempt(slot, at, status):
    at = canonical_time(at)
    if not slot["last_attempt_at"] or at >= slot["last_attempt_at"]:
        slot.update(last_attempt_at=at, last_attempt_status=status)


def observe(slot, at, values, *, nullable=()):
    """Update only fields actually observed. A null is unknown, while zero and false are values."""
    at = canonical_time(at)
    changed = {}
    for key, value in values.items():
        if (value is None and key not in nullable) or at < slot["field_observed_at"].get(key, ""):
            continue
        previous = slot["last_known_value"].get(key)
        if previous != value:
            changed[key] = previous, value
        slot["field_observed_at"][key] = at
        slot["last_known_value"][key] = value
    if not slot["last_successful_observation_at"] or at > slot["last_successful_observation_at"]:
        slot["last_successful_observation_at"] = at
    return changed


def merge_resources(existing, incoming):
    """Retain distinct statements without duplicating evidence every time a source is fetched."""
    previous_types = {item["normalized_url"]: item["type"] for item in existing}
    joined = combine_links(existing + incoming)
    for item in joined:
        evidence = {}
        for statement in item["evidence"]:
            signature = json.dumps({k: v for k, v in statement.items() if k != "collected_at"}, sort_keys=True)
            evidence.setdefault(signature, statement)
        item["evidence"] = list(evidence.values())
    fresh = [item for item in joined if item["normalized_url"] not in previous_types or (
        item["type"] in {"model", "dataset"} and previous_types[item["normalized_url"]] == "unknown"
    )]
    return joined, fresh


def heat_sample(state, metric, identity, at, value, **scope):
    if type(value) is not int or value < 0:
        return
    time = canonical_time(at)
    history = state["heat_history"][metric].setdefault(identity, {})
    day = time[:10]
    if day not in history or time >= history[day]["observed_at"]:
        history[day] = {"observed_at": time, "value": value, **scope}


def prune_heat(state, today, days):
    earliest = (today - timedelta(days=days - 1)).isoformat()
    for history in state["heat_history"].values():
        for key, samples in list(history.items()):
            remaining = {day: sample for day, sample in sorted(samples.items()) if day >= earliest}
            if remaining:
                history[key] = remaining
            else:
                del history[key]


def heat_delta(samples, now, days, latest=None):
    ordered = sorted(samples.values(), key=lambda s: s["observed_at"], reverse=True)
    current = latest or (ordered[0] if ordered else None)
    cutoff = utc_time(current["observed_at"]) - timedelta(days=days) if current else None
    previous = next((s for s in ordered if cutoff and utc_time(s["observed_at"]) <= cutoff), None)
    return {
        "current_value": current["value"] if current else None,
        "previous_value": previous["value"] if previous else None,
        "delta": current["value"] - previous["value"] if previous else None,
        "current_observed_at": current["observed_at"] if current else None,
        "previous_observed_at": previous["observed_at"] if previous else None,
        "span_days": round((utc_time(current["observed_at"]) - utc_time(previous["observed_at"])).total_seconds() / 86400, 6)
        if previous else None,
        "stale": bool(current and now - utc_time(current["observed_at"]) > timedelta(days=days)),
    }


def emit(state, run_id, event_type, at, source, previous, current, *, initial=False, **subject):
    event = {"event_type": event_type, "previous": deepcopy(previous), "current": deepcopy(current),
             "source": source, "observed_at": canonical_time(at), "run_id": run_id,
             "initial_observation": initial, **subject}
    event["event_id"] = sha(json.dumps(event, sort_keys=True).encode())
    state["events"].append(event)


def save_output(directory, state, summary):
    directory = Path(directory)
    if directory.exists():
        raise ValueError("Output directory already exists")
    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory.parent) as temporary:
        staged = Path(temporary) / "result"
        staged.mkdir()
        hashes = {}
        for name, value in zip(FILES, (state, summary)):
            content = (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
            (staged / name).write_bytes(content)
            hashes[name] = sha(content)
        manifest = {"schema_version": SCHEMA, "run_id": summary["run_id"], "files": hashes}
        (staged / "manifest.json").write_text(json.dumps(manifest) + "\n")
        staged.rename(directory)
