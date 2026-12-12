from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Lock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from openai import APIStatusError

from paper_document import document_bytes, to_markdown
from paper_fulltext_parse_experiment import PARSE_L3, PARSE_SAMPLE
from paper_l2_analysis import VERSION, ModelCallError, prepare_l2, run_l2
from paper_l2_dashscope import DEEPSEEK_FLASH, FINAL_MODELS, MODELS, RunBudget, DashScopeL2Backend, load_profiles
from paper_fulltext_fetch import BASE, acquire
from paper_l2_model_experiment import (CHECKPOINT_NAME, DEFAULT_PROFILE, FINAL_PROFILE, FINAL_SELECTION, FLASH,
                                      MAX_OUTPUT_TOKENS, PRODUCTION_VALIDATION,
                                      REPORT_NAMES, atomic_json, compare, experiment_protocol, folded, load_options, observed_validation,
                                      preflight, prepare, safe_to_publish, save_checkpoint, selected_papers)
from paper_l2_content import V3
from paper_l2_protocol import NORMALIZED_V2, V2
from paper_signal_history import sha
from test_paper_l2_analysis import plan, sample_output, synthetic_document, target
from test_paper_l2_protocol import v2_output
from test_paper_fulltext_fetch import Clock, POLICY, Response, Session

REPO = Path(__file__).resolve().parents[1]
BASIS = "https://help.aliyun.com/zh/model-studio/models"
PRIVATE_PHRASE = "A private synthetic paragraph that should never appear in the comparison outputs. " * 4


def profile_settings(**changes):
    model = {"context_tokens": 400000, "max_input_tokens": 350000, "max_output_tokens": 8192,
             "thinking": "off", "json_mode": True, "output_cap_includes_reasoning": True,
             "capability_source": BASIS, "pricing_source": BASIS,
             "pricing_tiers": [{"max_input_tokens": 350000, "input": "2", "output": "6", "cached_input": "0.5"}],
             **changes}
    return {"region": "cn-beijing", "currency": "CNY", "verified_on": "2026-12-10",
            "models": {name: deepcopy(model) for name in MODELS}}


def provider_error(status, code="Overloaded", retry_after="2"):
    response = SimpleNamespace(status_code=status, headers={"retry-after": retry_after}, request=SimpleNamespace(headers={}),
                               history=[], next_request=None)
    return APIStatusError("Sensitive provider details", response=response, body={"code": code})


def successful(model, output, *, usage=None, finish="stop"):
    return {"model": model, "choices": [{"finish_reason": finish,
            "message": {"content": output, "reasoning_content": "PRIVATE REASONING NEVER PUBLISHED"}}], "usage": usage}


class Client:
    def __init__(self, callback, catalog=MODELS):
        self.callback = callback
        self.requests = []
        self.catalog_calls = 0
        self.catalog = catalog
        self.models = SimpleNamespace(list=self.list_models)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def list_models(self):
        self.catalog_calls += 1
        return SimpleNamespace(data=[SimpleNamespace(id=name) for name in self.catalog])

    def create(self, **params):
        self.requests.append(params)
        return self.callback(**params)

    def __enter__(self):
        return self

    def __exit__(self, *errors):
        return False


