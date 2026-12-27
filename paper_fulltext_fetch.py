"""Sequential, version-pinned arXiv document acquisition with private local storage."""
from collections import Counter
from dataclasses import asdict, dataclass
import fcntl
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile, gettempdir
import time
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests
from urllib3.exceptions import HTTPError, ReadTimeoutError

from arxiv_collector import ID, normalize_id
from paper_fulltext_structure import (ACCEPTED_VERSIONS, DIAGNOSTICS_VERSION, analysis_admission, fallback, inspect_html,
                                     inspect_pdf, valid_license)
from paper_signal_sources.http_utils import retry_delay, utc_now


HOST = "arxiv.org"
BASE = f"https://{HOST}"
ROBOTS = BASE + "/robots.txt"
USER_AGENT = "daily-robot-report-fulltext/1.0 (+https://github.com/RedBeanCake/daily-robot-report)"
MIB = 2**20
CHUNK_SIZE = 64 * 1024
VERIFIED_BODY = {"available", "partial"}
TRANSPORT_ERRORS = (requests.RequestException, HTTPError)
TIMEOUT_ERRORS = (requests.Timeout, ReadTimeoutError, TimeoutError)


@dataclass(frozen=True)
class FetchConfig:
    max_papers: int = 30
    max_requests: int = 100
    html_max_bytes: int = 20 * MIB
    pdf_max_bytes: int = 100 * MIB
    max_total_bytes: int = 1024 * MIB
    request_timeout_seconds: float = 30
    max_retries: int = 2
    max_runtime_seconds: float = 25 * 60
    interval_seconds: float = 15
    failure_limit: int = 3
    max_redirects: int = 3

    def __post_init__(self):
        for name, least, most in (
            ("max_papers", 1, 30), ("max_requests", 1, 100), ("html_max_bytes", 1, 20 * MIB),
            ("pdf_max_bytes", 1, 100 * MIB), ("max_total_bytes", 1, 1024 * MIB),
            ("max_retries", 0, 2), ("failure_limit", 1, 3), ("max_redirects", 0, 3),
        ):
            value = getattr(self, name)
            if type(value) is not int or not least <= value <= most:
                raise ValueError(f"{name} must be an integer in [{least}, {most}]")
        for name, least, most in (
            ("request_timeout_seconds", 0.001, 30), ("max_runtime_seconds", 0.001, 25 * 60),
            ("interval_seconds", 15, 25 * 60),
        ):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or not least <= value <= most:
                raise ValueError(f"{name} must be finite and in [{least}, {most}]")


class FetchError(Exception):
    def __init__(self, status, reason, *, code=None, temporary=False, retry_after=None, redirect_identity=None):
        super().__init__(reason)
        self.status, self.reason = status, reason
        self.code, self.temporary = code, temporary
        self.retry_after, self.redirect_identity = retry_after, redirect_identity


