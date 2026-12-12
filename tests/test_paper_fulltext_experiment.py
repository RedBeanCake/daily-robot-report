from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import paper_fulltext_experiment as experiment
from paper_analysis_scheduler import empty_analysis_state
from paper_fulltext_fetch import FetchConfig
from paper_fulltext_structure import DIAGNOSTICS_VERSION, fallback
from paper_signal_history import sha
from scripts.fulltext_experiment_inputs import OUTPUT_NAMES


TARGET = {"id": "2612.10944", "version": 1, "title": "Fixture",
          "content_hashes": {"title_sha256": sha(b"Fixture"), "abstract_sha256": sha(b"Abstract")}}


class ExperimentTests(unittest.TestCase):
    def test_plan_only_publishes_exact_outputs_and_never_acquires(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            destination = root / "result"
            inputs = root / "archives"
            inputs.mkdir()
            fixture = inputs / "2026-12-08.json"
            fixture.write_bytes(b"immutable original")
            plan = {"schema_version": "paper-analysis-plan-v1", "l2": [TARGET], "l3": []}
            arguments = SimpleNamespace(
                output_dir=destination, archive_dir=inputs, signals=root / "signals.zip",
                mode="plan-only", sample="daily", batch=1, batch_size=30, cache_dir=None,
                first_batch_reviewed=False, pdf_limit=5, code_sha=None, run_id="test-1",
                previous_state=None, **asdict(FetchConfig()),
            )
            with patch.object(experiment, "prepare_fixed_plan", return_value=(plan, empty_analysis_state(), {})), patch.object(
                experiment, "acquire", side_effect=AssertionError("Network accessed in plan-only")
            ):
                report = experiment.run_experiment(arguments)
            self.assertEqual(report["planned"]["selected"], 1)
            self.assertEqual(report["budget"], {})
            self.assertEqual({path.name for path in destination.iterdir()}, set(OUTPUT_NAMES))
            manifest = json.loads((destination / "manifest.json").read_bytes())
            for name, checksum in manifest["files"].items():
                self.assertEqual(sha((destination / name).read_bytes()), checksum)
            state = json.loads((destination / "acquisition_state.json").read_bytes())
            self.assertEqual(state["records"]["2612.10944v1"]["latest_attempt"]["status"], "planned")
            self.assertEqual(fixture.read_bytes(), b"immutable original")

    def test_extended_acquisition_requires_human_review_and_initial_diagnostics(self):
        args = SimpleNamespace(sample="extended", mode="html-only", batch=1, batch_size=30,
                               first_batch_reviewed=True)
        plan = {"extended_targets": [TARGET]}
        with self.assertRaisesRegex(ValueError, "reviewed first"):
            experiment.select_targets(plan, {}, args)
        args.first_batch_reviewed = False
        with self.assertRaisesRegex(ValueError, "reviewed first"):
            experiment.select_targets(plan, {"daily_a1_reviewable": True}, args)
        args.first_batch_reviewed = True
        self.assertEqual(experiment.select_targets(plan, {"daily_a1_reviewable": True}, args), ([TARGET], 1))

    def test_pdf_uses_only_reviewed_version_and_hash_matched_html_diagnostics(self):
        args = SimpleNamespace(sample="daily", mode="pdf-fallback", batch=1, batch_size=30,
                               first_batch_reviewed=True, pdf_limit=5)
        record = {"id": TARGET["id"], "version": 1, "content_hashes": TARGET["content_hashes"],
                  "needs_pdf": True, "html": {"status": "partial", "diagnostics_version": DIAGNOSTICS_VERSION,
                                             **fallback("targeted", ["formula"], l2=True, l3=True)}, "pdf": None}
        state = {"acquisition_results": {"2612.10944v1": record}}
        self.assertEqual(experiment.select_targets({"l2": [TARGET]}, state, args), ([TARGET], 1))
        record["content_hashes"] = {}
        with self.assertRaisesRegex(ValueError, "prior HTML diagnostics"):
            experiment.select_targets({"l2": [TARGET]}, state, args)

    def test_legacy_need_pdf_is_not_reused_and_l3_repair_requires_l3_target(self):
        args = SimpleNamespace(sample="daily", mode="pdf-fallback", batch=1, batch_size=30,
                               first_batch_reviewed=True, pdf_limit=5)
        record = {**TARGET, "html": {"status": "version_unverified", "needs_pdf": True}}
        state = {"acquisition_results": {"2612.10944v1": record}}
        plan = {"l2": [TARGET], "l3": [TARGET]}
        with self.assertRaisesRegex(ValueError, "prior HTML diagnostics"):
            experiment.select_targets(plan, state, args)
        record["html"] = {"status": "partial", "diagnostics_version": DIAGNOSTICS_VERSION,
                          **fallback("targeted", ["important_figure_markup_missing"], l3=True)}
        with self.assertRaisesRegex(ValueError, "prior HTML diagnostics"):
            experiment.select_targets({"l2": [TARGET]}, state, args)
        self.assertEqual(experiment.select_targets(plan, state, args), ([TARGET], 1))

    def test_comparison_distinguishes_old_diagnostics_from_new_network_attempt(self):
        old = {**TARGET, "html": {"status": "version_unverified", "needs_pdf": True, "attempted_this_run": True}}
        new = {**TARGET, "html": {"status": "available", "version_status": "trusted_versioned_endpoint",
                                 "quality_grade": "Q3", "attempted_this_run": False, "reused": "cache"}}
        comparison, = experiment.compare_html([old], [new])
        self.assertFalse(comparison["attempted_this_run"])
        self.assertIsNone(comparison["previous"]["quality_grade"])
        self.assertEqual(comparison["current"]["quality_grade"], "Q3")
        self.assertEqual(comparison["reused"], "cache")

    def test_private_fetch_input_uses_only_hash_matched_pinned_abstract(self):
        day = "2026-12-08"
        target = {**TARGET, "announcement_date": day}
        archive = {"papers": [{**target, "announcement_type": "new", "abstract": "Abstract"}]}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / f"{day}.json"
            data = json.dumps(archive).encode()
            path.write_bytes(data)
            self.assertEqual(experiment.attach_pinned_abstracts([target], root, {day: sha(data)}),
                             [{**target, "expected_abstract": "Abstract"}])
            self.assertNotIn("expected_abstract", target)
            path.write_bytes(data + b" ")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                experiment.attach_pinned_abstracts([target], root, {day: sha(data)})

    def test_private_cache_cannot_be_nested_in_public_output(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            args = SimpleNamespace(output_dir=root / "result", archive_dir=root / "input",
                                   signals=root / "signals.zip", mode="html-only",
                                   cache_dir=root / "result" / "documents")
            with self.assertRaisesRegex(ValueError, "Private cache"):
                experiment.check_destinations(args)
            self.assertFalse(args.output_dir.exists())
