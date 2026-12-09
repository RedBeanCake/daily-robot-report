import io
import json
from contextlib import redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Lock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from openai import APITimeoutError, AuthenticationError, InternalServerError, PermissionDeniedError, RateLimitError

from paper_filter import FilterConfig, RequestBudget, calculate_budget, filter_papers, load_candidates, main
from test_paper_filter_concurrency import papers, payload
from test_paper_filter_v3 import response, row


def status_error(error_class, status, message="test error"):
    reply = Mock(status_code=status, headers={}, history=[], next_request=None, request=Mock(headers={}))
    return error_class(message, response=reply, body=None)


class FilterProtectionTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.create = self.client.with_options.return_value.chat.completions.create
        self.sleep = patch("paper_filter.time.sleep")
        self.sleep.start()
        self.addCleanup(self.sleep.stop)

    def test_v3_runtime_budget_boundaries_and_v2_compatibility(self):
        cases = [
            (0, 5, 0, 0, 0, 120),
            (40, 3, 4, 3, 2, 300),
            (263, 1, 27, 1, 27, 2550),
            (263, 3, 27, 3, 9, 930),
            (263, 5, 27, 5, 6, 660),
            (1000, 5, 100, 5, 20, 1920),
            (1000, 1, 100, 1, 100, 9120),
        ]
        for count, workers, normal, effective, waves, runtime in cases:
            with self.subTest(count=count, workers=workers):
                plan = calculate_budget(count, FilterConfig(strategy="v3.0", batch_size=10, max_workers=workers))
                self.assertEqual((plan.normal_requests, plan.effective_workers, plan.estimated_waves),
                                 (normal, effective, waves))
                self.assertEqual(plan.max_runtime_seconds, runtime)
                self.assertEqual(plan.max_api_requests, min((2 * count - normal) * 3, 3 * normal + 8))

        long_timeout = FilterConfig(strategy="v3.0", batch_size=10, max_workers=5, request_timeout_seconds=120)
        self.assertEqual(calculate_budget(263, long_timeout).max_runtime_seconds, 840)
        self.assertEqual(calculate_budget(40, FilterConfig(strategy="v3.0", batch_size=10, max_workers=3,
                                                          request_timeout_seconds=10)).max_runtime_seconds, 300)
        self.assertEqual(calculate_budget(263, FilterConfig(strategy="v3.0", max_runtime_seconds=75)).max_runtime_seconds, 75)
        self.assertEqual(calculate_budget(263, FilterConfig(batch_size=10, max_workers=5)).max_runtime_seconds, 900)
        self.assertEqual(calculate_budget(40, FilterConfig(batch_size=10, max_workers=3)).max_runtime_seconds, 330)

        empty = filter_papers([], self.client, long_timeout)
        self.create.assert_not_called()
        self.assertEqual(empty["papers"], [])
        self.assertEqual(empty["stats"]["max_runtime_seconds"], 120)
        self.assertIsNone(empty["stats"]["stop_reason"])

    def test_workflow_runtime_cap_is_checked_before_constructing_client(self):
        with TemporaryDirectory() as folder:
            archive = Path(folder) / "archive.json"
            output = Path(folder) / "result.json"
            archive.write_text(json.dumps({"papers": [{**p, "announcement_type": "new"} for p in papers(34)]}))
            args = ["--input", str(archive), "--output", str(output), "--strategy", "v3.0", "--batch-size", "1"]
            with patch("openai.OpenAI", return_value=self.client) as sdk:
                for extra in ([], ["--max-runtime-seconds", "3001"]):
                    with redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit) as exit:
                        main(args + extra, runtime_limit_seconds=3000)
                    self.assertEqual(exit.exception.code, 2)
                    self.assertIn("exceeds the Actions limit", stderr.getvalue())
                sdk.assert_not_called()
                self.assertFalse(output.exists())

                self.create.side_effect = lambda **request: response([row()])
                self.assertEqual(main(args + ["--max-runtime-seconds", "3000"], runtime_limit_seconds=3000), 0)
                self.assertEqual(json.loads(output.read_text())["stats"]["budget_mode"], "explicit")
                output.unlink()
                self.assertEqual(main(args), 0)
                self.assertEqual(json.loads(output.read_text())["stats"]["max_runtime_seconds"], 3180)

    def test_auth_errors_trip_once_and_never_archive_provider_credentials(self):
        for status, error_type in ((401, AuthenticationError), (403, PermissionDeniedError)):
            with self.subTest(status=status):
                self.create.reset_mock()
                self.create.side_effect = status_error(error_type, status, "private-credential")
                run = filter_papers(papers(8), self.client, FilterConfig(strategy="v3.0", batch_size=2))
                self.create.assert_called_once()
                self.assertEqual(run["stats"]["retries"], 0)
                self.assertEqual(run["stats"]["batch_splits"], 0)
                self.assertIn(f"HTTP {status}", run["stats"]["stop_reason"])
                self.assertIsNone(run["stats"]["budget_exhausted"])
                self.assertEqual(run["request_errors"][0]["request"], 1)
                self.assertEqual(run["request_errors"][0]["status_code"], status)
                self.assertEqual(len(run["papers"]), 8)
                self.assertTrue(all(p["reason"] == run["stats"]["stop_reason"] and "category" not in p
                                    for p in run["papers"]))
                self.assertNotIn("private-credential", json.dumps(run))

        self.create.reset_mock()
        self.create.side_effect = RuntimeError("HTTP 401 mentioned in ordinary text")
        run = filter_papers(papers(2), self.client, FilterConfig(strategy="v3.0", batch_size=1))
        self.assertEqual(run["stats"]["api_requests"], 5)
        self.assertEqual(run["stats"]["stop_reason"], "consecutive API failures reached 5")

    def test_timeout_and_server_error_threshold_without_budget_exhaustion(self):
        for error in (APITimeoutError(request=Mock(headers={})), status_error(InternalServerError, 503)):
            with self.subTest(error=type(error).__name__):
                self.create.reset_mock()
                self.create.side_effect = error
                run = filter_papers(papers(10), self.client, FilterConfig(strategy="v3.0", batch_size=1))
                stats = run["stats"]
                self.assertEqual(self.create.call_count, 5)
                self.assertEqual((stats["failure_threshold"], stats["peak_consecutive_api_failures"]), (5, 5))
                self.assertEqual(stats["stop_reason"], "consecutive API failures reached 5")
                self.assertIsNone(stats["budget_exhausted"])
                self.assertEqual([e["request"] for e in run["request_errors"]], list(range(1, 6)))
                self.assertIsNone(stats["tokens"]["input"]["total"])

    def test_429_recovers_and_even_malformed_responses_reset_api_streak(self):
        self.client.api_key = "sdk-secret-credential"
        limited = status_error(RateLimitError, 429, "rate limited sdk-secret-credential")
        valid = response([row()])
        valid.usage = SimpleNamespace(prompt_tokens=10)
        malformed = response([row(relevance=True)])
        self.create.side_effect = [limited, valid, limited, limited, malformed, limited, limited, valid]
        run = filter_papers(papers(3), self.client, FilterConfig(strategy="v3.0", batch_size=1))
        stats = run["stats"]
        self.assertEqual((stats["api_requests"], stats["successful"], stats["failed"]), (8, 2, 1))
        self.assertEqual(stats["peak_consecutive_api_failures"], 2)
        self.assertIsNone(stats["stop_reason"])
        self.assertEqual(stats["tokens"]["input"], {"total": None, "reported_total": 20, "reported_requests": 2})
        self.assertEqual(run["validation_diagnostics"][0]["request"], 5)
        self.assertNotIn(self.client.api_key, json.dumps(run))

        self.create.reset_mock()
        self.create.side_effect = [malformed] * 20
        run = filter_papers(papers(20), self.client, FilterConfig(strategy="v3.0", batch_size=1, max_retries=0))
        self.assertEqual(run["stats"]["api_requests"], 20)
        self.assertEqual(run["stats"]["peak_consecutive_api_failures"], 0)
        self.assertIsNone(run["stats"]["stop_reason"])

    def test_v2_auth_and_consecutive_errors_use_legacy_policy(self):
        self.create.side_effect = status_error(AuthenticationError, 401)
        run = filter_papers(papers(3), self.client, FilterConfig(batch_size=1))
        self.assertEqual(run["stats"]["api_requests"], 9)
        self.assertNotIn("stop_reason", run["stats"])
        self.assertNotIn("budget_mode", run["stats"])

    def test_concurrent_circuit_cannot_be_reset_by_inflight_success(self):
        initial = Barrier(3, timeout=5)
        tripped = Event()
        lock = Lock()
        count = 0
        finish = RequestBudget.finish

        def finish_and_signal(budget, **kwargs):
            result = finish(budget, **kwargs)
            if result:
                tripped.set()
            return result

        def api(**request):
            nonlocal count
            with lock:
                count += 1
                first_wave = count <= 3
            if first_wave:
                initial.wait()
            if payload(request)[0]["title"] == "Paper 20":
                if not tripped.wait(5):
                    raise AssertionError("expected the other workers to trip the circuit")
                return response([row()])
            raise status_error(InternalServerError, 503)

        self.create.side_effect = api
        entries = papers(20)
        with patch.object(RequestBudget, "finish", finish_and_signal):
            run = filter_papers(entries, self.client, FilterConfig(strategy="v3.0", max_workers=3, batch_size=1))
        stats = run["stats"]
        self.assertIn(stats["api_requests"], (7, 8))
        self.assertEqual(stats["peak_in_flight_requests"], 3)
        self.assertEqual(stats["stop_reason"], "consecutive API failures reached 6")
        self.assertIn(stats["peak_consecutive_api_failures"], (6, 7))
        self.assertIsNone(stats["budget_exhausted"])
        self.assertEqual([p["id"] for p in run["papers"]], [p["id"] for p in entries])
        self.assertEqual(run["papers"][0]["status"], "success")
        self.assertEqual((stats["successful"], stats["failed"]), (1, 19))
        self.assertEqual(len(run["request_errors"]), stats["api_requests"] - 1)

    def test_budget_stop_is_distinct_and_first_reason_survives_late_403(self):
        budget = RequestBudget(1, float("inf"), failure_threshold=5)
        self.assertIsNotNone(budget.reserve(90, "1", 1)[0])
        self.assertEqual(budget.limit(), "API request budget exhausted")
        self.assertEqual(budget.finish(failed=True, status_code=403), budget.exhausted)
        self.assertEqual(budget.stop_reason, "API request budget exhausted")

    def test_v3_deadline_remains_a_budget_stop(self):
        clock = 0

        def score(**request):
            nonlocal clock
            self.assertEqual(request["timeout"], 2)
            clock = 2
            return response([row()])

        self.create.side_effect = score
        config = FilterConfig(strategy="v3.0", batch_size=1, max_runtime_seconds=2)
        with patch("paper_filter.time.monotonic", side_effect=lambda: clock):
            run = filter_papers(papers(3), self.client, config)
        self.create.assert_called_once()
        self.assertEqual(run["stats"]["budget_exhausted"], "screening time budget exhausted")
        self.assertEqual(run["stats"]["stop_reason"], run["stats"]["budget_exhausted"])
        self.assertEqual([p["status"] for p in run["papers"]], ["success", "failed", "failed"])

    def test_fixed_263_archive_with_five_workers_in_three_scenarios(self):
        archive = Path(__file__).resolve().parents[1] / "data/arxiv/2026-12-08.json"
        entries = load_candidates(archive)
        config = FilterConfig(strategy="v3.0", batch_size=10, max_workers=5)
        for scenario in ("normal", "format", "api"):
            with self.subTest(scenario=scenario):
                lock = Lock()
                initial = Barrier(5, timeout=5)
                success_recorded = Event()
                counts = {}
                finish = RequestBudget.finish
                first = entries[0]["title"]

                def signal_success(budget, **kwargs):
                    value = finish(budget, **kwargs)
                    if not kwargs["failed"]:
                        success_recorded.set()
                    return value

                def api(**request):
                    batch = payload(request)
                    title = batch[0]["title"]
                    with lock:
                        counts[title] = counts.get(title, 0) + 1
                        attempt = counts[title]
                        first_wave = sum(counts.values()) <= 5
                    if first_wave:
                        initial.wait()
                    if scenario == "api" and title != first:
                        if not success_recorded.wait(5):
                            raise AssertionError("expected the first batch to succeed")
                        raise status_error(InternalServerError, 503)
                    rows = [row(item["index"]) for item in batch]
                    if scenario == "format" and title == first and attempt == 1:
                        rows[0]["relevance"] = True
                    return response(rows)

                self.create.reset_mock()
                self.create.side_effect = api
                with patch.object(RequestBudget, "finish", signal_success):
                    run = filter_papers(entries, self.client, config)
                stats = run["stats"]
                self.assertEqual([p["id"] for p in run["papers"]], [p["id"] for p in entries])
                self.assertEqual(stats["peak_in_flight_requests"], 5)
                self.assertEqual(stats["estimated_waves"], 6)
                if scenario == "api":
                    self.assertEqual((stats["successful"], stats["failed"]), (10, 253))
                    self.assertGreaterEqual(stats["api_requests"], 11)
                    self.assertLessEqual(stats["api_requests"], 15)
                    self.assertEqual(stats["stop_reason"], "consecutive API failures reached 10")
                    self.assertIsNone(stats["budget_exhausted"])
                else:
                    self.assertEqual(stats["successful"], 263)
                    extra = int(scenario == "format")
                    self.assertEqual((stats["api_requests"], stats["retries"], stats["batch_splits"]), (27 + extra, extra, 0))
                    self.assertEqual(len(run["validation_diagnostics"]), extra)
                    self.assertIsNone(stats["stop_reason"])
