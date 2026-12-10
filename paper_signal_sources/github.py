"""Exact named repository lookup and conservative README evidence."""
import base64
import binascii
import re

from .http_utils import SourceError, utc_now
from .project_page import TEMPLATE_REPOS, normalized_title, safe_excerpt
from .resources import LINK, clean_url, count, github_key, text

API = "https://api.github.com/repos/"
FIELDS = ("id", "full_name", "html_url", "description", "stargazers_count", "forks_count",
          "created_at", "updated_at", "pushed_at", "archived", "fork", "language", "license")
IMPLEMENTATION = re.compile(r"\b(?:official\s+)?(?:code|implementation|repository)\s+(?:for|of|accompanying)\b", re.I)
THIRD_PARTY = re.compile(r"\b(?:unofficial|third.party|reproduction|reimplementation)\b", re.I)
AGGREGATE = re.compile(r"\b(?:awesome list|curated list|project page template|website template|starter template)\b", re.I)
DEPENDENCY = re.compile(r"\b(?:dependencies|dependency|library|framework|toolkit)\b", re.I)


def legacy_relation(paper, readme, metadata):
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


relation = legacy_relation


NARROW_IMPL = re.compile(
    r"\b(?:(?:official|unofficial)\s+(?:code|implementation)|"
    r"(?:provide[sd]?|contain[s]?|release[sd]?)\s+(?:the\s+)?(?:source code|implementation|code))\b",
    re.I,
)
DEPENDENCY_ONLY = re.compile(r"\b(?:dependency only|upstream dependency|used as (?:a |an )?dependency)\b", re.I)
DEPENDENCY_SELF = re.compile(
    r"\bthis (?:repository|repo) (?:is (?:only )?(?:an? |the )?(?:upstream )?dependency|"
    r"is used as (?:an? )?dependency)\b", re.I,
)
TEMPLATE_SELF = re.compile(r"\b(?:this (?:repository|repo) is (?:an? |the )?)"
                           r"(?:awesome list|curated list|(?:website|project page|starter) template)\b", re.I)
CITATION_SECTION = re.compile(r"^#+\s*(?:citation|bibtex|references|related work|acknowledg(?:e)?ments)\b", re.I)

CITATION_LINE = re.compile(r"^(?:citation|references?|bibtex|cite as|related work)\s*[:：]", re.I)
EXPLICIT_ARXIV = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf)/|arxiv:\s*)(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?(?!\w|\.\w)", re.I,
)


def boundary(line):
    line = line.lstrip()
    return line.startswith(("#", "```", "~~~", "@", ">")) or bool(CITATION_LINE.search(line))