class DashScopeAdapterTests(TestCase):
    def setUp(self):
        row = target("2612.10944")
        self.request = prepare_l2(synthetic_document(row), row)
        self.answer = json.dumps(sample_output(self.request))

    def test_unknown_usage_stays_unknown_and_keeps_reservation(self):
        name = MODELS[0]
        profile = load_profiles(profile_settings())[2][name]
        client = Client(lambda **_: successful(name, self.answer))
        ledger = RunBudget(max_requests=1, max_output_tokens=2000, limit_cny=Decimal("10"))
        backend = DashScopeL2Backend(client, profile, ledger, 2000)
        result = run_l2(self.request, backend)
        self.assertEqual(result.status, "validated")
        self.assertEqual(set(backend.attempts[0]["usage"].values()), {None})
        self.assertIsNone(backend.attempts[0]["cost_cny"])
        self.assertEqual(ledger.output_charged, 2000)
        self.assertGreater(ledger.charged, 0)
        payload = client.requests[0]
        self.assertEqual(payload["extra_body"], {"enable_search": False, "enable_thinking": False})
        self.assertNotIn("tools", payload)
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["max_completion_tokens"], 2000)
        self.assertNotIn("max_tokens", payload)
        self.assertNotIn("PRIVATE REASONING", str(result.to_dict()))

    def test_retry_pool_is_bounded_and_bad_json_is_not_retried(self):
        name = MODELS[1]
        profile = load_profiles(profile_settings())[2][name]
        replies = iter([provider_error(503), successful(name, "{"), provider_error(503)])

        def complete(**_):
            response = next(replies)
            if isinstance(response, Exception):
                raise response
            return response

        client = Client(complete)
        clock = Clock()
        ledger = RunBudget(max_requests=4, max_output_tokens=10000, limit_cny=Decimal(6), max_retry_requests=1, clock=clock)
        sleep = []

        def wait_for_cooldown(delay):
            sleep.append(delay)
            clock.sleep(delay)

        backend = DashScopeL2Backend(client, profile, ledger, 2000)
        with patch.object(ledger._condition, "wait", side_effect=wait_for_cooldown):
            result = run_l2(self.request, backend)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.reason, "Invalid L2 model JSON")
        self.assertEqual([item["http_status"] for item in backend.attempts], [503, 200])
        self.assertEqual(ledger.retry_requests, 1)
        self.assertEqual(sleep, [2])
        next_call = DashScopeL2Backend(client, profile, ledger, 2000)
        run_l2(self.request, next_call)
        self.assertEqual(len(next_call.attempts), 1)
        self.assertEqual(len(client.requests), 3)

    def test_usage_and_cached_fee_and_model_mismatch(self):
        name = MODELS[2]
        profile = load_profiles(profile_settings())[2][name]
        usage = {"prompt_tokens": 1000, "completion_tokens": 100,
                 "prompt_tokens_details": {"cached_tokens": 800},
                 "completion_tokens_details": {"reasoning_tokens": 30}}
        client = Client(lambda **_: successful(name, self.answer, usage=usage))
        ledger = RunBudget(max_requests=2, max_output_tokens=4000, limit_cny=Decimal("10"))
        backend = DashScopeL2Backend(client, profile, ledger, 2000)
        self.assertEqual(run_l2(self.request, backend).status, "validated")
        self.assertEqual(backend.attempts[0]["usage"]["reasoning_tokens"], 30)
        self.assertEqual(Decimal(backend.attempts[0]["cost_cny"]), Decimal("0.0014"))
        self.assertEqual(ledger.output_charged, 100)
        mismatch = Client(lambda **_: successful("another-model", self.answer))
        backend = DashScopeL2Backend(mismatch, profile, ledger, 2000)
        self.assertEqual(run_l2(self.request, backend).status, "failed")
        self.assertEqual(ledger.stop_reason, "unexpected_returned_model")

    def test_retry_after_is_shared_across_models_even_when_throttled_task_cannot_retry(self):
        profiles = load_profiles(profile_settings())[2]
        clock = Clock()
        ledger = RunBudget(max_requests=2, max_output_tokens=4000, limit_cny=Decimal(10), clock=clock)

        def complete(**params):
            if params["model"] == MODELS[0]:
                raise provider_error(429, "Throttling.RateQuota", retry_after="7")
            self.assertEqual(clock(), 107)
            return successful(params["model"], self.answer)

        client = Client(complete)
        first = DashScopeL2Backend(client, profiles[MODELS[0]], ledger, 2000)
        self.assertEqual(run_l2(self.request, first).status, "failed")
        self.assertEqual(first.attempts[0]["retry_after_seconds"], 7)
        second = DashScopeL2Backend(client, profiles[MODELS[1]], ledger, 2000)
        with patch.object(ledger._condition, "wait", side_effect=clock.sleep) as wait:
            self.assertEqual(run_l2(self.request, second).status, "validated")
        wait.assert_called_once_with(7)
        self.assertEqual(ledger.retry_requests, 0)

    def test_long_retry_after_stops_all_models_without_new_attempts(self):
        name = MODELS[0]
        profile = load_profiles(profile_settings())[2][name]
        ledger = RunBudget(max_requests=3, max_output_tokens=6000, limit_cny=Decimal(10), max_retry_requests=1)

        def complete(**_):
            raise provider_error(429, "Throttling.RateQuota", retry_after="31")

        client = Client(complete)
        for _ in range(2):
            self.assertEqual(run_l2(self.request, DashScopeL2Backend(client, profile, ledger, 2000)).status, "failed")
        self.assertEqual(ledger.stop_reason, "provider_retry_after_exceeds_limit")
        self.assertEqual(len(client.requests), 1)

    def test_eligible_throttle_retries_once_after_http_date(self):
        name = MODELS[0]
        profile = load_profiles(profile_settings())[2][name]
        clock = Clock()
        ledger = RunBudget(max_requests=2, max_output_tokens=4000, limit_cny=Decimal(10),
                           max_retry_requests=1, clock=clock)

        def complete(**_):
            if clock() == 100:
                raise provider_error(429, "Throttling.RateQuota", retry_after="Thu, 01 Jan 1970 00:00:07 GMT")
            return successful(name, self.answer)

        backend = DashScopeL2Backend(Client(complete), profile, ledger, 2000)
        with (patch("paper_l2_dashscope.time.time", return_value=2),
              patch.object(ledger._condition, "wait", side_effect=clock.sleep) as wait):
            self.assertEqual(run_l2(self.request, backend).status, "validated")
        wait.assert_called_once_with(5)
        self.assertEqual([attempt["http_status"] for attempt in backend.attempts], [429, 200])
        self.assertEqual(ledger.retry_requests, 1)

    def test_stream_reads_only_final_answer_and_usage(self):
        name = MODELS[0]
        profile = load_profiles(profile_settings(thinking="on", stream=True))[2][name]
        events = [{"model": name, "choices": [{"index": 0, "delta": {"reasoning_content": "PRIVATE SECRET THOUGHT"}}]},
                  {"model": name, "choices": [{"index": 0, "delta": {"content": self.answer[:50]}}]},
                  {"model": name, "choices": [{"index": 0, "delta": {"content": self.answer[50:]}, "finish_reason": "stop"}]},
                  {"model": name, "choices": [], "usage": {"prompt_tokens": 30, "completion_tokens": 20}}]

        class Stream:
            def __enter__(self):
                return iter(events)

            def __exit__(self, *errors):
                return False

        client = Client(lambda **_: Stream())
        ledger = RunBudget(max_requests=1, max_output_tokens=2000, limit_cny=Decimal("10"))
        backend = DashScopeL2Backend(client, profile, ledger, 2000)
        result = run_l2(self.request, backend)
        self.assertEqual(result.status, "validated")
        self.assertTrue(backend.attempts[0]["reasoning_observed"])
        self.assertTrue(client.requests[0]["stream_options"]["include_usage"])
        self.assertNotIn("PRIVATE SECRET THOUGHT", str(backend.attempts) + str(result.to_dict()))

    def test_preflight_refuses_unknown_pricing_and_excess_input_or_cost(self):
        profile = profile_settings()
        profile["models"][MODELS[0]]["pricing_tiers"] = []
        with self.assertRaisesRegex(ValueError, "tariff"):
            load_profiles(profile)
        profiles = load_profiles(profile_settings())[2]
        entries = [(None, self.request, "")]
        self.assertEqual(preflight(entries, profiles, 2000, 2, Decimal(".01"))["status"], "cost_preflight_refused")
        small = load_profiles(profile_settings(max_input_tokens=5000))[2]
        with self.assertRaisesRegex(ValueError, "context_prescreen"):
            preflight(entries, small, 2000, 2, Decimal(10))

    def test_default_profile_prices_and_smoke_with_observed_document_sizes(self):
        args = SimpleNamespace(mode="smoke", max_cost_cny="30", max_output_tokens=32_768, run_id="smoke",
                               concurrency_per_model=None)
        with patch.dict("os.environ", {"L2_DASHSCOPE_PROFILE": ""}):
            region, _, profiles = load_options(args)
            with self.assertRaisesRegex(ValueError, r"\[1, 32768\]"):
                load_options(SimpleNamespace(mode="smoke", max_cost_cny="30", max_output_tokens=32_769, run_id="smoke",
                                             concurrency_per_model=2))
            for slots in (0, 4, 1.5, True):
                with self.subTest(slots=slots), self.assertRaisesRegex(ValueError, "concurrency_per_model"):
                    load_options(SimpleNamespace(mode="smoke", max_cost_cny="30", max_output_tokens=32_768, run_id="smoke",
                                                 concurrency_per_model=slots))
        self.assertEqual(args.concurrency_per_model, 2)
        self.assertEqual(region, "cn-beijing")
        self.assertIsNone(profiles[MODELS[0]].context_tokens)
        self.assertEqual(profiles[MODELS[0]].cost(1_000_000, 1_000_000), Decimal("3.5"))
        self.assertEqual(profiles[MODELS[1]].cost(256000, 1000), Decimal("0.520"))
        self.assertEqual(profiles[MODELS[1]].cost(256001, 1000), Decimal("1.560006"))
        self.assertEqual(profiles[MODELS[2]].cost(1_000_000, 1_000_000), Decimal(40))
        entries = [(None, replace(self.request, user_message=self.request.user_message + "x" * size), "")
                   for size in (187246, 82200)]
        estimate = preflight(entries, profiles, args.max_output_tokens, 2, Decimal(30))
        self.assertEqual(estimate["status"], "ready")
        self.assertFalse(estimate["strict_cost_upper_bound"])
        self.assertEqual(estimate["input_projection_counts"], {"payload_bytes_with_margin": 6})

    def test_verified_lower_model_limit_still_rejects_request_before_inference(self):
        name = MODELS[0]
        profile = load_profiles(profile_settings(max_output_tokens=16_384))[2][name]
        client = Client(lambda **_: self.fail("model request above the configured cap"))
        ledger = RunBudget(max_requests=1, max_output_tokens=MAX_OUTPUT_TOKENS, limit_cny=Decimal(30))
        backend = DashScopeL2Backend(client, profile, ledger, MAX_OUTPUT_TOKENS)
        self.assertEqual(run_l2(self.request, backend).status, "failed")
        self.assertEqual(backend.failure, "output_limit_exceeds_documented_model_cap")
        self.assertEqual(ledger.requests, 0)

    def test_known_tokens_are_preferred_only_for_the_exact_request_fingerprint(self):
        settings = json.loads(DEFAULT_PROFILE.read_bytes())
        name = MODELS[0]
        original = load_profiles(settings)[2][name].request_estimate(self.request.messages(), 2000)
        settings["models"][name]["known_input_tokens"] = {original.request_sha256: 4321}
        profile = load_profiles(settings)[2][name]
        known = profile.request_estimate(self.request.messages(), 2000)
        self.assertEqual((known.input_tokens, known.input_basis), (4321, "recorded_provider_usage"))
        self.assertEqual(known.cost_cny, profile.cost(4321, 2000))
        self.assertEqual(profile.request_estimate(self.request.messages(), 2001).input_basis, "payload_bytes_with_margin")
        # Retry reserves are informational during preflight.
        profiles = load_profiles(settings)[2]
        estimate = preflight([(None, self.request, "")], profiles, 2000, 2, Decimal(30))
        primary = Decimal(estimate["primary_cost_estimate_cny"])
        revised = preflight([(None, self.request, "")], profiles, 2000, 2, primary)
        self.assertEqual(revised["status"], "ready")
        self.assertGreater(Decimal(revised["cost_estimate_with_retry_pool_cny"]), primary)

    def test_above_projection_uses_real_usage_then_stops_only_at_budget(self):
        name = MODELS[2]
        settings = json.loads(DEFAULT_PROFILE.read_bytes())
        settings["models"][name]["stream"] = False
        profile = load_profiles(settings)[2][name]
        estimate = profile.request_estimate(self.request.messages(), 2000)
        usage = {"prompt_tokens": estimate.input_tokens * 2, "completion_tokens": 100}
        real_cost = profile.cost(usage["prompt_tokens"], usage["completion_tokens"])
        self.assertGreater(real_cost, estimate.cost_cny)
        limit = real_cost + estimate.cost_cny + Decimal("0.000001")
        ledger = RunBudget(max_requests=3, max_output_tokens=6000, limit_cny=limit)
        client = Client(lambda **_: successful(name, self.answer, usage=usage))
        for step in range(2):
            backend = DashScopeL2Backend(client, profile, ledger, 2000)
            self.assertEqual(run_l2(self.request, backend).status, "validated")
            self.assertEqual(ledger.charged, real_cost * (step + 1))
            self.assertEqual(ledger.stop_reason, "cost_budget_exhausted" if step else None)
        backend = DashScopeL2Backend(client, profile, ledger, 2000)
        self.assertEqual(run_l2(self.request, backend).status, "failed")
        self.assertEqual(len(client.requests), 2)

    def test_observed_evidence_counts_invalid_block_even_when_json_schema_passes(self):
        analysis = sample_output(self.request)
        analysis["analysis"]["experiments"]["key_results"][0]["block_ids"] = ["b999999"]
        metrics = observed_validation(json.dumps(analysis), self.request.block_ids)
        self.assertTrue(metrics["schema_valid"])
        self.assertEqual(metrics["citation_total"] - metrics["citation_valid"], 1)
        self.assertFalse(observed_validation("{", self.request.block_ids)["schema_valid"])
        self.assertIsNone(observed_validation(None, self.request.block_ids)["schema_valid"])

    def test_truncated_final_answer_never_retries_or_becomes_an_l2_result(self):
        name = MODELS[0]
        profile = load_profiles(profile_settings())[2][name]
        client = Client(lambda **_: successful(name, self.answer, finish="length"))
        ledger = RunBudget(max_requests=3, max_output_tokens=6000, limit_cny=Decimal(10), max_retry_requests=2)
        backend = DashScopeL2Backend(client, profile, ledger, 2000)
        self.assertEqual(run_l2(self.request, backend).status, "failed")
        self.assertEqual(backend.failure, "incomplete_or_non_text_final_answer")
        self.assertEqual(backend.attempts[0]["finish_reason"], "length")
        self.assertEqual(len(client.requests), 1)

    def test_publication_guard_detects_folded_long_verbatim_passage(self):
        self.assertFalse(safe_to_publish({"text": "Prefix " + PRIVATE_PHRASE.upper()}, folded(PRIVATE_PHRASE)))
        self.assertTrue(safe_to_publish({"text": "概述。"}, folded(PRIVATE_PHRASE)))


