from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from arxiv_collector import report_candidates
from paper_filter import FilterConfig, filter_papers, load_candidates, main, save_run, validate_response


def response(rows, usage=None):
    message = SimpleNamespace(content=json.dumps({"papers": rows}))
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage)


def evaluation(index, score=3, **fields):
    return {"index": index, "score": score, "reason": "测试评分理由", **fields}


def inputs(params):
    return json.loads(params["messages"][0]["content"].rsplit("待处理数据：", 1)[1])


class PaperFilterTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.create = self.client.with_options.return_value.chat.completions.create
        self.papers = [
            {"id": pid, "title": title, "abstract": "真实摘要内容", "announcement_date": "2026-12-08"}
            for pid, title in (("2612.11656", "UniWAVE"), ("2612.11668", "Another Paper"), ("2612.00003", "Third Paper"))
        ]
        sleep = patch("paper_filter.time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def test_model_indices_map_to_original_metadata_and_save_all_scores(self):
        usage = SimpleNamespace(prompt_tokens=120, completion_tokens=55,
                                completion_tokens_details=SimpleNamespace(reasoning_tokens=14))
        self.create.return_value = response([
            evaluation(3, 7),
            evaluation(1, 9, title_zh="统一波形", id="2612.11668", title_en="Wrong"),
            evaluation(2),
        ], usage)
        run = filter_papers(self.papers, self.client)
        self.client.with_options.assert_called_once_with(max_retries=0)
        sent = inputs(self.create.call_args.kwargs)
        self.assertEqual(sent, [
            {"index": i, "title": p["title"], "abstract": p["abstract"]}
            for i, p in enumerate(self.papers, 1)
        ])
        self.assertEqual([(p["id"], p["title"], p["score"]) for p in run["papers"]], [
            ("2612.11656", "UniWAVE", 9), ("2612.11668", "Another Paper", 3),
            ("2612.00003", "Third Paper", 7),
        ])
        self.assertEqual([p["id"] for p in run["inputs"]], [p["id"] for p in self.papers])
        self.assertEqual(run["inputs"][0]["title_sha256"], sha256(b"UniWAVE").hexdigest())
        self.assertEqual(run["inputs"][0]["abstract_sha256"],
                         sha256(self.papers[0]["abstract"].encode("utf-8")).hexdigest())
        self.assertEqual(run["stats"]["recommended"], 1)
        self.assertEqual(run["stats"]["successful"], 3)
        self.assertEqual(run["stats"]["score_distribution"]["7"], 1)
        self.assertEqual(run["stats"]["tokens"]["reasoning"]["total"], 14)
        self.assertEqual(run["stats"]["tokens"]["input"]["total"], 120)
        self.assertEqual(run["stats"]["tokens"]["output"]["total"], 55)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "run.json"
            save_run(path, run)
            self.assertEqual(json.loads(path.read_text()), run)
            with self.assertRaises(FileExistsError):
                save_run(path, {"run_id": "different"})
            self.assertEqual(json.loads(path.read_text()), run)

    def test_rejects_invalid_output(self):
        invalid = [
            ("invalid JSON", "{bad"),
            ("duplicates", {"papers": [evaluation(1), evaluation(1)]}),
            ("missing index", {"papers": [evaluation(2)]}),
            ("index out of range", {"papers": [evaluation(1), evaluation(3)]}),
            ("bool index", {"papers": [evaluation(True), evaluation(2)]}),
            ("bool score", {"papers": [evaluation(1, True), evaluation(2)]}),
            ("float score", {"papers": [evaluation(1, 8.0), evaluation(2)]}),
            ("score out of range", {"papers": [evaluation(1, 11), evaluation(2)]}),
            ("score missing", {"papers": [{"index": 1, "reason": "理由"}, evaluation(2)]}),
            ("reason missing", {"papers": [{"index": 1, "score": 3}, evaluation(2)]}),
            ("reason wrong type", {"papers": [{"index": 1, "score": 3, "reason": 1}, evaluation(2)]}),
            ("recommended title missing", {"papers": [evaluation(1, 8), evaluation(2)]}),
            ("recommended title invalid", {"papers": [evaluation(1, 8, title_zh="  "), evaluation(2)]}),
        ]
        for name, value in invalid:
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_response(value if isinstance(value, str) else json.dumps(value), 2, 8)

    def test_validation_error_is_retried_and_usage_counts_invalid_responses(self):
        usage = SimpleNamespace(prompt_tokens=10, completion_tokens=20)
        self.create.side_effect = [response([], usage), response([evaluation(1)], usage)]
        run = filter_papers(self.papers[:1], self.client)
        stats = run["stats"]
        self.assertEqual((stats["api_requests"], stats["retries"], stats["batch_splits"]), (2, 1, 0))
        self.assertEqual(stats["tokens"]["input"]["total"], 20)
        self.assertIsNone(stats["tokens"]["reasoning"]["total"])
        self.assertEqual(stats["successful"], 1)

    def test_splits_to_singletons_and_marks_exhausted_paper_failed(self):
        def score(**params):
            batch = inputs(params)
            if len(batch) == 1 and batch[0]["title"] == "UniWAVE":
                return response([evaluation(1)])
            return response([])

        self.create.side_effect = score
        run = filter_papers(self.papers[:2], self.client, FilterConfig(max_retries=1))
        stats = run["stats"]
        self.assertEqual([len(inputs(call.kwargs)) for call in self.create.call_args_list], [2, 2, 1, 1, 1])
        self.assertEqual((stats["successful"], stats["failed"], stats["batch_splits"]), (1, 1, 1))
        self.assertEqual(stats["retries"], 2)
        failed = run["papers"][1]
        self.assertEqual(failed["status"], "failed")
        self.assertIsNone(failed["score"])
        self.assertIn("missing indices", failed["reason"])

    def test_request_budget_bounds_a_fully_invalid_tree(self):
        self.create.return_value = response([])
        run = filter_papers(self.papers, self.client, FilterConfig(max_retries=1))
        stats = run["stats"]
        self.assertEqual(stats["api_requests"], stats["max_api_requests"])
        self.assertEqual(stats["api_requests"], 10)
        self.assertEqual(stats["failed"], 3)
        self.assertEqual(stats["successful"], 0)
        self.assertEqual(sum(stats["score_distribution"].values()), 0)
        self.assertIsNone(stats["tokens"]["output"]["total"])

    def test_global_request_cap_stops_retries_and_split_preserving_successes(self):
        self.create.side_effect = [
            response([evaluation(1), evaluation(2)]),
            response([]),
            response([]),
        ]
        run = filter_papers(self.papers + self.papers, self.client,
                            FilterConfig(batch_size=2, max_retries=5, max_api_requests=3))
        self.assertEqual(self.create.call_count, 3)
        self.assertEqual(run["stats"]["batch_splits"], 0)
        self.assertEqual(run["stats"]["successful"], 2)
        self.assertEqual(run["stats"]["budget_exhausted"], "API request budget exhausted")
        self.assertTrue(all(p["score"] is None and "budget exhausted" in p["reason"]
                            for p in run["papers"][2:]))

    def test_runtime_limits_timeout_retry_sleep_and_prevents_later_calls(self):
        clock = 0.0

        def invalid_response(**params):
            nonlocal clock
            self.assertEqual(params["timeout"], 3)
            clock += 2.25
            return response([])

        def sleep(delay):
            nonlocal clock
            self.assertEqual(delay, 0.75)
            clock += delay

        self.create.side_effect = invalid_response
        with patch("paper_filter.time.monotonic", side_effect=lambda: clock), \
             patch("paper_filter.time.sleep", side_effect=sleep):
            run = filter_papers(self.papers, self.client, FilterConfig(batch_size=2, max_runtime_seconds=3))
        self.create.assert_called_once()
        self.assertEqual(run["stats"]["batch_splits"], 0)
        self.assertEqual(run["stats"]["elapsed_seconds"], 3)
        self.assertEqual(run["stats"]["budget_exhausted"], "screening time budget exhausted")
        self.assertTrue(all(p["status"] == "failed" for p in run["papers"]))

    def test_default_budget_for_263_papers_bounds_a_fully_invalid_run(self):
        self.create.return_value = response([])
        run = filter_papers(self.papers * 87 + self.papers[:2], self.client)
        self.assertEqual(run["stats"]["api_requests"], 29)
        self.assertEqual(run["stats"]["max_runtime_seconds"], 510)
        self.assertEqual(run["stats"]["failed"], 263)

    def test_archive_and_production_share_order_and_version_selection(self):
        day = "2026-12-08"
        older = {**self.papers[0], "announcement_type": "new", "version": 1}
        newer = {**older, "announcement_type": "cross", "version": 2, "abstract": "Version two"}
        replacement = {**newer, "announcement_type": "replace", "version": 3, "abstract": "Revision"}
        other = {**self.papers[1], "announcement_type": "recent", "version": 1}
        rows = [newer, other, replacement, older]
        with TemporaryDirectory() as directory:
            archive = Path(directory)
            path = archive / "day.json"
            path.write_text(json.dumps({"announcement_date": day, "papers": rows}))
            daily, _ = report_candidates({"dates": [day], "papers": rows}, archive)
            (archive / "delivery.json").write_text("not valid JSON")
            self.assertEqual(load_candidates(path), daily)
        self.assertEqual([p["id"] for p in daily], ["2612.11668", "2612.11656"])
        self.assertEqual(daily[1]["abstract"], "Version two")

    def test_thinking_modes_send_only_explicit_dashscope_fields(self):
        cases = [
            ({}, None),
            ({"enable_thinking": "true", "thinking_budget": 512},
             {"enable_thinking": True, "thinking_budget": 512}),
            ({"enable_thinking": "false"}, {"enable_thinking": False}),
            ({"thinking_budget": 512}, {"thinking_budget": 512}),
        ]
        for options, expected in cases:
            with self.subTest(options=options):
                completion = response([evaluation(1)])
                completion.model = "qwen3.7-flash-snapshot"
                self.create.return_value = completion
                config = FilterConfig(**options)
                run = filter_papers(self.papers[:1], self.client, config)
                self.assertNotIn("enable_thinking", self.create.call_args.kwargs)
                self.assertNotIn("thinking_budget", self.create.call_args.kwargs)
                if expected is None:
                    self.assertNotIn("extra_body", self.create.call_args.kwargs)
                    self.assertNotIn("extra_body", run["api_parameters"])
                else:
                    self.assertEqual(self.create.call_args.kwargs["extra_body"], expected)
                    self.assertEqual(run["api_parameters"]["extra_body"], expected)
                self.assertEqual(run["response_models"], {"qwen3.7-flash-snapshot": 1})

    def test_invalid_inference_configuration_is_rejected(self):
        cases = [
            {"enable_thinking": "maybe"},
            {"enable_thinking": True},
            {"enable_thinking": "false", "thinking_budget": 10},
            {"thinking_budget": 0},
            {"thinking_budget": 2.5},
            {"thinking_budget": True},
            {"request_timeout_seconds": 0},
            {"request_timeout_seconds": True},
            {"request_timeout_seconds": float("inf")},
            {"request_timeout_seconds": float("nan")},
        ]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                FilterConfig(**kwargs)

    def test_configured_request_timeout_is_capped_by_remaining_time(self):
        config = FilterConfig(batch_size=1, request_timeout_seconds=120, max_runtime_seconds=160)
        now = 0

        def score(**params):
            nonlocal now
            now += 80
            return response([evaluation(1)])

        self.create.side_effect = score
        with patch("paper_filter.time.monotonic", side_effect=lambda: now):
            run = filter_papers(self.papers, self.client, config)
        self.assertEqual([call.kwargs["timeout"] for call in self.create.call_args_list], [120, 80])
        self.assertEqual(run["config"]["request_timeout_seconds"], 120)
        self.assertEqual(run["stats"]["request_timeout_seconds"], {"min": 80, "max": 120})
        self.assertEqual(run["stats"]["budget_exhausted"], "screening time budget exhausted")

    def test_unsupported_thinking_parameter_is_preserved_as_api_failure(self):
        self.create.side_effect = RuntimeError("This model does not support enable_thinking")
        config = FilterConfig(enable_thinking="false", max_retries=1)
        run = filter_papers(self.papers[:1], self.client, config)
        self.assertEqual(self.create.call_count, 2)
        for call in self.create.call_args_list:
            self.assertEqual(call.kwargs["extra_body"], {"enable_thinking": False})
        self.assertIn("does not support enable_thinking", run["papers"][0]["reason"])
        self.assertIn("does not support enable_thinking", run["request_errors"][0]["reason"])

    def test_cli_uses_config_and_leaves_delivery_state_untouched(self):
        def score(**params):
            return response([evaluation(p["index"], 7, title_zh="实验标题") for p in inputs(params)])

        self.create.side_effect = score
        with TemporaryDirectory() as directory:
            archive = Path(directory)
            input_path = archive / "day.json"
            output_path = archive / "experiment.json"
            state_path = archive / "delivery.json"
            state_path.write_text('{"ids":["existing"]}')
            input_path.write_text(json.dumps({"announcement_date": "2026-12-08", "papers": [
                {**paper, "announcement_type": "cross"} for paper in self.papers
            ] + [
                {**self.papers[0], "id": "2612.11656v2", "announcement_type": "cross"},
                {**self.papers[1], "announcement_type": "replace"},
            ]}))
            with patch("openai.OpenAI", return_value=self.client), patch("requests.Session.request") as network:
                self.assertEqual(main([
                    "--input", str(input_path), "--output", str(output_path), "--model", "test-model",
                    "--batch-size", "2", "--temperature", "0.2", "--recommendation-threshold", "7",
                    "--max-retries", "0", "--enable-thinking", "true", "--thinking-budget", "256",
                    "--request-timeout-seconds", "120.5",
                ]), 0)
                network.assert_not_called()
            self.assertEqual(state_path.read_text(), '{"ids":["existing"]}')
            run = json.loads(output_path.read_text())
        self.assertEqual([len(inputs(call.kwargs)) for call in self.create.call_args_list], [2, 1])
        for call in self.create.call_args_list:
            self.assertEqual(call.kwargs["model"], "test-model")
            self.assertEqual(call.kwargs["temperature"], 0.2)
            self.assertEqual(call.kwargs["extra_body"], {"enable_thinking": True, "thinking_budget": 256})
            self.assertEqual(call.kwargs["timeout"], 120.5)
        self.assertEqual(run["stats"]["recommended"], 3)
        self.assertEqual(run["config"]["max_retries"], 0)

    def test_real_archive_input_has_263_unique_new_and_cross_listed_papers(self):
        path = Path(__file__).resolve().parents[1] / "data/arxiv/2026-12-08.json"
        papers = load_candidates(path)
        self.assertEqual(len(papers), 263)
        self.assertEqual(len({paper["id"] for paper in papers}), 263)
        self.assertTrue(all(paper["announcement_date"] == "2026-12-08" for paper in papers))
        titles = {paper["id"]: paper["title"] for paper in papers}
        self.assertIn("UniWAVE", titles["2612.11656"])
        self.assertNotIn("UniWAVE", titles["2612.11668"])
        with TemporaryDirectory() as directory:
            archive_data = json.loads(path.read_text())
            daily, _ = report_candidates({"dates": ["2026-12-08"], "papers": archive_data["papers"]},
                                         Path(directory))
        self.assertEqual(papers, daily)


if __name__ == "__main__":
    unittest.main()
