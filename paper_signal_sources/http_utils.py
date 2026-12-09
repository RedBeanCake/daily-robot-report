"""Bounded, host-scoped HTTP requests. Errors intentionally omit URLs and bodies."""
from collections import Counter
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from threading import Lock, local
import json
import time
from urllib.parse import urljoin, urlsplit

import requests

MAX_RETRY_WAIT = 30
FAILURE_THRESHOLD = 5


class SourceError(Exception):
    def __init__(self, status, code=None, *, reason=None):
        super().__init__(status)
        self.status = status
        self.code = code
        self.reason = reason


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def retry_delay(headers):
    value = headers.get("Retry-After", "")
    if value.isdigit():
        return int(value) if len(value) <= 12 else float("inf")
    if value:
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            pass
    reset = headers.get("X-RateLimit-Reset", "")
    if headers.get("X-RateLimit-Remaining") == "0" and reset.isdigit():
        return max(0, int(reset) - time.time()) if len(reset) <= 12 else float("inf")
    return None


class HttpBudget:
    def __init__(self, max_requests, max_runtime, timeout, session_factory=requests.Session):
        self.max_requests = max_requests
        self.deadline = time.monotonic() + max_runtime
        self.timeout = timeout
        self.session_factory = session_factory
        self.local = local()
        self.lock = Lock()
        self.counts = Counter()
        self.retries = Counter()
        self.rate_limits = Counter()
        self.total = 0
        self.exhausted = None
        self.sessions = []

    def close(self):
        for session in self.sessions:
            session.close()

    def source(self, name, host, cap, token=None, interval=0, *, redirect_hosts=()):
        return SourceHttp(self, name, host, cap, token, interval, redirect_hosts)

    def reserve(self, name, cap, retry):
        with self.lock:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0 or self.total >= self.max_requests:
                self.exhausted = "time" if remaining <= 0 else "requests"
                raise SourceError("budget_exhausted")
            if self.counts[name] >= cap:
                raise SourceError("budget_exhausted")
            self.total += 1
            self.counts[name] += 1
            if retry:
                self.retries[name] += 1
            return min(self.timeout, remaining)

    def session(self):
        if not hasattr(self.local, "session"):
            session = self.session_factory()
            with self.lock:
                self.sessions.append(session)
            self.local.session = session
        return self.local.session

    def stats(self):
        return {"http_requests": self.total, "retries": sum(self.retries.values()),
                "rate_limits": sum(self.rate_limits.values()), "budget_exhausted": self.exhausted}


