"""Collect arXiv announcements. Run directly for a collection-only dry run.

The relevance rules are adapted from Embodied AI Radar (see LICENSE.embodied-ai-radar).
"""
import argparse
from collections import defaultdict
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import time
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
import requests

CATEGORIES = ("cs.RO", "cs.CV", "cs.LG", "cs.AI", "cs.CL")
ARCHIVE = Path(__file__).resolve().parent / "data" / "arxiv"
API = "https://export.arxiv.org/api/query"
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"
ID = re.compile(r"(\d{4}\.\d{4,5}|[a-z][a-z0-9.-]*/\d{7})(?:v([1-9]\d*))?", re.I)
TITLE_KW = re.compile(r"\b(robot\w*|embodied|humanoid\w*|manipulat\w*|locomotion|vision-language-action|vla|vlas|"
                      r"sim-to-real|sim2real|tactile|visuotactile|quadruped\w*|dexterous|grasp\w*)\b", re.I)
ROBOT_CTX = re.compile(r"\b(robot\w*|embodied|humanoid\w*|vision-language-action|vla|quadruped\w*|legged|"
                       r"gripper|end-effector|sim-to-real|sim2real|teleoperat\w*)\b", re.I)
NEW = {"new", "cross", "recent"}


def normalize_id(raw):
    raw = re.sub(r"^.*?/abs/|^(?:oai:arxiv\.org:|arxiv:)", "", raw.strip(), flags=re.I)
    match = ID.fullmatch(raw)
    if not match:
        raise ValueError(f"Invalid arXiv ID: {raw}")
    return match[1].lower(), int(match[2]) if match[2] else None


def relevant(paper):
    return "cs.RO" in paper["categories"] or bool(
        TITLE_KW.search(paper["title"])
        and ROBOT_CTX.search(paper["title"] + " " + paper["abstract"])
    )


class ArxivClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "daily-robot-report/arxiv-collector-v2 (+https://github.com/RedBeanCake/daily-robot-report)"
        self.restricted = False
        self.next_request = 0

    def get(self, url, params=None):
        for attempt in range(3):
            time.sleep(max(0, self.next_request - time.monotonic()))
            self.next_request = time.monotonic() + 3
            delay = 2 ** (attempt + 1)
            try:
                response = self.session.get(url, params=params, timeout=(5, 20))
                response.raise_for_status()
                return response.content
            except (requests.Timeout, requests.ConnectionError, requests.HTTPError) as error:
                response = error.response
                if response is not None:
                    status = response.status_code
                    if status in (401, 403, 429):
                        self.restricted = True
                    if status not in (408, 429) and status < 500:
                        raise
                    retry_after = response.headers.get("Retry-After", "")
                    if retry_after.isdigit():
                        delay = max(delay, int(retry_after))
                    elif retry_after:
                        try:
                            delay = max(delay, parsedate_to_datetime(retry_after).timestamp() - time.time())
                        except (TypeError, ValueError, OverflowError):
                            pass
                if attempt == 2 or delay > 60:
                    raise
                print(f"arXiv request {attempt + 1}/3 failed for {url}: {error}; retrying", flush=True)
                self.next_request = max(self.next_request, time.monotonic() + delay)


def parse_rss(xml, category):
    channel = ET.fromstring(xml).find("channel")
    if channel is None:
        raise ValueError("RSS channel missing")
    days = set()
    if stamp := channel.findtext("pubDate"):
        days.add(parsedate_to_datetime(stamp).date().isoformat())
    papers = []
    for item in channel.findall("item"):
        raw = item.findtext("guid") or item.findtext("link") or ""
        paper_id, version = normalize_id(raw)
        stamp = item.findtext("pubDate")
        day = parsedate_to_datetime(stamp).date().isoformat() if stamp else None
        description = item.findtext("description") or ""
        header, _, abstract = description.partition("Abstract:")
        if not version:
            match = re.search(r"arXiv:(\S+)", header)
            if match:
                _, version = normalize_id(match[1])
        kind = item.findtext(ARXIV + "announce_type")
        if not kind:
            match = re.search(r"Announce Type:\s*([\w-]+)", header)
            kind = match[1] if match else None
        if not day or not version or kind not in NEW | {"replace", "replace-cross"}:
            raise ValueError(f"RSS item missing announcement date, version or type: {paper_id}")
        days.add(day)
        papers.append({
            "id": paper_id, "version": version, "title": " ".join(item.findtext("title", "").split()),
            "abstract": abstract.strip(), "categories": sorted({category} | {
                node.text.strip() for node in item.findall("category") if node.text
            }),
            "announcement_date": day, "rss_announcement_date": day, "announcement_type": kind,
            "submitted_at": None, "updated_at": None, "sources": [f"rss:{category}"],
        })
    return days, papers


