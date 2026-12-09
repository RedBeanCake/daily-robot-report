import json
from pathlib import Path
from threading import Barrier, Event, Lock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from openai import APITimeoutError, RateLimitError

from paper_filter import FilterConfig, filter_papers, load_candidates
from test_paper_filter_v3 import response, row


def papers(count):
    return [
        {"id": f"2612.{n:05d}", "title": f"Paper {n}", "abstract": f"Abstract {n}"}
        for n in range(count, 0, -1)
    ]


def payload(request):
    return json.loads(request["messages"][0]["content"].split("待处理数据：\n")[-1])


def v2_rows(request):
    return [{"index": paper["index"], "score": 3, "reason": "测试"} for paper in payload(request)]


class ConcurrentFilterTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.create = self.client.with_options.return_value.chat.completions.create

    def test_settings_and_serial_archive_compatibility(self):
        for invalid in (True, False, 0, 11, 1.5, "3"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                FilterConfig(max_workers=invalid)
        self.create.side_effect = lambda **request: response(v2_rows(request))
        for config in (FilterConfig(batch_size=1), FilterConfig(batch_size=1, max_workers=1)):
            with patch("paper_filter.ThreadPoolExecutor") as pool:
                result = filter_papers(papers(3), self.client, config)
                pool.assert_not_called()
            self.assertEqual(result["prompt_version"], "paper-filter-v2.1")
            self.assertNotIn("max_workers", result["config"])
            self.assertNotIn("max_workers", result["stats"])
            self.assertNotIn("requests", result)
            self.assertEqual([paper["score"] for paper in result["papers"]], [3, 3, 3])

    def test_out_of_order_requests_refill_workers_restore_order_and_measure_peak(self):
        first_wave = Barrier(3, timeout=5)
        release_first = Event()
        completion_order = []
        entries = papers(5)

        def api(**request):
            title = payload(request)[0]["title"]
            if title in ("Paper 5", "Paper 4", "Paper 3"):
                first_wave.wait()
            if title == "Paper 5":
                self.assertTrue(release_first.wait(5))
            completion_order.append(title)
            if title in ("Paper 2", "Paper 1"):
                release_first.set()
            return response(v2_rows(request))

        self.create.side_effect = api
        run = filter_papers(entries, self.client, FilterConfig(batch_size=1, max_workers=3, max_api_requests=5))
        self.assertTrue(any(completion_order.index(title) < completion_order.index("Paper 5")
                            for title in ("Paper 2", "Paper 1")))
        self.assertEqual(run["stats"]["peak_in_flight_requests"], 3)
        self.assertEqual(run["stats"]["effective_workers"], 3)
        self.assertEqual(run["stats"]["successful"], 5)
        self.assertIsNone(run["stats"]["budget_exhausted"])
        self.assertEqual([p["id"] for p in run["papers"]], [p["id"] for p in entries])
        self.assertEqual([p["batch"] for p in run["batches"]], list("12345"))
        self.assertEqual([r["request_id"] for r in run["requests"]], list(range(1, 6)))

    def test_global_budget_race_does_not_discard_an_inflight_success(self):
        barrier = Barrier(3, timeout=5)
        entries = papers(7)
        errored = {"Paper 7", "Paper 5"}

        def api(**request):
            title = payload(request)[0]["title"]
            barrier.wait()
            if title in errored:
                raise RuntimeError(f"failure for {title}")
            return response(v2_rows(request))

        self.create.side_effect = api
        with patch("paper_filter.time.sleep"):
            run = filter_papers(entries, self.client, FilterConfig(batch_size=1, max_workers=3, max_api_requests=3))
        self.assertEqual(self.create.call_count, 3)
        self.assertEqual(run["stats"]["api_requests"], 3)
        self.assertEqual(run["stats"]["peak_in_flight_requests"], 3)
        self.assertEqual(run["stats"]["retries"], 0)
        self.assertEqual(run["stats"]["budget_exhausted"], "API request budget exhausted")
        self.assertEqual([p["title"] for p in run["papers"] if p["status"] == "success"], ["Paper 6"])
        self.assertTrue(all("API request budget exhausted" in p["reason"]
                            for p in run["papers"] if p["status"] == "failed"))
        requests = {r["request_id"]: r for r in run["requests"]}
        for error in run["request_errors"]:
            call = requests[error["request"]]
            self.assertEqual(call["batch"], error["batch"])
            self.assertEqual(call["outcome"], "api_error")
            self.assertIn(entries[int(call["batch"]) - 1]["title"], error["reason"])
        self.assertEqual(len(run["request_errors"]), 2)
        self.assertIsNone(run["stats"]["tokens"]["input"]["total"])

    def test_concurrent_retries_splits_timeouts_429_and_partial_usage(self):
        entries = papers(10)
        initial = Barrier(3, timeout=5)
        counts = {}
        lock = Lock()

        def api(**request):
            payload_rows = payload(request)
            title = payload_rows[0]["title"]
            key = (title, len(payload_rows))
            with lock:
                counts[key] = counts.get(key, 0) + 1
                attempt = counts[key]
            if title in ("Paper 10", "Paper 8", "Paper 6") and len(payload_rows) == 2 and attempt == 1:
                initial.wait()
            if title == "Paper 6" and attempt == 1:
                raise APITimeoutError(request=Mock(headers={}))
            if title == "Paper 4" and attempt == 1:
                error_response = Mock(status_code=429, headers={}, history=[], next_request=None,
                                      request=Mock(headers={}))
                raise RateLimitError("HTTP 429", response=error_response, body=None)
            rows = [row(paper["index"]) for paper in payload_rows]
            if (title == "Paper 10" and len(rows) == 2) or (title == "Paper 8" and attempt == 1):
                rows[0]["relevance"] = True
            if title == "Paper 2":
                rows[0].pop("title_zh")
            reply = response(rows)
            reply.model = "mock-model"
            reply.usage = SimpleNamespace(prompt_tokens=10, completion_tokens=3,
                                          completion_tokens_details=SimpleNamespace(reasoning_tokens=0))
            return reply

        self.create.side_effect = api
        with patch("paper_filter.time.sleep"):
            run = filter_papers(entries, self.client,
                                FilterConfig(strategy="v3.0", batch_size=2, max_workers=3, max_retries=1))
        stats = run["stats"]
        self.assertEqual((stats["api_requests"], stats["retries"], stats["batch_splits"]), (11, 4, 1))
        self.assertEqual(stats["peak_in_flight_requests"], 3)
        self.assertEqual((stats["successful"], stats["failed"], stats["papers_with_field_warnings"]), (10, 0, 1))
        self.assertEqual([r["batch"] for r in run["batches"]], ["1.1", "1.2", "2", "3", "4", "5"])
        self.assertEqual([p["id"] for p in run["papers"]], [p["id"] for p in entries])
        self.assertEqual(run["response_models"], {"mock-model": 9})
        self.assertEqual(stats["tokens"]["input"], {"total": None, "reported_total": 90, "reported_requests": 9})
        self.assertEqual(stats["tokens"]["reasoning"], {"total": None, "reported_total": 0, "reported_requests": 9})
        self.assertEqual(len(run["request_errors"]), 5)
        self.assertTrue(any(e["reason"].startswith("RateLimitError:") for e in run["request_errors"]))
        self.assertTrue(any(e["reason"].startswith("APITimeoutError:") for e in run["request_errors"]))
        invalid = {r["request_id"]: r["batch"] for r in run["requests"] if r["outcome"] == "invalid_response"}
        self.assertEqual({d["request"]: d["batch"] for d in run["validation_diagnostics"]}, invalid)

    def test_deadline_after_backoff_blocks_retries_and_preserves_active_response(self):
        first_two = Barrier(2, timeout=5)
        after_backoff = Event()
        now = 0

        def api(**request):
            self.assertEqual(request["timeout"], 3)
            first_two.wait()
            if payload(request)[0]["title"] == "Paper 3":
                raise RuntimeError("retry this call")
            self.assertTrue(after_backoff.wait(5))
            return response(v2_rows(request))

        def sleep(delay):
            nonlocal now
            self.assertEqual(delay, 2)
            now = 3
            after_backoff.set()

        self.create.side_effect = api
        with patch("paper_filter.time.monotonic", side_effect=lambda: now), patch("paper_filter.time.sleep", side_effect=sleep):
            run = filter_papers(papers(3), self.client,
                                FilterConfig(batch_size=1, max_workers=2, max_runtime_seconds=3))
        self.assertEqual(run["stats"]["api_requests"], 2)
        self.assertEqual(run["stats"]["retries"], 0)
        self.assertEqual(run["stats"]["budget_exhausted"], "screening time budget exhausted")
        self.assertEqual([p["status"] for p in run["papers"]], ["failed", "success", "failed"])
        self.assertTrue(all(p["reason"] == "screening time budget exhausted"
                            for p in run["papers"] if p["status"] == "failed"))

    def test_empty_single_and_all_failed_batches(self):
        self.create.side_effect = lambda **request: response(v2_rows(request))
        for size in (0, 1, 4):
            with self.subTest(size=size), patch("paper_filter.ThreadPoolExecutor") as pool:
                self.create.reset_mock()
                run = filter_papers(papers(size), self.client, FilterConfig(batch_size=10, max_workers=10))
                pool.assert_not_called()
                self.assertEqual(run["stats"]["effective_workers"], int(size > 0))
                self.assertEqual(run["stats"]["peak_in_flight_requests"], int(size > 0))
                self.assertEqual(self.create.call_count, int(size > 0))
        barrier = Barrier(2, timeout=5)

        def two_batches(**request):
            barrier.wait()
            return response(v2_rows(request))

        self.create.side_effect = two_batches
        run = filter_papers(papers(2), self.client, FilterConfig(batch_size=1, max_workers=10))
        self.assertEqual(run["stats"]["effective_workers"], 2)
        self.assertEqual(run["stats"]["peak_in_flight_requests"], 2)

        self.create.side_effect = lambda **request: response([row(1, relevance=True)])
        run = filter_papers(papers(24), self.client,
                            FilterConfig(strategy="v3.0", batch_size=1, max_workers=10, max_retries=0))
        self.assertEqual(run["stats"]["failed"], 24)
        self.assertEqual(len(run["request_errors"]), 24)
        self.assertEqual([d["request"] for d in run["validation_diagnostics"]], list(range(1, 21)))
        self.assertTrue(all("category" not in paper for paper in run["papers"]))

    def test_fixed_263_archive_matches_across_worker_counts(self):
        archive = Path(__file__).resolve().parents[1] / "data/arxiv/2026-12-08.json"
        entries = load_candidates(archive)
        baseline = None
        for workers in (1, 3, 5):
            with self.subTest(workers=workers):
                barrier = Barrier(workers, timeout=5)
                lock = Lock()
                seen = 0

                def score(**request):
                    nonlocal seen
                    with lock:
                        seen += 1
                        first_wave = seen <= workers
                    if first_wave:
                        barrier.wait()
                    return response([row(p["index"]) for p in payload(request)])

                self.create.side_effect = score
                run = filter_papers(entries, self.client,
                                    FilterConfig(strategy="v3.0", batch_size=10, max_workers=workers))
                stats = run["stats"]
                self.assertEqual((stats["candidates"], stats["successful"]), (263, 263))
                self.assertEqual(stats["peak_in_flight_requests"], workers)
                self.assertEqual((stats["api_requests"], stats["retries"], stats["batch_splits"]), (27, 0, 0))
                self.assertEqual(len(run["batches"][-1]["ids"]), 3)
                normalized = (run["inputs"], [{k: v for k, v in r.items() if k != "screened_at"} for r in run["papers"]])
                if baseline is None:
                    baseline = normalized
                else:
                    self.assertEqual(normalized, baseline)
