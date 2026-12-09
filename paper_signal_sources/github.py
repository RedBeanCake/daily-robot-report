"""Exact named repository lookup and conservative README evidence."""
import base64
import binascii
import re

from .http_utils import SourceError, utc_now
from .resources import LINK, clean_url, count, github_key, text

API = "https://api.github.com/repos/"
FIELDS = ("id", "full_name", "html_url", "description", "stargazers_count", "forks_count",
          "created_at", "updated_at", "pushed_at", "archived", "fork", "language", "license")
IMPLEMENTATION = re.compile(r"\b(?:official\s+)?(?:code|implementation|repository)\s+(?:for|of|accompanying)\b", re.I)
THIRD_PARTY = re.compile(r"\b(?:unofficial|third.party|reproduction|reimplementation)\b", re.I)
AGGREGATE = re.compile(r"\b(?:awesome list|curated list|project page template|website template|starter template)\b", re.I)
DEPENDENCY = re.compile(r"\b(?:dependencies|dependency|library|framework|toolkit)\b", re.I)


def relation(paper, readme, metadata):
    if readme is None:
        return "unverified", "unknown", []
    pid = paper["id"]
    id_pattern = re.compile(r"(?<![\w./])(?:arxiv:\s*)?" + re.escape(pid) + r"(?:v\d+)?(?![\w.])", re.I)
    url_pattern = re.compile(r"arxiv\.org/(?:abs|pdf)/" + re.escape(pid) + r"(?:v\d+)?(?![\w.])", re.I)
    title = " ".join(paper["title"].casefold().split())
    overview = "\n".join(readme.splitlines()[:30])
    description = metadata.get("description") or ""
    evidence = []
    implementation_excerpt = None
    for line in readme.splitlines():
        hit_id = bool(id_pattern.search(line) or url_pattern.search(line))
        hit_title = bool(len(title) >= 12 and title in " ".join(line.casefold().split()))
        if hit_id or hit_title:
            if len(evidence) < 4:
                evidence.append({"type": "readme_arxiv_id" if hit_id else "readme_title",
                                 "match": pid if hit_id else paper["title"][:180]})
            # A citation or an unrelated release statement elsewhere does not verify the relationship.
            if IMPLEMENTATION.search(line):
                excerpt = LINK.sub(lambda match: clean_url(match[0]) or "[link omitted]", line)
                implementation_excerpt = excerpt.strip()[:180]
    if implementation_excerpt:
        evidence.append({"type": "readme_implementation_claim", "excerpt": implementation_excerpt})
        role = "third_party" if THIRD_PARTY.search(overview) else "paper_implementation_candidate"
        return "verified", role, evidence
    if AGGREGATE.search(overview + "\n" + description):
        return "rejected", "paper_related" if evidence else "unknown", evidence + [{"type": "template_or_collection"}]
    if DEPENDENCY.search(description + "\n" + overview) and not evidence:
        return "rejected", "dependency", [{"type": "framework_or_dependency"}]
    return "unverified", "paper_related" if evidence else "unknown", evidence


def lookup(key, http):
    at = utc_now()
    result = dict.fromkeys(FIELDS)
    result.update(status="error", stars=None, requested_keys=[key], collected_at=at, readme_status="not_checked")
    anonymous = False
    try:
        try:
            data = http.json(API + key, query_path="repository")
        except SourceError as error:
            auth_errors = {"permission_error", "authentication_error"}
            can_fallback = (error.status in auth_errors | {"not_found"}
                            or (error.status == "provider_stopped" and error.reason in auth_errors))
            if not http.token or not can_fallback:
                raise
            result["token_status"] = error.status
            anonymous = True
            data = http.json(API + key, authenticated=False, query_path="repository")
        if not isinstance(data, dict):
            raise SourceError("invalid_payload")
        canonical = github_key(f"https://github.com/{data.get('full_name', '')}")
        if not canonical or count(data.get("id")) is None:
            raise SourceError("invalid_payload")
    except SourceError as error:
        result.update(status="not_found_or_inaccessible" if error.status in {"not_found", "permission_error"}
                      else "not_checked" if error.status in {"budget_exhausted", "provider_stopped"} else "error",
                      error=error.status)
        if error.reason:
            result["stop_reason"] = error.reason
        return key, result, anonymous
    result.update({field: text(data.get(field)) for field in FIELDS})
    for field in ("id", "stargazers_count", "forks_count"):
        result[field] = count(data.get(field))
    license_data = data.get("license")
    result["license"] = {name: text(license_data.get(name)) for name in ("name", "spdx_id", "url")} if isinstance(
        license_data, dict
    ) else None
    for field in ("archived", "fork"):
        value = data.get(field)
        result[field] = value if type(value) is bool else None
    result.update(status="accessible", stars=count(data.get("stargazers_count")), collected_at=utc_now())
    return canonical, result, anonymous


def fetch_readme(key, http, anonymous):
    try:
        data = http.json(API + key + "/readme", authenticated=not anonymous, max_bytes=600_000, query_path="readme")
        if not isinstance(data, dict) or data.get("encoding") != "base64" or not isinstance(data.get("content"), str):
            raise SourceError("invalid_payload")
        encoded = "".join(data["content"].split())
        return base64.b64decode(encoded, validate=True).decode("utf-8"), "found"
    except (binascii.Error, UnicodeError):
        return None, "invalid_payload"
    except SourceError as error:
        return None, error.status


def collect(papers, links, http):
    aliases, stable_ids, repositories, readmes = {}, {}, {}, {}
    records = {}
    for paper in papers:
        pid = paper["id"]
        candidates = {}
        for link in links[pid]:
            if link["type"] != "github_repository":
                continue
            key = github_key(link["normalized_url"])
            if key not in aliases:
                canonical, metadata, anonymous = lookup(key, http)
                rid = metadata["id"]
                if rid is not None:
                    canonical = stable_ids.setdefault(rid, canonical)
                aliases[key] = canonical
                aliases.setdefault(canonical, canonical)
                if canonical not in repositories:
                    repositories[canonical] = metadata
                    if metadata["status"] == "accessible":
                        readmes[canonical], metadata["readme_status"] = fetch_readme(canonical, http, anonymous)
                elif key not in repositories[canonical]["requested_keys"]:
                    repositories[canonical]["requested_keys"].append(key)
            canonical = aliases[key]
            metadata = repositories[canonical]
            state, role, evidence = relation(paper, readmes.get(canonical), metadata)
            candidate = candidates.setdefault(canonical, {
                "repository_key": canonical, "status": metadata["status"],
                "association_status": state, "role": role, "sources": [], "evidence": list(evidence),
            })
            for source in link["sources"]:
                if source not in candidate["sources"]:
                    candidate["sources"].append(source)
            for item in link["evidence"]:
                if item not in candidate["evidence"]:
                    candidate["evidence"].append(item)
            link["verification_status"] = state
        records[pid] = {"repository_candidates": list(candidates.values())}
    accessible = sum(row["status"] == "accessible" for row in repositories.values())
    partial = any(row["status"] != "accessible" or row["readme_status"] not in {"found", "not_found"}
                  for row in repositories.values())
    status = "not_checked" if not repositories else "partial" if accessible and partial else (
        "success" if all(r["status"] in {"accessible", "not_found_or_inaccessible"}
                         and r.get("error") != "permission_error" for r in repositories.values()) else "error"
    )
    return records, {"status": status, "queried_aliases": len(aliases),
                     "actual_repository_lookups": sum(len(r["requested_keys"]) for r in repositories.values()
                                                       if r["status"] != "not_checked"), "accessible": accessible,
                     "source_url": API}, repositories
