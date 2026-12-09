import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import requests

from arxiv_collector import read_json, write_json

with patch("openai.OpenAI"):
    import main


class DailyDeliveryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.archive = Path(directory.name)
        self.state_path = self.archive / "delivery.json"
        self.day = "2026-12-07"
        self.ids = [f"2612.{i:05d}" for i in range(1, 121)]
        self.result = {
            "dates": [self.day],
            "official_recent": {self.day: {"cs.RO": {"total": len(self.ids)}}},
            "warnings": [],
            "papers": [
                {"id": pid, "title": "Test", "abstract": "Test abstract",
                 "announcement_date": self.day, "announcement_type": "new"}
                for pid in self.ids
            ],
        }
        self.collect = self.start_patch("main.collect", return_value=self.result)
        self.create = self.start_patch("main.client_llm.chat.completions.create")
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

    def submitted_ids(self, model_call):
        prompt = model_call.kwargs["messages"][0]["content"]
        return [paper["id"] for paper in json.loads(prompt.rsplit("待处理数据：", 1)[1])]

    def test_first_run_records_successful_batches_and_next_day_retries_only_failed_ids(self):
        batch1 = list(reversed(self.ids[80:]))
        batch2 = list(reversed(self.ids[40:80]))
        batch3 = list(reversed(self.ids[:40]))
        self.create.side_effect = [
            self.model_response([]),
            RuntimeError("mock LLM error"), RuntimeError("mock LLM error"), RuntimeError("mock LLM error"),
            self.model_response([{"id": batch3[0], "title_zh": "低分论文", "score": 7}]),
        ]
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
        self.create.return_value = self.model_response([])
        main.run_daily_report(self.archive)

        self.create.assert_called_once()
        self.assertEqual(self.submitted_ids(self.create.call_args), batch2)
        self.assertEqual(read_json(self.state_path, None), {"first_date": self.day, "ids": self.ids})

        self.create.reset_mock()
        main.run_daily_report(self.archive)
        self.create.assert_not_called()

    def test_feishu_http_error_keeps_existing_delivery_state(self):
        original = {"first_date": self.day, "ids": [self.ids[0]]}
        write_json(self.state_path, original)
        before = self.state_path.read_bytes()
        self.create.return_value = self.model_response([])
        self.response.raise_for_status.side_effect = requests.HTTPError("mock HTTP error")

        with self.assertRaises(requests.HTTPError):
            main.run_daily_report(self.archive)

        self.assertEqual(self.create.call_count, 3)
        self.assertEqual(self.state_path.read_bytes(), before)
        self.response.json.assert_not_called()

    def test_feishu_business_error_does_not_create_first_delivery_state(self):
        self.create.return_value = self.model_response([])
        self.response.json.return_value = {"code": 19021}

        with self.assertRaisesRegex(RuntimeError, "飞书未确认日报送达"):
            main.run_daily_report(self.archive)

        self.assertEqual(self.create.call_count, 3)
        self.assertFalse(self.state_path.exists())


if __name__ == "__main__":
    unittest.main()
