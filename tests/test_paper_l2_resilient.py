from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from paper_l2_analysis import ModelCallError, ModelReply, canonical_json
from paper_l2_content import normalize_v3, report_lengths
from paper_l2_model_experiment import EDITOR_POLISH, EDITOR_RESILIENT, FLASH, load_options
from paper_l2_resilient import (EXAMPLE, POLISH_EXAMPLE, compact_result, ROOT, ResilientRequest, comparison, metrics, numbers, recover, render)
from scripts.l2_editor_experiment import edit, run
from test_paper_l2_model_experiment import Client, provider_error


class ResilientTests(TestCase):
    def setUp(self):
        raw = json.loads((ROOT / "docs/examples/paper-l2-editor-v2-source.json").read_bytes())
        self.source = normalize_v3(raw, {"id": "2612.11656", "version": 1, "input_sha256": "a"*64})
        self.request = ResilientRequest(self.source)
        self.raw = json.loads(EXAMPLE)

    def run_edit(self, text):
        backend = SimpleNamespace(attempts=[], generate=lambda _: ModelReply(FLASH, text))
        return edit(self.request, backend, "secret-only")

    def test_stable_source_ids_and_binding(self):
        data = json.loads(self.request.messages()[1]["content"])
        self.assertEqual(set(data), {"analysis"})
        self.assertEqual(data["analysis"]["methods"][1]["source_id"], "methods:02")
        self.assertNotIn("block_ids", canonical_json(data))
        original = deepcopy(self.source)
        self.raw.update(paper={"id": "fake"}, reassessment={"relevance": 0}, abstract_zh="fake")
        result = self.run_edit(json.dumps(self.raw))
        self.assertEqual(result["status"], "edited")
        self.assertEqual(original, self.source)
        self.assertNotIn("fake", canonical_json(result))
        self.assertEqual(self.request.messages(), ResilientRequest(original).messages())

    def test_mixed_forms_unknown_refs_and_order(self):
        self.raw.update(task="不用箭头，输入状态，输出预测。", motivation=["短句", "补充说明"],
                        methods={"text": "保留有效技术描述", "refs": ["bogus", "methods:01"]},
                        base_model={"source_id": "base_model:01"}, results="results:01")
        self.raw["Core Idea"] = self.raw.pop("core_idea")[0]
        answer = "  ```JSON\n" + json.dumps(dict(reversed(self.raw.items()))) + "\n``` "
        row = self.run_edit(answer)
        self.assertEqual(row["status"], "partial")
        self.assertIn("code_fence", row["validation"]["format_repairs"])
        edited = row["edited"]
        self.assertEqual(len(edited["motivation"]), 2)
        self.assertEqual(edited["methods"][0]["block_ids"], [])
        self.assertEqual(edited["task"][0]["source_ids"], [])
        self.assertNotIn("Methods 1 →", "\n".join(render(edited, self.source)[0]))
        self.assertEqual(edited["base_model"][0]["text"], self.source["analysis"]["base_model"][0]["text"])

    def test_independent_recovery_and_visible_length(self):
        self.source["analysis"]["task"].append({"task":"次要任务", "block_ids":["b000004"]})
        del self.raw["challenge"]
        self.raw["training_set"][0]["text"] = "有 999999 条轨迹。"
        self.raw["methods"][1]["text"] = "控制器参数有 123456 个。"
        self.raw["results"] = ["results:999"]
        self.raw["limitations"][0]["text"] = "已验证迁移。"
        self.source["analysis"]["limitations"][0]["text"] = "尚未验证迁移。"
        row = self.run_edit(json.dumps(self.raw))
        self.assertEqual(row["status"], "partial")
        edited = row["edited"]
        self.assertEqual(edited["methods"][0]["origin"], "edited")
        self.assertEqual(edited["methods"][1]["origin"], "fallback")
        for key in ("training_set", "challenge", "limitations", "results"):
            self.assertEqual(edited[key][0]["origin"], "fallback")
        self.assertEqual(edited["task"][-1]["text"], "次要任务。")
        self.assertNotIn("999999", canonical_json(edited))
        self.assertEqual(row["after"]["methods"], sum(len(i["text"]) for i in edited["methods"]))
        self.assertEqual(row["after_characters"], sum(row["after"].values()))
        self.assertEqual(metrics([row])["risk_warnings"]["unconfirmed_number"], 2)

    def test_numeric_equivalence_model_names_and_percentages(self):
        self.assertEqual(list(numbers("8,000 75.00％")), list(numbers("0.8万 75%")))
        self.assertNotEqual(list(numbers("75%")), list(numbers("75")))
        self.assertEqual(list(numbers("Wan2.2-TI2V-5B")), [])
        self.raw["training_set"][0]["text"] = "共 8k 条轨迹。"
        self.assertEqual(self.run_edit(json.dumps(self.raw))["status"], "edited")

    def test_result_selection_only_and_folded_details(self):
        self.raw["results"] = [{"id":"results:01","text":"错误结论","value":999}, "results:02"]
        edited = recover(json.dumps(self.raw), self.source, {})
        result = self.source["analysis"]["results"][0]
        self.assertEqual(edited["results"][0]["result"], result)
        lines, lengths = render(edited, self.source)
        body, folded = "\n".join(lines).split("<details>", 1)
        self.assertIn(result["text"], body)
        self.assertIn(result["condition"], body)
        self.assertNotIn("错误结论", body)
        self.assertNotIn("**基线数值**", body)
        self.assertIn("**基线数值** 74", folded)
        self.assertEqual(lengths["results"], sum(len(line[2:]) for line in body.split("**Results**")[1]
                         .split("####")[0].splitlines() if line.startswith("- ")))

    def test_failure_isolation_metrics_and_original_report(self):
        def fail(_):
            raise ModelCallError("rejected")
        backend = SimpleNamespace(generate=fail, failure="api_error", attempts=[])
        bad = edit(self.request, backend, "secret")
        self.assertEqual(bad["status"], "fallback")
        self.assertEqual(bad["after"], report_lengths(self.source)["visible_section_characters"])
        for answer in ("", "{}", "null", "[]"):
            self.assertEqual(self.run_edit(answer)["status"], "fallback")
        good = self.run_edit(EXAMPLE)
        partial = self.run_edit('{"methods":"保留内容"}')
        stats = metrics([bad, good, partial])
        self.assertEqual(stats["usable_report_rate"], 1)
        for key in ("complete_edit_rate", "partial_recovery_rate", "full_fallback_rate"):
            self.assertEqual(stats[key], 1/3)
        review = comparison([dict(bad, title="Test", id="2612.11656v1", stage1=self.source)])
        self.assertIn(self.source["abstract_zh"], review)

    def test_profile_and_cap(self):
        args = SimpleNamespace(mode=EDITOR_RESILIENT, max_output_tokens=None, max_cost_cny="30",
                               run_id="mock", concurrency_per_model=None)
        with patch.dict("os.environ", {"L2_DASHSCOPE_PROFILE": ""}):
            profile = load_options(args)[2][FLASH]
        self.assertEqual(args.max_output_tokens, 8192)
        self.assertIs(profile.request_payload([], 8192)["extra_body"]["enable_thinking"], False)
        args.max_output_tokens = 8193
        with self.assertRaises(ValueError):
            load_options(args)

    def test_three_papers_one_retry_and_no_second_pass(self):
        self.check_experiment(EDITOR_RESILIENT)

    def test_polish_experiment_summary(self):
        self.check_experiment(EDITOR_POLISH)

    def check_experiment(self, mode):
        rows = []
        for index in range(3):
            source = deepcopy(self.source)
            source["paper"]["id"] = f"2612.0000{index}"
            rows.append({"id": source["paper"]["id"] + "v1", "title": f"Mock {index}",
                         "stage1": source, "before": report_lengths(source)["visible_section_characters"],
                         "status": "pending", "edited": None, "attempts": []})

        def complete(**params):
            if len(client.requests) == 1:
                raise provider_error(503)
            output = [EXAMPLE, '{"task":"测试"}', "invalid json"][len(client.requests) - 2]
            return nullcontext(iter([{"model": FLASH, "choices": [
                {"index": 0, "delta": {"content": output}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 500}}]))

        client = Client(complete, catalog=(FLASH,))
        with TemporaryDirectory() as tmp, patch("scripts.l2_editor_experiment.load_sources", return_value=rows), \
                patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only", "L2_DASHSCOPE_PROFILE": ""}):
            args = SimpleNamespace(cache_dir=Path(tmp)/"cache", output_dir=Path(tmp)/"reports", mode=mode,
                                   max_output_tokens=None, max_cost_cny="30", concurrency_per_model=1, run_id="mock")
            report = run(args, load_options(args), client_factory=lambda *_: client)
            if mode == EDITOR_POLISH:
                self.assertEqual(report["prompt_version"], "paper-l2-editor-v4")
                self.assertEqual(len(report["budget_metrics"]["sections"]), 12)
                self.assertTrue(all(len(r["before"]) == len(r["after"]) == 12 for r in rows))
            self.assertEqual(len(client.requests), 4)
            self.assertEqual(report["retry_requests"], 1)
            self.assertEqual(report["usable_report_rate"], 1)
            self.assertEqual(report["usage"]["total_tokens"]["known_total"], 4500)
            self.assertEqual([row["status"] for row in rows], ["edited", "partial", "fallback"])
            self.assertEqual((args.output_dir/"review.md").read_text().count("## [Mock "), 3)

    def test_polish_twelve_sections_legacy_and_extra_limitations(self):
        self.request = ResilientRequest(self.source, polished=True)
        original = deepcopy(self.source)
        messages = self.request.messages()
        self.assertNotIn("limitations", canonical_json(messages))
        self.assertEqual(len(json.loads(messages[1]["content"])["analysis"]), 12)
        self.assertIn("limitations", canonical_json(ResilientRequest(self.source).messages()))
        row = self.run_edit(POLISH_EXAMPLE)
        self.assertEqual(row["status"], "edited")
        self.raw["limitations"] = "999999"
        extra = self.run_edit(json.dumps(self.raw))
        self.assertEqual(extra["status"], "edited")
        self.assertEqual(extra["validation"], row["validation"])
        for key in ("after", "edited"):
            self.assertEqual(len(extra[key]), 12)
            self.assertNotIn("limitations", extra[key])
        self.assertEqual(len(row["budget_metrics"]["sections"]), 12)
        self.assertEqual(self.source, original)

    def test_polish_results_fallback_units_and_zero(self):
        result = dict(self.source["analysis"]["results"][0], baseline_value=0)
        self.assertEqual(compact_result(result), "Pick，成功率（%）：ContactGate 82 vs. SingleTransition 0（训练材质）")
        for key in ("benchmark", "metric", "baseline", "unit", "baseline_value", "value", "method"):
            with self.subTest(key=key):
                self.assertEqual(compact_result(dict(result, **{key: None})), result["text"] + "（训练材质）")
        result.update(method=None, text="UniWAVE 的原始结果")
        self.assertIn("UniWAVE 82 vs.", compact_result(result, "UniWAVE"))
        self.assertNotIn("vs.", compact_result(result, "Other"))
        self.assertEqual(compact_result(dict(result, condition="原始结果")), result["text"])

    def test_polish_hidden_results_do_not_count(self):
        self.request = ResilientRequest(self.source, polished=True)
        first = self.source["analysis"]["results"][0]
        self.source["analysis"]["results"] = [dict(first, benchmark=f"Trial{i}") for i in range(1, 8)]
        self.raw["results"] = [f"results:{i:02}" for i in range(7, 0, -1)]
        row = self.run_edit(json.dumps(self.raw))
        self.assertEqual(row["folded_results"], 2)
        self.assertEqual(row["budget_metrics"]["sections"]["results"]["items"], 5)
        self.assertEqual(len(row["edited"]["results"]), 7)
        lines, lengths = render(row["edited"], self.source, polished=True)
        body, folded = "\n".join(lines).split("<details>", 1)
        self.assertIn("Trial7", body)
        self.assertNotIn("Trial2", body)
        self.assertIn("Trial2", folded)
        self.assertEqual(lengths["results"], sum(len(line[2:]) for line in body.split("**Results**")[1]
                                                .splitlines() if line.startswith("- ")))
        self.assertEqual(sum(lengths.values()), row["after_characters"])

    def test_polish_fallback_preserves_full_source(self):
        self.request = ResilientRequest(self.source, polished=True)
        self.source["analysis"]["training_set"][0]["text"] = "来自 Train 的 8000 条轨迹，global batch size 512，peak learning rate 1e-4。"
        row = self.run_edit("invalid")
        self.assertEqual(row["status"], "fallback")
        review = comparison([dict(row, title="Mock", id="mock", stage1=self.source)], polished=True)
        visible, expanded = review.split("<summary>Stage 1")
        self.assertEqual(visible.count("#### "), 4)
        self.assertIn("来自 Train 的 8000 条轨迹。", visible)
        self.assertNotIn("batch size", visible)
        self.assertNotIn("**Limitations**", visible)
        self.assertIn("**Limitations**", expanded)
        self.assertIn("batch size", expanded)
        self.assertNotIn("limitations", row["after"])
        self.assertEqual(row["after"]["training_set"], len("来自 Train 的 8000 条轨迹。"))
