"""Opt-in external discovery. No model, delivery or production state writes."""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import xml.etree.ElementTree as ET

from arxiv_collector import API, ATOM, normalize_id, parse_atom, read_json, write_json
from paper_signal_sources import alphaxiv, huggingface, radar
from paper_signal_sources.http_utils import HttpBudget, SourceError, utc_now
from paper_signal_sources.resources import arxiv_identity, count

SCHEMA = "ohana-discovery-v1"


def picks(payload, today, observed_at, url=radar.CURATED):
    curated, _, _ = radar.parse_curated(payload, observed_at)
    for pid, item in curated.items():
        try:
            added = date.fromisoformat(item["added_date"])
        except (TypeError, ValueError):
            continue
        if 0 <= (today - added).days < 7:
            yield dict(source="radar", id=pid, version=item["version"], observed_at=observed_at,
                       source_day=added.isoformat(), rating=item["rating"], url=url)


def hot(entries, observed_at):
    for entry in entries:
        if entry.get("id"):
            yield dict(source="hot", id=entry["id"], version=entry.get("version"),
                       observed_at=observed_at, position=entry["feed_position"])


def daily(pid, item, position):
    return dict(source="hf", id=pid, version=item.get("version"), observed_at=item["collected_at"],
                source_day=item["hf_daily_date"], position=position, upvotes=item["upvotes"])


def discover(budget, today, hf_days, alpha_key):
    rows = []
    _, hf, _ = huggingface.collect(
        [], budget.source("huggingface", "huggingface.co", 45, interval=1),
        days=hf_days, today=today, paper_limit=0, workers=1,
        on_daily=lambda *args: rows.append(daily(*args)))
    info = {"hf": hf, "radar_attribution": radar.ATTRIBUTION}
    try:
        client = budget.source("radar", radar.HOST, 6, redirect_hosts=(radar.LEGACY_HOST,))
        body, _, url = radar.fetch_export(client, "curated.json", 4_000_000)
        rows.extend(picks(json.loads(body), today, utc_now(), url))
        info["radar"] = "success"
    except (ValueError, SourceError, RecursionError) as exc:
        info["radar"] = getattr(exc, "status", "invalid_payload")
    _, alpha, _ = alphaxiv.collect(
        [], budget.source("alphaxiv", "api.alphaxiv.org", 10, alpha_key), strict_coverage=True)
    rows.extend(hot(alpha["entries"], alpha.get("collected_at")))
    info["hot"] = {k: alpha.get(k) for k in (
        "status", "authentication", "collected_at", "actual_returned_count",
        "feed_complete", "rank_comparable", "unresolved_identity_count")}
    info["unresolved_positions"] = [e["feed_position"] for e in alpha["entries"] if not e["id"]]
    return {"observations": rows, "diagnostics": info}


def merge(state, observations):
    """Keep one observation per source, source day and UTC observation day."""
    papers = state["papers"]
    for row in observations:
        source = row["source"]
        identity = arxiv_identity(row["id"])
        version = row.get("version")
        if not identity or source not in ("hf", "hot", "radar"):
            raise ValueError("Invalid discovery identity")
        pid, suffix = identity
        if version is not None and (not count(version) or suffix and suffix != version):
            raise ValueError("Invalid discovery version")
        stamp = datetime.fromisoformat(row["observed_at"])
        if stamp.tzinfo is None:
            raise ValueError("Missing observation timezone")
        at = stamp.astimezone(timezone.utc).isoformat(timespec="microseconds")
        event = {"at": at, "version": version or suffix}
        if source != "hot":
            event["source_day"] = date.fromisoformat(row["source_day"]).isoformat()
        if source != "radar":
            if not count(row["position"]):
                raise ValueError("Invalid feed position")
            event["position"] = row["position"]
        if source == "radar":
            event["rating"] = count(row.get("rating"))
            event["url"] = row["url"]
        elif source == "hf":
            event["upvotes"] = count(row.get("upvotes"))

        paper = papers.setdefault(pid, {"first_discovered_at": at, "sources": {}})
        paper["first_discovered_at"] = min(at, paper["first_discovered_at"])
        history = paper["sources"].setdefault(source, {})
        key = at[:10] + "/" + event.get("source_day", "")
        old = history.get(key)
        if not old or old["at"] < at:
            history[key] = event
        if source == "hf" and event["upvotes"] is not None:
            prior = paper.get("last_hf_votes")
            if not prior or prior["at"] < at:
                paper["last_hf_votes"] = {"at": at, "value": event["upvotes"]}
        if event["version"]:
            paper["seen_version"] = max(paper.get("seen_version", 0), event["version"])