class ConcurrentBudgetTests(TestCase):
    def test_reservations_wait_for_actual_cost_or_output_to_release_capacity(self):
        for max_output, cost_limit in ((10, 100), (100, 10)):
            with self.subTest(max_output=max_output, cost_limit=cost_limit):
                ledger = RunBudget(max_requests=2, max_output_tokens=max_output, limit_cny=Decimal(cost_limit))
                first = ledger.reserve(7, Decimal(7))
                waiting = Event()
                original_wait = ledger._condition.wait

                def notify_waiting(timeout=None):
                    waiting.set()
                    return original_wait(timeout)

                with (patch.object(ledger._condition, "wait", side_effect=notify_waiting),
                      ThreadPoolExecutor(1) as pool):
                    second = pool.submit(ledger.reserve, 7, Decimal(7))
                    try:
                        self.assertTrue(waiting.wait(5))
                        self.assertEqual(ledger.snapshot()["paid_requests_attempted"], 1)
                    finally:
                        ledger.settle(first, actual_output=1, fee=Decimal(1))
                    ledger.settle(second.result(timeout=5), actual_output=2, fee=Decimal(2))
                summary = ledger.snapshot()
                self.assertEqual(summary["outputs_charged_or_reserved"], 3)
                self.assertEqual(summary["known_estimated_cost_cny"], "3")
                self.assertEqual(summary["peak_requests_in_flight"], 1)
                self.assertIsNone(summary["stop_reason"])

    def test_concurrent_request_cap_and_retry_pool_cannot_be_overbooked(self):
        for is_retry in (True, False):
            with self.subTest(is_retry=is_retry):
                ledger = RunBudget(max_requests=2, max_output_tokens=10, limit_cny=Decimal(10), max_retry_requests=1)
                barrier = Barrier(6)

                def reserve():
                    barrier.wait(5)
                    try:
                        return ledger.reserve(1, Decimal(1), retry=is_retry)
                    except ModelCallError as error:
                        return str(error)

                with ThreadPoolExecutor(6) as pool:
                    results = list(pool.map(lambda _: reserve(), range(6)))
                limit = 1 if is_retry else 2
                self.assertCountEqual([row for row in results if isinstance(row, int)], range(1, limit + 1))
                reason = "retry_budget_exhausted" if is_retry else "request_budget_exhausted"
                self.assertEqual(results.count(reason), 6 - limit)
                self.assertEqual(ledger.retry_requests, int(is_retry))
                for ticket in range(1, limit + 1):
                    ledger.settle(ticket, actual_output=1, fee=Decimal(1))

    def test_retries_from_different_models_take_turns_and_inflight_overrun_is_recorded(self):
        ledger = RunBudget(max_requests=4, max_output_tokens=20, limit_cny=Decimal(10), max_retry_requests=2)
        primary = ledger.reserve(5, Decimal(4))
        retry = ledger.reserve(5, Decimal(4), retry=True)
        waiting = Event()
        original_wait = ledger._condition.wait

        def notify_waiting(timeout=None):
            waiting.set()
            return original_wait(timeout)

        with (patch.object(ledger._condition, "wait", side_effect=notify_waiting), ThreadPoolExecutor(1) as pool):
            other_retry = pool.submit(ledger.reserve, 5, Decimal(1), retry=True)
            try:
                self.assertTrue(waiting.wait(5))
                self.assertEqual(ledger.retry_requests, 1)
            finally:
                ledger.settle(primary, actual_output=4, fee=Decimal(11))
            with self.assertRaisesRegex(ModelCallError, "cost_budget_exhausted"):
                other_retry.result(timeout=5)
        ledger.settle(retry, actual_output=3, fee=Decimal(3))
        summary = ledger.snapshot()
        self.assertEqual(summary["known_estimated_cost_cny"], "14")
        self.assertEqual(summary["peak_requests_in_flight"], 2)
        self.assertEqual(summary["requests_in_flight"], 0)
        self.assertEqual(summary["paid_requests_attempted"], 2)


def fixed_test_plan():
    rows = [target(identifier[:-2], position=index) for index, (identifier, _) in enumerate(PARSE_SAMPLE)]
    rows.extend(target(f"2612.{20000 + position}", position=position) for position in range(len(rows), 30))
    fixed = plan(rows, [row for row in rows if row["id"] + "v1" in PARSE_L3])
    fixed.update(code_sha="b" * 40, provenance={"archive_ref": "a" * 40})
    return fixed


