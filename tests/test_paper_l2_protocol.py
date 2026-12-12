from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from unittest import TestCase

from paper_analysis_scheduler import empty_analysis_state, record_attempt
from paper_l2_analysis import (LiveModelBackend, MockModelBackend, ModelReply, inspect_response, prepare_l2,
                               record_l2_completion, run_l2, validate_response)
from paper_l2_protocol import ADAPTER_VERSION, NORMALIZED_V2, STATEMENT_KINDS, V2, V2_SCHEMA, V2_VALIDATOR, section
from test_paper_l2_analysis import sample_output, synthetic_document, target

EXAMPLE_V2 = Path(__file__).resolve().parents[1] / "docs/examples/paper-l2-analysis-v2.json"


def without_kind(item):
    return {key: value for key, value in item.items() if key != "kind"}


def v1_to_v2_fixture(response):
    """Replay an available V1 analysis in the new wire format without model inference."""
    raw = deepcopy(response)
    del raw["schema_version"], raw["paper"]
    raw["missing_information"] = {}
    for name in ("contribution", "recommendation"):
        raw["overview"][name].pop("kind")
    for name in ("exclusion", "uncertainty"):
        if raw["reassessment"][name]:
            raw["reassessment"][name].pop("kind")
    analysis = raw["analysis"]
    for name in STATEMENT_KINDS:
        wrapped = section(analysis, name)
        items = [without_kind(item) for item in wrapped["items"]]
        if wrapped["status"] != "reported":
            raw["missing_information"][name] = {"status": wrapped["status"], "reason": wrapped["reason"]}
        parent, dot, child = name.partition(".")
        if dot:
            analysis[parent][child] = items
        else:
            analysis[parent] = items
    for wrapper, fields in (("training", ("details",)), ("experiments", ("protocols", "key_results"))):
        wrapped = analysis[wrapper]
        flag = wrapped.pop("status")
        if flag != "reported":
            reason = wrapped.pop("reason")
            for field in fields:
                name = f"{wrapper}.{field}" if wrapper == "experiments" else wrapper
                raw["missing_information"][name] = {"status": flag, "reason": reason}
        if wrapper == "training":
            analysis[wrapper] = wrapped["details"]
    return raw


def v2_output(request, r=5, t=4):
    return v1_to_v2_fixture(sample_output(request, r, t))