def metadata(paper):
    """Only complete, versioned arXiv metadata can supply future brief inputs."""
    pid, suffix = normalize_id(paper["id"])
    version = paper.get("version")
    if not count(version) or suffix and suffix != version:
        raise ValueError("Missing or conflicting metadata version")
    result = {"id": pid, "version": version}
    for field in ("title", "abstract"):
        value = paper.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Empty metadata")
        result[field] = value
        result[field + "_sha256"] = sha256(value.encode()).hexdigest()
    result.update(published_at=paper.get("submitted_at"), updated_at=paper.get("updated_at"))
    return result


def fetch_metadata(http, ids):
    body, _ = http.request(API, params={"id_list": ",".join(ids), "max_results": len(ids)})
    fields = parse_atom(body)
    for entry in ET.fromstring(body).findall(ATOM + "entry"):
        pid, v = normalize_id(entry.findtext(ATOM + "id"))
        if pid in ids and v:
            yield metadata(dict(fields[pid, v], id=pid, title=entry.findtext(ATOM + "title")))


def enrich(state, archives, http=None):
    papers = state["papers"]
    for path in sorted(archives.glob("????-??-??.json")):
        for item in read_json(path, {})["papers"]:
            paper = papers.get(item["id"])
            if not paper or not item.get("version") or not item.get("abstract"):
                continue
            if item["version"] >= paper.get("metadata", {}).get("version", 0):
                paper["metadata"] = metadata(item)
    pending = sorted(pid for pid, p in papers.items()
                     if p.get("metadata", {}).get("version", 0) < p.get("seen_version", 1))
    if http is None:
        return
    for n in range(0, len(pending), 50):
        try:
            for item in fetch_metadata(http, pending[n:n+50]):
                paper = papers[item["id"]]
                if item["version"] >= paper.get("seen_version", 1):
                    paper["metadata"] = item
        except (SourceError, ET.ParseError, ValueError) as exc:
            return getattr(exc, "status", "invalid_payload")


def unified(site, state):
    """Join the prepared reader (including historical editions), never write it."""
    root = site / "library"
    rows = {}
    archive_ids = {}
    for day in read_json(root / "index.json", {})["days"]:
        name = date.fromisoformat(day["date"]).isoformat() + ".json"
        for row in read_json(root / "days" / name, []):
            rows[row["id"]] = row
    for pid in sorted(rows.keys() | state["papers"].keys()):
        original = rows.get(pid)
        extra = state["papers"].get(pid)
        item = {"id": pid, "library": original, "external": extra}
        if extra:
            meta = extra.get("metadata", {})
            current = original or {}
            version = max(extra.get("seen_version", 1), current.get("version") or 0)
            if meta.get("version", 0) < version:
                action = "metadata_pending"
            elif current.get("report"):
                action = "check_version"
                if current.get("version") == meta["version"] and current["title"] == meta["title"]:
                    path = site / "data/arxiv" / (date.fromisoformat(current.get("archive") or current["date"]).isoformat() + ".json")
                    if path not in archive_ids:
                        archive_ids[path] = {
                            (x.get("id"), x.get("version"), x.get("abstract"))
                            for x in read_json(path, {}).get("papers", [])
                        }
                    same = (pid, meta["version"], meta["abstract"]) in archive_ids[path]
                    report = root / "reports" / current["report"]
                    prefix = f"{pid}v{meta['version']}-"
                    if (same and report.parent == root / "reports" and report.is_file()
                            and report.name == prefix + sha256(report.read_bytes()).hexdigest()[:16] + ".md"):
                        action = "reuse_l2"
            else:
                action = "brief_candidate"
            item["action"] = action
        yield item