def create_prepared(root, mode):
    fixed = fixed_test_plan()
    cache = root / "cache"
    cache.mkdir(mode=0o700)
    output_rows, by_id = [], {}
    abstracts = {}
    protocol = experiment_protocol(mode)
    for row in selected_papers(fixed, mode):
        document = synthetic_document(row)
        document["blocks"][0]["content"] += PRIVATE_PHRASE
        folder = cache / "parse-comparison" / f"{row['id']}v{row['version']}"
        folder.mkdir(parents=True, mode=0o700)
        data = document_bytes(document)
        markdown = to_markdown(document)
        (folder / "paper_document.json").write_bytes(data)
        (folder / "paper.md").write_text(markdown)
        abstract = "synthetic abstract" if protocol == V3 else None
        if abstract:
            abstracts[f"{row['id']}v{row['version']}"] = abstract
        request = prepare_l2(document, row, markdown=markdown, protocol=protocol, archive_abstract=abstract)
        by_id[row["id"]] = request
        output_rows.append({"id": row["id"], "version": row["version"], "status": "parsed",
                            "source_sha256": document["source_sha256"], "paper_document_sha256": sha(data),
                            "markdown_sha256": sha(markdown.encode())})
    prepared = {"mode": mode, "run_id": "comparison", "plan": fixed, "parsed": {"papers": output_rows}, "arxiv_budget": {}}
    if abstracts:
        prepared["archive_abstracts"] = abstracts
    (cache / "prepared.json").write_text(json.dumps(prepared))
    return SimpleNamespace(mode=mode, run_id="comparison", output_dir=root / "reports", cache_dir=cache,
                           max_output_tokens=3000, max_cost_cny=Decimal(30), concurrency_per_model=None), by_id