class SourceHttp:
    def __init__(self, budget, name, host, cap, token, interval, redirect_hosts):
        self.budget, self.name, self.host, self.cap = budget, name, host, cap
        self.token, self.interval = token, interval
        self.next_request = 0
        self.lock = Lock()
        self.blocked_until = 0
        self.redirect_hosts = frozenset(redirect_hosts)
        self.failure_streak = 0
        self.stop_reason = None
        self.stopped_paths = {}
        self.unfinished_queries = 0

    def _observe(self, error, path):
        with self.lock:
            if error and (error.status in {"timeout", "connection_error"} or
                          error.code is not None and 500 <= error.code < 600):
                self.failure_streak += 1
                if self.failure_streak >= FAILURE_THRESHOLD and self.stop_reason is None:
                    self.stop_reason = f"consecutive_transport_failures:{FAILURE_THRESHOLD}"
            else:
                self.failure_streak = 0
            if error and error.status in {"authentication_error", "permission_error"}:
                self.stopped_paths.setdefault(path, error)
            return self.stop_reason

    def request(self, url, **kwargs):
        try:
            return self._request(url, **kwargs)
        except SourceError as error:
            if error.status != "not_found":
                with self.lock:
                    self.unfinished_queries += 1
            raise

    def _wait(self, delay, status="budget_exhausted"):
        if delay <= 0:
            return
        if delay >= self.budget.deadline - time.monotonic():
            if status == "budget_exhausted":
                with self.budget.lock:
                    self.budget.exhausted = "time"
            raise SourceError(status)
        time.sleep(delay)

    def _request(self, url, *, method="GET", params=None, payload=None, headers=None,
                authenticated=True, max_bytes=2_000_000, retries=2, stop_when=None,
                 query_path="default", include_url=False):
        outgoing = {"User-Agent": "daily-robot-report-paper-signals", **(headers or {})}
        if self.token and authenticated:
            outgoing["Authorization"] = f"Bearer {self.token}"
        path = (query_path, "authenticated" if self.token and authenticated else "anonymous")
        attempt = redirects = 0
        retry_next = False
        while True:
            try:
                parsed = urlsplit(url)
            except ValueError:
                raise SourceError("unsafe_redirect") from None
            # Only explicitly permitted anonymous Radar hosts can be used across a redirect.
            trusted_host = parsed.netloc.lower() == self.host or (
                not self.token and headers is None and parsed.netloc.lower() in self.redirect_hosts
            )
            if parsed.scheme != "https" or not trusted_host or parsed.username or parsed.password:
                raise SourceError("unsafe_redirect")
            with self.lock:
                if self.stop_reason:
                    raise SourceError("provider_stopped", reason=self.stop_reason)
                if stopped := self.stopped_paths.get(path):
                    raise SourceError("provider_stopped", stopped.code, reason=stopped.status)
                blocked = self.blocked_until - time.monotonic()
                if blocked > MAX_RETRY_WAIT:
                    raise SourceError("rate_limited")
                self._wait(blocked, "rate_limited")
                self._wait(max(0, self.next_request - time.monotonic()))
                timeout = self.budget.reserve(self.name, self.cap, retry_next)
                retry_next = False
                self.next_request = time.monotonic() + self.interval
            delay = None
            try:
                with self.budget.session().request(
                    method, url, params=params, json=payload, headers=outgoing,
                    timeout=timeout, allow_redirects=False, stream=True,
                ) as response:
                    code = response.status_code
                    if code in (301, 302, 303, 307, 308):
                        if method != "GET" or redirects >= 2 or not response.headers.get("Location"):
                            raise SourceError("unsafe_redirect", code)
                        self._observe(None, path)
                        redirects += 1
                        url = urljoin(url, response.headers["Location"])
                        params = None
                        continue
                    if 200 <= code < 300:
                        chunks = bytearray()
                        for chunk in response.iter_content(16384):
                            if time.monotonic() >= self.budget.deadline:
                                with self.budget.lock:
                                    self.budget.exhausted = "time"
                                raise SourceError("budget_exhausted")
                            chunks.extend(chunk)
                            if len(chunks) > max_bytes:
                                raise SourceError("response_too_large")
                            if stop_when is not None and "text/event-stream" in response.headers.get("Content-Type", ""):
                                if stop_when(chunks):
                                    break
                        self._observe(None, path)
                        result = (bytes(chunks), response.headers)
                        return (*result, url) if include_url else result
                    delay = retry_delay(response.headers)
                    limited = code == 429 or (code == 403 and (
                        delay is not None or response.headers.get("X-RateLimit-Remaining") == "0"
                    ))
                    if limited:
                        with self.budget.lock:
                            self.budget.rate_limits[self.name] += 1
                        with self.lock:
                            self.blocked_until = max(self.blocked_until, time.monotonic() + max(1, delay or 0))
                        error = SourceError("rate_limited", code)
                    else:
                        status = {401: "authentication_error", 403: "permission_error", 404: "not_found"}
                        error = SourceError(status.get(code, "http_error"), code)
                    retryable = limited or code == 408 or 500 <= code < 600
            except requests.Timeout:
                error, retryable = SourceError("timeout"), True
            except requests.RequestException:
                error, retryable = SourceError("connection_error"), True
            stopped = self._observe(error, path)
            if stopped or not retryable or attempt >= retries or (delay is not None and delay > MAX_RETRY_WAIT):
                raise error
            if error.status != "rate_limited":
                self._wait(max(2 ** attempt, delay or 0))
            attempt += 1
            retry_next = True

    def json(self, url, **kwargs):
        body, _ = self.request(url, **kwargs)
        try:
            return json.loads(body)
        except (ValueError, RecursionError):
            raise SourceError("invalid_payload") from None

    def counts(self):
        return {
            "http_requests": self.budget.counts[self.name], "request_cap": self.cap,
            "retries": self.budget.retries[self.name], "rate_limits": self.budget.rate_limits[self.name],
            "stop_reason": self.stop_reason,
            "stopped_paths": {f"{scope}:{auth}": error.status for (scope, auth), error in self.stopped_paths.items()},
            "unfinished_queries": self.unfinished_queries,
        }
