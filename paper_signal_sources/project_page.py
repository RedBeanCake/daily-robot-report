"""Single-hop resource discovery from paper-linked project HTML."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import http.client
import ipaddress
import re
import socket
import ssl
import time
from threading import Lock
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, ParserRejectedMarkup

from .http_utils import SourceError, utc_now
from .resources import LINK, arxiv_identity, association_hint, clean_url, combine_links, github_key, make_link

NAME = "project_page"
REQUEST_CAP = 200
PAGE_CAP = 100
BODY_CAP = 1_500_000
REDIRECT_CAP = 2
MAX_WORKERS = 5
TIMEOUT = 15
BINARY_PATH = re.compile(r"\.(?:pdf|zip|gz|tar|7z|rar|png|jpg|jpeg|webp|svg|gif|mp4|webm|pt|pth|ckpt|safetensors|bin|npz|parquet|csv|json)(?:/)?$", re.I)
CODE = re.compile(r"\b(?:code|github|implementation|repository|source code)\b", re.I)
MODEL = re.compile(r"\b(?:models?|weights|checkpoints?)\b", re.I)
DATA = re.compile(r"\b(?:datasets?|data)\b", re.I)
MODEL_FILE = re.compile(r"\.(?:safetensors|ckpt|onnx|pt|pth)$", re.I)
DATASET_FILE = re.compile(r"\.(?:parquet|csv|tsv|jsonl)$", re.I)
PAPER_HOSTS = {"arxiv.org", "doi.org", "openreview.net"}
HF_NON_MODEL_PATHS = {"api", "datasets", "models", "organizations", "settings", "tasks", "users"}
EXTERNAL_ROLES = {"base_model", "dependency", "reference", "third_party"}
COMPLETE_PAGE_STATUSES = {"parsed", "no_resources"}
PARSED_PAGE_STATUSES = COMPLETE_PAGE_STATUSES | {"possible_dynamic"}
RESOURCE_KINDS = ("github_repository", "model", "dataset")
COMING = re.compile(r"\b(?:coming soon|not (?:yet )?available|to be released|will be (?:released|available))\b", re.I)
TEMPLATE = re.compile(r"\b(?:website|page|site)\s+(?:template|theme)\b|\btemplate\s+(?:by|from)\b", re.I)
TEMPLATE_REPOS = {
    "nerfies/nerfies.github.io", "keunhong/nerfies", "jonbarron/website",
    "eliahuhorwitz/academic-project-page-template", "academicpages/academicpages.github.io",
    "alshedivat/al-folio",
}
UNSAFE_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".test", ".invalid", ".onion")
REFERENCE_HOSTS = {"arxiv.org", "www.arxiv.org", "export.arxiv.org", "doi.org", "dx.doi.org", "github.com", "www.github.com",
                   "huggingface.co", "youtube.com", "www.youtube.com", "youtu.be", "openreview.net",
                   "docs.google.com", "drive.google.com"}
HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
TRANSLATION_NETWORKS = tuple(ipaddress.IPv6Network(prefix) for prefix in (
    "64:ff9b::/96", "64:ff9b:1::/48", "2001::/32", "2002::/16",
))


def public_address(value):
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    return (ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified)
            and getattr(ip, "ipv4_mapped", None) is None
            and not getattr(ip, "is_site_local", False) and "%" not in value
            and not any(ip in network for network in TRANSLATION_NETWORKS))


def target(url):
    """Return canonical HTTPS URL and TLS hostname without resolving DNS."""
    if any(ord(ch) < 33 or ord(ch) == 127 for ch in url) or "\\" in url:
        raise SourceError("unsafe_target")
    try:
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.username is not None or parts.password is not None
                or parts.port not in (None, 443) or not parts.hostname):
            raise SourceError("unsafe_target")
        host = parts.hostname.rstrip(".").encode("idna").decode("ascii").lower()
        if "%" in host or len(host) > 253:
            raise SourceError("unsafe_target")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if ("." not in host or host.endswith(UNSAFE_HOST_SUFFIXES)
                    or not all(HOST_LABEL.fullmatch(label) for label in host.split("."))):
                raise SourceError("unsafe_target")
        else:
            if not public_address(host):
                raise SourceError("unsafe_target")
        if host in REFERENCE_HOSTS or BINARY_PATH.search(parts.path):
            raise SourceError("unsupported_target")
        authority = f"[{host}]" if ":" in host else host
        canonical = urlunsplit(("https", authority, parts.path or "/", parts.query, ""))
        if clean_url(canonical) != canonical:
            raise SourceError("unsafe_target")
        return canonical, host
    except (UnicodeError, ValueError):
        raise SourceError("unsafe_target") from None


def resolve_public(host, resolver):
    try:
        answers = resolver(host, 443, type=socket.SOCK_STREAM)
        addresses = list(dict.fromkeys(item[4][0] for item in answers))
    except OSError:
        raise SourceError("dns_error") from None
    # A mixed public/private DNS answer is rejected as a whole.
    if not addresses:
        raise SourceError("dns_error")
    if any(not public_address(address) for address in addresses):
        raise SourceError("unsafe_target")
    return addresses


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, address, timeout):
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        # Use an address-family socket directly. DNS is never consulted again
        # between validation and connect. TLS SNI and verification use self.host.
        family = socket.AF_INET6 if ":" in self.address else socket.AF_INET
        raw = socket.socket(family, socket.SOCK_STREAM)
        try:
            raw.settimeout(self.timeout)
            raw.connect((self.address, 443))
            peer = raw.getpeername()[0]
            if not public_address(peer) or ipaddress.ip_address(peer) != ipaddress.ip_address(self.address):
                raise SourceError("unsafe_peer")
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


@dataclass(frozen=True)
class PageResponse:
    final_url: str
    html: bytes


class ProjectClient:
    """No API session, proxy, cookies, authorization or external assets."""

    def __init__(self, budget, *, resolver=socket.getaddrinfo, connection_factory=PinnedHTTPSConnection):
        self.budget = budget
        self.resolver = resolver
        self.connection_factory = connection_factory
        self.lock = Lock()
        self.limited_hosts = set()
        self.http_visited = set()

    def fetch(self, start):
        url = start
        for hop in range(REDIRECT_CAP + 1):
            url, host = target(url)
            if time.monotonic() >= self.budget.deadline:
                raise SourceError("budget_exhausted")
            addresses = resolve_public(host, self.resolver)
            with self.lock:
                if host in self.limited_hosts:
                    raise SourceError("rate_limited")
                timeout = min(TIMEOUT, self.budget.reserve(NAME, REQUEST_CAP, False))
                self.http_visited.add(start)
            connection = self.connection_factory(host, addresses[0], timeout)
            deadline = min(self.budget.deadline, time.monotonic() + timeout)
            try:
                parts = urlsplit(url)
                path = parts.path + ("?" + parts.query if parts.query else "")
                connection.request("GET", path, headers={
                    "Accept": "text/html, application/xhtml+xml",
                    "Accept-Encoding": "identity",
                    "User-Agent": "daily-robot-report-project-signals",
                })
                connected_socket = connection.sock
                with connection.getresponse() as response:
                    if response.status in (301, 302, 303, 307, 308):
                        location = response.getheader("Location")
                        if not location or hop == REDIRECT_CAP:
                            raise SourceError("redirect_limit")
                        url = urljoin(url, location)
                        continue
                    if response.status == 429 or (response.status == 403 and (
                        response.getheader("Retry-After") or response.getheader("X-RateLimit-Remaining") == "0"
                    )):
                        with self.lock, self.budget.lock:
                            self.limited_hosts.add(host)
                            self.budget.rate_limits[NAME] += 1
                        raise SourceError("rate_limited", response.status)
                    if not 200 <= response.status < 300:
                        raise SourceError("http_error", response.status)
                    content_type = (response.getheader("Content-Type") or "").split(";")[0].strip().lower()
                    if content_type not in {"text/html", "application/xhtml+xml"}:
                        raise SourceError("unsupported_content_type")
                    if (response.getheader("Content-Encoding") or "identity").lower() != "identity":
                        raise SourceError("unsupported_content_encoding")
                    length = response.getheader("Content-Length") or ""
                    if length.isdigit() and (len(length) > 12 or int(length) > BODY_CAP):
                        raise SourceError("response_too_large")
                    body = bytearray()
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise SourceError("timeout")
                        if connected_socket is not None:
                            connected_socket.settimeout(remaining)
                        chunk = response.read1(min(16384, BODY_CAP + 1 - len(body)))
                        if not chunk:
                            break
                        body.extend(chunk)
                        if len(body) > BODY_CAP:
                            raise SourceError("response_too_large")
                    return PageResponse(url, bytes(body))
            except TimeoutError:
                raise SourceError("timeout") from None
            except (OSError, http.client.HTTPException, UnicodeError, ValueError):
                raise SourceError("connection_error") from None
            finally:
                connection.close()
        raise SourceError("redirect_limit")


def candidate_reason(link):
    if link["type"] == "project":
        return "declared_project_page"
    if link["type"] == "unknown":
        parts = urlsplit(link["normalized_url"])
        if parts.hostname and parts.hostname.endswith(".github.io") and parts.path.strip("/"):
            if github_key(f"https://github.com/{parts.hostname[:-10]}/{parts.path.strip('/').split('/')[0]}") not in TEMPLATE_REPOS:
                return "paper_linked_github_pages_project_path"
    return None


def compact(value, limit=180):
    return " ".join(value.split())[:limit]


def safe_excerpt(value, limit=180):
    return compact(LINK.sub(lambda m: clean_url(m[0]) or "[link omitted]", value), limit)


def normalized_title(value):
    return " ".join(re.findall(r"[^\W_]+", value.casefold()))


def classify_anchor(url, label, hint):
    parts = urlsplit(url)
    host = parts.hostname.rstrip(".")
    path = parts.path.rstrip("/")
    top_path = path.lstrip("/").split("/", 1)[0].lower()
    paper_link = (any(host == domain or host.endswith("." + domain) for domain in PAPER_HOSTS)
                  or path.lower().endswith(".pdf") or (host == "huggingface.co" and top_path == "papers"))
    resource = make_link(url, NAME, None)
    if paper_link:
        resource.update(type="reference",
                        normalized_url=urlunsplit((parts.scheme, parts.netloc, path or "/", parts.query, "")))
        return resource, "reference", None

    kind = resource["type"]
    if kind == "model" and top_path in HF_NON_MODEL_PATHS:
        resource.update(type="unknown", normalized_url=urlunsplit((parts.scheme, parts.netloc, path, parts.query, "")))
        kind = "unknown"
    proposed = "model" if MODEL.search(label) else "dataset" if DATA.search(label) else None
    if kind == "unknown":
        if ((proposed == "model" and MODEL_FILE.search(path))
                or (proposed == "dataset" and DATASET_FILE.search(path))):
            resource["type"] = kind = proposed
        elif CODE.search(label) and host not in REFERENCE_HOSTS:
            resource["type"] = kind = "code"
        elif not proposed:
            return None, None, None

    if hint in EXTERNAL_ROLES:
        role = hint
    elif kind in {"model", "dataset", "code"} or (kind == "github_repository" and hint in {"code", "official_code"}):
        role = "paper_resource_candidate"
    else:
        role = "unknown"
    return resource, role, proposed if kind == "unknown" else None


def parse_html(result):
    soup = BeautifulSoup(result.html, "html.parser")
    title = compact(soup.title.get_text(" ", strip=True)) if soup.title else None
    heading = soup.find("h1")
    heading = compact(heading.get_text(" ", strip=True)) if heading else None
    ids = []
    for meta in soup.find_all("meta", attrs={"name": re.compile(r"^citation_arxiv_id$", re.I)}):
        value = (meta.get("content") or "").strip()
        if value:
            ids.append(value)
    has_script = soup.find("script") is not None
    has_candidates = False
    anchors = []
    skipped = Counter()
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        label = safe_excerpt(anchor.get_text(" ", strip=True))
        hints = safe_excerpt(" ".join((label, anchor.get("title", ""), anchor.get("aria-label", ""))))
        parent = anchor.find_parent(["li", "p", "footer"]) or anchor.find_parent("div")
        context = safe_excerpt(parent.get_text(" ", strip=True)) if parent else ""
        single_link_context = parent is not None and len(parent.find_all("a", limit=2)) == 1
        placeholder = COMING.search(hints) or (single_link_context and COMING.search(context))
        if not href or href.startswith("#") or placeholder:
            skipped["placeholder"] += 1
            continue
        try:
            absolute = urljoin(result.final_url, href)
            resolved = clean_url(absolute)
        except ValueError:
            resolved = None
        if not resolved:
            continue
        key = github_key(resolved)
        if key in TEMPLATE_REPOS or TEMPLATE.search(hints + " " + context):
            skipped["template"] += 1
            continue
        hint = association_hint(hints, context if single_link_context else "")
        resource, role, proposed_kind = classify_anchor(resolved, hints, hint)
        if not resource:
            continue
        has_candidates |= role not in EXTERNAL_ROLES
        raw_href = href if clean_url(absolute) == absolute else resolved
        anchors.append((resource, raw_href[:1000], label, context, hint, role, proposed_kind))
    return {"title": title, "heading": heading, "citation_arxiv_ids": ids,
            "has_script": has_script, "has_candidates": has_candidates, "anchors": anchors, "skipped": dict(skipped)}


def page_evidence(parsed, paper):
    ids = {identity[0] for value in parsed["citation_arxiv_ids"] if (identity := arxiv_identity(value))}
    if ids:
        return "citation_arxiv_id" if ids == {paper["id"]} else "conflicting_arxiv_id"
    title = normalized_title(paper["title"])
    titles = [normalized_title(parsed[key]) for key in ("title", "heading") if parsed[key]]
    return "page_title_match" if len(title) >= 12 and any(title in item for item in titles) else "source_link_only"


def page_identity(link):
    try:
        request_url, _ = target(link["url"])
        parts = urlsplit(request_url)
        url = urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/") or "/", parts.query, ""))
        return url, request_url, None
    except SourceError as failure:
        return link["normalized_url"], link["normalized_url"], failure.status


def collect(papers, links, client, max_workers):
    started = time.monotonic()
    queues = {}
    candidates = set()
    for paper in papers:
        pid = paper["id"]
        known_code = any(link["type"] == "github_repository" for link in links[pid])
        for link in links[pid]:
            reason = candidate_reason(link)
            if not reason:
                continue
            candidates.add(pid)
            url, request_url, error = page_identity(link)
            item = queues.setdefault(url, {"inputs": {}, "priority": known_code, "error": error,
                                          "request_url": request_url})
            item["inputs"].setdefault(pid, {"reason": reason, "sources": link["sources"], "url": link["url"]})
            item["priority"] &= known_code

    ordered = sorted(queues, key=lambda url: queues[url]["priority"])
    results = {p["id"]: {"pages": [], "links": []} for p in papers}
    papers_by_id = {paper["id"]: paper for paper in papers}

    def fetch(url):
        if queues[url]["error"]:
            return url, None, queues[url]["error"], None
        try:
            response = client.fetch(queues[url]["request_url"])
        except SourceError as error:
            return url, None, error.status, None
        try:
            parsed = parse_html(response)
        except (ParserRejectedMarkup, RecursionError):
            return url, response.final_url, "invalid_html", None
        status = "parsed" if parsed["has_candidates"] else "possible_dynamic" if parsed["has_script"] else "no_resources"
        return url, response.final_url, status, parsed

    eligible = ordered[:PAGE_CAP]
    observed = {}
    if eligible:
        with ThreadPoolExecutor(max_workers=min(max_workers, MAX_WORKERS, len(eligible))) as pool:
            observed = {url: (final, status, data) for url, final, status, data in pool.map(fetch, eligible)}
    statuses = Counter()
    duplicates = 0
    evidence_counts = Counter()
    role_counts = Counter()
    new_github = set()
    global_github = {link["normalized_url"] for rows in links.values() for link in rows
                     if link["type"] == "github_repository"}
    for url in ordered:
        final, status, data = observed.get(url, (None, "page_limit", None))
        statuses[status] += 1
        at = utc_now() if final else None
        for pid, candidate in queues[url]["inputs"].items():
            page = {"project_page_url": candidate["url"], "final_page_url": final, "status": status,
                    "candidate_reason": candidate["reason"], "sources": candidate["sources"], "collected_at": at}
            results[pid]["pages"].append(page)
            if not data:
                continue
            match = page_evidence(data, papers_by_id[pid])
            page.update(title=data["title"], heading=data["heading"], paper_match=match, skipped=data["skipped"])
            existing = {link["normalized_url"] for link in links[pid] + results[pid]["links"]}
            for resource, href, label, context, hint, role, proposed_kind in data["anchors"]:
                key = resource["normalized_url"]
                duplicates += key in existing
                existing.add(key)
                level = "conflicting" if match == "conflicting_arxiv_id" else (
                    "strong" if match == "citation_arxiv_id" and hint in {"code", "official_code"}
                    else "moderate" if match in {"citation_arxiv_id", "page_title_match"} else "weak"
                )
                if role == "paper_resource_candidate" and match == "conflicting_arxiv_id":
                    role = "unknown"
                evidence = {
                    "source": NAME, "url": resource["url"], "project_page_url": candidate["url"],
                    "final_page_url": final, "original_href": href, "anchor_text": label, "context_excerpt": context,
                    "extraction_method": "html_anchor", "resource_type": resource["type"], "collected_at": at,
                    "association_status": "unverified", "association_evidence_level": level, "paper_match": match,
                    "link_role_hint": hint, "resource_role": role,
                }
                if proposed_kind:
                    evidence["candidate_resource_type"] = proposed_kind
                link = {**resource, "collected_at": at, "evidence": [evidence]}
                results[pid]["links"].append(link)
                evidence_counts[(resource["type"], level)] += 1
                role_counts[evidence["resource_role"]] += 1
                if resource["type"] == "github_repository" and key not in global_github:
                    new_github.add(key)

    before, after, candidate_coverage = Counter(), Counter(), Counter()
    for pid, result in results.items():
        initial_types = {link["type"] for link in links[pid]}
        result["links"] = combine_links(result["links"])
        observations = [e for link in result["links"] for e in link["evidence"]]
        observed_types = {e.get("candidate_resource_type", e["resource_type"]) for e in observations}
        before.update(initial_types)
        after.update(initial_types | observed_types)
        paper_resource_types = set()
        for link in result["links"]:
            roles = {e["resource_role"] for e in link["evidence"]}
            if "paper_resource_candidate" in roles and not roles & EXTERNAL_ROLES:
                paper_resource_types.add(link["type"])
        candidate_coverage.update(paper_resource_types)
        pages = result["pages"]
        result["status"] = "no_candidates" if not pages else "complete" if all(
            page["status"] in COMPLETE_PAGE_STATUSES for page in pages
        ) else "incomplete"
    parsed_count = sum(statuses[key] for key in PARSED_PAGE_STATUSES)
    completed_count = sum(statuses[key] for key in COMPLETE_PAGE_STATUSES)
    safety = sum(statuses[key] for key in ("unsafe_target", "unsafe_peer", "unsupported_target", "redirect_limit"))
    attempted = sum(not queues[url]["error"] for url in eligible)
    visited = len(client.http_visited)
    return results, {
        "status": "not_checked" if not ordered else "success" if completed_count == len(ordered)
                  else "partial" if parsed_count else "error",
        "candidate_papers": len(candidates), "unique_pages": len(ordered), "attempted_pages": attempted, "http_visited_pages": visited,
        "parsed_pages": parsed_count, "completed_pages": completed_count, "inaccessible_pages": sum(statuses[key] for key in
            ("http_error", "connection_error", "dns_error", "timeout", "rate_limited", "response_too_large",
             "unsupported_content_type", "unsupported_content_encoding", "invalid_html")),
        "safety_rejected_pages": safety, "possible_dynamic_pages": statuses["possible_dynamic"],
        "page_statuses": dict(statuses), "coverage_before": {kind: before[kind] for kind in RESOURCE_KINDS},
        "coverage_after": {kind: after[kind] for kind in RESOURCE_KINDS},
        "coverage_gain": {kind: after[kind] - before[kind] for kind in RESOURCE_KINDS},
        "paper_resource_candidate_coverage": {kind: candidate_coverage[kind] for kind in (*RESOURCE_KINDS, "code")},
        "resource_role_counts": dict(role_counts),
        "new_unique_github_candidates": len(new_github), "duplicate_resources": duplicates,
        "resource_evidence_levels": {f"{kind}:{level}": n for (kind, level), n in evidence_counts.items()},
        "page_limit": PAGE_CAP, "response_byte_limit": BODY_CAP, "max_redirects": REDIRECT_CAP,
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }
