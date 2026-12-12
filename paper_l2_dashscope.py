"""DashScope OpenAI-compatible L2 adapter and usage-based experiment ledger."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
import re
from threading import Condition
import time
from urllib.parse import urlsplit

from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError

from paper_l2_analysis import LiveModelBackend, ModelCallError, ModelReply, canonical_json
from paper_signal_history import sha

MODELS = ("qwen3.8-flash", "qwen3.7-plus", "qwen4-max")
BASE_URLS = {
    "cn-beijing": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "sg-international": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
}
MILLION = Decimal(1_000_000)
TEMPORARY = {408, 429, 500, 502, 503, 504}
SAFE_LABEL = re.compile(r"[A-Za-z0-9_.:-]{1,100}")
REQUEST_HASH = re.compile(r"[0-9a-f]{64}")


def label(value):
    return value if isinstance(value, str) and SAFE_LABEL.fullmatch(value) else None


def count(value):
    return value if type(value) is int and value >= 0 else None


def value(obj, key):
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def positive_integer(value, field):
    if type(value) is not int or value <= 0:
        raise ValueError(f"Invalid {field}")
    return value


def price(value, field, *, allow_zero=False):
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"Invalid {field}") from None
    if not result.is_finite() or result < 0 or (result == 0 and not allow_zero):
        raise ValueError(f"Invalid {field}")
    return result


def official_source(url):
    if not isinstance(url, str) or len(url) > 300:
        raise ValueError("Provide an official Alibaba Cloud documentation URL")
    link = urlsplit(url)
    if (link.scheme != "https" or link.netloc not in {"help.aliyun.com", "www.alibabacloud.com"}
            or not link.path or link.query or link.fragment):
        raise ValueError("Provide an official Alibaba Cloud documentation URL without query or fragment")
    return url


@dataclass(frozen=True)
class PriceTier:
    max_input_tokens: int | None
    input_rate: Decimal
    output_rate: Decimal
    cache_rate: Decimal | None

    def cost(self, input_tokens, output_tokens, cached_tokens=None):
        # Unknown cache usage or price receives no discount in the estimate.
        matched = cached_tokens if self.cache_rate is not None and cached_tokens is not None else 0
        return ((input_tokens - matched) * self.input_rate + matched * (self.cache_rate or 0)
                + output_tokens * self.output_rate) / MILLION


@dataclass(frozen=True)
class RequestEstimate:
    input_tokens: int
    input_basis: str
    body_bytes: int
    request_sha256: str
    cost_cny: Decimal


@dataclass(frozen=True)
class ModelProfile:
    requested: str
    allowed_versions: frozenset
    context_tokens: int | None
    max_input_tokens: int | None
    max_output_tokens: int | None
    thinking: str
    stream: bool
    tiers: tuple
    capability_source: str
    pricing_source: str
    known_input_tokens: dict[str, int]

    def request_payload(self, messages, output_cap):
        extra = {"enable_search": False}
        if self.thinking != "default":
            extra["enable_thinking"] = self.thinking == "on"
        payload = {"model": self.requested, "messages": messages, "response_format": {"type": "json_object"},
                   "stream": self.stream, "n": 1, "max_completion_tokens": output_cap, "extra_body": extra}
        if self.stream:
            payload["stream_options"] = {"include_usage": True}
        return payload

    def request_estimate(self, messages, output_cap):
        body = self.request_payload(messages, output_cap)
        body.update(body.pop("extra_body"))
        raw = canonical_json(body).encode()
        digest = sha(raw)
        known = self.known_input_tokens.get(digest)
        # One estimated token per UTF-8 byte of the complete body, with 10% and a framing buffer.
        projected = (len(raw) * 11 + 9) // 10 + 1024
        input_tokens = projected if known is None else known
        basis = "payload_bytes_with_margin" if known is None else "recorded_provider_usage"
        if self.max_output_tokens is not None and output_cap > self.max_output_tokens:
            raise ValueError("output_limit_exceeds_documented_model_cap")
        if ((self.max_input_tokens is not None and input_tokens > self.max_input_tokens)
                or (self.context_tokens is not None and input_tokens + output_cap > self.context_tokens)):
            raise ValueError("input_exceeds_conservative_context_prescreen")
        fee = self.cost(input_tokens, output_cap)
        if fee is None:
            raise ValueError("no_tariff_for_projected_input")
        return RequestEstimate(input_tokens, basis, len(raw), digest, fee)

    def cost(self, input_tokens, output_tokens, cached_tokens=None):
        tier = next((tier for tier in self.tiers
                     if tier.max_input_tokens is None or input_tokens <= tier.max_input_tokens), None)
        return tier.cost(input_tokens, output_tokens, cached_tokens) if tier else None

    def estimate(self, usage):
        if usage["input_tokens"] is None or usage["output_tokens"] is None:
            return None
        return self.cost(usage["input_tokens"], usage["output_tokens"], usage["cached_tokens"])


def optional_limit(entry, field):
    amount = entry.get(field)
    return None if amount is None else positive_integer(amount, field)


def load_profiles(raw, *, models=MODELS):
    if not isinstance(raw, dict) or raw.get("region") not in BASE_URLS or raw.get("currency") != "CNY":
        raise ValueError("Set a verified DashScope region and CNY price profile")
    verified = date.fromisoformat(raw.get("verified_on", ""))
    entries = raw.get("models")
    if not isinstance(entries, dict) or not set(models) <= entries.keys() <= set(MODELS):
        raise ValueError("The verified profile must cover every participating model ID")
    profiles = {}
    for name in models:
        entry = entries[name]
        context = optional_limit(entry, "context_tokens")
        prompt = optional_limit(entry, "max_input_tokens")
        output = optional_limit(entry, "max_output_tokens")
        thinking = entry.get("thinking", "default")
        stream = entry.get("stream", False)
        if ((context is not None and prompt is not None and prompt > context)
                or (context is not None and output is not None and output >= context)
                or thinking not in {"off", "on", "default"} or type(stream) is not bool
                or entry.get("json_mode") is False or entry.get("output_cap_includes_reasoning") is False):
            raise ValueError(f"Incompatible JSON mode, context or total output cap for {name}")
        versions = entry.get("documented_snapshots", [])
        if not isinstance(versions, list) or any(not label(item) or not item.startswith(name + "-") for item in versions):
            raise ValueError(f"Snapshot IDs must be documented versions of {name}")
        tiers = []
        previous = 0
        for row in entry.get("pricing_tiers", ()):
            limit = optional_limit(row, "max_input_tokens")
            input_rate = price(row.get("input"), "input")
            output_rate = price(row.get("output"), "output")
            cache_rate = None if row.get("cached_input") is None else price(row["cached_input"], "cached_input", allow_zero=True)
            if previous is None or (limit is not None and limit <= previous) or (cache_rate is not None and cache_rate > input_rate):
                raise ValueError(f"Invalid increasing tariff tiers for {name}")
            tiers.append(PriceTier(limit, input_rate, output_rate, cache_rate))
            previous = limit
        if not tiers or (previous is not None and prompt is not None and previous < prompt):
            raise ValueError(f"No verified tariff covering configured input for {name}")
        known = entry.get("known_input_tokens", {})
        if not isinstance(known, dict) or any(not REQUEST_HASH.fullmatch(digest) or count(amount) in {None, 0}
                                             for digest, amount in known.items()):
            raise ValueError(f"Invalid recorded provider usage for {name}")
        profiles[name] = ModelProfile(name, frozenset([name, *versions]), context, prompt, output, thinking, stream, tuple(tiers),
                                      official_source(entry.get("capability_source")),
                                      official_source(entry.get("pricing_source")), known)
    return raw["region"], verified.isoformat(), profiles


class RunBudget:
    def __init__(self, *, max_requests, max_output_tokens, limit_cny, max_retry_requests=0, clock=time.monotonic):
        self.max_requests = max_requests
        self.max_output_tokens = max_output_tokens
        self.limit_cny = limit_cny
        self.max_retry_requests = max_retry_requests
        self.retry_requests = 0
        self.requests = self.output_charged = 0
        self.charged = Decimal(0)
        self.known_cost = None
        self._stop_reason = None
        self._condition = Condition()
        self._clock = clock
        self._not_before = 0
        self._in_flight = {}
        self._peak_in_flight = 0

    @property
    def stop_reason(self):
        with self._condition:
            return self._stop_reason

    def stop(self, reason):
        with self._condition:
            if self._stop_reason is None:
                self._stop_reason = reason
                self._condition.notify_all()

    def defer(self, delay):
        with self._condition:
            if delay is None:
                self.stop("provider_retry_after_exceeds_limit")
            else:
                self._not_before = max(self._not_before, self._clock() + delay)
                self._condition.notify_all()

    def retry_available(self):
        with self._condition:
            return self._stop_reason is None and self.retry_requests < self.max_retry_requests

    def snapshot(self):
        with self._condition:
            return {"paid_requests_attempted": self.requests, "retry_requests": self.retry_requests,
                    "outputs_charged_or_reserved": self.output_charged,
                    "cost_charged_or_reserved_cny": str(self.charged),
                    "known_estimated_cost_cny": str(self.known_cost) if self.known_cost is not None else None,
                    "requests_in_flight": len(self._in_flight), "peak_requests_in_flight": self._peak_in_flight,
                    "stop_reason": self._stop_reason}

    def reserve(self, output, fee, *, retry=False):
        with self._condition:
            while True:
                if self._stop_reason:
                    raise ModelCallError(self._stop_reason)
                if retry and self.retry_requests >= self.max_retry_requests:
                    raise ModelCallError("retry_budget_exhausted")
                if self.requests >= self.max_requests:
                    self.stop("request_budget_exhausted")
                    raise ModelCallError(self._stop_reason)
                blocked = ("output_budget_exhausted" if self.output_charged + output > self.max_output_tokens else
                           "cost_budget_exhausted" if self.charged + fee > self.limit_cny else None)
                if blocked:
                    if not self._in_flight:
                        self.stop(blocked)
                        raise ModelCallError(self._stop_reason)
                    # In-flight estimates may be released when actual usage arrives.
                    self._condition.wait()
                    continue
                delay = self._not_before - self._clock()
                if delay > 0:
                    self._condition.wait(delay)
                    continue
                if retry and any(attempt[2] for attempt in self._in_flight.values()):
                    self._condition.wait()
                    continue
                self.requests += 1
                self.retry_requests += retry
                self.output_charged += output
                self.charged += fee
                self._in_flight[self.requests] = (output, fee, retry)
                self._peak_in_flight = max(self._peak_in_flight, len(self._in_flight))
                return self.requests

    def settle(self, ticket, *, actual_output=None, fee=None, partial_projection=None):
        with self._condition:
            output_cap, reserved_fee, _ = self._in_flight.pop(ticket)
            if actual_output is not None:
                self.output_charged += actual_output - output_cap
                if actual_output > output_cap:
                    self.stop("provider_exceeded_output_cap")
            if fee is not None:
                self.known_cost = (self.known_cost or Decimal(0)) + fee
                self.charged += fee - reserved_fee
            elif partial_projection is not None:
                self.charged += max(Decimal(0), partial_projection - reserved_fee)
            settled = self.charged - sum(attempt[1] for attempt in self._in_flight.values())
            if settled >= self.limit_cny:
                self.stop("cost_budget_exhausted")
            self._condition.notify_all()


def token_usage(response):
    usage = value(response, "usage")
    prompt = count(value(usage, "prompt_tokens"))
    output = count(value(usage, "completion_tokens"))
    cached = count(value(value(usage, "prompt_tokens_details"), "cached_tokens"))
    reasoning = count(value(value(usage, "completion_tokens_details"), "reasoning_tokens"))
    return {"input_tokens": prompt, "output_tokens": output,
            "cached_tokens": cached if prompt is None or cached is None or cached <= prompt else None,
            "reasoning_tokens": reasoning}


def retry_delay(error):
    header = error.response.headers.get("retry-after")
    if header:
        if re.fullmatch(r"[0-9]+(\.[0-9]+)?", header):
            delay = float(header)
            return max(2, delay) if delay <= 30 else None
        try:
            delay = parsedate_to_datetime(header).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError, OSError):
            return None
        return max(2, delay) if delay <= 30 else None
    return 2


def collect_stream(stream):
    """Keep final-answer deltas and usage only. Reasoning text is never concatenated."""
    answer = []
    model = usage = finish = None
    reasoning = tool_calls = refusal = False
    with stream as events:
        for event in events:
            if actual := value(event, "model"):
                model = actual if model in {None, actual} else "inconsistent_stream_models"
            if event_usage := value(event, "usage"):
                usage = event_usage
            for choice in (value(event, "choices") or ()):
                if value(choice, "index") != 0:
                    tool_calls = True
                    continue
                finish = value(choice, "finish_reason") or finish
                delta = value(choice, "delta")
                text = value(delta, "content")
                if isinstance(text, str):
                    answer.append(text)
                reasoning |= bool(value(delta, "reasoning_content"))
                refusal |= bool(value(delta, "refusal"))
                tool_calls |= bool(value(delta, "tool_calls"))
    return {"model": model, "usage": usage, "choices": [{"finish_reason": finish, "message": {
        "content": "".join(answer), "tool_calls": tool_calls, "refusal": refusal,
        "reasoning_content": "observed" if reasoning else None,
    }}]}


class DashScopeL2Backend(LiveModelBackend):
    def __init__(self, client, profile, budget, max_tokens, *, retries=1, clock=time.monotonic):
        self.client, self.profile, self.budget = client, profile, budget
        self.max_tokens, self.retries = max_tokens, retries
        self.clock = clock
        self.attempts = []
        self.failure = None
        self.answer = None

    def generate(self, messages):
        try:
            estimate = self.profile.request_estimate(messages, self.max_tokens)
        except ValueError as error:
            self.failure = str(error)
            raise ModelCallError(self.failure) from None
        payload = self.profile.request_payload(messages, self.max_tokens)
        for index in range(self.retries + 1):
            try:
                ticket = self.budget.reserve(self.max_tokens, estimate.cost_cny, retry=index > 0)
            except ModelCallError as error:
                self.failure = str(error)
                raise
            started = self.clock()
            row = {"attempt": index + 1, "requested_model": self.profile.requested, "actual_model": None,
                   "api_success": False, "http_status": None, "failure_reason": None, "finish_reason": None,
                   "usage": token_usage(None), "reasoning_observed": None, "provider_reported_thinking": None,
                   "thinking_config_mismatch": None,
                   "cost_cny": None, "projected_cost_cny": str(estimate.cost_cny),
                   "input_tokens_projected": estimate.input_tokens, "input_tokens_basis": estimate.input_basis,
                   "request_sha256": estimate.request_sha256, "request_body_bytes": estimate.body_bytes,
                   "reserved_output_tokens": self.max_tokens}
            self.attempts.append(row)
            delay = None
            stream_started = False
            try:
                response = self.client.chat.completions.create(**payload)
                if self.profile.stream:
                    stream_started = True
                    response = collect_stream(response)
            except APIStatusError as error:
                row["http_status"] = error.status_code
                row["failure_reason"] = f"http_{error.status_code}"
                code = label(error.code)
                row["provider_error_code"] = code
                throttled = code and code.lower() in {"rate_limit_exceeded", "throttling", "throttling.ratequota",
                                                       "throttling.ratelimit", "throttling.request"}
                if error.status_code in {401, 403}:
                    self.budget.stop("provider_authentication_or_permission_error")
                can_retry = (not stream_started and index < self.retries and self.budget.retry_available()
                             and error.status_code in TEMPORARY and (error.status_code != 429 or throttled))
                if (error.status_code == 429
                        or (error.status_code in TEMPORARY and error.response.headers.get("retry-after"))
                        or can_retry):
                    pause = retry_delay(error)
                    self.budget.defer(pause)
                    if pause is not None:
                        row["retry_after_seconds"] = pause
                    if can_retry:
                        delay = pause
            except APITimeoutError:
                row["failure_reason"] = "request_timeout"
            except APIConnectionError:
                row["failure_reason"] = "connection_error"
            except APIError:
                row["failure_reason"] = "provider_response_error"
            else:
                return self.handle_response(response, row)
            finally:
                row["elapsed_seconds"] = round(self.clock() - started, 6)
                self.settle_attempt(ticket, row)
            if delay is None:
                self.failure = row["failure_reason"]
                raise ModelCallError(self.failure) from None
        raise AssertionError("Unreachable request state")

    def handle_response(self, response, row):
        row.update(api_success=True, http_status=200, actual_model=label(value(response, "model")))
        row["usage"] = usage = token_usage(response)
        provider_thinking = value(response, "enable_thinking")
        if type(provider_thinking) is bool:
            row["provider_reported_thinking"] = provider_thinking
        choices = value(response, "choices") or ()
        choice = choices[0] if len(choices) == 1 else None
        message = value(choice, "message")
        row["finish_reason"] = label(value(choice, "finish_reason"))
        if isinstance(value(message, "reasoning_content"), str):
            row["reasoning_observed"] = bool(value(message, "reasoning_content"))
        elif usage["reasoning_tokens"] is not None:
            row["reasoning_observed"] = usage["reasoning_tokens"] > 0
        if self.profile.thinking != "default":
            if type(provider_thinking) is bool:
                row["thinking_config_mismatch"] = provider_thinking != (self.profile.thinking == "on")
            if self.profile.thinking == "off" and row["reasoning_observed"] is True:
                row["thinking_config_mismatch"] = True
        if row["actual_model"] not in self.profile.allowed_versions:
            self.budget.stop("unexpected_returned_model")
            row["failure_reason"] = self.failure = "unexpected_returned_model"
            raise ModelCallError(self.failure)
        answer = value(message, "content")
        if isinstance(answer, str) and answer.strip():
            self.answer = answer
        if row["finish_reason"] != "stop" or value(message, "tool_calls") or value(message, "refusal") or self.answer is None:
            row["failure_reason"] = self.failure = "incomplete_or_non_text_final_answer"
            raise ModelCallError(self.failure)
        return ModelReply(row["actual_model"], self.answer)

    def settle_attempt(self, ticket, row):
        usage = row["usage"]
        if row["actual_model"] not in self.profile.allowed_versions:
            self.budget.settle(ticket, actual_output=usage["output_tokens"])
            return
        partial_projection = None
        cost = None
        try:
            cost = self.profile.estimate(usage)
            row["cost_cny"] = str(cost) if cost is not None else None
            if cost is None and usage["input_tokens"] is not None:
                partial_projection = self.profile.cost(usage["input_tokens"], self.max_tokens)
                if partial_projection is None:
                    self.budget.stop("provider_usage_outside_configured_tariff")
        finally:
            self.budget.settle(ticket, actual_output=usage["output_tokens"], fee=cost,
                               partial_projection=partial_projection)
