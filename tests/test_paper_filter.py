import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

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
                    "--max-retries", "0",
                ]), 0)
                network.assert_not_called()
            self.assertEqual(state_path.read_text(), '{"ids":["existing"]}')
            run = json.loads(output_path.read_text())
        self.assertEqual([len(inputs(call.kwargs)) for call in self.create.call_args_list], [2, 1])
        for call in self.create.call_args_list:
            self.assertEqual(call.kwargs["model"], "test-model")
            self.assertEqual(call.kwargs["temperature"], 0.2)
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


if __name__ == "__main__":
    unittest.main()
