import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import requests

from arxiv_collector import read_json, write_json
from paper_filter import FilterConfig

with patch("openai.OpenAI"):
    import main


class DailyDeliveryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.archive = Path(directory.name) / "arxiv"
        self.state_path = self.archive / "delivery.json"
        self.day = "2026-12-07"
        self.ids = [f"2612.{i:05d}" for i in range(1, 121)]
        self.result = {
            "dates": [self.day],
            "official_recent": {self.day: {"cs.RO": {"total": len(self.ids)}}},
            "warnings": [],
            "papers": [
                {"id": pid, "title": f"Test {pid}", "abstract": "Test abstract",
                 "announcement_date": self.day, "announcement_type": "new"}
                for pid in self.ids
            ],
        }
        self.collect = self.start_patch("main.collect", return_value=self.result)
        self.create = main.client_llm.with_options.return_value.chat.completions.create
        self.create.reset_mock(return_value=True, side_effect=True)
        self.post = self.start_patch("main.requests.post")
        self.response = self.post.return_value
        self.response.json.return_value = {"code": 0}
        self.start_patch("main.time.sleep")
        self.log = self.start_patch("builtins.print")

    def start_patch(self, target, **kwargs):
        patcher = patch(target, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    @staticmethod
    def model_response(papers):
        message = SimpleNamespace(content=json.dumps({"papers": papers}))
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    def model_scores(self, call, first_score=1):
        scores = [{"index": i, "score": first_score if i == 1 else 1, "reason": "测试：未达推荐阈值"}
                  for i in range(1, len(self.submitted_ids(call)) + 1)]
        return self.model_response(scores)

    def successful_response(self, **kwargs):
        return self.model_scores(SimpleNamespace(kwargs=kwargs))

    def submitted_ids(self, model_call):
        prompt = model_call.kwargs["messages"][0]["content"]
        return [paper["title"].removeprefix("Test ") for paper in json.loads(prompt.rsplit("待处理数据：", 1)[1])]

    def test_daily_defaults_use_validated_inference_configuration(self):
        self.result["papers"] = self.result["papers"][:23]
        self.create.side_effect = self.successful_response

        main.run_daily_report(self.archive)

        calls = self.create.call_args_list
        self.assertEqual([len(self.submitted_ids(call)) for call in calls], [10, 10, 3])
        for call in calls:
            self.assertEqual(call.kwargs["model"], "qwen3.7-flash")
            self.assertEqual(call.kwargs["extra_body"], {"enable_thinking": False})
            self.assertEqual(call.kwargs["timeout"], 90)

        [path] = (self.archive.parent / "paper-filter").glob("*.json")
        run = read_json(path, None)
        self.assertEqual(run["config"]["recommendation_threshold"], 8)
        self.assertIsNone(run["config"]["max_api_requests"])
        self.assertIsNone(run["config"]["max_runtime_seconds"])
        self.assertEqual(run["stats"]["max_api_requests"], 17)
        self.assertEqual(run["stats"]["max_runtime_seconds"], 270)
        self.assertEqual(read_json(self.state_path, None)["ids"], self.ids[:23])

    @patch("main.DAILY_FILTER_CONFIG", FilterConfig(batch_size=40))
    def test_first_run_records_successful_batches_and_next_day_retries_only_failed_ids(self):
        batch1 = list(reversed(self.ids[80:]))
        batch2 = list(reversed(self.ids[40:80]))
        batch3 = list(reversed(self.ids[:40]))
        def partial_response(**kwargs):
            call = SimpleNamespace(kwargs=kwargs)
            ids = self.submitted_ids(call)
            if ids == batch2:
                raise RuntimeError("mock LLM error")
            return self.model_scores(call, first_score=7 if ids == batch3 else 1)

        self.create.side_effect = partial_response
        main.run_daily_report(self.archive)

        self.assertEqual(self.create.call_count, 5)
        self.assertEqual(
            [self.submitted_ids(call) for call in self.create.call_args_list],
            [batch1, batch2, batch2, batch2, batch3],
        )
        self.log.assert_any_call(f"[初筛批次 1] 成功：{', '.join(batch1)}")
        self.log.assert_any_call(f"[初筛批次 2] 失败：{', '.join(batch2)}")
        self.log.assert_any_call(f"[初筛批次 3] 成功：{', '.join(batch3)}")
        self.assertIn("今日无高分精选论文", self.post.call_args.kwargs["json"]["content"]["text"])
        self.assertEqual(read_json(self.state_path, None), {
            "first_date": self.day, "ids": sorted(batch1 + batch3),
        })

        next_day = "2026-12-08"
        self.result["dates"].append(next_day)
        self.result["official_recent"][next_day] = {}
        self.create.reset_mock(side_effect=True)
        self.create.side_effect = self.successful_response
        main.run_daily_report(self.archive)

        self.create.assert_called_once()
        self.assertEqual(self.submitted_ids(self.create.call_args), batch2)
        self.assertEqual(read_json(self.state_path, None), {"first_date": self.day, "ids": self.ids})

        self.create.reset_mock()
        main.run_daily_report(self.archive)
        self.create.assert_not_called()

    def test_split_persists_only_successful_paper_and_archives_the_failure(self):
        self.result["papers"] = self.result["papers"][:2]

        def malformed_until_second_paper(**kwargs):
            call = SimpleNamespace(kwargs=kwargs)
            if self.submitted_ids(call) == [self.ids[1]]:
                return self.model_scores(call)
            return self.model_response([])

        self.create.side_effect = malformed_until_second_paper
        main.run_daily_report(self.archive)

        self.assertEqual(read_json(self.state_path, None)["ids"], [self.ids[1]])
        runs = list((self.archive.parent / "paper-filter").glob("*.json"))
        self.assertEqual(len(runs), 1)
        result = read_json(runs[0], None)
        self.assertEqual([(p["id"], p["score"], p["status"]) for p in result["papers"]], [
            (self.ids[1], 1, "success"), (self.ids[0], None, "failed"),
        ])
        self.assertEqual(result["stats"]["batch_splits"], 1)

    def test_request_budget_excludes_unprocessed_papers_from_delivery(self):
        self.result["papers"] = self.result["papers"][:3]
        self.create.side_effect = self.successful_response
        config = FilterConfig(batch_size=1, max_api_requests=1)
        with patch("main.DAILY_FILTER_CONFIG", config):
            main.run_daily_report(self.archive)

        self.create.assert_called_once()
        self.assertEqual(read_json(self.state_path, None)["ids"], [self.ids[2]])
        runs = list((self.archive.parent / "paper-filter").glob("*.json"))
        run = read_json(runs[0], None)
        self.assertEqual(run["stats"]["successful"], 1)
        self.assertEqual(run["stats"]["failed"], 2)

    def test_feishu_http_error_keeps_existing_delivery_state(self):
        original = {"first_date": self.day, "ids": [self.ids[0]]}
        write_json(self.state_path, original)
        before = self.state_path.read_bytes()
        self.create.side_effect = self.successful_response
        self.response.raise_for_status.side_effect = requests.HTTPError("mock HTTP error")

        with self.assertRaises(requests.HTTPError):
            main.run_daily_report(self.archive)

        self.assertEqual(self.create.call_count, 12)
        self.assertEqual(self.state_path.read_bytes(), before)
        self.response.json.assert_not_called()

    def test_feishu_business_error_does_not_create_first_delivery_state(self):
        self.create.side_effect = self.successful_response
        self.response.json.return_value = {"code": 19021}

        with self.assertRaisesRegex(RuntimeError, "飞书未确认日报送达"):
            main.run_daily_report(self.archive)

        self.assertEqual(self.create.call_count, 12)
        self.assertFalse(self.state_path.exists())


if __name__ == "__main__":
    unittest.main()