def parse_recent(html, category):
    soup = BeautifulSoup(html, "html.parser")
    totals = {}
    papers = []
    for block in soup.select("dl#articles"):
        heading = block.find("h3")
        if heading is None:
            raise ValueError("recent list heading missing")
        heading = heading.get_text(strip=True)
        day = datetime.strptime(heading.split(" (", 1)[0], "%a, %d %b %Y").date().isoformat()
        count = re.search(r"of (\d+) entries", heading)
        if not count:
            raise ValueError(f"recent list count missing: {heading}")
        totals[day] = int(count[1])
        for entry in block.find_all("dt"):
            paper_id, version = normalize_id(entry.find("a", title="Abstract")["href"])
            metadata = entry.find_next_sibling("dd")
            title = metadata.select_one(".list-title")
            title.select_one(".descriptor").decompose()
            subjects = metadata.select_one(".list-subjects").get_text()
            papers.append({
                "id": paper_id, "version": version, "title": " ".join(title.get_text().split()),
                "abstract": "", "categories": sorted({category} | set(re.findall(r"\(([\w-]+\.[\w-]+)\)", subjects))),
                "announcement_date": day, "rss_announcement_date": None, "announcement_type": "recent",
                "submitted_at": None, "updated_at": None, "sources": [f"recent:{category}"],
            })
    if not totals:
        raise ValueError("recent list has no date blocks")
    return totals, papers


def parse_atom(xml):
    root = ET.fromstring(xml)
    if root.tag != ATOM + "feed":
        raise ValueError("API response is not an Atom feed")
    papers = {}
    for entry in root.findall(ATOM + "entry"):
        paper_id, version = normalize_id(entry.findtext(ATOM + "id", ""))
        papers[paper_id, version] = {
            "version": version, "abstract": entry.findtext(ATOM + "summary", "").strip(),
            "submitted_at": entry.findtext(ATOM + "published"),
            "updated_at": entry.findtext(ATOM + "updated"),
            "comment": entry.findtext(ARXIV + "comment", "").strip() or None,
            "journal_ref": entry.findtext(ARXIV + "journal_ref", "").strip() or None,
            "comment_metadata_status": "checked",
        }
    return papers


def merge(paper, other):
    paper["categories"] = sorted(set(paper["categories"]) | set(other["categories"]))
    paper["sources"] = sorted(set(paper["sources"]) | set(other["sources"]))
    for field in ("abstract", "rss_announcement_date", "submitted_at", "updated_at"):
        if not paper[field]:
            paper[field] = other[field]
    for field in ("comment", "journal_ref", "comment_observed_at"):
        if field in other and (field not in paper or not paper[field]):
            paper[field] = other[field]
    if other.get("comment_metadata_status") == "checked":
        paper["comment_metadata_status"] = "checked"
    if (paper["announcement_type"] == "recent"
            or other["announcement_type"] in {"new", "cross"} and paper["announcement_type"] not in NEW):
        paper["announcement_type"] = other["announcement_type"]
    return paper