def trusted_url(url, kind, identifier):
    """Withhold redirects to unpinned versions or to anything except the original document."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        raise FetchError("access_denied", "invalid_redirect_url") from None
    if (parsed.scheme != "https" or parsed.netloc != HOST or parsed.query or parsed.fragment
            or any(ord(char) < 33 or ord(char) == 127 for char in url) or "\\" in url):
        raise FetchError("access_denied", "unsafe_redirect")
    if kind == "robots":
        if parsed.path == "/robots.txt":
            return
        raise FetchError("access_denied", "unsafe_robots_redirect")
    wanted = f"/{kind}/{identifier}"
    if parsed.path == wanted or (kind == "pdf" and parsed.path == wanted + ".pdf"):
        return
    path = re.fullmatch(r"/(abs|html|pdf)/(.*)", parsed.path)
    if path:
        candidate = path[2].removesuffix(".pdf") if path[1] == "pdf" else path[2]
        if ID.fullmatch(candidate):
            pid, version = normalize_id(candidate)
            requested_pid, requested_version = normalize_id(identifier)
            if pid != requested_pid:
                raise FetchError("version_mismatch", "redirect_names_different_paper", redirect_identity=(pid, version))
            if version is not None and version != requested_version:
                raise FetchError("version_mismatch", "redirect_names_different_version", redirect_identity=(pid, version))
            if kind == "html" and path[1] == "abs":
                raise FetchError("not_available", "official_html_redirect_to_abstract")
            if version is None and path[1] == kind:
                raise FetchError("version_unverified", "redirect_drops_version")
    raise FetchError("access_denied", "unsafe_document_redirect")


class SerialGate:
    """A host-local lock with a persisted request start spacing across invocations."""

    def __init__(self, path):
        try:
            descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        except OSError:
            raise FetchError("access_denied", "cannot_open_serial_request_lock") from None
        self.handle = os.fdopen(descriptor, "r+")
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            self.handle.close()
            raise FetchError("access_denied", "unsafe_serial_request_lock")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            stored = self.handle.read(100).strip()
            self.next_request = float(stored) if stored else 0
            if not math.isfinite(self.next_request) or self.next_request < 0:
                raise ValueError
        except BlockingIOError:
            self.handle.close()
            raise FetchError("budget_skipped", "another_fulltext_batch_active") from None
        except (OSError, ValueError):
            self.handle.close()
            raise FetchError("access_denied", "cannot_read_serial_request_lock") from None

    def defer(self, until):
        self.next_request = max(self.next_request, until)
        self.handle.seek(0)
        self.handle.truncate()
        self.handle.write(str(self.next_request))
        self.handle.flush()

    def close(self):
        self.handle.close()


class DownloadBatch:
    def __init__(self, config, clock, sleep, session_factory, gate_path):
        self.config, self.clock, self.sleep = config, clock, sleep
        self.started = clock()
        self.deadline = self.started + config.max_runtime_seconds
        self.session_factory, self.gate_path = session_factory, gate_path
        self.session = self.gate = self.robots = None
        self.interval = config.interval_seconds
        self.requests = self.retries = self.downloaded = self.failure_streak = 0
        self.document_requests = Counter()
        self.exhausted = self.stop_reason = None

    def close(self):
        try:
            if self.session is not None:
                self.session.close()
        finally:
            if self.gate is not None:
                self.gate.close()

    def stats(self):
        return {"http_requests": self.requests, "retries": self.retries,
                "downloaded_bytes": self.downloaded,
                "elapsed_seconds": round(max(0, self.clock() - self.started), 6),
                "exhausted": self.exhausted, "stop_reason": self.stop_reason}

    def exhaust(self, field):
        self.exhausted = field
        raise FetchError("budget_skipped", f"{field}_budget_exhausted")

    def remaining(self):
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            self.exhaust("time")
        return remaining

    def reserve(self, retry):
        if self.stop_reason:
            raise FetchError("budget_skipped", self.stop_reason)
        if self.exhausted:
            self.exhaust(self.exhausted)
        if self.requests >= self.config.max_requests:
            self.exhaust("request")
        if self.downloaded >= self.config.max_total_bytes:
            self.exhaust("byte")
        if self.gate is None:
            try:
                self.gate = SerialGate(self.gate_path)
            except FetchError as error:
                self.stop_reason = error.reason
                raise
        delay = self.gate.next_request - self.clock()
        if delay >= self.remaining():
            self.exhaust("time")
        if delay > 0:
            self.sleep(delay)
        if self.session is None:
            self.session = self.session_factory()
            # Do not inherit netrc authentication, cookies, or an environment proxy's credentials.
            self.session.trust_env = False
        timeout = min(self.remaining(), self.config.request_timeout_seconds)
        self.gate.defer(self.clock() + self.interval)
        self.requests += 1
        self.retries += int(retry)
        return timeout

    def observe_error(self, error):
        if error.retry_after is not None and self.gate is not None:
            if math.isfinite(error.retry_after):
                self.gate.defer(self.clock() + max(self.interval, error.retry_after))
            else:
                self.gate.defer(self.clock() + self.config.max_runtime_seconds)
        if error.status in {"access_denied", "rate_limited"}:
            self.stop_reason = error.reason
        if error.temporary:
            self.failure_streak += 1
            if self.failure_streak >= self.config.failure_limit:
                self.stop_reason = "consecutive_transport_failures"

    def check_robots(self, url):
        if self.robots is None:
            with NamedTemporaryFile() as downloaded:
                try:
                    self.download(ROBOTS, "robots", "", downloaded, 512 * 1024)
                    downloaded.seek(0)
                    body = downloaded.read().decode("utf-8-sig")
                except UnicodeError:
                    self.stop_reason = "invalid_robots_policy"
                    raise FetchError("access_denied", self.stop_reason) from None
                except FetchError as error:
                    self.stop_reason = self.stop_reason or f"robots_policy_unavailable:{error.reason}"
                    if error.status == "not_available":
                        raise FetchError("access_denied", self.stop_reason, code=error.code) from None
                    raise
            rules = [line.split("#", 1)[0].strip() for line in body.splitlines()]
            if (not any(line.lower().startswith("user-agent:") for line in rules)
                    or any(re.match(r"^(allow|disallow):.*[*$]", line, re.I) for line in rules)
                    or any(line.lower().startswith("crawl-delay:") and not re.fullmatch(
                        r"crawl-delay:\s*\d+(\.\d+)?", line, re.I
                    ) for line in rules)):
                self.stop_reason = "unsupported_robots_policy"
                raise FetchError("access_denied", self.stop_reason)
            parser = RobotFileParser(ROBOTS)
            parser.parse(rules)
            # Honor a stricter delay even if a fractional value cannot be parsed by RobotFileParser.
            delays = [float(line.split(":", 1)[1].strip()) for line in rules
                      if line.lower().startswith("crawl-delay:")]
            self.interval = max(self.interval, *delays) if delays else self.interval
            if self.gate is not None:
                self.gate.defer(self.clock() + self.interval)
            self.robots = parser
        if not self.robots.can_fetch(USER_AGENT, url):
            self.stop_reason = "disallowed_by_robots"
            raise FetchError("access_denied", self.stop_reason)

    def stream(self, response, destination, cap, request_deadline):
        length = response.headers.get("Content-Length", "")
        length = int(length) if length.isascii() and length.isdigit() and len(length) <= 20 else None
        if response.headers.get("Content-Encoding", "identity").lower() not in {"", "identity"}:
            raise FetchError("invalid_content", "unexpected_content_encoding")
        if length is not None and (length > cap or length > self.config.max_total_bytes - self.downloaded):
            if length > cap:
                raise FetchError("size_limit", "content_length_over_file_limit")
            self.exhaust("byte")
        digest = sha256()
        size = 0
        while True:
            self.remaining()
            if self.clock() >= request_deadline:
                raise FetchError("timeout", "request_time_budget_exhausted", temporary=True)
            if length is not None and size == length:
                break
            if size == cap:
                raise FetchError("size_limit", "stream_reached_file_limit_without_confirmed_end")
            if self.downloaded >= self.config.max_total_bytes:
                self.exhaust("byte")
            chunk_size = min(CHUNK_SIZE, cap - size, self.config.max_total_bytes - self.downloaded)
            read = getattr(response.raw, "read1", response.raw.read)
            chunk = read(chunk_size)
            if not chunk:
                break
            size += len(chunk)
            self.downloaded += len(chunk)
            if length is not None and size > length:
                raise FetchError("invalid_content", "stream_over_declared_content_length")
            digest.update(chunk)
            destination.write(chunk)
        if length is not None and length != size:
            raise FetchError("network_error", "truncated_transfer", temporary=True)
        return size, digest.hexdigest()

    def download(self, initial_url, kind, identifier, destination, cap):
        url = initial_url
        last_requested = initial_url
        redirects = attempts = 0
        retry = False
        while True:
            try:
                trusted_url(url, kind, identifier)
                if kind != "robots":
                    self.check_robots(url)
                destination.seek(0)
                destination.truncate()
                timeout = self.reserve(retry)
                retry = False
                self.document_requests[kind] += 1
                request_deadline = self.clock() + timeout
                last_requested = url
                if hasattr(self.session, "cookies"):
                    self.session.cookies.clear()
                with self.session.get(
                    url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"},
                    timeout=timeout, stream=True, allow_redirects=False,
                ) as response:
                    code = response.status_code
                    delay = retry_delay(response.headers)
                    if code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("Location")
                        if not location or redirects >= self.config.max_redirects:
                            raise FetchError("access_denied", "redirect_limit_or_missing_location", code=code)
                        if delay is not None:
                            if not math.isfinite(delay):
                                raise FetchError("rate_limited", "unbounded_redirect_retry_after", code=code,
                                                 retry_after=delay)
                            self.gate.defer(self.clock() + delay)
                        url = urljoin(url, location)
                        redirects += 1
                        continue
                    if code in {401, 403, 429, 451}:
                        limited = code == 429 or (code == 403 and delay is not None)
                        raise FetchError("rate_limited" if limited else "access_denied",
                                         f"http_{code}", code=code, retry_after=delay)
                    if code in {404, 410}:
                        raise FetchError("not_available", f"http_{code}", code=code)
                    if code in {408, 425} or 500 <= code < 600:
                        raise FetchError("timeout" if code == 408 else "network_error", f"http_{code}",
                                         code=code, temporary=True, retry_after=delay)
                    mime = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                    expected = {"html": {"text/html", "application/xhtml+xml"}, "pdf": {"application/pdf"},
                                "robots": {"text/plain"}}
                    if code != 200 or mime not in expected[kind]:
                        raise FetchError("invalid_content", "unexpected_http_status_or_type", code=code)
                    size, checksum = self.stream(response, destination, cap, request_deadline)
                    self.failure_streak = 0
                    return {"final_url": url, "content_type": mime, "bytes": size, "sha256": checksum,
                            "http_status": code, "fetched_at": utc_now(), "headers": dict(response.headers)}
            except TIMEOUT_ERRORS:
                error = FetchError("timeout", "request_timeout", temporary=True)
            except TRANSPORT_ERRORS:
                error = FetchError("network_error", "transport_error", temporary=True)
            except FetchError as failure:
                error = failure
            self.observe_error(error)
            error.final_url = last_requested
            if (not error.temporary or attempts >= self.config.max_retries or self.stop_reason
                    or (error.retry_after is not None and error.retry_after >= self.deadline - self.clock())):
                if not error.temporary:
                    self.failure_streak = 0
                raise error
            attempts += 1
            retry = True
            if self.gate is not None:
                self.gate.defer(self.clock() + max(self.interval, 2**attempts))


def private_cache(value):
    path = Path(value).resolve()
    if path.is_relative_to(Path(__file__).resolve().parent):
        raise ValueError("Private fulltext storage must be outside the repository")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Private fulltext storage must be owned by this user and not group/world accessible")
    return path


def cache_paths(cache, identifier, kind):
    key = sha256(identifier.encode()).hexdigest()
    return cache / f"{key}.{kind}", cache / f"{key}.{kind}.json"


def fits_target(document, identifier, version, title_hash, abstract_hash=None):
    return (isinstance(document, dict) and document.get("requested_id") == identifier
            and document.get("target_version") == version and document.get("expected_title_sha256") == title_hash
            and document.get("expected_abstract_sha256") == abstract_hash)


def accepted_document(document):
    return (bool(document) and document.get("status") in VERIFIED_BODY
            and document.get("version_status") in ACCEPTED_VERSIONS
            and document.get("accepted_for_analysis") is True)


def reusable_document(document):
    return (document.get("diagnostics_version") == DIAGNOSTICS_VERSION
            and (document.get("status") == "not_available" or accepted_document(document)))


def pdf_repair_planned(document):
    return (bool(document) and document.get("diagnostics_version") == DIAGNOSTICS_VERSION
            and document.get("fallback_scope") in {"targeted", "full_document"}
            and (document.get("needs_pdf_l2") is True or document.get("needs_pdf_l3") is True))


def reused(document, source):
    return {**document, "reused": source, "attempted_this_run": False, "completed_attempt": False,
            "local_file_available": source == "cache"}


def load_cache(body, record, identifier, version, title_hash, abstract_hash):
    if not body.is_file() or not record.is_file() or body.is_symlink() or record.is_symlink():
        return None
    try:
        if record.stat().st_size > 1024 * 1024:
            return None
        document = json.loads(record.read_bytes())
        if (not fits_target(document, identifier, version, title_hash, abstract_hash)
                or not reusable_document(document) or not accepted_document(document)
                or document.get("bytes") != body.stat().st_size):
            return None
        with body.open("rb") as cached:
            checksum = sha256()
            for chunk in iter(lambda: cached.read(CHUNK_SIZE), b""):
                checksum.update(chunk)
        if checksum.hexdigest() != document.get("sha256"):
            return None
    except (OSError, ValueError, TypeError):
        return None
    return reused(document, "cache")


def store_cache(downloaded, body, record, result):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=body.parent, delete=False) as metadata:
        staged = Path(metadata.name)
        try:
            json.dump(result, metadata, ensure_ascii=False)
            metadata.flush()
            os.replace(downloaded, body)
            os.replace(staged, record)
        finally:
            staged.unlink(missing_ok=True)


def use_private_cache(batch, cache, pid, version, title, kind, previous=None, *,
                      expected_abstract=None, reuse_repair_plan=False, require_local_body=False, verify_stamp=False, cache_checked=False):
    identifier = f"{pid}v{version}"
    title_hash = sha256(title.encode()).hexdigest()
    abstract_hash = sha256(expected_abstract.encode()).hexdigest() if expected_abstract else None
    body, record = cache_paths(cache, identifier, kind)
    if not cache_checked and (cached := load_cache(body, record, identifier, version, title_hash, abstract_hash)):
        return cached
    if not require_local_body and fits_target(previous, identifier, version, title_hash, abstract_hash) and (
        reusable_document(previous) or (reuse_repair_plan and pdf_repair_planned(previous))
    ):
        return reused(previous, "previous_diagnostics")
    result = {"requested_id": identifier, "target_version": version, "expected_title_sha256": title_hash,
              "expected_abstract_sha256": abstract_hash, "diagnostics_version": DIAGNOSTICS_VERSION,
              "requested_url": f"{BASE}/{kind}/{identifier}", "returned_version": None, "version_status": "unverified",
              "verification_basis": "no_verified_document", **analysis_admission(False),
              "source": "official_arxiv", "document_kind": kind, "license": None, "license_source": None,
              "local_file_available": False}
    cap = batch.config.html_max_bytes if kind == "html" else batch.config.pdf_max_bytes
    before = batch.document_requests[kind]
    staging = None
    try:
        if batch.stop_reason:
            raise FetchError("budget_skipped", batch.stop_reason)
        batch.check_robots(result["requested_url"])
        with NamedTemporaryFile(dir=cache, delete=False) as downloaded:
            staging = Path(downloaded.name)
            details = batch.download(result["requested_url"], kind, identifier, downloaded, cap)
            headers = details.pop("headers")
            result.update(details)
            downloaded.seek(0)
            # Bound text parsing or PDF signature inspection by the corresponding stream cap.
            raw = downloaded.read(cap + 1)
            if kind == "html":
                inspector = inspect_html(raw, pid, version, title, headers=headers, expected_abstract=expected_abstract,
                                         response={**result, "redirects_verified": True})
            else:
                inspector = inspect_pdf(raw, pid, version, headers=headers)
                if verify_stamp and inspector["status"] in ("available", "version_unverified"):
                    from paper_pdf_parser import STAMP, PDFError, extract
                    try:
                        stamps = STAMP.findall(extract(raw, first_page=True))
                    except PDFError as exc:
                        raise FetchError("invalid_content", str(exc)) from exc
                    inspector = inspect_pdf(raw, pid, version, headers=headers, stamps=stamps)
            result.update(inspector)
            if accepted_document(result):
                store_cache(staging, body, record, result)
                result["local_file_available"] = True
    except FetchError as error:
        result.update(status=error.status, reason=error.reason, http_status=error.code,
                      final_url=getattr(error, "final_url", result["requested_url"]))
        if error.status == "version_mismatch":
            redirect_id, redirect_version = error.redirect_identity
            result.update(version_status="mismatch", verification_basis="conflicting_redirect_target", version_evidence=[{
                "source": "official_redirect_target", "id": redirect_id, "version": redirect_version,
                "declared_identity": False,
            }])
        if kind == "html":
            full = error.status in {"not_available", "invalid_content", "version_mismatch"}
            result.update(fallback("full_document" if full else "review_required", [error.reason], l2=full, l3=full),
                          quality_grade="Q0" if error.status in {"not_available", "invalid_content"} else None)
        if error.retry_after is not None and math.isfinite(error.retry_after):
            result["retry_after_seconds"] = error.retry_after
    finally:
        if staging:
            staging.unlink(missing_ok=True)
    attempted = batch.document_requests[kind] > before
    return {**result, "attempted_this_run": attempted,
            "completed_attempt": attempted and result["status"] != "budget_skipped"}


def validate_target(target):
    raw = target.get("id")
    if not isinstance(raw, str) or len(raw) > 120 or not ID.fullmatch(raw):
        raise ValueError("Fulltext target must contain a canonical arXiv identifier")
    pid, embedded = normalize_id(raw)
    version = target.get("version")
    if version is None:
        version = embedded
    if version is not None and (type(version) is not int or not 1 <= version <= 99999):
        raise ValueError("Invalid fulltext target version")
    if embedded is not None and embedded != version:
        raise ValueError("Conflicting arXiv target versions")
    title = target.get("title") or ""
    if not isinstance(title, str):
        raise ValueError("Fulltext target title must be text")
    abstract = target.get("expected_abstract")
    if abstract is not None and not isinstance(abstract, str):
        raise ValueError("Fulltext target abstract must be text")
    return pid, version, title, valid_license(target.get("license")), abstract


def read_local_html(cache, target, document):
    return read_local_body(cache, target, document, "html")


def read_local_body(cache, target, document, kind):
    """Return the exact private bytes associated with an admitted acquisition result."""
    cap = {"html": FetchConfig.html_max_bytes, "pdf": FetchConfig.pdf_max_bytes}[kind]
    pid, version, title, _, abstract = validate_target(target)
    identifier = f"{pid}v{version}"
    if (not accepted_document(document) or document.get("diagnostics_version") != DIAGNOSTICS_VERSION
            or document.get("local_file_available") is not True or document.get("document_kind") != kind
            or not fits_target(document, identifier, version, sha256(title.encode()).hexdigest(),
                               sha256(abstract.encode()).hexdigest() if abstract else None)):
        raise ValueError(f"No verified local {kind.upper()} for this target")
    trusted_url(document["final_url"], kind, identifier)
    path, _ = cache_paths(cache, identifier, kind)
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Local {kind.upper()} file is missing or invalid")
    with path.open("rb") as handle:
        content = handle.read(cap + 1)
    if (len(content) > cap or len(content) != document.get("bytes")
            or sha256(content).hexdigest() != document.get("sha256")):
        raise ValueError(f"Local {kind.upper()} does not match the acquired SHA-256")
    return content


def acquire(
    targets, *, cache_dir, config=FetchConfig(), mode="html-only", previous_results=(),
    require_local_body=False, session_factory=requests.Session, clock=time.monotonic, sleep=time.sleep, gate_path=None,
):
    """Acquire documents in input order. The returned report contains diagnostics, never document bytes."""
    if mode not in {"html-only", "pdf-fallback", "l2-fallback"}:
        raise ValueError("Unsupported acquisition mode")
    targets = [validate_target(target) for target in targets]
    if len({(pid, version) for pid, version, _, _, _ in targets}) != len(targets):
        raise ValueError("Duplicate fulltext target")
    cache = private_cache(cache_dir)
    gate = gate_path or Path(gettempdir()) / f"daily-robot-report-arxiv-fulltext-{os.getuid()}.lock"
    batch = DownloadBatch(config, clock, sleep, session_factory, gate)
    previous = {(row["id"], row["version"]): row for row in previous_results}
    results = []
    try:
        for position, (pid, version, title, archive_license, abstract) in enumerate(targets):
            result = {"id": pid, "version": version, "html": None, "pdf": None, **fallback("review_required", [])}
            if position >= config.max_papers:
                result.update(status="budget_skipped", state="planned", reason="paper_budget_exhausted")
                batch.exhausted = batch.exhausted or "paper"
            elif version is None:
                result.update(status="version_unresolved", state="acquisition_failed",
                              reason="missing_version_in_verified_input")
            else:
                old = previous.get((pid, version), {})
                prior_html = old.get("html")
                html = use_private_cache(batch, cache, pid, version, title, "html", prior_html, expected_abstract=abstract,
                                         reuse_repair_plan=mode == "pdf-fallback", require_local_body=require_local_body)
                repair = {name: html[name] for name in fallback("none", [])}
                pdf = None
                if mode == "pdf-fallback" and pdf_repair_planned(html):
                    pdf = use_private_cache(batch, cache, pid, version, title, "pdf", old.get("pdf"))
                elif mode == "l2-fallback" and html["status"] == "not_available":
                    # Only definitive HTML absence, never a warning, restriction or transient failure.
                    pdf = use_private_cache(batch, cache, pid, version, title, "pdf",
                                            expected_abstract=abstract, require_local_body=True, verify_stamp=True)
                for document in (html, pdf):
                    if document and archive_license and not document.get("license"):
                        document.update(license=archive_license, license_source="pinned_arxiv_archive")
                acquired = any(accepted_document(doc) for doc in (html, pdf))
                status = (pdf or html)["status"]
                result.update(html=html, pdf=pdf, **repair, status=status,
                              state="acquired" if acquired else "planned" if status == "budget_skipped" else "acquisition_failed")
            results.append(result)
    finally:
        batch.close()
    return {"mode": mode, "config": asdict(config), "results": results, "budget": batch.stats()}


def summarize_acquisition(results):
    documents = [row["html"] for row in results if row["html"]]
    raw = [doc for doc in documents if doc.get("has_paper_body") is True and doc["version_status"] != "mismatch"]
    attempted = [doc for doc in documents if doc["attempted_this_run"]]
    completed = [doc for doc in documents if doc["completed_attempt"]]
    completed_bodies = sum(bool(doc.get("has_paper_body")) and doc["version_status"] != "mismatch"
                           for doc in completed)
    passes = sum(doc.get("structure_status") == "structural_pass" for doc in raw)
    uncertain = {"access_denied", "rate_limited", "timeout", "network_error", "size_limit", "budget_skipped",
                 "version_unresolved", "version_unverified"}
    return {
        "target_count": len(results), "html_attempted": len(attempted), "html_attempts_completed": len(completed),
        "html_bodies_acquired": len(raw), "html_bodies_acquired_in_completed_attempts": completed_bodies,
        "html_version_confirmed": sum(doc["version_status"] == "confirmed" for doc in raw),
        "html_version_trusted": sum(doc["version_status"] == "trusted_versioned_endpoint" for doc in raw),
        "html_identity_or_version_conflicts": sum(doc["version_status"] == "mismatch" for doc in documents),
        "html_auxiliary_identity_warnings": sum(bool({"title_mismatch", "abstract_mismatch"}.intersection(
            doc.get("diagnostics", ()))) for doc in documents),
        "html_analysis_status_counts": dict(Counter(doc.get("analysis_status", "legacy_unspecified") for doc in documents)),
        "html_quality_grades": {grade: sum(doc.get("quality_grade") == grade for doc in documents)
                                for grade in ("Q3", "Q2", "Q1", "Q0")},
        "html_usable_for_l2": sum(doc.get("usable_for_l2") is True for doc in documents),
        "html_usable_for_l3": sum(doc.get("usable_for_l3") is True for doc in documents),
        "html_structural_pass": passes, "html_structural_warning": len(raw) - passes,
        "html_with_conversion_issues": sum(bool(set(doc.get("diagnostics", ())) & {
            "conversion_error", "placeholder", "formula_representation_missing", "figure_visual_markup_missing",
        }) for doc in raw),
        "html_not_available": sum(doc["status"] == "not_available" for doc in documents),
        "html_temporary_or_indeterminate": sum((row["html"] or row)["status"] in uncertain for row in results),
        "needs_pdf": sum(row["needs_pdf"] for row in results),
        "needs_pdf_l2": sum(row.get("needs_pdf_l2") is True for row in results),
        "needs_pdf_l3": sum(row.get("needs_pdf_l3") is True for row in results),
        "fallback_scope_counts": dict(Counter(row.get("fallback_scope", "legacy_unspecified") for row in results)),
        "pdf_attempted": sum(bool(row["pdf"] and row["pdf"]["attempted_this_run"]) for row in results),
        "html_reused": sum(bool(doc.get("reused")) for doc in documents),
        "html_availability_rate": completed_bodies / len(completed) if completed else None,
        "html_structural_pass_rate": passes / len(raw) if raw else None,
        "fixed_sample_html_body_coverage": len(raw) / len(results) if results else None,
        "html_status_counts": dict(Counter((row["html"] or row)["status"] for row in results)),
    }
