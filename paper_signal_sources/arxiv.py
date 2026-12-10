"""Read author metadata and historical versions from arXiv Atom."""
import re
import xml.etree.ElementTree as ET

from arxiv_collector import API, parse_atom
from .http_utils import SourceError, utc_now
from .resources import text_links

ACCEPTED = re.compile(
    r"\baccepted\s+(?:(?:to appear\s+)?(?:at|to|in|by)\s+|for(?:\s+(?:publication|presentation))?\s+(?:at|in)\s+)"
    r"(?:(?:the\s+)?(?:main\s+)?(?:conference\s+of\s+)?)"
    r"(?P<venue>ICLR|ICML|NeurIPS|CVPR|ICCV|ECCV|CoRL|ICRA|IROS|RSS|ACL|EMNLP|AAAI|IJCAI)\b"
    r"(?:[ '\-]*?(?P<year>20\d{2}))?", re.I,
)
NON_ACCEPTANCE = re.compile(r"\b(?:submitted|under review|workshop|not accepted|acceptance pending)\b", re.I)
MODE = re.compile(r"\b(oral|spotlight)\b", re.I)


def venue_claim(comment):
    if not comment:
        return None
    for sentence in re.split(r"[;\n]|\.(?=\s|$)", comment):
        match = ACCEPTED.search(sentence)
        if not match or NON_ACCEPTANCE.search(sentence):
            continue
        mode = MODE.search(sentence)
        year = match["year"]
        return {"status": "author_reported", "statement": comment, "venue": match["venue"],
                "year": int(year) if year else None, "presentation": mode[1].lower() if mode else None,
                "source": "arxiv_comment"}
    return None


def collect(papers, http, *, latest_version=False):
    fetched = {}
    def archived_comment(paper):
        return not latest_version and "comment" in paper and paper.get("comment_metadata_status") != "not_checked"

    missing = [p for p in papers if not archived_comment(p)]
    errors = {}
    batches = 0
    for start in range(0, len(missing), 50):
        chunk = missing[start:start + 50]
        ids = [p["id"] for p in chunk]
        # Request the archived version when it is known. A mismatched response remains labeled.
        lookup = [f"{p['id']}v{p['version']}" if p.get("version") and not latest_version else p["id"] for p in chunk]
        try:
            body, _ = http.request(API, params={"id_list": ",".join(lookup), "max_results": len(ids)})
            entries = parse_atom(body)
            batches += 1
        except (ValueError, ET.ParseError, SourceError) as error:
            errors.update(dict.fromkeys(ids, getattr(error, "status", "invalid_payload")))
            continue
        latest = {}
        for pid, version in sorted(entries, key=lambda key: key[1] or 0):
            if pid in ids:
                latest[pid] = entries[pid, version]
        at = utc_now()
        for p in chunk:
            pid = p["id"]
            meta = latest.get(pid) if latest_version else entries.get((pid, p.get("version"))) or latest.get(pid)
            if meta:
                fetched[pid] = {**meta, "observed_at": at}
            else:
                errors[pid] = "not_found"

    results = {}
    for p in papers:
        pid = p["id"]
        archived = archived_comment(p)
        meta = p if archived else fetched.get(pid, {})
        version = meta.get("version")
        at = (meta.get("comment_observed_at") or meta.get("collected_at")) if archived else meta.get("observed_at")
        comment = meta.get("comment")
        status = errors.get(pid) or ("found" if comment else "not_available")
        results[pid] = {
            "comment": comment, "comment_status": status, "journal_ref": meta.get("journal_ref"),
            "venue_claim": venue_claim(comment), "archive_version": p.get("version"),
            "observed_version": version, "version_mismatch": (
                version != p["version"] if version and p.get("version") else None
            ),
            "source": "archive" if archived else "arxiv_api", "collected_at": at,
            "links": text_links(comment, "arxiv_comment", at, observed_version=version),
        }
    success = len(papers) - len(errors)
    info = {"status": "partial" if errors and success else "error" if errors else "success",
            "queried_batches": batches, "available": success, "api_supplemented": len(fetched),
        "archived_comments": sum(archived_comment(p) and bool(p.get("comment")) for p in papers),
            "source_url": API}
    return results, info, []