class ComparisonTests(TestCase):
    def test_concurrent_results_checkpoint_before_other_tasks_finish_and_isolate_exception(self):
        profiles = load_profiles(profile_settings())
        with TemporaryDirectory() as directory:
            args, prepared = create_prepared(Path(directory), "smoke")
            first_id, second_id = prepared
            first_finished = Event()
            release = Event()
            all_started = Barrier(6)
            lock = Lock()
            active = {name: 0 for name in MODELS}
            peaks = dict(active)

            def complete(**params):
                name = params["model"]
                paper_id = json.loads(params["messages"][1]["content"])["paper"]["id"]
                with lock:
                    active[name] += 1
                    peaks[name] = max(peaks[name], active[name])
                try:
                    all_started.wait(5)
                    if (paper_id, name) != (second_id, MODELS[2]) and not release.wait(5):
                        raise RuntimeError("test release timed out")
                    if (paper_id, name) == (first_id, MODELS[0]):
                        raise RuntimeError(PRIVATE_PHRASE)
                    usage = {"prompt_tokens": 30, "completion_tokens": 20}
                    return successful(name, json.dumps(v2_output(prepared[paper_id])), usage=usage)
                finally:
                    with lock:
                        active[name] -= 1

            def checkpoint(*params):
                save_checkpoint(*params)
                if params[1]["task_counts"]["completed"] == 1:
                    first_finished.set()

            client, logs = Client(complete), StringIO()
            with (patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}),
                  patch("paper_l2_model_experiment.save_checkpoint", side_effect=checkpoint),
                  redirect_stdout(logs), ThreadPoolExecutor(1) as pool):
                experiment = pool.submit(compare, args, profiles, client_factory=lambda *_: client)
                try:
                    self.assertTrue(first_finished.wait(5))
                    self.assertEqual(peaks, dict.fromkeys(MODELS, 2))
                    partial = json.loads((args.output_dir / CHECKPOINT_NAME).read_bytes())
                    self.assertFalse(partial["experiment_summary"]["comparison_complete"])
                    self.assertEqual(partial["experiment_summary"]["task_counts"],
                                     {"completed": 1, "running": 5, "failed": 0, "not_executed": 0})
                    self.assertEqual(partial["l2_results"][-1]["task_state"], "completed")
                    alias = partial["l2_results"][-1]["alias"]
                    self.assertEqual(partial["model_metrics"][alias]["published"], 1)
                    self.assertFalse((args.output_dir / "l3_selection_comparison.json").exists())
                finally:
                    release.set()
                report = experiment.result(timeout=5)
            self.assertTrue(report["comparison_complete"])
            self.assertEqual(report["task_counts"], {"completed": 5, "failed": 1, "running": 0, "not_executed": 0})
            self.assertEqual(report["peak_requests_in_flight"], 6)
            self.assertEqual(report["requests_in_flight"], 0)
            final = json.loads((args.output_dir / CHECKPOINT_NAME).read_bytes())
            results = final["l2_results"]
            self.assertEqual([(row["paper"]["id"], row["model"]) for row in results],
                             [(paper_id, model) for paper_id in prepared for model in MODELS])
            self.assertEqual(results[0]["reason"], "task_exception")
            self.assertEqual(len(results[0]["attempts"]), 1)
            self.assertNotIn(PRIVATE_PHRASE, str(final) + logs.getvalue())
            lines = logs.getvalue().splitlines()
            self.assertEqual(len(lines), 6)
            self.assertIn(f"L2 1/6 | {MODELS[2]} {second_id}v1 | validated", lines[0])
            self.assertIn('"known_total":30', lines[0])
            self.assertIn("cumulative_estimated_cny=", lines[0])

    def test_stop_drains_inflight_and_does_not_publish_partial_comparisons(self):
        profiles = load_profiles(profile_settings())
        with TemporaryDirectory() as directory:
            args, prepared = create_prepared(Path(directory), "smoke")
            args.concurrency_per_model = 1
            all_started = Barrier(3)
            stopped = Event()

            def complete(**params):
                paper_id = json.loads(params["messages"][1]["content"])["paper"]["id"]
                all_started.wait(5)
                if params["model"] == MODELS[0]:
                    raise provider_error(401)
                if not stopped.wait(5):
                    raise RuntimeError("test stop timed out")
                return successful(params["model"], json.dumps(v2_output(prepared[paper_id])))

            def checkpoint(*params):
                save_checkpoint(*params)
                if params[1]["task_counts"]["failed"] == 1:
                    stopped.set()

            client = Client(complete)
            with (patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}),
                  patch("paper_l2_model_experiment.save_checkpoint", side_effect=checkpoint)):
                report = compare(args, profiles, client_factory=lambda *_: client)
            self.assertFalse(report["comparison_complete"])
            self.assertEqual(report["stop_reason"], "provider_authentication_or_permission_error")
            self.assertEqual(report["task_counts"], {"completed": 2, "failed": 1, "running": 0, "not_executed": 3})
            self.assertEqual(report["requests_in_flight"], 0)
            self.assertEqual(len(client.requests), 3)
            self.assertEqual({path.name for path in args.output_dir.iterdir()},
                             {*REPORT_NAMES[:3], CHECKPOINT_NAME, "model_mapping.json"})
            results = json.loads((args.output_dir / "l2_results.json").read_bytes())
            self.assertTrue(all(row["reason"] == report["stop_reason"] and not row["attempts"] for row in results[3:]))

    def test_atomic_checkpoint_keeps_previous_snapshot_after_interrupted_write(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / CHECKPOINT_NAME
            atomic_json(path, {"completed": 1})

            def interrupted(_payload, stream, **_options):
                stream.write('{"completed": ')
                raise OSError("test write failure")

            with patch("paper_l2_model_experiment.json.dump", side_effect=interrupted), self.assertRaises(OSError):
                atomic_json(path, {"completed": 2})
            self.assertEqual(json.loads(path.read_bytes()), {"completed": 1})
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_prepare_smoke_uses_existing_fetch_and_parser_for_only_two_papers(self):
        rows = [target(identifier[:-2], position=index) for index, (identifier, _) in enumerate(PARSE_SAMPLE)]
        fixed = plan(rows, [row for row in rows if row["id"] + "v1" in PARSE_L3])
        provenance = {"archive_files": {}}
        fixed.update(code_sha="b" * 40, provenance=provenance)
        sample = selected_papers(fixed, "smoke")
        clock = Clock()
        body = (b'<article class="ltx_document"><h1>Synthetic paper</h1>'
                b'<section><h2>Method</h2><p>Synthetic experimental details.</p></section></article>')
        session = Session(clock, [Response(POLICY, mime="text/plain"), *[
            Response(body, headers={"Link": f"<{BASE}/abs/{row['id']}>; rel=canonical"}) for row in sample
        ]])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            args = SimpleNamespace(cache_dir=root / "cache", mode="smoke", run_id="smoke-prepare",
                                   archive_dir=root / "archive")

            def mock_acquire(targets, **kwargs):
                return acquire(targets, **kwargs, clock=clock, sleep=clock.sleep,
                               gate_path=root / "gate", session_factory=lambda: session)

            with (patch("paper_l2_model_experiment.prepare_fixed_plan", return_value=(fixed, {}, provenance)),
                  patch("paper_l2_model_experiment.attach_pinned_abstracts", side_effect=lambda targets, *_: targets),
                  patch("paper_l2_model_experiment.acquire", side_effect=mock_acquire)):
                prepare(args)
            parsed = json.loads((args.cache_dir / "prepared.json").read_bytes())["parsed"]
            self.assertEqual(parsed["parsed"], 2)
            self.assertEqual([row["id"] for row in parsed["papers"]], [row["id"] for row in sample])
            self.assertEqual(len(session.calls), 3)

    def test_fixed_modes_share_exact_input_and_only_export_allowed_files(self):
        profiles = load_profiles(profile_settings(max_output_tokens=32_768, thinking="default"))
        for mode, papers, output_budget in (("smoke", 2, 262_144), ("full", 10, 1_081_344), ("regression", 3, 393_216)):
            with self.subTest(mode=mode), TemporaryDirectory() as directory:
                root = Path(directory)
                args, prepared = create_prepared(root, mode)
                args.max_output_tokens = MAX_OUTPUT_TOKENS

                def complete(**params):
                    request = prepared[json.loads(params["messages"][1]["content"])["paper"]["id"]]
                    answer = v2_output(request)
                    answer["overview"]["recommendation"]["text"] = f"建议复查。{params['model']}"
                    return successful(params["model"], json.dumps(answer))

                client = Client(complete)
                with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "never-expose-this-key"}):
                    report = compare(args, profiles, client_factory=lambda *_: client)
                self.assertEqual(report["published_analyses"], papers * 3)
                self.assertEqual(len(client.requests), papers * 3)
                self.assertEqual(client.catalog_calls, 1)
                self.assertEqual(report["config"]["max_run_output_tokens"], output_budget)
                self.assertEqual(report["config"]["max_cost_cny"], "30")
                self.assertEqual(report["analysis_protocol"]["model_output_schema_version"], V2)
                if mode == "regression":
                    self.assertEqual(list(prepared), ["2612.11656", "2612.10741", "2612.09794"])
                for request in client.requests:
                    self.assertEqual(request["max_completion_tokens"], 32_768)
                    self.assertNotIn("enable_thinking", request["extra_body"])
                for paper_id in prepared:
                    trio = [row for row in client.requests
                            if json.loads(row["messages"][1]["content"])["paper"]["id"] == paper_id]
                    self.assertCountEqual([item["model"] for item in trio], MODELS)
                    self.assertTrue(all(item["messages"] == trio[0]["messages"] for item in trio))
                output = args.output_dir
                self.assertEqual({path.name for path in output.iterdir()},
                                 {*REPORT_NAMES, CHECKPOINT_NAME, "review.md", "model_mapping.json"})
                results = json.loads((output / "l2_results.json").read_bytes())
                self.assertTrue(all(row["response"]["schema_version"] == NORMALIZED_V2 for row in results))
                self.assertEqual([(row["paper"]["id"], row["model"]) for row in results],
                                 [(paper_id, name) for paper_id in prepared for name in MODELS])
                for artifact in output.iterdir():
                    contents = artifact.read_text()
                    self.assertNotIn(PRIVATE_PHRASE.strip(), contents)
                    self.assertNotIn("PRIVATE REASONING", contents)
                    self.assertNotIn("never-expose-this-key", contents)
                review = (output / "review.md").read_text()
                self.assertTrue(all(name not in review for name in MODELS))
                selections = json.loads((output / "l3_selection_comparison.json").read_bytes())
                self.assertEqual(len(selections), 3)
                self.assertTrue(all(row["automatic"] for row in selections.values()))
                self.assertFalse((args.cache_dir / "acquisition_state.json").exists())

    def test_account_catalog_and_preflight_fail_closed_before_inference(self):
        profiles = load_profiles(profile_settings())
        with TemporaryDirectory() as directory:
            args, _ = create_prepared(Path(directory), "smoke")
            args.max_cost_cny = Decimal("0.001")
            no_inference = Client(lambda **_: self.fail("paid call"), catalog=MODELS[:-1])
            with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}):
                report = compare(args, profiles, client_factory=lambda *_: no_inference)
                self.assertEqual(report["preflight"]["status"], "cost_preflight_refused")
                self.assertEqual(no_inference.catalog_calls, 0)
                args.max_cost_cny = Decimal(30)
                args.output_dir = args.output_dir.with_name("again")
                report = compare(args, profiles, client_factory=lambda *_: no_inference)
                self.assertEqual(report["preflight"]["status"], "required_exact_model_not_in_region_catalog")
                self.assertEqual(no_inference.catalog_calls, 1)
                self.assertFalse(no_inference.requests)

    def test_regression_reports_distinct_validation_stages_and_excludes_failed_results_from_l3(self):
        profiles = load_profiles(profile_settings())
        with TemporaryDirectory() as directory:
            args, prepared = create_prepared(Path(directory), "regression")
            test_id = "2612.10741"
            raw_key = "private-provider-value"

            def complete(**params):
                model = params["model"]
                paper_id = json.loads(params["messages"][1]["content"])["paper"]["id"]
                answer = v2_output(prepared[paper_id])
                if paper_id == test_id:
                    if model == MODELS[0]:
                        del answer["analysis"]["method"]
                        del answer["overview"]["research_types"]
                        answer[raw_key] = PRIVATE_PHRASE
                    elif model == MODELS[1]:
                        answer["overview"]["contribution"]["block_ids"] = ["b123456"]
                    else:
                        return successful(model, '{"' + raw_key + '":')
                return successful(model, json.dumps(answer))

            client = Client(complete)
            with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}):
                report = compare(args, profiles, client_factory=lambda *_: client)
            self.assertTrue(report["comparison_complete"])
            self.assertEqual(report["published_analyses"], 6)
            self.assertEqual(len(client.requests), 9)
            metrics = report["validation"]
            self.assertEqual(metrics["first_json_parse_pass_rate"], 8 / 9)
            self.assertEqual(metrics["first_schema_pass_rate"], 7 / 9)
            self.assertEqual(metrics["post_normalization_full_validation_pass_rate"], 6 / 9)
            self.assertEqual(metrics["core_content_complete_rate"], 7 / 9)
            self.assertEqual(metrics["citations_total"] - metrics["citations_valid"], 1)
            self.assertEqual(metrics["validation_failure_counts"],
                             {"additionalProperties": 1, "block_id": 1, "json": 1, "required": 2})
            archive = (args.output_dir / "l2_results.json").read_text()
            self.assertNotIn(raw_key, archive)
            self.assertNotIn(PRIVATE_PHRASE, archive)
            self.assertNotIn("b123456", archive)
            decisions = json.loads((args.output_dir / "l3_selection_comparison.json").read_bytes())
            self.assertTrue(all({row["id"] for row in model["automatic"]} == set(prepared) - {test_id}
                                for model in decisions.values()))

    def test_three_models_report_raw_validation_and_kind_repairs_separately(self):
        profiles = load_profiles(profile_settings())
        with TemporaryDirectory() as directory:
            args, prepared = create_prepared(Path(directory), "smoke")

            def complete(**params):
                paper_id = json.loads(params["messages"][1]["content"])["paper"]["id"]
                answer = sample_output(prepared[paper_id])
                if paper_id == "2612.11656":
                    answer["analysis"]["evidence_and_limitations"]["demonstrated"]["items"][0]["kind"] = "Fact"
                elif params["model"] == MODELS[0]:
                    answer["overview"]["contribution"].update(kind="Analysis", block_ids=["b999999"])
                elif params["model"] == MODELS[1]:
                    answer["overview"]["contribution"]["kind"] = PRIVATE_PHRASE
                return successful(params["model"], json.dumps(answer))

            client = Client(complete)
            with (patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}),
                  patch("paper_l2_model_experiment.EXPERIMENT_PROTOCOL", VERSION)):
                report = compare(args, profiles, client_factory=lambda *_: client)
            self.assertEqual(report["published_analyses"], 5)
            self.assertEqual(len(client.requests), 6)
            results = json.loads((args.output_dir / "l2_results.json").read_bytes())
            metrics = json.loads((args.output_dir / "model_metrics.json").read_bytes())
            for row in results[:3]:
                self.assertFalse(row["first_output"]["schema_valid"])
                self.assertTrue(row["first_output"]["full_validation_passed"])
                self.assertEqual(row["kind_normalization_count"], 1)
                self.assertEqual(row["kind_normalizations"][0]["after"], "Analysis")
            invalid, withheld_audit, valid = results[3:]
            self.assertEqual(invalid["status"], "failed")
            self.assertEqual(invalid["kind_normalization_count"], 1)
            self.assertEqual(metrics[invalid["alias"]]["first_schema_pass_rate"], 0.0)
            self.assertEqual(metrics[invalid["alias"]]["post_normalization_full_validation_pass_rate"], 0.5)
            self.assertEqual(metrics[invalid["alias"]]["kind_normalization_count"], 2)
            self.assertEqual(withheld_audit["status"], "validated")
            self.assertIsNone(withheld_audit["kind_normalizations"][0]["before"])
            self.assertTrue(withheld_audit["kind_normalizations"][0]["before_withheld"])
            self.assertNotIn(PRIVATE_PHRASE.strip(), str(results))
            self.assertEqual(metrics[valid["alias"]]["first_schema_pass_rate"], 0.5)
            self.assertEqual(metrics[valid["alias"]]["post_normalization_full_validation_pass_rate"], 1.0)

    def test_missing_fixed_parse_never_sends_a_partial_cohort(self):
        profiles = load_profiles(profile_settings())
        for mode, planned in (("smoke", 6), (PRODUCTION_VALIDATION, 30)):
            with self.subTest(mode=mode), TemporaryDirectory() as directory:
                args, _ = create_prepared(Path(directory), mode)
                prepared = args.cache_dir / "prepared.json"
                data = json.loads(prepared.read_bytes())
                data["parsed"]["papers"][1].update(status="failed", failure_reason="local_html_validation_failed")
                prepared.write_text(json.dumps(data))
                with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}):
                    report = compare(args, profiles, client_factory=lambda *_: self.fail("model client created"))
                self.assertEqual(report["preflight"]["status"], "fixed_cohort_incomplete")
                self.assertEqual(report["paid_requests_attempted"], 0)
                self.assertEqual(report["failures"]["not_executed_reasons"], {"fixed_cohort_incomplete": planned})
                self.assertEqual(report["missing_parse"][0]["reason"], "local_html_validation_failed")

    def test_workflow_is_manual_and_only_uploads_allowlisted_files(self):
        workflow = (REPO / ".github/workflows/l2-model-comparison-experiment.yml").read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("auto uses 8192 for budget, resilient and polish editors, 32768 otherwise", workflow)
        self.assertIn("- production_validation", workflow)
        self.assertIn("- final_selection", workflow)
        self.assertIn("- content_validation", workflow)
        self.assertIn("- editor_validation", workflow)
        self.assertIn("Download pinned V3 analysis only\n        if: inputs.mode == 'editor_validation' || inputs.mode == 'editor_budget_validation' || inputs.mode == 'editor_resilient_validation' || inputs.mode == 'editor_polish_validation'", workflow)
        for step in ("Verify fixed inputs and check for overlapping arXiv workflows", "Acquire and parse each paper once"):
            self.assertIn(step + "\n        if: inputs.mode != 'editor_validation' && inputs.mode != 'editor_budget_validation' && inputs.mode != 'editor_resilient_validation' && inputs.mode != 'editor_polish_validation'", workflow)
        self.assertIn("default: auto", workflow)
        self.assertIn("options: [auto, '1', '2', '3', '4', '5', '6']", workflow)
        self.assertIn("timeout-minutes: 150", workflow)
        self.assertIn("timeout-minutes: 120", workflow)
        self.assertIn("timeout-minutes: 30", workflow)
        self.assertNotIn("schedule:", workflow)
        self.assertIn("group: paper-fulltext-acquisition-experiment", workflow)
        self.assertIn("DASHSCOPE_API_KEY: ${{ secrets.DASHSCOPE_API_KEY }}", workflow)
        paths = [line.strip().split("/")[-1] for line in workflow.splitlines() if "/reports/" in line]
        self.assertEqual(set(paths), {*REPORT_NAMES, CHECKPOINT_NAME, "review.md", "model_mapping.json",
                                      "editor_results.json"})