class V2ProtocolTests(TestCase):
    def setUp(self):
        self.row = target("2612.10944")
        self.document = synthetic_document(self.row)
        self.request = prepare_l2(self.document, self.row, protocol=V2)
        self.raw = v2_output(self.request)

    def validate(self, raw=None):
        diagnostics = {}
        saved = validate_response(self.request, json.dumps(self.raw if raw is None else raw), diagnostics=diagnostics)
        return saved, diagnostics

    def test_prompt_example_uses_same_document_input_and_l1_rubric(self):
        V2_VALIDATOR.check_schema(V2_SCHEMA)
        v1 = prepare_l2(self.document, self.row)
        self.assertEqual(self.request.messages()[1], v1.messages()[1])
        self.assertEqual(self.request.input_sha256, v1.input_sha256)
        v2_prompt = self.request.messages()[0]["content"]
        l1 = v1.messages()[0]["content"].split("# 与 L1 共用的研究方向和评分依据")[1].split("# 分析要求")[0]
        self.assertIn(l1, v2_prompt)
        self.assertNotIn("{{", v2_prompt)
        output, diagnostics = self.validate(json.loads(EXAMPLE_V2.read_bytes()))
        self.assertEqual(output["paper"], self.request.paper)
        self.assertTrue(diagnostics["core_content_complete"])
        self.assertTrue(diagnostics["full_validation_passed"])

    def test_replay_preserves_saved_v1_content_and_evidence_including_roles(self):
        v1 = sample_output(self.request)
        self.assertEqual(validate_response(prepare_l2(self.document, self.row), json.dumps(v1)), v1)
        v1_snapshot = deepcopy(v1)
        raw_snapshot = deepcopy(self.raw)
        saved, diagnostics = self.validate()
        self.assertEqual(saved["schema_version"], NORMALIZED_V2)
        self.assertEqual(saved["paper"], v1["paper"])
        for field in ("overview", "reassessment"):
            self.assertEqual(saved[field], v1[field])
        analysis = deepcopy(saved["analysis"])
        self.assertIsNone(analysis["experiments"]["key_results"][0].pop("dataset"))
        self.assertEqual(analysis, v1["analysis"])
        self.assertEqual(v1, v1_snapshot)
        self.assertEqual(self.raw, raw_snapshot)
        self.assertEqual(diagnostics["citation_total"], diagnostics["citation_valid"])

    def test_optional_metadata_gaps_and_confirmed_missing_information(self):
        analysis = self.raw["analysis"]
        analysis["training"][0].pop("unit")
        analysis["training"][0].pop("condition")
        result = analysis["experiments"]["key_results"][0]
        for field in ("benchmark", "unit", "condition", "baseline"):
            del result[field]
        analysis["experiments"]["protocols"] = []
        self.raw["missing_information"]["experiments.protocols"] = {
            "status": "insufficient_parse", "reason": "协议表缺失"}
        analysis["research_inspiration"] = []
        saved, diagnostics = self.validate()
        self.assertIsNone(saved["analysis"]["training"]["details"][0]["unit"])
        normalized = saved["analysis"]["experiments"]
        self.assertTrue(all(normalized["key_results"][0][key] is None
                            for key in ("benchmark", "dataset", "unit", "condition", "baseline")))
        self.assertEqual(normalized["key_results"][0]["value"], 82)
        self.assertEqual(normalized["status"], "reported")
        self.assertEqual(saved["missing_information"]["experiments.protocols"]["status"], "insufficient_parse")
        self.assertEqual(saved["analysis"]["research_inspiration"]["status"], "unknown")
        self.assertEqual(saved["missing_information"]["research_inspiration"], {"status": "unknown"})
        self.assertTrue(diagnostics["full_validation_passed"])
        self.assertFalse(diagnostics["core_content_complete"])

    def test_true_exclusion_and_uncertainty_require_evidenced_explanations(self):
        reassessment = self.raw["reassessment"]
        reassessment.update(excluded=True, uncertain=True)
        del reassessment["exclusion"]
        _, _, observed = inspect_response(json.dumps(self.raw), self.request.block_ids, V2)
        self.assertIn({"path": ["reassessment"], "constraint": "required", "missing_fields": ["exclusion"]},
                      observed["errors"])
        self.assertTrue(any(row["path"] == ["reassessment", "uncertainty"] for row in observed["errors"]))
        reassessment.update(exclusion={"text": "合成排除说明", "block_ids": ["b000002"]},
                            uncertainty={"text": "合成不确定说明", "block_ids": ["b000004"]})
        saved, _ = self.validate()
        for key in ("exclusion", "uncertainty"):
            self.assertEqual(saved["reassessment"][key], {**reassessment[key], "kind": "Analysis"})

    def test_core_errors_and_citations_are_diagnosed_together_without_response_data(self):
        self.raw["analysis"]["method"] = []
        self.raw["missing_information"]["training"] = {"status": "not_applicable", "reason": "contradictory"}
        result = self.raw["analysis"]["experiments"]["key_results"][0]
        del result["value"], result["metric"]
        self.raw["reassessment"]["relevance"]["score"] = 6
        self.raw["reassessment"]["inspiration"]["score"] = 4.0
        self.raw["overview"]["contribution"]["block_ids"] = ["b123456"]
        self.raw["credential_in_key"] = {"block_ids": ["original_paper_content"]}
        diagnostics = {}
        with self.assertRaises(ValueError):
            validate_response(self.request, json.dumps(self.raw), diagnostics=diagnostics)
        self.assertTrue(diagnostics["json_valid"])
        self.assertFalse(diagnostics["schema_valid"])
        self.assertFalse(diagnostics["full_validation_passed"])
        self.assertFalse(diagnostics["core_content_complete"])
        self.assertEqual(diagnostics["citation_total"] - diagnostics["citation_valid"], 2)
        self.assertIn({"path": ["analysis", "experiments", "key_results", 0], "constraint": "required",
                       "missing_fields": ["metric", "value"]}, diagnostics["errors"])
        self.assertEqual({row["constraint"] for row in diagnostics["errors"]},
                         {"minItems", "required", "maximum", "type", "additionalProperties", "block_id",
                          "conflicting_missing_information"})
        for raw in ("b123456", "credential_in_key", "original_paper_content", "contradictory"):
            self.assertNotIn(raw, json.dumps(diagnostics))

    def test_strict_json_scores_and_spoofed_identity_are_rejected(self):
        for text, constraint in (
                ("{}", "required"), ('{"x": 1, "x":2}', "json_duplicate_key"),
                ('{"x":NaN}', "json_nonfinite_number"), ('{"x":1e999}', "json_nonfinite_number"),
                ('{"x":Infinity}', "json_nonfinite_number"), ('{\"x\": "\\ud800"}', "json"), ("{", "json")):
            with self.subTest(text=text):
                diagnostics = {}
                with self.assertRaises(ValueError):
                    validate_response(self.request, text, diagnostics=diagnostics)
                self.assertEqual(diagnostics["errors"][0]["constraint"], constraint)
        for score in (True, False, -1, "3", 3.0):
            with self.subTest(score=score):
                self.raw["reassessment"]["relevance"]["score"] = score
                with self.assertRaises(ValueError):
                    self.validate()
        self.raw["reassessment"]["relevance"]["score"] = 3
        self.raw["paper"] = {"id": "2612.00001"}
        with self.assertRaisesRegex(ValueError, "additionalProperties"):
            self.validate()

    def test_completion_binds_saved_v2_projection_and_mock_stays_isolated(self):
        def reply(_):
            return ModelReply("test", json.dumps(self.raw))

        class LiveStub(LiveModelBackend):
            def generate(self, messages):
                return reply(messages)

        state = empty_analysis_state()
        mock = run_l2(self.request, MockModelBackend(reply))
        self.assertEqual(mock.status, "mock_validated")
        with self.assertRaisesRegex(ValueError, "validated live"):
            record_l2_completion(state, mock)
        live = run_l2(self.request, LiveStub())
        self.assertEqual(live.to_dict()["adapter_version"], ADAPTER_VERSION)
        self.assertEqual(live.to_dict()["model_output_schema_version"], V2)
        self.assertNotIn("_validated_model_output", live.to_dict())
        record_attempt(state, self.row, "parsed", details=self.request.parse_hashes)
        different = replace(live, request=replace(self.request, input_sha256="0" * 64))
        with self.assertRaisesRegex(ValueError, "diverges"):
            record_l2_completion(state, different)
        record_l2_completion(state, live)
        success = state["records"]["2612.10944v1"]["last_success"]
        self.assertEqual(success["schema_version"], NORMALIZED_V2)
        self.assertEqual(success["input_sha256"], self.request.input_sha256)
