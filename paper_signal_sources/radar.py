"""Read Radar's independent curated JSON and recent picks Atom exports."""
from collections import defaultdict
import json
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

from arxiv_collector import ATOM
from .http_utils import SourceError, utc_now
from .resources import arxiv_identity, count, links_from_fields, text

HOST = "embodied-ai-radar.com"
LEGACY_HOST = "hu-zlatan.github.io"
BASE = f"https://{HOST}/"
LEGACY_BASE = f"https://{LEGACY_HOST}/embodied-ai-radar/"
CURATED = BASE + "curated.json"
PICKS = BASE + "picks.xml"
ATTRIBUTION = "Embodied AI Radar (https://github.com/hu-zlatan/embodied-ai-radar), CC BY 4.0"
FIELDS = {"code": "github_repository", "project": "project"}


def entry_slug(url):
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme != "https" or parsed.netloc.lower() not in {HOST, LEGACY_HOST}:
        return None
    prefix = "/embodied-ai-radar/e/" if parsed.netloc.lower() == LEGACY_HOST else "/e/"
    if not parsed.path.startswith(prefix) or not parsed.path.endswith(".html"):
        return None
    return parsed.path[len(prefix):-5] or None


def parse_curated(data, at):
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise SourceError("invalid_payload")
    result = {}
    slug_identities = defaultdict(set)
    for row in data["items"]:
        if not isinstance(row, dict):
            continue
        identity = arxiv_identity(row.get("arxiv"))
        if identity:
            pid, version = identity
            for slug in (text(row.get("id")), entry_slug(text(row.get("page")) or "")):
                if slug:
                    slug_identities[slug].add(identity)
            links = links_from_fields(row, FIELDS, "radar_curated", at)
            topics = row.get("topics")
            result.setdefault(pid, {
                "id": pid, "version": version, "title": text(row.get("title")), "rating": count(row.get("rating")),
                "added_date": text(row.get("added")), "topics": [x for x in topics if isinstance(x, str)]
                if isinstance(topics, list) else None, "source_url": text(row.get("page")) or CURATED,
                "links": links, "collected_at": at,
            })
    return result, len(data["items"]), {slug: next(iter(ids)) for slug, ids in slug_identities.items() if len(ids) == 1}


def parse_picks(body, at, slug_index=None):
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise SourceError("invalid_payload") from None
    if root.tag != ATOM + "feed":
        raise SourceError("invalid_payload")
    selected = {}
    entries = root.findall(ATOM + "entry")
    coverage_dates = []
    unmapped = 0
    slug_index = slug_index or {}
    for entry in entries:
        url = entry.findtext(ATOM + "id", "")
        day = (entry.findtext(ATOM + "updated") or "")[:10] or None
        if day:
            coverage_dates.append(day)
        slug = entry_slug(url)
        identity = arxiv_identity(url)
        if slug:
            if slug.startswith("arxiv-"):
                identity = arxiv_identity(slug.removeprefix("arxiv-"))
            identity = identity or slug_index.get(slug)
        if not identity:
            unmapped += 1
            continue
        pid, version = identity
        selected.setdefault(pid, {"id": pid, "version": version, "title": entry.findtext(ATOM + "title"),
                                  "added_date": day, "source_url": url, "collected_at": at})
    coverage = {"first_added_date": min(coverage_dates, default=None), "last_added_date": max(coverage_dates, default=None)}
    return selected, len(entries), coverage, unmapped


def fetch_export(http, filename, max_bytes):
    kwargs = {"query_path": filename, "max_bytes": max_bytes, "include_url": True}
    try:
        return http.request(BASE + filename, **kwargs)
    except SourceError as error:
        if error.status != "not_found":
            raise
        return http.request(LEGACY_BASE + filename, **kwargs)


def collect(papers, http, *, separate_observations=False):
    curated, picks = {}, {}
    curated_status = picks_status = "success"
    curated_total = picks_total = None
    coverage, slug_index = {}, {}
    curated_at = picks_at = None
    curated_url, picks_url = CURATED, PICKS
    picks_unmapped = None
    try:
        body, _, curated_url = fetch_export(http, "curated.json", 4_000_000)
        curated_at = utc_now()
        curated, curated_total, slug_index = parse_curated(json.loads(body), curated_at)
    except (SourceError, ValueError, RecursionError) as error:
        curated_status = getattr(error, "status", "invalid_payload")
    try:
        body, _, picks_url = fetch_export(http, "picks.xml", 2_000_000)
        picks_at = utc_now()
        picks, picks_total, coverage, picks_unmapped = parse_picks(body, picks_at, slug_index)
        if picks_unmapped:
            picks_status = "partial_unmapped_entries" if picks else "unparsed_entries"
    except SourceError as error:
        picks_status = error.status
    both = curated_status == picks_status == "success"
    any_success = curated_status == "success" or picks_status in {"success", "partial_unmapped_entries"}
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
            "in_recent_picks": True if recent else False if picks_status == "success" else None,
            "rating": known.get("rating"), "added_date": recent.get("added_date") or known.get("added_date"),
            "topics": known.get("topics"), "project_urls": [link["url"] for link in links if link["type"] == "project"],
            "code_urls": [link["url"] for link in links if link["type"] == "github_repository"],
            "source_url": recent.get("source_url") or known.get("source_url"),
            "collected_at": recent.get("collected_at") or known.get("collected_at") or picks_at or curated_at,
            "links": links,
        }
        if separate_observations:
            results[pid].update(curated_observed_at=curated_at, picks_observed_at=picks_at,
                                curated_added_date=known.get("added_date"), picks_added_date=recent.get("added_date"))
    ids = {p["id"] for p in papers}
    outside = [{**item, "source": "radar_picks", "attribution": ATTRIBUTION}
               for pid, item in picks.items() if pid not in ids]
    return results, {"status": "success" if both else "partial" if any_success else "error",
                     "curated_status": curated_status, "picks_status": picks_status, "curated_total": curated_total,
                     "picks_total": picks_total, "curated_valid_ids": len(curated), "picks_valid_ids": len(picks),
                     "curated_matches": len(ids & curated.keys()), "picks_matches": len(ids & picks.keys()),
                     "picks_coverage": coverage, "attribution": ATTRIBUTION,
                     "picks_unmapped_entries": picks_unmapped,
                     "picks_diagnostic": "No Atom entries could be linked to an arXiv ID"
                     if picks_status == "unparsed_entries" else None,
                     "curated_url": curated_url, "picks_url": picks_url}, outside
