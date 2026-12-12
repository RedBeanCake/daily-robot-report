from contextlib import nullcontext
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from paper_l2_analysis import canonical_json
from paper_l2_editor_budget import measure
from paper_l2_content import V3_VALIDATOR, normalize_v3, report_lengths
from paper_l2_editor import (BUDGET_EXAMPLE, BUDGET_PROMPT, PROMPT, EditRequest, EXAMPLE, InvalidEdit,
                             ROOT, SECTIONS, comparison, render_edit, validate_edit)
from paper_l2_model_experiment import EDITOR, EDITOR_BUDGET, FLASH, load_options
from paper_signal_history import sha
from scripts import l2_editor_experiment as experiment
from test_paper_l2_model_experiment import Client, provider_error


class EditorTests(TestCase):
    def setUp(self):
        raw = json.loads((ROOT / "docs/examples/paper-l2-analysis-v3-concise-1.json").read_bytes())
        self.source = normalize_v3(raw, {"id": "2612.11656", "version": 1, "input_sha256": "a" * 64})
        self.checks = {"links_checked": 0, "valid_links": 0}

    def test_analysis_only_and_inherited_evidence(self):
        original = deepcopy(self.source)
        data = json.loads(EditRequest(self.source).messages()[1]["content"])
        self.assertEqual(set(data), {"analysis"})
        self.assertNotIn("block_ids", canonical_json(data))
        edited = validate_edit(EXAMPLE, self.source, self.checks)
        self.assertEqual(set(edited), set(SECTIONS))
        self.assertEqual(edited["methods"][1]["block_ids"], ["b000002", "b000003"])
        self.assertEqual(edited["results"][1]["result"], original["analysis"]["results"][1])
        lines, lengths = render_edit(edited, self.source)
        self.assertIn("SingleTransition · 6.1", "\n".join(lines))
        self.assertEqual(set(lengths), set(SECTIONS))
        self.assertEqual(self.checks["links_checked"], self.checks["valid_links"])
        self.assertEqual(self.source, original)

    def test_invalid_references_fabricated_numbers_and_bad_shapes(self):
        for key, value in (("methods", [{"text": "无效", "refs": [0]}]),
                           ("methods", [{"text": "无效", "refs": [True]}]),
                           ("methods", [{"text": "添加 12345 个模块", "refs": [1]}]),
                           ("results", [1, 1]), ("results", [4]), ("task", []),
                           ("reassessment", {}), ("task", [{"text": "注入", "refs": [1], "block_ids": []}])):
            with self.subTest(key=key, value=value), self.assertRaises(InvalidEdit):
                validate_edit(json.dumps({**json.loads(EXAMPLE), key: value}), self.source, self.checks)
        for invalid in ('{"x":1,"x":2}', 'NaN', 'not json'):
            with self.assertRaisesRegex(InvalidEdit, "invalid_json"):
                validate_edit(invalid, self.source, self.checks)

    def test_absent_section_and_fallback(self):
        self.source["analysis"]["training_set"] = []
        self.source["missing_information"]["training_set"] = {"status": "not_applicable", "reason": "无训练"}
        edited = validate_edit(json.dumps({**json.loads(EXAMPLE), "training_set": []}), self.source, self.checks)
        row = {"title": "Test", "id": "2612.11656v1", "stage1": self.source, "edited": edited}
        review = comparison([row])
        self.assertIn("不适用 · 无训练", review)
        self.assertLess(review.index("编辑条目与原文证据"), review.index("Stage 1 完整报告"))
        self.assertIn(self.source["abstract_zh"], review)
        fallback = comparison([{**row, "edited": None}])
        self.assertIn("编辑未完成", fallback)
        self.assertNotIn("Stage 1 完整报告", fallback)
        self.assertIn(self.source["analysis"]["methods"][0]["text"], fallback)

    def fixture(self, root):
        path = root / "stage1.zip"
        sources, rows = {}, []
        for key, (title, _) in experiment.SOURCES.items():
            report = deepcopy(self.source)
            report["paper"]["id"] = key.split("v")[0]
            sources[key] = title, sha(canonical_json(report).encode())
            row = {"paper": report["paper"], "status": "validated", "first_output": {"full_validation_passed": True},
                   "response": report, "alias": "M1", "model": FLASH, "prompt_sha256": "a" * 64}
            rows.extend([{**row, "status": "failed"}, row, {**row, "alias": "M2"}])
        with ZipFile(path, "w") as archive:
            archive.writestr("l2_results.json", canonical_json(rows))
        return path, sources

    def test_pinned_first_validated_and_digest_checks(self):
        with TemporaryDirectory() as tmp:
            path, sources = self.fixture(Path(tmp))
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                experiment.load_sources(path)
            with patch.object(experiment, "DIGEST", sha(path.read_bytes())):
                with self.assertRaisesRegex(ValueError, "Stage 1"):
                    experiment.load_sources(path)
                with patch.object(experiment, "SOURCES", sources):
                    rows = experiment.load_sources(path)
                    self.assertEqual([r["stage1_alias"] for r in rows], ["M1"] * 3)

    def test_three_edits_one_shared_retry_and_isolated_fallback(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "cache"
            cache.mkdir()
            path, sources = self.fixture(cache)
            args = SimpleNamespace(cache_dir=cache, output_dir=root / "reports", mode=EDITOR, run_id="mock-editor",
                                   max_cost_cny="30", max_output_tokens=32768, concurrency_per_model=1)

            def generate(**params):
                if len(client.requests) in (1, 3):
                    raise provider_error(503)
                content = EXAMPLE if len(client.requests) == 2 else '{"bad":"PRIVATE_FAILED_OUTPUT"}'
                return nullcontext(iter([{"model": FLASH, "choices": [
                    {"index": 0, "delta": {"content": content}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1000, "completion_tokens": 500}}]))

            client = Client(generate, catalog=(FLASH,))
            with patch.object(experiment, "DIGEST", sha(path.read_bytes())), patch.object(experiment, "SOURCES", sources), \
                    patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-secret", "L2_DASHSCOPE_PROFILE": ""}):
                report = experiment.run(args, load_options(args), client_factory=lambda *_: client)
            self.assertEqual(report["paid_requests_attempted"], 4)
            self.assertEqual(report["retry_requests"], 1)
            self.assertEqual(report["published_analyses"], 1)
            self.assertEqual(report["usage"]["input_tokens"]["known_total"], 2000)
            for call in client.requests:
                self.assertEqual(call["model"], FLASH)
                self.assertEqual(set(json.loads(call["messages"][1]["content"])), {"analysis"})
            rows = json.loads((args.output_dir / "editor_results.json").read_bytes())
            self.assertEqual([r["status"] for r in rows], ["edited", "fallback", "fallback"])
            self.assertEqual(rows[0]["before"], report_lengths(self.source)["visible_section_characters"])
            for row in rows:
                self.assertEqual(sha(canonical_json(row["stage1"]).encode()), row["stage1_sha256"])
            review = (args.output_dir / "review.md").read_text()
            self.assertEqual(review.count("编辑未完成"), 2)
            for file in args.output_dir.iterdir():
                self.assertNotIn("PRIVATE_FAILED_OUTPUT", file.read_text())
                self.assertNotIn("mock-secret", file.read_text())

    def test_budget_example_and_legacy_prompt(self):
        self.assertEqual(sha(PROMPT.encode()), "e64511d6d02e18c229a2a7fc0d993d2ff84e1259f48245180065c3bdc48cefed")
        raw = json.loads((ROOT / "docs/examples/paper-l2-editor-v2-source.json").read_bytes())
        V3_VALIDATOR.validate(raw)
        source = normalize_v3(raw, self.source["paper"])
        edited = validate_edit(BUDGET_EXAMPLE, source, self.checks, budgeted=True)
        lines, lengths = render_edit(edited, source, budgeted=True)
        metrics = measure(edited, source, lengths)
        self.assertEqual(metrics["body_status"], "within")
        self.assertEqual(len(metrics["sections"]), 13)
        for section in metrics["sections"].values():
            self.assertEqual(section["length_status"], "within")
            self.assertEqual(section["count_status"], "within")
        self.assertIn("仅领先两个百分点。", "\n".join(lines))
        self.assertIn("未见材质", "\n".join(lines))
        self.assertEqual(self.checks["unsupported_numbers"], 0)

    def test_task_format_coverage_and_soft_overruns(self):
        source = deepcopy(self.source)
        source["analysis"]["task"].append({"task": "辅助任务", "input": "位姿", "output": "轨迹",
                                           "block_ids": ["b000003"]})
        raw = json.loads(EXAMPLE)
        raw["task"][0]["text"] = "输入物体位姿，输出下一时刻位置。"
        raw["motivation"] *= 3
        raw["methods"][0]["text"] = "连续预测。" * 300
        with self.assertRaisesRegex(InvalidEdit, "task.input_output"):
            validate_edit(json.dumps(raw), source, self.checks)
        edited = validate_edit(json.dumps(raw), source, self.checks, budgeted=True)
        lines, lengths = render_edit(edited, source, budgeted=True)
        self.assertIn(raw["methods"][0]["text"], "\n".join(lines))
        metrics = measure(edited, source, lengths)
        self.assertEqual(metrics["tasks"]["omitted_refs"], [2])
        self.assertEqual(metrics["tasks"]["both_cues"], 1)
        self.assertEqual(metrics["tasks"]["formats"], {"prose_or_other": 1})
        self.assertFalse(metrics["tasks"]["one_per_task"])
        self.assertEqual(metrics["sections"]["motivation"]["count_status"], "above")
        self.assertIn("excess_items", metrics["sections"]["motivation"]["overrun_factors"])
        self.assertEqual(metrics["body_status"], "above")
        raw["task"].append({"text": "位姿 -> 轨迹", "refs": [2]})
        edited = validate_edit(json.dumps(raw), source, self.checks, budgeted=True)
        coverage = measure(edited, source, render_edit(edited, source, budgeted=True)[1])["tasks"]
        self.assertTrue(coverage["one_per_task"])
        self.assertEqual(coverage["both_cues"], 2)

    def test_budget_checks_still_reject_fabrication_and_bad_evidence(self):
        raw = json.loads(EXAMPLE)
        raw["methods"][0]["text"] = "伪造 99999。"
        with self.assertRaisesRegex(InvalidEdit, "unsupported_number"):
            validate_edit(json.dumps(raw), self.source, self.checks, budgeted=True)
        self.assertEqual(self.checks["unsupported_numbers"], 1)
        raw = json.loads(EXAMPLE)
        raw["task"][0]["refs"] = [False]
        with self.assertRaisesRegex(InvalidEdit, "task.refs"):
            validate_edit(json.dumps(raw), self.source, self.checks, budgeted=True)
        raw = json.loads(EXAMPLE)
        self.source["analysis"]["limitations"].append({"basis": "author_claim", "text": "作者说明",
                                                       "block_ids": ["b000003"]})
        raw["limitations"][0]["refs"] = [1, 2]
        with self.assertRaisesRegex(InvalidEdit, "mixed_basis"):
            validate_edit(json.dumps(raw), self.source, self.checks, budgeted=True)

    def test_budget_only_overrides_editor_and_reports_usage(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "cache"
            cache.mkdir()
            path, sources = self.fixture(cache)
            args = SimpleNamespace(cache_dir=cache, output_dir=root / "reports", mode=EDITOR_BUDGET, run_id="budget",
                                   max_cost_cny="30", max_output_tokens=None, concurrency_per_model=1)
            with patch.dict("os.environ", {"L2_DASHSCOPE_PROFILE": ""}):
                profiles = load_options(args)
                for mode in (EDITOR, "content_validation"):
                    original = SimpleNamespace(**{**vars(args), "mode": mode, "max_output_tokens": None,
                                                  "max_cost_cny": "30"})
                    self.assertEqual(load_options(original)[2][FLASH].thinking, "default")
                    self.assertEqual(original.max_output_tokens, 32768)
            self.assertEqual(args.max_output_tokens, 8192)
            raw = json.loads(EXAMPLE)
            raw["task"][0]["text"] = "输入当前状态，输出下一状态。"
            raw["methods"][0]["text"] = "连续预测。" * 300

            def generate(**params):
                if len(client.requests) == 1:
                    raise provider_error(503)
                return nullcontext(iter([{"model": FLASH, "enable_thinking": False, "choices": [
                    {"index": 0, "delta": {"content": json.dumps(raw)}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1000, "completion_tokens": 500,
                              "completion_tokens_details": {"reasoning_tokens": 0}}}]))

            client = Client(generate, catalog=(FLASH,))
            with patch.object(experiment, "DIGEST", sha(path.read_bytes())), patch.object(experiment, "SOURCES", sources), \
                    patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}):
                report = experiment.run(args, profiles, client_factory=lambda *_: client)
            for call in client.requests:
                self.assertIs(call["extra_body"]["enable_thinking"], False)
                self.assertEqual(call["max_completion_tokens"], 8192)
                self.assertEqual(call["messages"][0]["content"], BUDGET_PROMPT)
            self.assertEqual(report["paid_requests_attempted"], 4)
            self.assertEqual(report["retry_requests"], 1)
            self.assertEqual(report["edit_success_rate"], 1)
            self.assertEqual(report["budget_metrics"]["body_status"], {"above": 3})
            self.assertEqual(report["observed_thinking_modes"], {"off": 3, "unknown": 1})
            self.assertEqual(report["usage"]["reasoning_tokens"]["known_total"], 0)
            self.assertEqual(report["usage"]["total_tokens"]["known_total"], 4500)
            self.assertEqual(report["usage"]["total_tokens"]["unknown_attempts"], 1)
