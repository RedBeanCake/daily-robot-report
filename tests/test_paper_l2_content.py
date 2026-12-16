from contextlib import nullcontext
from hashlib import sha256
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import re
from threading import Barrier
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from paper_l2_analysis import CONCISE_PROMPT, prepare_l2, validate_response
from paper_l2_content import GROUPS, NORMALIZED_V3, V3, V3_SCHEMA, V3_VALIDATOR, report_lengths
from paper_l2_dashscope import FINAL_MODELS, load_profiles
from paper_l2_model_experiment import (CONCISE, CONCISE_COMPARISON, CONTENT_VALIDATION, FINAL_PROFILE,
                                      FINAL_SELECTION, FLASH, FLASH_BASELINE, MAX_OUTPUT_TOKENS, compare,
                                      content_metrics, load_options, load_prepared, render_review)
from paper_l2_protocol import V2
from test_paper_l2_analysis import synthetic_document, target
from test_paper_l2_model_experiment import Client, create_prepared, provider_error, successful

EXAMPLE = Path(__file__).resolve().parents[1] / "docs/examples/paper-l2-analysis-v3.json"
ARCHIVE_ABSTRACT = "synthetic abstract"


class ContentProtocolTests(TestCase):
    def setUp(self):
        self.target = target("2612.11656")
        self.document = synthetic_document(self.target)
        self.request = prepare_l2(self.document, self.target, protocol=V3, archive_abstract=ARCHIVE_ABSTRACT)
        self.raw = json.loads(EXAMPLE.read_bytes())

    def test_pinned_abstract_is_added_without_changing_the_full_paper_projection(self):
        v2 = prepare_l2(self.document, self.target, protocol=V2)
        body = json.loads(self.request.user_message)
        old = json.loads(v2.user_message)
        self.assertEqual(body["archive_abstract"], ARCHIVE_ABSTRACT)
        self.assertEqual(body["paper_markdown"], old["paper_markdown"])
        self.assertEqual(body["block_ids"], old["block_ids"])
        self.assertEqual(self.request.parse_hashes, v2.parse_hashes)
        self.assertNotEqual(self.request.input_sha256, v2.input_sha256)
        for supplied in (None, "", "author-modified abstract"):
            with self.subTest(supplied=supplied), self.assertRaisesRegex(ValueError, "archive abstract"):
                prepare_l2(self.document, self.target, protocol=V3, archive_abstract=supplied)
        system = self.request.messages()[0]["content"]
        rubric = v2.messages()[0]["content"].split("# 与 L1 共用的研究方向和评分依据")[1].split("# 分析要求")[0]
        self.assertIn(rubric, system)
        self.assertIn("完整翻译", system)
        self.assertIn("性能提升或泛化增强本身不是技术区别", system)

    def test_strict_normalization_binds_identity_without_rewriting_content(self):
        V3_VALIDATOR.check_schema(V3_SCHEMA)
        normalized = validate_response(self.request, json.dumps(self.raw))
        self.assertEqual(normalized["paper"], self.request.paper)
        self.assertEqual(normalized["schema_version"], NORMALIZED_V3)
        self.assertNotIn("overview", normalized)
        self.assertEqual(normalized["analysis"]["difference"][0],
                         {**self.raw["analysis"]["difference"][0], "kind": "Analysis"})
        self.assertEqual(normalized["analysis"]["task"][0]["kind"], "Fact")
        self.assertEqual(normalized["analysis"]["inspiration"][0]["kind"], "Recommendation")
        result = normalized["analysis"]["results"][0]
        self.assertEqual(result, {**self.raw["analysis"]["results"][0], "kind": "Fact"})
        self.assertEqual(result["baseline_value"], 74)

    def test_non_learning_paper_and_incomplete_experiment_metadata_remain_valid(self):
        analysis = self.raw["analysis"]
        analysis["task"] = [{"task": "构建机器人评测数据集", "block_ids": ["b000001"]}]
        analysis["results"] = [{"text": "覆盖了未见过的物体类别。", "block_ids": ["b000004"], "value": 0}]
        analysis.pop("training_set")
        analysis.pop("difference")
        self.raw["missing_information"]["training_set"] = {"status": "not_applicable", "reason": "无模型训练。"}
        self.raw["missing_information"]["difference"] = {"status": "insufficient_evidence", "reason": "原文只给结果对比。"}
        checks = {}
        normalized = validate_response(self.request, json.dumps(self.raw), diagnostics=checks)
        self.assertTrue(checks["core_content_complete"])
        self.assertEqual(normalized["analysis"]["results"][0]["value"], 0)
        self.assertNotIn("baseline", normalized["analysis"]["results"][0])
        self.assertEqual(normalized["analysis"]["training_set"], [])
        del self.raw["missing_information"]["difference"]
        normalized = validate_response(self.request, json.dumps(self.raw), diagnostics=checks)
        self.assertFalse(checks["core_content_complete"])
        self.assertEqual(normalized["missing_information"]["difference"], {"status": "unknown"})

    def test_research_core_metrics_distinguish_reported_not_applicable_and_other_gaps(self):
        for section in ("training_set", "benchmark", "results"):
            for status in (None, "not_reported", "insufficient_parse", "insufficient_evidence", "not_applicable"):
                with self.subTest(section=section, status=status):
                    raw = deepcopy(self.raw)
                    raw["analysis"].pop(section)
                    if status is not None:
                        raw["missing_information"][section] = {"status": status, "reason": "合成缺失说明。"}
                    checks = {}
                    result = validate_response(self.request, json.dumps(raw), diagnostics=checks)
                    self.assertTrue(checks["full_validation_passed"])
                    self.assertEqual(checks["core_content_complete"], status == "not_applicable")
                    self.assertEqual(result["missing_information"][section]["status"], status or "unknown")

        raw = deepcopy(self.raw)
        raw["research_types"] = ["理论分析"]
        for section in ("training_set", "benchmark", "results"):
            raw["analysis"].pop(section)
            raw["missing_information"][section] = {"status": "not_applicable", "reason": "纯理论推导，未训练或执行实验。"}
        checks = {}
        validate_response(self.request, json.dumps(raw), diagnostics=checks)
        self.assertTrue(checks["core_content_complete"])

    def test_contradictions_bad_reference_invalid_number_and_missing_core_fail(self):
        changes = (
            (lambda raw: raw["analysis"].pop("methods"), "required"),
            (lambda raw: raw["analysis"].update(methods=[]), "minItems"),
            (lambda raw: raw["analysis"]["results"][0].update(block_ids=["b999999"]), "block_id"),
            (lambda raw: raw["analysis"]["results"][0].update(value=float("nan")), "json_nonfinite_number"),
            (lambda raw: raw["reassessment"]["relevance"].update(score=6), "maximum"),
            (lambda raw: raw["reassessment"]["relevance"].update(score=4.0), "type"),
            (lambda raw: raw.update(abstract_zh="English only"), "pattern"),
            (lambda raw: raw.update(paper={"id": "2612.00001"}), "additionalProperties"),
            (lambda raw: raw["missing_information"].update(
                difference={"status": "not_reported", "reason": "矛盾。"}), "conflicting_missing_information"),
        )
        for edit, constraint in changes:
            with self.subTest(constraint=constraint):
                raw = deepcopy(self.raw)
                edit(raw)
                checks = {}
                with self.assertRaises(ValueError):
                    validate_response(self.request, json.dumps(raw), diagnostics=checks)
                self.assertIn(constraint, {row["constraint"] for row in checks["errors"]})

    def test_reading_report_folds_translation_and_scores_and_retains_all_content(self):
        methods = self.raw["analysis"]["methods"][0]
        methods.update(text="连续完整段落。" * 1000 + "\n\n完结标记")
        self.raw["analysis"]["limitations"].append({"text": "<script>关键作者说明</script>", "basis": "author_claim",
                                                   "block_ids": ["b000004"]})
        response = validate_response(self.request, json.dumps(self.raw))
        rendered = render_review([self.target], [{"paper": self.request.paper, "alias": "M1", "response": response,
                                                 "schema_version": NORMALIZED_V3}], ())
        self.assertIn("https://arxiv.org/abs/2612.11656v1", rendered)
        for group in GROUPS.values():
            for name in group.values():
                self.assertIn(f"**{name}**", rendered)
        self.assertIn("<summary>中文摘要翻译</summary>", rendered)
        self.assertIn("<summary>R/T 评分依据与证据</summary>", rendered)
        self.assertIn("Block ID 存在性校验不代表语义正确", rendered)
        body, evidence = rendered.split("<details>\n<summary>正文证据引用（按栏目与条目顺序）</summary>")
        self.assertNotRegex(body, r"\bb\d{6,}\b")
        folded_refs = evidence.split("</details>", 1)[0]
        expected_refs = []
        for group in GROUPS.values():
            for key, label in group.items():
                entries = response["analysis"][key]
                if key == "core_idea":
                    entries = [entries]
                for index, item in enumerate(entries, 1):
                    expected_refs.extend(item["block_ids"])
                    self.assertIn(f"**{label} {index}** 〔{', '.join(item['block_ids'])}〕", folded_refs)
        self.assertEqual(re.findall(r"\bb\d{6,}\b", folded_refs), expected_refs)
        self.assertIn("**R 5** 直接研究动作条件状态预测。 〔b000002〕", evidence)
        self.assertIn("<br><br>完结标记", rendered)
        self.assertNotIn("**常见路线**", rendered)
        self.assertIn("在合成拾取中，动作条件状态预测。输入为当前状态、动作，输出为下一状态。", rendered)
        self.assertIn("用一条转移路径预测所有状态。最接近的工作是SingleTransition。将共享转移", rendered)
        self.assertIn("**基于证据的分析**", rendered)
        self.assertIn("**作者说明** &lt;script&gt;关键作者说明&lt;/script&gt;", rendered)
        self.assertIn("**基线数值** 74", rendered)
        self.assertNotIn("推荐理由", rendered)
        self.assertEqual(report_lengths(response)["methods_characters"], len(methods["text"]))


    def test_visible_lengths_and_folded_results_preserve_historical_content(self):
        result = self.raw["analysis"]["results"][0]
        result.update(value=0, condition="仅折叠展示的实验条件")
        self.raw["analysis"]["results"].insert(0, {"text": "仅定性结论", "block_ids": ["b000002"]})
        response = validate_response(self.request, json.dumps(self.raw))
        before = deepcopy(response)
        row = {"paper": self.request.paper, "alias": "M1", "response": response, "schema_version": NORMALIZED_V3}
        review = render_review([self.target], [row], ())
        visible = re.sub(r"<details>.*?</details>", "", review, flags=re.S)
        self.assertIn(result["text"], visible)
        self.assertIn("仅定性结论", visible)
        self.assertNotIn(result["condition"], visible)
        folded = review.split("<summary>实验数值与比较条件</summary>")[1].split("</details>")[0]
        for detail in ("**Results 2**", "**数值** 0", result["condition"], "**基线数值** 74"):
            self.assertIn(detail, folded)
        lengths = report_lengths(response)
        self.assertEqual(lengths["visible_section_characters"]["results"], len(result["text"]) + len("仅定性结论"))
        self.assertEqual(lengths["visible_body_characters"], sum(lengths["visible_section_characters"].values()))
        self.assertEqual(lengths["methods_share_of_visible_body"],
                         lengths["methods_characters"] / lengths["visible_body_characters"])
        self.assertEqual(before, response)


