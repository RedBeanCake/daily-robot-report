from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
import json
from unittest import TestCase

from paper_l2_analysis import prepare_l2, validate_response
from paper_l2_content import V3
from paper_l2_dashscope import RunBudget, load_profiles
from paper_l2_model_experiment import FINAL_PROFILE
from paper_l2_resilient import POLISH_EXAMPLE, POLISH_PROMPT, ResilientRequest, comparison, original_items, render
from paper_l2_stage1 import MODEL, PARTIAL, parse_stage1, run_candidate
from test_paper_l2_analysis import synthetic_document, target
from test_paper_l2_content import ARCHIVE_ABSTRACT, EXAMPLE
from test_paper_l2_model_experiment import Client


class StageOneTests(TestCase):
    def setUp(self):
        self.target = target("2612.11656")
        self.request = prepare_l2(synthetic_document(self.target), self.target, protocol=V3,
                                  archive_abstract=ARCHIVE_ABSTRACT)
        self.raw = json.loads(EXAMPLE.read_bytes())
        self.analysis = self.raw["analysis"]

    def parse(self):
        return parse_stage1(self.request, json.dumps(self.raw))

    def test_clean_matches_strict(self):
        result = self.parse()
        self.assertEqual(result["content_status"], "complete")
        self.assertEqual(result["response"], validate_response(self.request, json.dumps(self.raw)))
        self.assertIsNone(result["facts_verified"])
        self.assertTrue(result["references_valid"])

    def test_benign_repairs_match_strict_original(self):
        expected = self.parse()["response"]
        self.analysis["Core Idea"] = [self.analysis.pop("core_idea")]
        method = self.analysis["methods"] = self.analysis["methods"][0]
        method["blockIds"] = method.pop("block_ids") * 2
        self.analysis["task"][0]["Input"] = self.analysis["task"][0].pop("input")
        self.analysis["difference"][0]["noise"] = "unused"
        self.raw["reassessment"]["notes"] = True
        answer = "```json\n" + json.dumps(self.raw) + "\n```"
        result = parse_stage1(self.request, answer)
        self.assertEqual(result["content_status"], "repaired")
        self.assertFalse(result["first_output"]["json_valid"])
        self.assertTrue(result["normalized_validation"]["schema_valid"])
        self.assertEqual(result["response"], expected)
        with self.assertRaises(ValueError):
            validate_response(self.request, answer)

    def test_bad_refs_quarantined_locally(self):
        self.analysis["methods"][0]["block_ids"].append("b999999")
        self.analysis["methods"].append({"text": "未核实条目", "block_ids": ["b999998"]})
        self.analysis["limitations"][0]["basis"] = "maybe"
        result = self.parse()
        self.assertEqual(result["content_status"], "partial")
        self.assertFalse(result["references_valid"])
        self.assertFalse(result["normalized_validation"]["full_validation_passed"])
        source = result["response"]
        self.assertEqual(source["schema_version"], PARTIAL)
        self.assertEqual(source["analysis"]["methods"][0]["block_ids"], ["b000002"])
        self.assertEqual(result["unverified"][-1]["basis"], "unknown")
        self.assertEqual(len(result["unverified"]), 2)
        self.assertNotIn("未核实条目", ResilientRequest(source, polished=True).messages()[1]["content"])
        self.assertNotIn("b99999", str(source))

    def test_unknown_scores_and_flags_do_not_default(self):
        for field, invalid in (("excluded", 0), ("uncertain", "false"),
                               ("relevance", dict(self.raw["reassessment"]["relevance"], score=True)),
                               ("inspiration", dict(self.raw["reassessment"]["inspiration"], score=6))):
            with self.subTest(field=field):
                raw = deepcopy(self.raw)
                raw["reassessment"][field] = invalid
                result = parse_stage1(self.request, json.dumps(raw))
                self.assertIsNone(result["response"]["reassessment"])
                self.assertEqual(result["content_status"], "partial")

    def test_no_derived_numbers_or_guessed_metadata(self):
        self.analysis["task"][0]["input"] = 123
        self.analysis["results"][0]["value"] = "82% ± 1"
        result = self.parse()
        values = result["response"]["analysis"]
        self.assertNotIn("value", values["results"][0])
        self.assertNotIn("input", values["task"][0])
        self.assertEqual(values["results"][0]["text"], self.analysis["results"][0]["text"])
        self.assertEqual(result["content_status"], "partial")

    def test_ambiguous_alias_is_not_silently_selected(self):
        self.analysis["methods"][0]["Text"] = "different"
        result = self.parse()
        self.assertEqual(result["content_status"], "partial")
        self.assertEqual(result["response"]["analysis"]["methods"], [])
        self.assertEqual(result["response"]["missing_information"]["methods"], {"status": "unknown"})

    def test_bad_json_and_empty_are_unusable(self):
        for text in ("{}", "[]", '{"a":1,"a":2}', '{"value":NaN}', "invalid", '{"analysis":{"methods":7}}'):
            self.assertEqual(parse_stage1(self.request, text)["content_status"], "unusable")

    def test_request_and_response_binding(self):
        for field, value in (("id", "2612.12345"), ("version", True), ("input_sha256", "f"*64)):
            with self.assertRaises(ValueError):
                parse_stage1(self.request, json.dumps(dict(self.raw, paper={field: value})))
        for field, value in (("block_ids", frozenset()), ("source_sha256", "0"*64), ("input_sha256", "0"*64)):
            with self.assertRaises(ValueError):
                parse_stage1(replace(self.request, **{field: value}), json.dumps(self.raw))

    def test_partial_works_with_real_editor_adapter_and_mock_transport(self):
        del self.analysis["core_idea"], self.analysis["task"], self.raw["reassessment"]
        self.analysis["methods"].append({"text": "不得转交", "block_ids": []})
        raw = json.dumps(self.raw, ensure_ascii=False)
        outputs = iter([raw, POLISH_EXAMPLE])

        def complete(**_):
            return nullcontext(iter([{"model": MODEL, "choices": [
                {"index": 0, "delta": {"content": next(outputs)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 500}}]))

        client = Client(complete)
        profile = load_profiles(json.loads(FINAL_PROFILE.read_text()), models=(MODEL,))[2][MODEL]
        budget = RunBudget(max_requests=2, max_output_tokens=40960, limit_cny=Decimal("30"))
        result = run_candidate(self.request, client, profile, budget, "mock-only")
        first, second = client.requests
        self.assertEqual(first["model"], second["model"])
        self.assertEqual(first["model"], MODEL)
        self.assertNotIn("enable_thinking", first.get("extra_body", {}))
        self.assertIs(second["extra_body"]["enable_thinking"], False)
        self.assertEqual(second["messages"][0]["content"], POLISH_PROMPT)
        self.assertNotIn("不得转交", second["messages"][1]["content"])
        self.assertEqual(result["private_raw_response"], raw)
        self.assertEqual(result["execution"], "received")
        self.assertEqual(result["content_status"], "partial")
        self.assertTrue(result["stage2"]["validation"]["passed"])
        source = result["response"]
        self.assertIn("未知", render(original_items(source), source, polished=True)[0])
        review = comparison([dict(result["stage2"], stage1=source, title="Mock", id="2612.11656v1")], polished=True)
        self.assertIn("R 未知 / T 未知", review)
        self.assertNotIn("不得转交", review)

    def test_safe_decimal_and_singleton_root(self):
        expected = self.parse()["response"]
        self.analysis["results"][0]["value"] = "82"
        result = parse_stage1(self.request, json.dumps([self.raw]))
        self.assertEqual(result["response"], expected)
        self.assertEqual(result["content_status"], "repaired")
        self.analysis["results"][0]["value"] = "0.123456789012345678901"
        self.assertNotIn("value", self.parse()["response"]["analysis"]["results"][0])

    def test_missing_evidence_and_missing_observation_are_distinct(self):
        del self.analysis["methods"][0]["block_ids"], self.analysis["benchmark"]
        self.raw["reassessment"]["inspiration"]["block_ids"] = ["b000002", "b999999"]
        result = self.parse()
        self.assertFalse(result["references_valid"])
        self.assertIsNone(result["response"]["reassessment"])
        self.assertEqual(result["response"]["missing_information"]["benchmark"]["status"], "unknown")
        self.assertEqual(result["unverified"][0]["item"]["text"], self.analysis["methods"][0]["text"])

    def test_editor_skipped_on_unusable_output(self):
        client = Client(lambda **_: nullcontext(iter([{"model": MODEL, "choices": [
            {"index": 0, "delta": {"content": "not JSON"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 500}}])))
        profile = load_profiles(json.loads(FINAL_PROFILE.read_text()), models=(MODEL,))[2][MODEL]
        budget = RunBudget(max_requests=2, max_output_tokens=40960, limit_cny=Decimal("30"))
        with self.assertRaises(ValueError):
            run_candidate(self.request, client, replace(profile, thinking="off"), budget, "mock-only")
        result = run_candidate(self.request, client, profile, budget, "mock-only")
        self.assertEqual(result["content_status"], "unusable")
        self.assertEqual(result["execution"], "received")
        self.assertIsNone(result["stage2"])
        self.assertEqual(len(client.requests), 1)

    def test_filtering_does_not_reassign_evidence(self):
        self.analysis["methods"].insert(0, {"text": "bad", "block_ids": ["b999999"]})
        self.analysis["methods"].append({"text": "second", "block_ids": ["b000003"]})
        result = self.parse()
        self.assertEqual(result["source_indices"]["methods"], [1, 2])
        self.assertEqual([v["block_ids"] for v in result["response"]["analysis"]["methods"]],
                         [["b000002"], ["b000003"]])