def collect(client, archive, days=3, through=None):
    """Return dated rows and diagnostics. Use official lists to anchor API lookups."""
    started = time.monotonic()
    collected_at = datetime.now(timezone.utc).isoformat()
    warnings = []
    rss = []
    dates = set()
    recent = []
    official = defaultdict(dict)
    complete = defaultdict(set)

    for category in CATEGORIES:
        try:
            feed_days, rows = parse_rss(client.get(f"https://rss.arxiv.org/rss/{category}"), category)
            dates.update(feed_days)
            rss.extend(rows)
        except (ValueError, ET.ParseError, requests.RequestException) as error:
            warnings.append(f"RSS {category}: {error}")

    for category in CATEGORIES:
        rows = []
        counts = {}
        url = f"https://arxiv.org/list/{category}/recent"
        try:
            for skip in range(0, 10000, 2000):
                totals, page = parse_recent(client.get(url, {"show": 2000, **({"skip": skip} if skip else {})}), category)
                counts.update(totals)
                rows.extend(page)
                eligible = sorted(d for d in counts if through is None or d <= through)[-days:]
                if len(eligible) == days and all(
                    sum(r["announcement_date"] == d for r in rows) == counts[d] for d in eligible
                ):
                    break
                if len(page) < 2000:
                    break
        except (ValueError, AttributeError, TypeError, KeyError, requests.RequestException) as error:
            warnings.append(f"recent {category}: {error}")
        dates.update(counts)
        for day, total in counts.items():
            ids = {paper["id"] for paper in rows if paper["announcement_date"] == day}
            official[day][category] = {"total": total, "ids": sorted(ids)}
            if len(ids) == total:
                complete[category].add(day)
        recent.extend(rows)

    selected = sorted(d for d in dates if through is None or d <= through)[-days:]
    if not selected:
        raise RuntimeError("arXiv: no announcement dates available. " + "; ".join(warnings))
    if len(selected) < days:
        warnings.append(f"Only {len(selected)} of {days} announcement dates available")
    for category in CATEGORIES:
        missing = set(selected) - complete[category]
        if missing:
            warnings.append(f"Official recent coverage incomplete for {category}: {', '.join(sorted(missing))}")

    rows_by_day = {day: {} for day in selected}
    for day in selected:
        for paper in read_json(archive / f"{day}.json", {"papers": []})["papers"]:
            rows_by_day[day][paper["id"], paper["version"]] = paper

    candidates = {}
    announced = {}
    duplicate_entries = 0
    for paper in rss:
        day = paper["announcement_date"]
        if day not in rows_by_day:
            continue
        key = day, paper["id"], paper["version"]
        if key in candidates:
            duplicate_entries += 1
            merge(candidates[key], paper)
        else:
            candidates[key] = paper
        if paper["announcement_type"] in NEW:
            announced[day, paper["id"]] = max(paper["version"], announced.get((day, paper["id"]), 0))
    known_versions = {
        (day, pid): paper.get("announcement_version")
        for day, rows in rows_by_day.items() for (pid, _), paper in rows.items()
        if paper["announcement_type"] in NEW and paper.get("announcement_version")
    }
    for paper in recent:
        day, paper_id = paper["announcement_date"], paper["id"]
        if day not in rows_by_day:
            continue
        # recent lists show new and cross-list announcements and often omit the version.
        version = paper["version"] or announced.get((day, paper_id)) or known_versions.get((day, paper_id))
        key = day, paper_id, version
        if key in candidates:
            duplicate_entries += 1
            merge(candidates[key], paper)
        else:
            paper["version"] = version
            candidates[key] = paper

    # Apply the title rule before requesting abstracts for off-topic categories.
    candidates = {key: paper for key, paper in candidates.items()
                  if "cs.RO" in paper["categories"] or TITLE_KW.search(paper["title"])}
    pending = defaultdict(list)
    cached_versions = {
        (day, pid): version
        for day, rows in rows_by_day.items() for (pid, version), paper in rows.items()
        if paper["announcement_type"] in NEW
    }
    for (day, paper_id, version), paper in candidates.items():
        lookup_version = version or cached_versions.get((day, paper_id))
        if saved := rows_by_day[day].get((paper_id, lookup_version)):
            paper["version"] = lookup_version
            merge(paper, saved)
            paper["collected_at"] = saved["collected_at"]
        if not paper["abstract"] or not paper["submitted_at"] or not paper["updated_at"]:
            pending[paper_id, lookup_version].append(paper)

    requests_by_id = sorted(pending, key=lambda key: (key[0], key[1] or 0))
    for start in range(0, len(requests_by_id), 50):
        batch = requests_by_id[start:start + 50]
        id_list = ",".join(f"{pid}v{v}" if v else pid for pid, v in batch)
        try:
            records = parse_atom(client.get(API, {"id_list": id_list, "max_results": len(batch)}))
        except (ValueError, ET.ParseError, requests.RequestException) as error:
            warnings.append(f"API batch {start // 50 + 1} ({len(batch)} IDs): {error}")
            continue
        latest = {pid: record for (pid, _), record in sorted(records.items(), key=lambda item: item[0][1] or 0)}
        observed_at = datetime.now(timezone.utc).isoformat()
        for pid, version in batch:
            record = records.get((pid, version)) if version else latest.get(pid)
            if not record:
                warnings.append(f"API metadata unavailable for {pid}" + (f"v{version}" if version else ""))
                continue
            for paper in pending[pid, version]:
                for field, value in record.items():
                    if not paper.get(field):
                        paper[field] = value
                paper.setdefault("comment_observed_at", observed_at)
                paper["sources"] = sorted(set(paper["sources"]) | {"api"})

    for (day, _, announced_version), paper in candidates.items():
        if not paper["abstract"] or not paper["version"]:
            warnings.append(f"Missing version or full abstract: {day} {paper['id']}")
            continue
        if not relevant(paper):
            continue
        # Only claim an announcement version when the official source or RSS identified it.
        paper["announcement_version"] = announced_version
        paper.setdefault("collected_at", collected_at)
        paper.setdefault("comment", None)
        paper.setdefault("journal_ref", None)
        paper.setdefault("comment_metadata_status", "not_checked")
        key = paper["id"], paper["version"]
        if key in rows_by_day[day]:
            saved = rows_by_day[day][key]
            merge(saved, paper)
            saved["announcement_version"] = announced_version or saved.get("announcement_version")
        else:
            rows_by_day[day][key] = paper
    papers = [paper for day in selected for _, paper in sorted(rows_by_day[day].items())]
    return {
        "dates": selected, "papers": papers, "official_recent": {d: official[d] for d in selected},
        "warnings": warnings, "duplicate_source_entries": duplicate_entries,
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def save_collection(archive, result):
    """Update the per-announcement JSON files without removing previously saved papers."""
    for day in result["dates"]:
        rows = [paper for paper in result["papers"] if paper["announcement_date"] == day]
        path = archive / f"{day}.json"
        data = {"announcement_date": day, "papers": rows}
        if read_json(path, None) != data:
            write_json(path, data)


def ordered_candidates(papers, *, first_date=None, processed=(), include_metadata=False):
    """Prefer the most recent eligible announcement, then the highest paper version."""
    ranked = []
    for paper in papers:
        day = paper.get("announcement_date") or ""
        if paper["announcement_type"] not in NEW or (first_date and day < first_date):
            continue
        paper_id, embedded_version = normalize_id(paper["id"])
        version = paper.get("version") or embedded_version or 0
        ranked.append(((day, paper_id, version), paper))
    chosen = {}
    seen = set(processed)
    for (_, paper_id, version), paper in sorted(ranked, key=lambda item: item[0], reverse=True):
        if paper_id not in seen and paper_id not in chosen:
            if include_metadata:
                chosen[paper_id] = {**paper, "id": paper_id, "version": version or None}
            else:
                chosen[paper_id] = {
                    "id": paper_id, "title": paper["title"], "abstract": paper["abstract"],
                    "announcement_date": paper.get("announcement_date"),
                }
    return list(chosen.values())


def report_candidates(result, archive):
    # Suppress historical bootstrap rows. Subsequent runs can deliver previously missed days.
    state = read_json(archive / "delivery.json", {"first_date": result["dates"][-1], "ids": []})
    return ordered_candidates(result["papers"], first_date=state["first_date"], processed=state["ids"]), state


def date_info(result):
    day = result["dates"][-1]
    parsed = date.fromisoformat(day)
    total = result["official_recent"][day].get("cs.RO", {}).get("total")
    if total is None:
        total = len({p["id"] for p in result["papers"]
                     if p["announcement_date"] == day and "cs.RO" in p["categories"]
                     and p["announcement_type"] in NEW})
    return {"prefix": parsed.strftime("%a, ") + str(parsed.day) + parsed.strftime(" %b %Y"), "total": str(total)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=3)
    parser.add_argument("--through", type=date.fromisoformat)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--output", type=Path, required=True, help="Write dry-run JSON here")
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days must be positive")
    result = collect(ArxivClient(), args.archive, args.days, args.through.isoformat() if args.through else None)
    write_json(args.output, result)
    for warning in result["warnings"]:
        print(f"arXiv warning: {warning}")
    print(f"arXiv: {len(result['papers'])} records in {result['elapsed_seconds']}s; dates {', '.join(result['dates'])}")


if __name__ == "__main__":
    main()
