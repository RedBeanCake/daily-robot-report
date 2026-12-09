import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from paper_filter import FilterConfig, filter_papers, main
from paper_filter_v3 import PROMPT_PATH, classify, validate_response


def row(index=1, **changes):
    return {
        "index": index, "title_zh": "动作建模", "topic": "Action modeling", "contribution": "作者提出动作表示方法",
        "relevance": 4, "inspiration": 3, "inspiration_reason": "",
        "excluded": False, "exclude_reason": "", "uncertain": False, "uncertainty_reason": "",
        **changes,
    }


def response(rows):
    content = json.dumps({"papers": rows}, ensure_ascii=False)
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


class FilterV3Tests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.create = self.client.with_options.return_value.chat.completions.create
        self.papers = [
            {"id": f"2612.{index:05}", "title": f"Paper {index}", "abstract": f"Full abstract {index}",
             "announcement_date": "2026-12-08"}
            for index in range(1, 7)
        ]
        self.config = FilterConfig(strategy="v3.0", max_retries=0)

    def test_default_and_explicit_v2_preserve_prompt_and_archive_shape(self):
        self.create.return_value = response([{"index": 1, "score": 8, "reason": "相关", "title_zh": "论文"}])
        default = filter_papers(self.papers[:1], self.client)
        default_prompt = self.create.call_args.kwargs["messages"][0]["content"]
        explicit = filter_papers(self.papers[:1], self.client, FilterConfig(strategy="v2.1"))
        self.assertEqual(default_prompt, self.create.call_args.kwargs["messages"][0]["content"])
        for run in (default, explicit):
            self.assertEqual(run["prompt_version"], "paper-filter-v2.1")
            self.assertNotIn("strategy", run)
            self.assertNotIn("strategy", run["config"])
            self.assertEqual(run["stats"]["score_distribution"]["8"], 1)
            self.assertTrue(run["papers"][0]["recommended"])
            self.assertNotIn("category", run["papers"][0])
            self.assertNotIn("field_warnings", run["papers"][0])
            self.assertNotIn("auxiliary_field_warnings", run["stats"])

    def test_v3_archive_classifies_and_preserves_uncertainty(self):
        self.create.return_value = response([
            row(6, relevance=0, inspiration=1),
            row(1, inspiration=5, inspiration_reason="可迁移动作表示", uncertain=True, uncertainty_reason="评估细节缺失"),
            row(2, relevance=2, inspiration=4, inspiration_reason="动作条件可用于仿真"),
            row(3, relevance=2, inspiration=1, uncertain=True, uncertainty_reason="缺少方法细节"),
            row(4, relevance=None, inspiration=None, excluded=True, exclude_reason="主要贡献是步态控制"),
            row(5, relevance=3, inspiration=3),
        ])
        run = filter_papers(self.papers, self.client, self.config)
        prompt = self.create.call_args.kwargs["messages"][0]["content"]
        prefix, payload = prompt.rsplit("\n待处理数据：\n", 1)
        self.assertEqual(prefix, PROMPT_PATH.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(payload), [
            {"index": i, "title": paper["title"], "abstract": paper["abstract"]}
            for i, paper in enumerate(self.papers, 1)
        ])
        self.assertEqual(run["strategy"], "v3.0")
        self.assertEqual(run["config"]["strategy"], "v3.0")
        self.assertEqual(run["prompt_version"], "paper-filter-v3.0.3")
        self.assertEqual([p["id"] for p in run["papers"]], [p["id"] for p in self.papers])
        self.assertEqual([p["title"] for p in run["papers"]], [p["title"] for p in self.papers])
        self.assertEqual([p["category"] for p in run["papers"]], list("ABCDCD"))
        self.assertEqual([p["decision"] for p in run["papers"]], [
            "core_relevant", "technical_inspiration", "general_or_uncertain", "hard_excluded",
            "general_or_uncertain", "low_priority",
        ])
        self.assertTrue(run["papers"][0]["uncertain"])
        self.assertEqual(run["papers"][0]["contribution"], row()["contribution"])
        self.assertTrue(all("score" not in p for p in run["papers"]))
        stats = run["stats"]
        self.assertNotIn("score_distribution", stats)
        self.assertEqual(stats["category_counts"], {"A": 1, "B": 1, "C": 2, "D": 2})
        self.assertEqual(stats["relevance_distribution"], {"0": 1, "1": 0, "2": 2, "3": 1, "4": 1, "5": 0})
        self.assertEqual(stats["inspiration_distribution"], {"0": 0, "1": 2, "2": 0, "3": 1, "4": 1, "5": 1})
        self.assertEqual((stats["hard_excluded"], stats["low_priority"], stats["uncertain"]), (1, 1, 2))
        self.assertEqual((stats["successful"], stats["failed"], stats["recommended"]), (6, 0, 2))

    def test_classification_priority(self):
        cases = [
            (row(excluded=True, relevance=None, inspiration=None), ("D", "hard_excluded")),
            (row(relevance=4, inspiration=5), ("A", "core_relevant")),
            (row(relevance=3, inspiration=4), ("B", "technical_inspiration")),
            (row(relevance=0, inspiration=3), ("C", "general_or_uncertain")),
            (row(relevance=0, inspiration=0, uncertain=True), ("C", "general_or_uncertain")),
            (row(relevance=2, inspiration=2), ("D", "low_priority")),
        ]
        for evaluation, expected in cases:
            self.assertEqual(classify(evaluation), expected)

    def test_invalid_outputs(self):
        invalid = [
            ("duplicate", [row(), row()], 2),
            ("missing", [row()], 2),
            ("outside", [row(2)], 1),
            ("boolean index", [row(True)], 1),
            ("negative", [row(relevance=-1)], 1),
            ("above range", [row(inspiration=6)], 1),
            ("float", [row(relevance=4.0)], 1),
            ("boolean score", [row(inspiration=True)], 1),
            ("null non-excluded", [row(relevance=None)], 1),
            ("excluded invalid score", [row(excluded=True, relevance=6, exclude_reason="步态控制")], 1),
            ("excluded boolean score", [row(excluded=True, inspiration=True, exclude_reason="步态控制")], 1),
            ("excluded placeholder", [row(excluded=True, exclude_reason="N/A")], 1),
            ("excluded reason missing", [row(excluded=True, relevance=None, inspiration=None)], 1),
            ("non-excluded reason", [row(exclude_reason=" 步态控制 ")], 1),
            ("high inspiration reason", [row(inspiration=4, inspiration_reason=" ")], 1),
            ("true uncertainty reason", [row(uncertain=True)], 1),
            ("false uncertainty reason", [row(uncertainty_reason="信息不足")], 1),
            ("non boolean excluded", [row(excluded=1)], 1),
            ("non boolean uncertain", [row(uncertain="false")], 1),
            ("bad reason type", [row(inspiration_reason=None)], 1),
            ("missing field", [{k: v for k, v in row().items() if k != "exclude_reason"}], 1),
            ("invented ID", [row(id="2612.00099")], 1),
            ("invented category", [row(category="A")], 1),
        ]
        for name, rows, size in invalid:
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_response(json.dumps({"papers": rows}), size)
        with self.assertRaises(ValueError):
            validate_response("{malformed", 1)

    def test_auxiliary_failures_in_ten_paper_batches_never_retry(self):
        papers = [
            {**self.papers[0], "id": f"2612.{index:05}", "title": f"Paper {index}"}
            for index in range(1, 11)
        ]
        baseline = [row(index) for index in range(1, 11)]
        baseline[1].update(relevance=2, inspiration=5, inspiration_reason="可迁移动作表示")
        baseline[2].update(relevance=0, inspiration=0, uncertain=True, uncertainty_reason="缺少细节")
        baseline[3].update(excluded=True, exclude_reason="机器人步态控制")

        single = [paper.copy() for paper in baseline]
        single[0]["title_zh"] = "English paper title"
        mixed = [paper.copy() for paper in baseline]
        missing = object()
        cases = [
            {"title_zh": ("English title", "no_chinese_characters")},
            {"title_zh": ("Another paper", "no_chinese_characters"),
             "topic": (None, "null_value"), "contribution": (42, "invalid_type")},
            {"title_zh": (missing, "missing"), "topic": ("  ", "empty_string"),
             "contribution": ("English contribution", "no_chinese_characters")},
            {"title_zh": (None, "null_value"), "topic": (missing, "missing"),
             "contribution": (missing, "missing")},
            {"title_zh": ("", "empty_string"), "topic": ([], "invalid_type"),
             "contribution": (None, "null_value")},
            {"title_zh": ("  ", "empty_string"), "topic": ("", "empty_string"),
             "contribution": ("", "empty_string")},
            {"title_zh": ({"title": "secret"}, "invalid_type"), "contribution": (" ", "empty_string")},
            {}, {}, {},
        ]
        mixed_warnings = []
        for paper, fields in zip(mixed, cases):
            expected = []
            for field, (value, reason) in fields.items():
                if value is missing:
                    del paper[field]
                else:
                    paper[field] = value
                expected.append({"field": field, "reason": reason})
            mixed_warnings.append(expected)
        mixed_warnings[2] = [{"field": "contribution", "reason": "no_chinese_characters"}]
        mixed_warnings[3] = []

        control = validate_response(json.dumps({"papers": baseline}), 10)
        for rows, warnings, counts, affected in (
            (single, [[{"field": "title_zh", "reason": "no_chinese_characters"}]] + [[] for _ in range(9)],
             {"title_zh": 1, "topic": 0, "contribution": 0}, 1),
            (mixed, mixed_warnings, {"title_zh": 5, "topic": 3, "contribution": 5}, 6),
        ):
            with self.subTest(affected=affected):
                self.create.reset_mock()
                self.create.return_value = response(rows)
                run = filter_papers(papers, self.client, FilterConfig(strategy="v3.0", batch_size=10))
                self.create.assert_called_once()
                stats = run["stats"]
                self.assertEqual((stats["successful"], stats["failed"]), (10, 0))
                self.assertEqual((stats["api_requests"], stats["retries"], stats["batch_splits"]), (1, 0, 0))
                self.assertEqual(stats["auxiliary_field_warnings"], counts)
                self.assertEqual(stats["papers_with_field_warnings"], affected)
                self.assertEqual(stats["normalized_papers"], 1)
                self.assertEqual(run["request_errors"], [])
                self.assertEqual(run["validation_diagnostics"], [])
                for index, (paper, expected) in enumerate(zip(run["papers"], warnings), 1):
                    self.assertEqual(paper["field_warnings"], expected)
                    self.assertEqual(paper["title"], f"Paper {index}")
                    self.assertEqual(paper["status"], "success")
                    for field in ("relevance", "inspiration", "excluded", "uncertain",
                                  "category", "decision", "recommended"):
                        self.assertEqual(paper[field], control[index][field])
                    for field in ("title_zh", "topic", "contribution"):
                        degraded = (rows is mixed and field in cases[index - 1]) or any(
                            w["field"] == field for w in expected
                        )
                        value = None if degraded else baseline[index - 1][field]
                        self.assertEqual(paper[field], value)
                self.assertNotIn("secret", json.dumps(run))

    def test_tiered_auxiliary_fields_and_coverage(self):
        def omitted(paper, *fields):
            return {key: value for key, value in paper.items() if key not in fields}

        cases = [
            row(1),
            row(2, relevance=3, inspiration=4, inspiration_reason="可迁移"),
            omitted(row(3, relevance=3), "title_zh", "topic"),
            omitted(row(4, relevance=2, inspiration=2), "title_zh", "topic", "contribution"),
            omitted(row(5, excluded=True, exclude_reason="步态控制"), "title_zh", "topic", "contribution"),
            omitted(row(6, topic=None), "title_zh"),
            omitted(row(7, relevance=3, title_zh="英文外附中文", topic=[]), "contribution"),
            row(8, relevance=2, inspiration=2, title_zh=None, topic=None, contribution=None),
            row(9, relevance=2, inspiration=2, topic="可保留", contribution="额外贡献"),
            row(10, relevance=1, inspiration=2, uncertain=True, uncertainty_reason="缺少机制",
                title_zh="Extra English text", topic=None, inspiration_reason="额外依据"),
        ]
        papers = [{**self.papers[0], "id": f"2612.{n:05}"} for n in range(10)]
        self.create.return_value = response(cases)
        run = filter_papers(papers, self.client, FilterConfig(strategy="v3.0", batch_size=10))
        self.create.assert_called_once()
        stats = run["stats"]
        self.assertEqual((stats["successful"], stats["retries"], stats["batch_splits"]), (10, 0, 0))
        self.assertEqual(run["request_errors"], [])
        self.assertEqual([p["category"] for p in run["papers"]], list("ABCDDACDDC"))
        self.assertEqual(stats["auxiliary_field_coverage"], {
            "title_zh": {"expected": 3, "available": 2, "missing": 1},
            "topic": {"expected": 3, "available": 2, "missing": 1},
            "contribution": {"expected": 6, "available": 5, "missing": 1},
        })
        self.assertEqual(stats["auxiliary_field_warnings"], {"title_zh": 1, "topic": 1, "contribution": 1})
        self.assertEqual(stats["papers_with_field_warnings"], 2)
        self.assertEqual(stats["normalized_papers"], 1)
        for n in (1, 2, 3, 4, 5, 8, 9, 10):
            self.assertEqual(run["papers"][n - 1]["field_warnings"], [])
        self.assertEqual(run["papers"][6]["title_zh"], "英文外附中文")
        self.assertIsNone(run["papers"][6]["topic"])
        self.assertEqual(run["papers"][8]["contribution"], "额外贡献")
        self.assertIsNone(run["papers"][9]["title_zh"])
        self.assertEqual(run["papers"][9]["inspiration_reason"], "额外依据")
        self.assertTrue(run["papers"][9]["uncertain"])

    def test_core_errors_still_retry_and_discard_intermediate_auxiliary_warnings(self):
        missing = row(2)
        del missing["inspiration"]
        cases = [
            [row(1), row(1)], [row(1)], [row(1), row(3)], [row(1), missing],
            [row(1), row(2, relevance=6)], [row(1), row(2, inspiration=True)],
            [row(1), row(2, exclude_reason="步态控制")],
            [row(1), row(2, inspiration=4)], [row(1), row(2, relevance=3, inspiration=4)],
            [row(1), row(2, relevance=0, inspiration=0, uncertain=True)],
        ]
        for invalid in cases:
            with self.subTest(invalid=invalid), patch("paper_filter.time.sleep"):
                self.create.reset_mock()
                invalid[0]["title_zh"] = "English title"
                self.create.side_effect = [response(invalid), response([row(1), row(2)])]
                run = filter_papers(self.papers[:2], self.client, FilterConfig(strategy="v3.0", max_retries=1))
                self.assertEqual((run["stats"]["api_requests"], run["stats"]["retries"]), (2, 1))
                self.assertEqual(run["stats"]["successful"], 2)
                self.assertEqual(run["stats"]["papers_with_field_warnings"], 0)
                self.assertEqual(run["stats"]["auxiliary_field_coverage"]["title_zh"],
                                 {"expected": 2, "available": 2, "missing": 0})
                self.assertEqual(len(run["validation_diagnostics"]), 1)

    def test_normalizes_excluded_integer_scores_and_empty_placeholders_without_retry(self):
        self.create.return_value = response([
            row(1, excluded=True, relevance=5, inspiration=4, exclude_reason="主要贡献是步态控制"),
            row(2, excluded=True, relevance=None, inspiration=0, exclude_reason="机械结构设计"),
            row(3, exclude_reason="  N/A  "),
            row(4, exclude_reason=" "),
        ])
        run = filter_papers(self.papers[:4], self.client, FilterConfig(strategy="v3.0"))
        self.create.assert_called_once()
        self.assertEqual(run["stats"]["failed"], 0)
        self.assertEqual(run["stats"]["retries"], 0)
        self.assertEqual(run["stats"]["batch_splits"], 0)
        self.assertEqual(run["stats"]["normalizations"], {"relevance": 1, "inspiration": 2, "exclude_reason": 2})
        self.assertEqual(run["stats"]["normalized_papers"], 4)
        for paper in run["papers"][:2]:
            self.assertEqual(paper["decision"], "hard_excluded")
            self.assertIsNone(paper["relevance"])
            self.assertIsNone(paper["inspiration"])
        self.assertEqual(run["papers"][2]["exclude_reason"], "")
        self.assertEqual(run["papers"][2]["category"], "A")
        self.assertEqual(run["validation_diagnostics"], [])

    def test_failure_diagnostics_capture_safe_values_and_distinguish_errors(self):
        credential = "sk-private-credential"
        self.create.side_effect = [
            response([row(excluded=True, relevance=6, exclude_reason="步态控制")]),
            response([row(excluded=True, exclude_reason="N/A")]),
            response([row(exclude_reason=f"步态控制 {credential}" + "x" * 1000)]),
        ]
        run = filter_papers(self.papers[:3], self.client, FilterConfig(strategy="v3.0", batch_size=1, max_retries=0))
        first, second, third = run["validation_diagnostics"]
        self.assertEqual((first["field"], first["raw_value"]), ("relevance", 6))
        self.assertEqual((second["field"], second["placeholder"]), ("exclude_reason", "n/a"))
        self.assertGreater(third["length"], 1000)
        self.assertNotIn("raw_value", third)
        self.assertIn("conflicts", run["request_errors"][2]["reason"])
        self.assertNotIn(credential, json.dumps(run))
        self.assertLess(len(json.dumps(run["validation_diagnostics"])), 500)

    def test_failure_diagnostics_are_capped_without_losing_request_errors(self):
        self.create.return_value = response([row(relevance=-1)])
        run = filter_papers(self.papers * 4, self.client, FilterConfig(strategy="v3.0", batch_size=1, max_retries=0))
        self.assertEqual(len(run["validation_diagnostics"]), 20)
        self.assertEqual(len(run["request_errors"]), 24)
        self.assertEqual(run["stats"]["failed"], 24)

    def test_validation_retry_and_split_preserve_success_without_classifying_failure(self):
        self.create.side_effect = [
            response([row()]), response([row()]), response([row()]),
            response([row(exclude_reason="矛盾")]), response([row(exclude_reason="矛盾")]),
        ]
        with patch("paper_filter.time.sleep"):
            run = filter_papers(self.papers[:2], self.client, FilterConfig(strategy="v3.0", max_retries=1))
        stats = run["stats"]
        self.assertEqual((stats["api_requests"], stats["retries"], stats["batch_splits"]), (5, 2, 1))
        self.assertEqual((stats["successful"], stats["failed"]), (1, 1))
        failure = run["papers"][1]
        self.assertEqual(failure["status"], "failed")
        self.assertIn("exclude_reason", failure["reason"])
        self.assertFalse(failure["recommended"])
        self.assertTrue({"category", "decision", "score", "excluded"}.isdisjoint(failure))
        self.assertEqual(stats["category_counts"], {"A": 1, "B": 0, "C": 0, "D": 0})

    def test_cli_selects_v3(self):
        self.create.return_value = response([row()])
        with TemporaryDirectory() as temp:
            archive = Path(temp) / "archive.json"
            output = Path(temp) / "result.json"
            archive.write_text(json.dumps({"papers": [{**self.papers[0], "announcement_type": "new"}]}))
            with patch("openai.OpenAI", return_value=self.client):
                result = main(["--strategy", "v3.0", "--input", str(archive), "--output", str(output)])
            self.assertEqual(result, 0)
            self.assertEqual(json.loads(output.read_text())["strategy"], "v3.0")


if __name__ == "__main__":
    unittest.main()
