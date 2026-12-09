"""Read Radar's independent curated JSON and recent picks Atom exports."""
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

from arxiv_collector import ATOM
from .http_utils import SourceError, utc_now
from .resources import arxiv_identity, count, links_from_fields, text

BASE = "https://hu-zlatan.github.io/embodied-ai-radar/"
CURATED = BASE + "curated.json"
PICKS = BASE + "picks.xml"
ATTRIBUTION = "Embodied AI Radar (https://github.com/hu-zlatan/embodied-ai-radar), CC BY 4.0"
FIELDS = {"code": "github_repository", "project": "project"}


def parse_curated(data, at):
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise SourceError("invalid_payload")
    result = {}
    for row in data["items"]:
        if not isinstance(row, dict):
            continue
        identity = arxiv_identity(row.get("arxiv"))
        if identity:
            pid, version = identity
            links = links_from_fields(row, FIELDS, "radar_curated", at)
            topics = row.get("topics")
            result.setdefault(pid, {
                "id": pid, "version": version, "title": text(row.get("title")), "rating": count(row.get("rating")),
                "added_date": text(row.get("added")), "topics": [x for x in topics if isinstance(x, str)]
                if isinstance(topics, list) else None, "source_url": text(row.get("page")) or CURATED,
                "links": links, "collected_at": at,
            })
    return result, len(data["items"])


def parse_picks(body, at):
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise SourceError("invalid_payload") from None
    if root.tag != ATOM + "feed":
        raise SourceError("invalid_payload")
    selected = {}
    entries = root.findall(ATOM + "entry")
    coverage_dates = []
    for entry in entries:
        url = entry.findtext(ATOM + "id", "")
        day = (entry.findtext(ATOM + "updated") or "")[:10] or None
        if day:
            coverage_dates.append(day)
        if url.startswith(BASE + "e/arxiv-"):
            identity = arxiv_identity(urlsplit(url).path.split("/arxiv-", 1)[-1].removesuffix(".html"))
        else:
            identity = arxiv_identity(url)
        if not identity:
            continue
        pid, version = identity
        selected.setdefault(pid, {"id": pid, "version": version, "title": entry.findtext(ATOM + "title"),
                                  "added_date": day, "source_url": url, "collected_at": at})
    coverage = {"first_added_date": min(coverage_dates, default=None), "last_added_date": max(coverage_dates, default=None)}
    return selected, len(entries), coverage


def collect(papers, http):
    curated, picks = {}, {}
    curated_status = picks_status = "success"
    curated_total = picks_total = None
    coverage = {}
    curated_at = picks_at = None
    try:
        data = http.json(CURATED, max_bytes=4_000_000)
        curated_at = utc_now()
        curated, curated_total = parse_curated(data, curated_at)
    except SourceError as error:
        curated_status = error.status
    try:
        body, _ = http.request(PICKS)
        picks_at = utc_now()
        picks, picks_total, coverage = parse_picks(body, picks_at)
    except SourceError as error:
        picks_status = error.status
    both = curated_status == picks_status == "success"
    any_success = "success" in {curated_status, picks_status}
    results = {}
    for paper in papers:
        pid = paper["id"]
        known = curated.get(pid, {})
        recent = picks.get(pid, {})
        links = list(known.get("links", []))
        # The Atom feed itself supplies no code links. Preserve the curated source on those links.
        status = "found" if known or recent else "not_found" if both else "error"
        results[pid] = {
            "status": status, "in_curated": pid in curated if curated_status == "success" else None,
            "in_recent_picks": pid in picks if picks_status == "success" else None,
            "rating": known.get("rating"), "added_date": recent.get("added_date") or known.get("added_date"),
            "topics": known.get("topics"), "project_urls": [link["url"] for link in links if link["type"] == "project"],
            "code_urls": [link["url"] for link in links if link["type"] == "github_repository"],
            "source_url": recent.get("source_url") or known.get("source_url"),
            "collected_at": recent.get("collected_at") or known.get("collected_at") or picks_at or curated_at,
            "links": links,
        }
    ids = {p["id"] for p in papers}
    outside = [{**item, "source": "radar_picks", "attribution": ATTRIBUTION}
               for pid, item in picks.items() if pid not in ids]
    return results, {"status": "success" if both else "partial" if any_success else "error",
                     "curated_status": curated_status, "picks_status": picks_status, "curated_total": curated_total,
                     "picks_total": picks_total, "curated_valid_ids": len(curated), "picks_valid_ids": len(picks),
                     "curated_matches": len(ids & curated.keys()), "picks_matches": len(ids & picks.keys()),
                     "picks_coverage": coverage, "attribution": ATTRIBUTION,
                     "curated_url": CURATED, "picks_url": PICKS}, outside
