from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import paper_fulltext_experiment as experiment
from paper_analysis_scheduler import ScheduleConfig, empty_analysis_state, record_attempt
from paper_fulltext_fetch import BASE, FetchConfig, acquire
from paper_fulltext_parse_experiment import PARSE_L3, PARSE_SAMPLE
from paper_signal_history import sha
from scripts.fulltext_experiment_inputs import OPTIONAL_OUTPUT_SCHEMAS, OUTPUT_NAMES
from test_paper_fulltext_fetch import Clock, POLICY, Response, Session
from test_paper_html_parser import BODY, PRIVATE_MARKER

DAY = "2026-12-08"
TITLE = "Synthetic paper"
ABSTRACT = "Synthetic archive abstract"


def fake_plan():
    targets = [{"id": identifier[:-2], "version": 1, "title": TITLE, "announcement_date": DAY,
                "content_hashes": {"title_sha256": sha(TITLE.encode()), "abstract_sha256": sha(ABSTRACT.encode())}}
               for identifier, _ in PARSE_SAMPLE]
    return {"schema_version": "paper-analysis-plan-v1", "l2": targets,
            "l3": [target for target in targets if target["id"] + "v1" in PARSE_L3]}


class ParseExperimentTests(TestCase):
    def test_parse_selection_has_fixed_id_order_and_planned_l3(self):
        args = SimpleNamespace(mode="html-parse", sample="daily", batch=1, batch_size=30)
        plan = fake_plan()
        plan["l2"].insert(5, {"id": "2612.00001", "version": 1})
        selected, total = experiment.select_targets(plan, {}, args)
        self.assertEqual(total, 10)
        self.assertEqual(tuple(target["id"] + "v1" for target in selected), tuple(identifier for identifier, _ in PARSE_SAMPLE))
        self.assertEqual({target["id"] + "v1" for target in selected if target["planned_l3"]}, PARSE_L3)
        for updates in ({"sample": "extended"}, {"batch": 2}, {"batch_size": 10}):
            with self.subTest(updates=updates), self.assertRaisesRegex(ValueError, "fixed ten-paper"):
                experiment.select_targets(plan, {}, SimpleNamespace(**{**vars(args), **updates}))
        plan["l3"].pop()
        with self.assertRaisesRegex(ValueError, "fixed R1"):
            experiment.select_targets(plan, {}, args)

    def test_html_parse_publishes_only_diagnostics_and_validates_before_marking_parsed(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            plan = fake_plan()
            archives = root / "archives"
            output = root / "result"
            archives.mkdir()
            data = json.dumps({"papers": [{**row, "abstract": ABSTRACT, "announcement_type": "new"}
                                         for row in plan["l2"]]}).encode()
            source = archives / f"{DAY}.json"
            source.write_bytes(data)
            provenance = {"archive_files": {DAY: sha(data)}}
            clock = Clock()
            replies = [Response(POLICY, mime="text/plain")]
            for position, target in enumerate(plan["l2"]):
                paper = BODY.replace(b"</header>", b'</header><div class="ltx_abstract">A different abstract.</div>')
                identifier = target["id"] if position != 9 else "2612.00001"
                reply = Response(paper, headers={"Link": f"<{BASE}/abs/{identifier}>; rel=canonical"})
                replies.append(Response(code=404) if position == 8 else reply)
            session = Session(clock, replies)

            def mock_acquisition(targets, **kwargs):
                self.assertTrue(kwargs["require_local_body"])
                self.assertEqual(kwargs["mode"], "html-only")
                return acquire(targets, **kwargs, clock=clock, sleep=clock.sleep,
                               session_factory=lambda: session, gate_path=root / "gate")

            args = SimpleNamespace(mode="html-parse", sample="daily", batch=1, batch_size=30, pdf_limit=5,
                                   run_id="parse-test", code_sha=None, previous_state=None, first_batch_reviewed=False,
                                   archive_dir=archives, output_dir=output, cache_dir=root / "private",
                                   signals=root / "signals.zip", **asdict(FetchConfig()), **asdict(ScheduleConfig()))
            with patch.object(experiment, "prepare_fixed_plan", return_value=(plan, empty_analysis_state(), provenance)), patch.object(
                experiment, "acquire", side_effect=mock_acquisition
            ):
                report = experiment.run_experiment(args)
            self.assertEqual(len(session.calls), 11)
            self.assertEqual((report["parse"]["planned"], report["parse"]["admitted"], report["parse"]["parsed"]), (10, 8, 8))
            self.assertEqual((report["parse"]["planned_l3"], report["parse"]["parsed_l3"]), (5, 4))
            self.assertEqual(set(output.iterdir()), {output / name for name in (*OUTPUT_NAMES, *OPTIONAL_OUTPUT_SCHEMAS)})
            manifest = json.loads((output / "manifest.json").read_bytes())
            for name, fingerprint in manifest["files"].items():
                content = (output / name).read_bytes()
                self.assertEqual(sha(content), fingerprint)
                self.assertNotIn(PRIVATE_MARKER.encode(), content)
            parsed = json.loads((output / "parse_summary.json").read_bytes())
            self.assertEqual(parsed["failure_reasons"], {"http_404": 1, "version_mismatch": 1})
            first = parsed["papers"][0]
            path = args.cache_dir / "parse-parse-test" / (first["id"] + "v1")
            self.assertEqual(sha((path / "paper.md").read_bytes()), first["markdown_sha256"])
            self.assertEqual(sha((path / "paper_document.json").read_bytes()), first["paper_document_sha256"])
            self.assertEqual(first["warning_counts"]["abstract_mismatch"], 1)
            self.assertIn(PRIVATE_MARKER, (path / "paper.md").read_text())
            state = json.loads((output / "acquisition_state.json").read_bytes())
            statuses = [record["latest_attempt"]["status"] for record in state["records"].values()]
            self.assertEqual(statuses.count("parsed"), 8)
            self.assertEqual(statuses.count("acquisition_failed"), 2)
            self.assertEqual(source.read_bytes(), data)

    def test_parse_state_requires_hashes(self):
        target = fake_plan()["l2"][0]
        state = empty_analysis_state()
        with self.assertRaisesRegex(ValueError, "validated document hashes"):
            record_attempt(state, target, "parsed", details={"body_sha256": "a" * 64})
        self.assertEqual(state["records"], {})
