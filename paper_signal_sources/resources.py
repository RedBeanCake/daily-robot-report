"""Normalize resource links while retaining their provenance."""
import re
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from arxiv_collector import ID, normalize_id

LINK = re.compile(r"https?://[^\s<>\[\]{}\\\"'`]+", re.I)
OWNER = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,37}[a-zA-Z0-9])?")
REPO = re.compile(r"[a-zA-Z0-9_.-]{1,100}")
NON_REPOS = {
    "about", "account", "apps", "business", "collections", "contact", "dashboard", "enterprise", "events",
    "explore", "features", "issues", "join", "login", "marketplace", "new", "notifications", "organizations",
    "orgs", "pricing", "pulls", "search", "security", "sessions", "settings", "site", "sponsors", "topics",
    "trending", "users",
}
SECRET_QUERY = re.compile(r"token|key|signature|sig$|credential|auth|password|secret", re.I)
PROJECT_LABEL = re.compile(r"(?:project\s*(?:page|site|website)|项目主页)\s*[:：]?\s*(?:\[|\\url\{)?$", re.I)

CODE_LABEL = re.compile(r"\b(?:code|github|implementation|repository|repo)\b|代码|实现", re.I)
NEGATIVE_LABELS = (
    ("third_party", re.compile(r"\b(?:unofficial|third.party|reproduction|reimplementation)\b|第三方|复现", re.I)),
    ("base_model", re.compile(r"\b(?:base|backbone|pretrained) model\b|基础模型", re.I)),
    ("dependency", re.compile(r"\b(?:dependencies|dependency|requires)\b|依赖", re.I)),
    ("reference", re.compile(r"\b(?:reference|citation|cited|related work)\b|参考", re.I)),
)


def association_hint(label, context=""):
    for role, pattern in NEGATIVE_LABELS:
        if pattern.search(label) or (context and pattern.search(context)):
            return role
    if re.search(r"\bofficial\b|官方", label, re.I):
        return "official_code" if CODE_LABEL.search(label) else "official_resource"
    return "code" if CODE_LABEL.search(label) else "unknown"


def arxiv_identity(value):
    if not isinstance(value, str):
        return None
    try:
        if value.startswith(("https://", "http://")):
            parsed = urlsplit(value)
            if parsed.netloc != "arxiv.org" or not parsed.path.startswith("/abs/"):
                return None
            value = parsed.path.removeprefix("/abs/")
        value = re.sub(r"^arxiv:", "", value.strip(), flags=re.I)
        return normalize_id(value) if ID.fullmatch(value) else None
    except ValueError:
        return None


def clean_url(value):
    if not isinstance(value, str):
        return None
    value = value.strip().rstrip(".,;:!?。，；）")
    while value.endswith(")") and value.count(")") > value.count("("):
        value = value[:-1]
    if len(value) > 1000 or not LINK.fullmatch(value):
        return None
    try:
        parsed = urlsplit(value)
        if not parsed.hostname or parsed.username or parsed.password:
            return None
        if any(SECRET_QUERY.search(key) for key, _ in parse_qsl(parsed.query)) or SECRET_QUERY.search(parsed.fragment):
            value = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
        return value
    except ValueError:
        return None


def github_key(value):
    url = clean_url(value)
    if not url:
        return None
    parsed = urlsplit(url)
    parts = parsed.path.strip("/").split("/")
    if parsed.netloc.lower() not in {"github.com", "www.github.com"} or len(parts) < 2:
        return None
    owner, repo = (part.lower() for part in parts[:2])
    repo = repo.removesuffix(".git")
    if (owner in NON_REPOS or not OWNER.fullmatch(owner) or not REPO.fullmatch(repo)
            or repo in {".", "..", "followers", "following", "stars", "repositories"}):
        return None
    return f"{owner}/{repo}"


def make_link(value, source, at, kind=None, **context):
    url = clean_url(value)
    if not url:
        return None
    parsed = urlsplit(url)
    host = parsed.netloc.lower()
    key = github_key(url)
    if key:
        kind, normalized = "github_repository", f"https://github.com/{key}"
    elif host in {"github.com", "www.github.com"}:
        kind, normalized = "unknown", url
    else:
        path = parsed.path.rstrip("/") or "/"
        normalized = urlunsplit((parsed.scheme.lower(), host, path, parsed.query, ""))
        if host == "huggingface.co":
            parts = path.strip("/").split("/")
            if len(parts) >= 3 and parts[0] == "datasets":
                kind = "dataset"
                normalized = f"https://huggingface.co/{'/'.join(parts[:3])}"
            elif len(parts) >= 2 and parts[0] not in {"papers", "docs", "spaces", "blog", "collections"}:
                kind = "model"
                normalized = f"https://huggingface.co/{'/'.join(parts[:2])}"
        kind = "unknown" if kind in (None, "github_repository") else kind
    return {"url": url, "normalized_url": normalized, "type": kind, "sources": [source],
            "evidence": [{"source": source, "url": url, "collected_at": at, **context}], "verification_status": "unverified",
            "collected_at": at}


def text_links(content, source, at, **context):
    if not content:
        return []
    links = []
    for match in LINK.finditer(content):
        before = content[max(0, match.start() - 80):match.start()]
        intro = re.split(r"[.;。；\n](?=\s|$)", before)[-1]
        kind = "project" if PROJECT_LABEL.search(intro) else None
        if link := make_link(match.group(), source, at, kind, **context):
            if link["type"] == "github_repository":
                label = LINK.sub("", intro)
                hint = association_hint(label)
                if hint != "unknown":
                    link["evidence"][0]["link_role_hint"] = hint
            links.append(link)
    return links


def combine_links(links):
    combined = {}
    for link in links:
        key = link["normalized_url"]
        if key not in combined:
            combined[key] = {**link, "sources": list(link["sources"]), "evidence": list(link["evidence"])}
            continue
        saved = combined[key]
        if saved["type"] == "unknown":
            saved["type"] = link["type"]
        for field in ("sources", "evidence"):
            for value in link[field]:
                if value not in saved[field]:
                    saved[field].append(value)
    return list(combined.values())


def text(value):
    return value.strip() or None if isinstance(value, str) else None


def count(value):
    return value if type(value) is int and value >= 0 else None


def links_from_fields(mapping, fields, source, at):
    links = []
    for name, kind in fields.items():
        values = mapping.get(name)
        values = values if isinstance(values, list) else [values]
        for value in values:
            if link := make_link(value, source, at, kind, metadata_field=name):
                links.append(link)
    return links