class ProductionValidationTests(TestCase):
    def test_mode_defaults_to_six_and_only_validates_the_flash_profile(self):
        settings = profile_settings()
        settings["models"] = {FLASH: settings["models"][FLASH]}
        with patch.dict("os.environ", {"L2_DASHSCOPE_PROFILE": json.dumps(settings)}):
            for slots, expected in ((None, 6), (1, 1), (3, 3), (6, 6)):
                args = SimpleNamespace(mode=PRODUCTION_VALIDATION, max_cost_cny="30", max_output_tokens=32_768,
                                       run_id="fixed", concurrency_per_model=slots)
                _, _, profiles = load_options(args)
                self.assertEqual((list(profiles), args.concurrency_per_model), ([FLASH], expected))
            for slots in (0, 7, True, 2.5):
                args.concurrency_per_model = slots
                with self.subTest(slots=slots), self.assertRaisesRegex(ValueError, r"\[1, 6\]"):
                    load_options(args)
            args.mode, args.concurrency_per_model = "full", 6
            with self.assertRaisesRegex(ValueError, r"\[1, 3\]"):
                load_options(args)
            args.concurrency_per_model = 2
            with self.assertRaisesRegex(ValueError, "every participating model"):
                load_options(args)

    def test_prepare_acquires_the_entire_daily_plan_in_order_at_existing_arxiv_rate(self):
        fixed = fixed_test_plan()
        provenance = {"archive_files": {}}
        clock = Clock()
        body = (b'<article class="ltx_document"><h1>Synthetic paper</h1>'
                b'<section><h2>Method</h2><p>Synthetic experimental details.</p></section></article>')
        session = Session(clock, [Response(POLICY, mime="text/plain"), *[
            Response(body, headers={"Link": f"<{BASE}/abs/{row['id']}>; rel=canonical"}) for row in fixed["l2"]
        ]])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            args = SimpleNamespace(cache_dir=root / "cache", mode=PRODUCTION_VALIDATION, run_id="fixed",
                                   archive_dir=root / "archive")

            def mock_acquire(targets, **kwargs):
                return acquire(targets, **kwargs, clock=clock, sleep=clock.sleep,
                               gate_path=root / "gate", session_factory=lambda: session)

            with (patch("paper_l2_model_experiment.prepare_fixed_plan", return_value=(fixed, {}, provenance)),
                  patch("paper_l2_model_experiment.attach_pinned_abstracts", side_effect=lambda targets, *_: targets),
                  patch("paper_l2_model_experiment.acquire", side_effect=mock_acquire)):
                prepare(args)
            parsed = json.loads((args.cache_dir / "prepared.json").read_bytes())["parsed"]
            self.assertEqual(parsed["parsed"], 30)
            self.assertEqual(parsed["planned_l3"], 5)
            self.assertEqual([row["id"] for row in parsed["papers"]], [row["id"] for row in fixed["l2"]])
            self.assertEqual(len(session.calls), 31)
            self.assertTrue(all(right[1] - left[1] >= 15 for left, right in zip(session.calls, session.calls[1:])))
            with self.assertRaisesRegex(ValueError, "fixed 30-paper"):
                selected_papers({**fixed, "l2": fixed["l2"][:-1]}, PRODUCTION_VALIDATION)

    def test_flash_only_catalog_preflight_six_workers_report_and_dynamic_l3(self):
        settings = profile_settings(max_output_tokens=32_768, thinking="default")
        settings["models"][MODELS[1]]["max_output_tokens"] = 1
        profiles = load_profiles(settings)
        with TemporaryDirectory() as directory:
            args, prepared = create_prepared(Path(directory), PRODUCTION_VALIDATION)
            args.max_output_tokens = MAX_OUTPUT_TOKENS
            first_six = set(list(prepared)[:6])
            partial_id = next(iter(prepared))
            barrier = Barrier(6)

            def complete(**params):
                paper_id = json.loads(params["messages"][1]["content"])["paper"]["id"]
                if paper_id in first_six:
                    barrier.wait(5)
                raw = v2_output(prepared[paper_id])
                if paper_id == partial_id:
                    raw["analysis"]["training"] = []
                    raw["analysis"]["experiments"]["protocols"] = []
                    raw["missing_information"]["experiments.protocols"] = {"status": "insufficient_parse", "reason": "协议表缺失"}
                usage = {"prompt_tokens": 30, "completion_tokens": 20, "prompt_tokens_details": {"cached_tokens": 5}}
                return successful(params["model"], json.dumps(raw), usage=usage)

            client = Client(complete, catalog=(FLASH,))
            with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}):
                report = compare(args, profiles, client_factory=lambda *_: client)
            self.assertTrue(report["comparison_complete"])
            self.assertEqual(report["config"]["models"], [FLASH])
            self.assertEqual(report["preflight"]["input_projection_counts"], {"payload_bytes_with_margin": 30})
            self.assertEqual(report["config"]["max_requests"], 33)
            self.assertEqual(report["config"]["max_run_output_tokens"], 1_081_344)
            self.assertEqual(report["config"]["concurrency_per_model"], 6)
            self.assertEqual(report["peak_requests_in_flight"], 6)
            self.assertEqual(report["published_analyses"], 30)
            self.assertEqual(len(client.requests), 30)
            self.assertEqual(client.catalog_calls, 1)
            self.assertTrue(all(row["model"] == FLASH and row["max_completion_tokens"] == 32768
                                and "enable_thinking" not in row["extra_body"] for row in client.requests))
            output = args.output_dir
            results = json.loads((output / "l2_results.json").read_bytes())
            self.assertEqual([(row["paper"]["id"], row["model"]) for row in results],
                             [(paper_id, FLASH) for paper_id in prepared])
            self.assertEqual(report["validation"]["full_validation_pass_rate_of_planned"], 1.0)
            self.assertEqual(report["validation"]["core_content_complete_rate"], 29 / 30)
            self.assertEqual(report["validation"]["citation_valid_rate"], 1.0)
            unknowns = report["validation"]["unknown_sections"]
            self.assertEqual((unknowns["validated_outputs_measured"], unknowns["outputs_with_unknown_sections"]), (30, 1))
            self.assertEqual(unknowns["counts_by_section"]["training"], 1)
            self.assertEqual(unknowns["counts_by_section"]["experiments.protocols"], 0)
            metrics = json.loads((output / "model_metrics.json").read_bytes())["M1"]
            self.assertEqual(metrics["usage"]["input_tokens"]["known_total"], 900)
            self.assertEqual(metrics["usage"]["output_tokens"]["known_total"], 600)
            self.assertIsNone(metrics["usage"]["reasoning_tokens"]["known_total"])
            self.assertEqual(Decimal(metrics["estimated_cost_cny"]), Decimal("0.005175"))
            l3 = json.loads((output / "l3_selection_comparison.json").read_bytes())
            self.assertEqual(list(l3), ["M1"])
            self.assertEqual(len(l3["M1"]["automatic"]), 5)
            review = (output / "review.md").read_text()
            self.assertEqual(review.count("### M1\n"), 30)
            self.assertNotIn("### M2", review)
            self.assertFalse((args.cache_dir / "acquisition_state.json").exists())

    def test_flash_retry_pool_stops_at_33_and_isolates_an_invalid_analysis(self):
        profiles = load_profiles(profile_settings(), models=(FLASH,))
        with TemporaryDirectory() as directory:
            args, prepared = create_prepared(Path(directory), PRODUCTION_VALIDATION)
            transient_ids = set(list(prepared)[:4])
            invalid_id = list(prepared)[4]
            first_attempts = set()
            lock = Lock()

            def complete(**params):
                paper_id = json.loads(params["messages"][1]["content"])["paper"]["id"]
                with lock:
                    first = paper_id not in first_attempts
                    first_attempts.add(paper_id)
                if first and paper_id in transient_ids:
                    raise provider_error(503)
                raw = v2_output(prepared[paper_id])
                if paper_id == invalid_id:
                    raw["analysis"]["method"][0]["block_ids"] = ["b987654"]
                return successful(params["model"], json.dumps(raw))

            client = Client(complete, catalog=(FLASH,))
            with (patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}),
                  patch("paper_l2_dashscope.retry_delay", return_value=0)):
                report = compare(args, profiles, client_factory=lambda *_: client)
            self.assertTrue(report["comparison_complete"])
            self.assertEqual(len(client.requests), 33)
            self.assertEqual(report["retry_requests"], 3)
            self.assertEqual(report["published_analyses"], 28)
            self.assertEqual(report["validation"]["validation_failure_counts"], {"block_id": 1})
            self.assertEqual(report["failures"]["request_failure_reasons"], {"http_503": 4})
            self.assertEqual(sum(report["failures"]["failed_analysis_reasons"].values()), 2)
            results = json.loads((args.output_dir / "experiment_checkpoint.json").read_bytes())["l2_results"]
            self.assertEqual(len(results), 30)
            rejected = json.loads((args.output_dir / "l3_selection_comparison.json").read_bytes())["M1"]["not_eligible"]
            self.assertEqual(len(rejected), 2)
            self.assertIn(f"{invalid_id}v1", rejected)


