import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import fulltext_version_control as control


class VersionControlTests(TestCase):
    def test_pinned_plan_is_offline_and_keeps_history_and_exact_version_urls(self):
        with TemporaryDirectory() as directory, patch.object(control, "acquire", side_effect=AssertionError("Network")):
            output = Path(directory) / "control-plan.json"
            self.assertEqual(control.main(["--output", str(output)]), 0)
            result = json.loads(output.read_bytes())
        self.assertEqual(result["comparison"], "not_run")
        first, second = result["version_history"]
        self.assertEqual((first["version"], second["version"]), (1, 2))
        self.assertTrue(first["requested_url"].endswith("2612.05650v1"))
        self.assertTrue(second["requested_url"].endswith("2612.05650v2"))
        self.assertNotEqual(first["archive_abstract_sha256"], second["archive_abstract_sha256"])
        self.assertNotIn("expected_abstract", str(result))

    def test_distinguishes_same_body_missing_evidence_and_expected_difference(self):
        first = {"body_text_sha256": "a", "aloha_in_body_paragraphs": False}
        second = {"body_text_sha256": "b", "aloha_in_body_paragraphs": True}
        self.assertEqual(control.compare_bodies(first, None), "inconclusive_missing_verified_body")
        self.assertEqual(control.compare_bodies(first, first), "same_normalized_body_text")
        self.assertEqual(control.compare_bodies(first, second), "expected_aloha_body_difference_observed")
        self.assertEqual(control.compare_bodies(first, {**second, "aloha_in_body_paragraphs": False}),
                         "different_normalized_body_text_expected_difference_unconfirmed")