def enhanced_relation(paper, readme, metadata, provenance):
    pid = paper["id"]
    title = normalized_title(paper["title"])
    pid_pattern = re.compile(r"(?<![\w.])" + re.escape(pid) + r"(?:v\d+)?(?:\.pdf)?(?!\w|\.\w)", re.I)
    repo = metadata.get("full_name") or ""
    nickname, sep, _ = paper["title"].partition(":")
    short_match = bool(sep and len(normalized_title(nickname)) >= 4
                       and normalized_title(repo.rsplit("/", 1)[-1]) == normalized_title(nickname))
    evidence = []
    author_sources = set()
    page_claim = False
    author_identity_claim = False
    third_party_source = False
    conflict = False
    for item in provenance:
        hint, source = item.get("link_role_hint"), item["source"]
        if source in {"arxiv_comment", "arxiv_abstract"} and hint in {"code", "official_code"}:
            author_sources.add(source)
            author_identity_claim |= hint == "official_code"
        if source == "project_page":
            match = item.get("paper_match")
            conflict |= match == "conflicting_arxiv_id"
            if hint in {"code", "official_code"} and match in {"citation_arxiv_id", "page_title_match"}:
                page_claim = True
                author_identity_claim |= hint == "official_code"
        third_party_source |= hint == "third_party"
    if author_sources:
        evidence.append({"type": "author_code_link", "sources": sorted(author_sources)})
    if page_claim:
        evidence.append({"type": "paper_matched_project_code_link"})
    if any(item.get("metadata_field") == "githubRepo" for item in provenance):
        evidence.append({"type": "hf_repository_metadata"})
    if any(item["source"].startswith("radar_") for item in provenance):
        evidence.append({"type": "radar_resource_metadata"})
    if short_match:
        evidence.append({"type": "repository_paper_acronym_match", "match": nickname[:100]})

    readme = readme or ""
    lines = readme.splitlines()
    # A project's heading and subtitle can together form the exact normalized title.
    header = normalized_title(" ".join(line for line in lines[:8] if not line.lstrip().startswith(("![", "|"))))
    title_header = len(title) >= 12 and title in header
    if title_header:
        evidence.append({"type": "readme_title_header", "match": paper["title"][:180]})
    if pid_pattern.search(readme):
        evidence.append({"type": "readme_arxiv_id", "match": pid})
    description = metadata.get("description") or ""
    if len(title) >= 12 and title in normalized_title(description):
        evidence.append({"type": "repository_description_title_match"})
    implementation = None
    citation = fenced = False
    for index, raw in enumerate(lines):
        line = raw.strip()
        if line.startswith(("```", "~~~")):
            fenced = not fenced
        if fenced or line.startswith(("```", "~~~")):
            continue
        if line.startswith("#"):
            citation = bool(CITATION_SECTION.search(line))
        if citation or boundary(line) or not (IMPLEMENTATION.search(line) or NARROW_IMPL.search(line)):
            continue
        explicit_ids = set(EXPLICIT_ARXIV.findall(line))
        if explicit_ids and pid not in explicit_ids:
            continue
        nearby = [line]
        for following in lines[index + 1:index + 3]:
            if boundary(following):
                break
            nearby.append(following.strip())
        for preceding in reversed(lines[max(0, index - 2):index]):
            if boundary(preceding):
                break
            nearby.insert(0, preceding.strip())
        excerpt = " ".join(nearby)
        if pid_pattern.search(excerpt) or (len(title) >= 12 and title in normalized_title(excerpt)):
            implementation = excerpt
            evidence.append({"type": "readme_local_implementation_claim", "excerpt": safe_excerpt(excerpt)})
            break
    apparent_third_party = bool(implementation and THIRD_PARTY.search(implementation)) or third_party_source
    explicit_official = bool(implementation and re.search(r"\bofficial\b", implementation, re.I))
    identity = "third_party_claimed" if apparent_third_party else (
        "author_claimed" if author_identity_claim or explicit_official else "unknown"
    )
    template = repo.casefold() in TEMPLATE_REPOS or bool(
        AGGREGATE.search(description) or TEMPLATE_SELF.search(" ".join(lines[:10]))
    )
    dependency = bool(DEPENDENCY_ONLY.search(description) or DEPENDENCY_SELF.search(" ".join(lines[:10])))
    strong = bool(implementation or page_claim or (author_sources and title_header))
    if conflict or (strong and (template or dependency or apparent_third_party and author_identity_claim)):
        evidence.append({"type": "conflicting_association_evidence"})
        return "unverified", "paper_related", "conflicting", "unknown", evidence
    if template or dependency:
        evidence.append({"type": "template_or_collection" if template else "explicit_dependency"})
        return "rejected", "dependency" if dependency else "unknown", "strong", "unknown", evidence
    if strong:
        return ("verified", "third_party" if apparent_third_party else "paper_implementation_candidate",
                "strong", identity, evidence)
    role = "third_party" if apparent_third_party else "paper_related" if evidence and not (
        len(evidence) == 1 and short_match
    ) else "unknown"
    level = "moderate" if author_sources or title_header else "weak" if evidence else "unknown"
    return "unverified", role, level, identity, evidence


def lookup(key, http, *, fallback_not_found=True):
    at = utc_now()
    result = dict.fromkeys(FIELDS)
    result.update(status="error", stars=None, requested_keys=[key], collected_at=at, readme_status="not_checked")
    anonymous = False
    try:
        try:
            data = http.json(API + key, query_path="repository")
        except SourceError as error:
            auth_errors = {"permission_error", "authentication_error"}
            can_fallback = (error.status in auth_errors or (fallback_not_found and error.status == "not_found")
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
            candidate = candidates.setdefault(canonical, {
                "repository_key": canonical, "status": metadata["status"],
                "sources": [], "evidence": [],
            })
            for source in link["sources"]:
                if source not in candidate["sources"]:
                    candidate["sources"].append(source)
            for item in link["evidence"]:
                if item not in candidate["evidence"]:
                    candidate["evidence"].append(item)
        for key, candidate in candidates.items():
            metadata = repositories[key]
            readme = readmes.get(key)
            old_state, old_role, _ = legacy_relation(paper, readme, metadata)
            state, role, level, identity, evidence = enhanced_relation(paper, readme, metadata, candidate["evidence"])
            candidate.update(association_status=state, role=role, association_evidence_level=level,
                             official_identity=identity, legacy_association_status=old_state, legacy_role=old_role)
            candidate["evidence"].extend(evidence)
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