class ContentValidationExperimentTests(TestCase):
    def test_concise_comparison_parallel_inputs_and_shared_retry(self):
        models = ("deepseek-v4.1-flash-1017", "glm-5.4", "kimi-k3.1-pro")
        body_only_prompt = "0e8233e9744d29cbe94cae7b092d09f42e31fda149c12ab18a72d6949188909a"
        example = json.loads(EXAMPLE.with_name(CONCISE_PROMPT + ".json").read_bytes())
        for transient in (False, True):
            with self.subTest(transient=transient), TemporaryDirectory() as directory:
                args, prepared = create_prepared(Path(directory), CONCISE_COMPARISON)
                args.max_output_tokens = MAX_OUTPUT_TOKENS
                args.max_cost_cny = "30"
                with patch.dict("os.environ", {"L2_DASHSCOPE_PROFILE": ""}):
                    profiles = load_options(args)
                self.assertEqual(tuple(profiles[2]), models)
                self.assertEqual(list(prepared), ["2612.11656"])
                paper = prepared["2612.11656"]
                barrier = Barrier(3)

                def complete(**params):
                    if len(client.requests) <= 3:
                        barrier.wait(timeout=5)
                        if transient:
                            raise provider_error(503)
                    return nullcontext(iter([{"model": params["model"], "choices": [
                        {"index": 0, "delta": {"content": json.dumps(example)}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 12000, "completion_tokens": 1500}}]))

                client = Client(complete, catalog=models)
                with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}), patch.dict(
                        FLASH_BASELINE, {"input_sha256": paper.input_sha256,
                                         "prompt_sha256": body_only_prompt}):
                    report = compare(args, profiles, client_factory=lambda *_: client)
                self.assertEqual(report["config"]["planned_analyses"], 3)
                self.assertEqual(report["config"]["max_requests"], 4)
                self.assertEqual(report["config"]["max_concurrent_requests"], 3)
                self.assertEqual(report["config"]["max_run_output_tokens"], 131072)
                self.assertEqual(report["retry_requests"], int(transient))
                self.assertEqual(report["published_analyses"], 1 if transient else 3)
                self.assertEqual(len(client.requests), 4 if transient else 3)
                self.assertEqual({call["model"] for call in client.requests}, set(models))
                for call in client.requests:
                    self.assertEqual(call["messages"][1], paper.messages()[1])
                    self.assertEqual(sha256(call["messages"][0]["content"].encode()).hexdigest(),
                                     body_only_prompt)
                    self.assertEqual(call["max_completion_tokens"], 32768)
                review = (args.output_dir / "review.md").read_text()
                self.assertFalse(any(model in review for model in models))
                rows = json.loads((args.output_dir / "l2_results.json").read_bytes())
                self.assertEqual([row["attempts"][0]["requested_model"] for row in rows], list(models))
                for row in rows:
                    if row["response"]:
                        lengths = row["content_lengths"]
                        other = sum(n for k, n in lengths["visible_section_characters"].items() if k != "methods")
                        self.assertEqual(lengths["other_sections_characters"], other)
                        self.assertEqual(report["content_metrics"]["mean_other_sections_characters"], other)
                        self.assertIn(example["analysis"]["methods"][-1]["text"], review)

    def test_concise_comparison_stops_before_api_if_control_differs(self):
        with TemporaryDirectory() as directory:
            args, _ = create_prepared(Path(directory), CONCISE_COMPARISON)
            args.max_cost_cny = "30"
            with self.assertRaisesRegex(ValueError, "output limit"):
                load_options(args)
            args.max_output_tokens = MAX_OUTPUT_TOKENS
            client = Client(lambda **_: self.fail("Unexpected generation"))
            profiles = load_profiles(json.loads(FINAL_PROFILE.read_bytes()), models=FINAL_MODELS)
            with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}):
                report = compare(args, profiles, client_factory=lambda *_: client)
            self.assertEqual(report["preflight"]["status"], "flash_baseline_mismatch")
            self.assertEqual(client.catalog_calls, 0)
            self.assertEqual(report["paid_requests_attempted"], 0)

    def test_concise_mode_retries_once_and_uses_original_v3_input_and_new_prompt(self):
        profiles = load_profiles(json.loads(FINAL_PROFILE.read_bytes()), models=(FLASH,))
        with TemporaryDirectory() as directory:
            args, original = create_prepared(Path(directory), CONCISE)
            args.max_output_tokens = MAX_OUTPUT_TOKENS
            self.assertEqual(list(original), ["2612.11656"])
            old = original["2612.11656"]
            example = json.loads(EXAMPLE.with_name(CONCISE_PROMPT + ".json").read_bytes())
            V3_VALIDATOR.validate(example)

            def complete(**params):
                if len(client.requests) == 1:
                    raise provider_error(503)
                return nullcontext(iter([{"model": FLASH, "choices": [
                    {"index": 0, "delta": {"content": json.dumps(example)}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 15000, "completion_tokens": 1200}}]))

            client = Client(complete, catalog=(FLASH,))
            with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}):
                report = compare(args, profiles, client_factory=lambda *_: client)
            self.assertEqual(len(client.requests), 2)
            self.assertEqual(report["published_analyses"], 1)
            self.assertEqual(report["config"]["models"], [FLASH])
            self.assertEqual(report["config"]["planned_analyses"], 1)
            self.assertEqual(report["config"]["max_requests"], 2)
            self.assertEqual(report["config"]["retry_request_pool"], 1)
            self.assertEqual(report["config"]["max_run_output_tokens"], 65536)
            system, user = client.requests[0]["messages"]
            self.assertEqual(user, old.messages()[1])
            self.assertNotEqual(system, old.messages()[0])
            self.assertIn("800–1300", system["content"])
            self.assertEqual(report["prompt_sha256"], sha256(system["content"].encode()).hexdigest())
            rows = json.loads((args.output_dir / "l2_results.json").read_bytes())
            row, = rows
            self.assertEqual(row["paper"], old.paper)
            self.assertEqual(row["prompt_version"], CONCISE_PROMPT)
            self.assertEqual(row["prompt_sha256"], report["prompt_sha256"])
            self.assertEqual(row["model_output_schema_version"], V3)
            self.assertEqual(row["schema_version"], NORMALIZED_V3)
            lengths = row["content_lengths"]
            self.assertEqual(len(lengths["visible_section_characters"]), 13)
            self.assertEqual(lengths["visible_body_characters"], report["content_metrics"]["mean_visible_body_characters"])
            self.assertIn(example["analysis"]["results"][0]["text"], (args.output_dir / "review.md").read_text())
            del lengths["visible_body_characters"], lengths["visible_section_characters"], lengths["methods_share_of_visible_body"]
            self.assertEqual(content_metrics(rows)["content_metrics"], report["content_metrics"])


    def test_four_models_share_verified_abstract_and_v3_input_with_separate_artifacts(self):
        region, verified, raw_profiles = load_profiles(json.loads(FINAL_PROFILE.read_bytes()), models=FINAL_MODELS)
        profiles = {name: replace(profile, stream=False) for name, profile in raw_profiles.items()}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            args, inputs = create_prepared(root, CONTENT_VALIDATION)
            (root / "v2").mkdir()
            _, old_inputs = create_prepared(root / "v2", FINAL_SELECTION)
            args.max_output_tokens = MAX_OUTPUT_TOKENS
            self.assertEqual(list(inputs), list(old_inputs))
            self.assertEqual(inputs.keys(), old_inputs.keys())
            self.assertTrue(all(inputs[key].parse_hashes == old_inputs[key].parse_hashes for key in inputs))

            def complete(**params):
                body = json.loads(params["messages"][1]["content"])
                request = inputs[body["paper"]["id"]]
                self.assertEqual(ARCHIVE_ABSTRACT, body["archive_abstract"])
                self.assertEqual(request.messages(), params["messages"])
                raw = json.loads(EXAMPLE.read_bytes())
                if request.paper_id == "2612.11656" and params["model"] == FINAL_MODELS[0]:
                    del raw["analysis"]["methods"]
                if request.paper_id == "2612.11656" and params["model"] == FINAL_MODELS[1]:
                    del raw["analysis"]["training_set"], raw["analysis"]["benchmark"]
                    raw["missing_information"]["training_set"] = {"status": "not_reported", "reason": "原文未交代训练数据。"}
                    raw["analysis"]["task"].extend([
                        {"task": "仅输入明确", "input": "状态", "output": None, "block_ids": ["b000002"]},
                        {"task": "仅输出明确", "output": "结论", "block_ids": ["b000002"]},
                        {"task": "输入输出均未说明", "block_ids": ["b000002"]},
                    ])
                usage = {"prompt_tokens": 12345, "completion_tokens": 1500,
                         "completion_tokens_details": {"reasoning_tokens": 500}}
                return successful(params["model"], json.dumps(raw), usage=usage)

            client = Client(complete, catalog=FINAL_MODELS)
            with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "only-a-mock"}):
                report = compare(args, (region, verified, profiles), client_factory=lambda *_: client)
            self.assertEqual(report["config"]["models"], list(FINAL_MODELS))
            self.assertEqual(report["config"]["max_concurrent_requests"], 8)
            self.assertEqual(report["config"]["max_requests"], 15)
            self.assertEqual(report["analysis_protocol"]["model_output_schema_version"], V3)
            self.assertTrue(all(row["archive_abstract_sha256"] == inputs[row["paper"]["id"]].target_abstract_sha256
                                for row in report["inputs"]))
            self.assertEqual(len(client.requests), 12)
            self.assertEqual(report["published_analyses"], 11)
            self.assertEqual(report["validation"]["first_schema_pass_rate"], 11 / 12)
            self.assertEqual(report["validation"]["core_content_complete_rate"], 10 / 12)
            content = report["content_metrics"]
            self.assertEqual(content["published_lengths_measured"], 11)
            self.assertEqual(content["missing_required_fields"], {"analysis.methods": 1})
            self.assertEqual(content["missing_sections_by_status"]["base_model"], {"not_applicable": 11})
            self.assertEqual(content["missing_sections_by_status"]["training_set"], {"not_reported": 1})
            self.assertEqual(content["missing_sections_by_status"]["benchmark"], {"unknown": 1})
            coverage = content["section_coverage"]
            self.assertEqual(set(coverage), {key for group in GROUPS.values() for key in group})
            self.assertEqual(coverage["task"], {"reported": 11, "explained_missing": 0, "unknown": 0, "coverage_rate": 1})
            self.assertEqual(coverage["training_set"], {"reported": 10, "explained_missing": 1, "unknown": 0,
                                                        "coverage_rate": 10 / 11})
            self.assertEqual(coverage["benchmark"], {"reported": 10, "explained_missing": 0, "unknown": 1,
                                                     "coverage_rate": 10 / 11})
            self.assertEqual(coverage["base_model"], {"reported": 0, "explained_missing": 11, "unknown": 0,
                                                      "coverage_rate": 0})
            self.assertEqual(content["task_io"], {"task_entries": 14, "with_input": 12, "with_output": 12, "with_both": 11,
                                                  "input_rate": 12 / 14, "output_rate": 12 / 14, "both_rate": 11 / 14})
            self.assertGreater(content["mean_methods_share_of_report"], 0)
            rows = json.loads((args.output_dir / "l2_results.json").read_bytes())
            self.assertEqual({row["schema_version"] for row in rows}, {NORMALIZED_V3})
            self.assertEqual(rows[1]["first_output"]["task_io"], {"task_entries": 4, "with_input": 2, "with_output": 2,
                                                                 "with_both": 1})
            self.assertEqual(rows[1]["attempts"][0]["usage"]["reasoning_tokens"], 500)
            self.assertGreater(rows[1]["content_lengths"]["report_characters"], rows[1]["content_lengths"]["methods_characters"])
            selections = json.loads((args.output_dir / "l3_selection_comparison.json").read_bytes())
            self.assertEqual(set(selections), {"M1", "M2", "M3", "M4"})
            self.assertEqual(sorted(len(entry["automatic"]) for entry in selections.values()), [2, 3, 3, 3])
            self.assertTrue(all(ARCHIVE_ABSTRACT not in path.read_text() for path in args.output_dir.iterdir()))
            review = (args.output_dir / "review.md").read_text()
            self.assertEqual(review.count("<summary>中文摘要翻译</summary>"), 11)
            self.assertTrue(all(model not in review for model in FINAL_MODELS))

    def test_tampered_cached_archive_abstract_cannot_reach_the_model(self):
        with TemporaryDirectory() as directory:
            args, _ = create_prepared(Path(directory), CONTENT_VALIDATION)
            path = args.cache_dir / "prepared.json"
            prepared = json.loads(path.read_bytes())
            prepared["archive_abstracts"]["2612.11656v1"] = "tampered"
            path.write_text(json.dumps(prepared))
            with self.assertRaisesRegex(ValueError, "archive abstract"):
                load_prepared(args)