def hf_window(state, today):
    last = state.get("hf_complete_through")
    if not last:
        return 7
    return min(7, max(3, (today - date.fromisoformat(last)).days + 1))


def run(site, archives, output, snapshot=None, *, alpha_key=None):
    path = output / "discovery.json"
    state = read_json(path, {"schema_version": SCHEMA, "papers": {}})
    if state.get("schema_version") != SCHEMA:
        raise ValueError("Unsupported discovery state")
    for pid, paper in state["papers"].items():
        if "metadata" in paper:
            m = paper["metadata"]
            checked = metadata(m)
            if m["id"] != pid or any(checked[k] != m[k] for k in ("title_sha256", "abstract_sha256")):
                raise ValueError("Corrupt discovery cache")
    previous = set(state["papers"])
    online = snapshot is None
    budget = HttpBudget(100, 600, 20)
    try:
        if online:
            today = datetime.now(timezone.utc).date()
            snapshot = discover(budget, today, hf_window(state, today), alpha_key)
        dates = snapshot.get("diagnostics", {}).get("hf", {}).get("query_dates", [])
        if dates and all(day.get("complete") for day in dates):
            state["hf_complete_through"] = max(state.get("hf_complete_through", ""),
                                              max(day["date"] for day in dates))
        merge(state, snapshot["observations"])
        if online:
            # Empty and unavailable runs cannot be inferred from paper events.
            info = snapshot["diagnostics"]
            state.setdefault("source_checks", {})[today.isoformat()] = {
                "at": utc_now(), "radar": info.get("radar"), "hot": info["hot"]["status"],
                "hf": {d["date"]: bool(d["complete"]) for d in dates},
            }
        hot_info = snapshot.get("diagnostics", {}).get("hot", {})
        if hot_info.get("collected_at"):
            stamp = hot_info["collected_at"]
            history = state.setdefault("hot_snapshots", {})
            if stamp > history.get(stamp[:10], {}).get("collected_at", ""):
                history[stamp[:10]] = hot_info
        http = budget.source("arxiv", "export.arxiv.org", 36, interval=3.1) if online else None
        error = enrich(state, archives, http)
    finally:
        budget.close()
    rows = list(unified(site, state))
    actions = Counter(action for r in rows if (action := r.get("action")))
    observed = snapshot["observations"]
    by_source = {name: len({arxiv_identity(r["id"])[0] for r in observed if r["source"] == name})
                 for name in ("hf", "hot", "radar")}
    summary = dict(snapshot_counts=by_source, unique=len(rows), external=len(state["papers"]), new_discoveries=len(state["papers"])-len(previous),
                   external_only=sum(not r["library"] for r in rows), actions=dict(actions),
                   requests=budget.stats(), metadata_error=error, sources=snapshot.get("diagnostics", {}))
    write_json(path, state)
    write_json(output / "summary.json", summary)
    if online:
        write_json(output / "snapshot.json", snapshot)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True, type=Path, help="Prepared Ohana directory")
    parser.add_argument("--archives", type=Path, default=Path("data/arxiv"))
    parser.add_argument("--output", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--snapshot", type=Path)
    mode.add_argument("--live", action="store_true")
    args = parser.parse_args()
    for root in (args.site, args.archives, Path("library")):
        if args.output.resolve().is_relative_to(root.resolve()):
            parser.error("Use a separate discovery output directory")
    snapshot = None
    if args.snapshot:
        if args.snapshot.resolve() in [(args.output / f).resolve() for f in ("discovery.json", "summary.json")]:
            parser.error("Snapshot must not be an output file")
        snapshot = json.loads(args.snapshot.read_bytes())
        if not isinstance(snapshot, dict):
            parser.error("Invalid snapshot")
    print(json.dumps(run(args.site, args.archives, args.output, snapshot,
                         alpha_key=os.getenv("ALPHAXIV_API_KEY")), ensure_ascii=False))


if __name__ == "__main__":
    main()
