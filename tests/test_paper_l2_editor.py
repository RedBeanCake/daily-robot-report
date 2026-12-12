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
from paper_l2_content import normalize_v3, report_lengths
from paper_l2_editor import (EditRequest, EXAMPLE, InvalidEdit, ROOT, SECTIONS, comparison, render_edit, validate_edit)
from paper_l2_model_experiment import EDITOR, FLASH, load_options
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