class FinalSelectionTests(TestCase):
    def test_beijing_profile_enforces_documented_limits_and_shared_json_contract(self):
        args = SimpleNamespace(mode=FINAL_SELECTION, max_cost_cny="30", max_output_tokens=32_768,
                               run_id="final", concurrency_per_model=None)
        with patch.dict("os.environ", {"L2_DASHSCOPE_PROFILE": ""}):
            region, _, profiles = load_options(args)
        self.assertEqual((region, tuple(profiles), args.concurrency_per_model), ("cn-beijing", FINAL_MODELS, 2))
        self.assertEqual([p.max_output_tokens for p in profiles.values()], [131072, 393216, 131072, 1048576])
        self.assertEqual([p.context_tokens for p in profiles.values()], [1000000, 1000000, 1048576, 1048576])
        self.assertEqual([p.documented_reasoning_effort for p in profiles.values()], ["xhigh", "high", "max", "max"])
        self.assertEqual([p.cost(1_000_000, 1_000_000) for p in profiles.values()],
                         [Decimal("3.5"), Decimal(10), Decimal(36), Decimal(81)])
        for name, profile in profiles.items():
            payload = profile.request_payload([], 32768)
            self.assertEqual(payload["response_format"], {"type": "json_object"})
            self.assertEqual(payload["max_completion_tokens"], 32768)
            self.assertEqual(payload["stream_options"], {"include_usage": True})
            for key in ("tools", "temperature", "max_tokens", "reasoning_effort"):
                self.assertNotIn(key, payload)
            if name == "glm-5.4":
                self.assertNotIn("extra_body", payload)
            else:
                self.assertEqual(payload["extra_body"], {"enable_search": False})
        override = json.loads(FINAL_PROFILE.read_bytes())
        override["region"] = "sg-international"
        with (patch.dict("os.environ", {"L2_DASHSCOPE_PROFILE": json.dumps(override)}),
              self.assertRaisesRegex(ValueError, "requires the Beijing")):
            load_options(args)

    def test_deepseek_window_estimates_and_peak_ledger_are_separate(self):
        profile = load_profiles(json.loads(FINAL_PROFILE.read_bytes()), models=FINAL_MODELS)[2][DEEPSEEK_FLASH]
        paper = target("2612.10944")
        request = prepare_l2(synthetic_document(paper), paper, protocol=V2)
        projected = profile.request_estimate(request.messages(), 32768)
        self.assertEqual(projected.cost_cny, profile.cost(projected.input_tokens, 32768))
        self.assertEqual(profile.budget_rate_basis, "beijing_peak")
        profile = replace(profile, stream=False)
        usage = {"prompt_tokens": 1000, "completion_tokens": 100, "prompt_tokens_details": {"cached_tokens": 100}}
        base_fee = Decimal("0.002604")
        result = json.dumps(v2_output(request))
        for hour, minute, duration, band, applicable_fee in (
                (12, 0, 30, "beijing_peak", base_fee), (14, 0, 30, "beijing_off_peak", base_fee / 2),
                (15, 59, 90, "beijing_off_peak", base_fee / 2),
                (13, 59, 90, "beijing_boundary_unknown", None),
                (23, 59, 90, "beijing_boundary_unknown", None)):
            with self.subTest(hour=hour, minute=minute):
                start = datetime(2026, 12, 12, hour, minute, tzinfo=timezone.utc)
                stamps = iter((start, start + timedelta(seconds=duration)))
                client = Client(lambda **_: successful(DEEPSEEK_FLASH, result, usage=usage))
                ledger = RunBudget(max_requests=1, max_output_tokens=32_768, limit_cny=Decimal(30))
                backend = DashScopeL2Backend(client, profile, ledger, 32_768, wall_clock=lambda: next(stamps))
                self.assertEqual(run_l2(request, backend).status, "validated")
                row = backend.attempts[0]
                self.assertEqual(row["cost_rate_basis"], band)
                fee = None if row["cost_cny"] is None else Decimal(row["cost_cny"])
                self.assertEqual(fee, applicable_fee)
                self.assertEqual(row["budget_cost_cny"], str(base_fee))
                self.assertEqual(Decimal(ledger.snapshot()["known_estimated_cost_cny"]), base_fee)

    def test_four_model_fixed_cohort_uses_eight_workers_and_all_blind_aliases(self):
        profiles = load_profiles(json.loads(FINAL_PROFILE.read_bytes()), models=FINAL_MODELS)
        with TemporaryDirectory() as directory:
            args, prepared = create_prepared(Path(directory), FINAL_SELECTION)
            args.max_output_tokens = MAX_OUTPUT_TOKENS
            self.assertEqual(list(prepared), ["2612.11656", "2612.11069", "2612.10741"])
            first_two = set(list(prepared)[:2])
            barrier = Barrier(8)

            @contextmanager
            def stream(params):
                model = params["model"]
                paper_id = json.loads(params["messages"][1]["content"])["paper"]["id"]
                if paper_id in first_two:
                    barrier.wait(5)
                output = json.dumps(v2_output(prepared[paper_id]))
                reasoning = model != "glm-5.4"
                yield iter([
                    {"model": model, "enable_thinking": True if reasoning else None, "reasoning_effort": "high",
                     "choices": [{"index": 0, "delta": {"reasoning_content": PRIVATE_PHRASE if reasoning else None}}]},
                    {"model": model, "choices": [{"index": 0, "delta": {"content": output}, "finish_reason": "stop"}]},
                    {"model": model, "choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 100}},
                ])

            client = Client(lambda **params: stream(params), catalog=FINAL_MODELS)
            with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}):
                report = compare(args, profiles, client_factory=lambda *_: client)
            self.assertEqual(report["model_catalog"]["listed_models"], list(FINAL_MODELS))
            self.assertFalse(report["model_catalog"]["generation_permission_verified"])
            self.assertEqual(report["config"]["planned_analyses"], 12)
            self.assertEqual(report["config"]["max_requests"], 15)
            self.assertEqual(report["config"]["retry_request_pool"], 3)
            self.assertEqual(report["config"]["max_run_output_tokens"], 491_520)
            self.assertEqual(report["peak_requests_in_flight"], 8)
            self.assertEqual(report["preflight"]["budget_rate_basis_by_model"][DEEPSEEK_FLASH], "beijing_peak")
            self.assertEqual(len(client.requests), 12)
            self.assertEqual(report["published_analyses"], 12)
            for payload in client.requests:
                paper_id = json.loads(payload["messages"][1]["content"])["paper"]["id"]
                self.assertEqual(payload["messages"], prepared[paper_id].messages())
                self.assertEqual(payload["max_completion_tokens"], 32768)
            result = json.loads((args.output_dir / "l2_results.json").read_bytes())
            self.assertEqual([(row["paper"]["id"], row["model"]) for row in result],
                             [(paper_id, name) for paper_id in prepared for name in FINAL_MODELS])
            for row in result:
                attempt = row["attempts"][0]
                self.assertEqual(attempt["provider_reported_reasoning_effort"], "high")
                self.assertEqual(attempt["observed_thinking_mode"], "unknown" if row["model"] == "glm-5.4" else "on")
            self.assertTrue(all(PRIVATE_PHRASE.strip() not in path.read_text() for path in args.output_dir.iterdir()))
            review = (args.output_dir / "review.md").read_text()
            self.assertTrue(all(model not in review for model in FINAL_MODELS))
            self.assertEqual(review.count("### M4\n"), 3)
            l3 = json.loads((args.output_dir / "l3_selection_comparison.json").read_bytes())
            self.assertEqual(set(l3), {"M1", "M2", "M3", "M4"})

    def test_catalog_does_not_substitute_a_namespaced_model_or_generate_after_auth_failure(self):
        profiles = load_profiles(json.loads(FINAL_PROFILE.read_bytes()), models=FINAL_MODELS)
        variant = (*FINAL_MODELS[:-1], "kimi/kimi-k3.1-pro")
        for denied in (False, True):
            with self.subTest(denied=denied), TemporaryDirectory() as directory:
                args, _ = create_prepared(Path(directory), FINAL_SELECTION)
                client = Client(lambda **_: self.fail("unexpected generation"), catalog=variant)
                catalog_method = patch.object(client.models, "list", side_effect=provider_error(403)) if denied else patch.object(
                    client.models, "list", wraps=client.models.list)
                with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}), catalog_method:
                    report = compare(args, profiles, client_factory=lambda *_: client)
                self.assertFalse(report["comparison_complete"])
                self.assertEqual(report["model_catalog_requests"], 1)
                self.assertEqual(report["paid_requests_attempted"], 0)
                if denied:
                    self.assertEqual(report["model_catalog_http_status"], 403)
                    self.assertEqual(report["preflight"]["status"], "regional_model_catalog_unavailable")
                else:
                    self.assertEqual(report["model_catalog"]["missing_models"], ["kimi-k3.1-pro"])
                    self.assertEqual(report["preflight"]["status"], "required_exact_model_not_in_region_catalog")

    def test_final_selection_retry_pool_caps_generation_at_fifteen(self):
        region, verified, profiles = load_profiles(json.loads(FINAL_PROFILE.read_bytes()), models=FINAL_MODELS)
        profiles = {model: replace(profile, stream=False) for model, profile in profiles.items()}
        with TemporaryDirectory() as directory:
            args, prepared = create_prepared(Path(directory), FINAL_SELECTION)
            fail_paper = next(iter(prepared))
            seen = set()
            guard = Lock()

            def complete(**params):
                model = params["model"]
                paper_id = json.loads(params["messages"][1]["content"])["paper"]["id"]
                with guard:
                    first = model not in seen and paper_id == fail_paper
                    if first:
                        seen.add(model)
                if first:
                    raise provider_error(503)
                return successful(model, json.dumps(v2_output(prepared[paper_id])))

            client = Client(complete, catalog=FINAL_MODELS)
            with (patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}),
                  patch("paper_l2_dashscope.retry_delay", return_value=0)):
                report = compare(args, (region, verified, profiles), client_factory=lambda *_: client)
            self.assertTrue(report["comparison_complete"])
            self.assertEqual(report["paid_requests_attempted"], 15)
            self.assertEqual(report["retry_requests"], 3)
            self.assertEqual(report["published_analyses"], 11)
