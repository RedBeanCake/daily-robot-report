from contextlib import nullcontext, redirect_stdout
from decimal import Decimal
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from paper_fulltext_fetch import BASE, acquire
from paper_l2_model_experiment import PIPELINE, key, prepare, selected_papers
from paper_l2_resilient import POLISH_EXAMPLE
from scripts.l2_daily_validation import MODEL, validate
from test_paper_fulltext_fetch import Clock, POLICY, Response, Session
from test_paper_html_parser import BODY, PRIVATE_MARKER
from test_paper_l2_analysis import target
from test_paper_l2_model_experiment import Client, provider_error


EXAMPLE = Path(__file__).resolve().parents[1] / "docs/examples/paper-l2-editor-v2-source.json"
# Run 48957829829, all v1.
IDS = ("10944 11656 11069 10741 09925 09794 09718 09657 09653 09437 09185 09138 09072 08038 11024 "
       "10940 08770 11135 11015 10559 11710 10255 10789 10438 11709 08583 10961 10458 10340 10326").split()
SECRET = "synthetic-key-do-not-publish"


def stream(text, thinking=True):
    return nullcontext(iter([{"model": MODEL, "choices": [{"index": 0, "finish_reason": "stop",
                             "delta": {"content": text, "reasoning_content": "private thought" if thinking else ""}}],
                             "usage": {"prompt_tokens": 1000, "completion_tokens": 200,
                                       "prompt_tokens_details": {"cached_tokens": 500}}}]))


class DailyValidationTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.plan = {"code_sha": "a"*40, "provenance": {}, "l3": [],
                     "l2": [target("2612." + pid) for pid in IDS]}
        self.args = SimpleNamespace(mode=PIPELINE, cache_dir=self.root/"private", output_dir=self.root/"public",
                                    archive_dir=self.root/"archives", run_id="123-1", workers=6, max_cost_cny=Decimal(30))

    def prepare(self):
        clock = Clock()
        session = Session(clock, [Response(POLICY, mime="text/plain")] + [
            Response(BODY, headers={"Link": f"<{BASE}/abs/{key(t)}>; rel=canonical"}) for t in self.plan["l2"]])

        def offline(targets, **kwargs):
            return acquire(targets, **kwargs, clock=clock, sleep=clock.sleep, gate_path=self.root/"gate",
                           session_factory=lambda: session)

        with (patch("paper_l2_model_experiment.prepare_fixed_plan", return_value=(self.plan, {}, {"archive_files": {}})),
              patch("paper_l2_model_experiment.attach_pinned_abstracts",
                    side_effect=lambda targets, *_: [dict(t, expected_abstract="synthetic abstract") for t in targets]),
              patch("paper_l2_model_experiment.acquire", side_effect=offline)):
            prepare(self.args)
        return session.calls

    def execute(self, callback):
        client = Client(callback, catalog=(MODEL,))
        log = StringIO()
        with patch.dict("os.environ", {"DASHSCOPE_API_KEY": SECRET}), redirect_stdout(log):
            summary = validate(self.args, client_factory=lambda *_: client)
        output = self.args.output_dir
        self.assertEqual({p.name for p in output.iterdir()}, {"reading.md", "validation.json"})
        details = (output/"validation.json").read_text()
        text = (output/"reading.md").read_text()
        for marker in (SECRET, PRIVATE_MARKER, "private thought", "private_raw_response", "DO-NOT-EXPORT"):
            self.assertNotIn(marker, log.getvalue() + details + text)
        self.assertEqual(summary, json.loads(details)["summary"])
        return summary, json.loads(details)["papers"], text, client.requests

    def test_full_cohort_order_privacy_cache_and_checkpoint(self):
        self.assertEqual(len(self.prepare()), 31)
        self.args.run_id = "124-1"
        self.assertLessEqual(len(self.prepare()), 1)
        barrier = Barrier(6)
        first = {t["id"] for t in self.plan["l2"][:6]}

        def respond(**params):
            payload = json.loads(params["messages"][1]["content"])
            if "paper" in payload:
                if payload["paper"]["id"] in first:
                    barrier.wait(5)
                return stream(EXAMPLE.read_text())
            snapshot = json.loads((self.args.output_dir/"validation.json").read_text())
            if snapshot["summary"]["readable"] != 30:
                raise RuntimeError("No Stage 1 checkpoint")
            return stream(POLISH_EXAMPLE, thinking=False)

        summary, papers, text, requests = self.execute(respond)
        self.assertEqual(summary["readable"], 30)
        self.assertEqual(summary["parse"]["html_cache_hits"], 30)
        self.assertEqual(summary["peak_requests_in_flight"], 6)
        self.assertEqual(summary["stage1"]["complete"]["count"], 30)
        self.assertEqual(summary["stage2"]["edited"]["count"], 30)
        self.assertEqual(summary["usage"]["total"]["cache_hits"], 60)
        self.assertEqual(summary["usage"]["total"]["thinking_mismatches"], 0)
        self.assertIn("方法与实验原文抽查", text)
        self.assertEqual(summary["usage"]["total"]["tokens"]["input_tokens"]["known_total"], 60000)
        self.assertIsNone(summary["usage"]["total"]["tokens"]["reasoning_tokens"]["known_total"])
        self.assertEqual([r["paper"] for r in papers], list(map(key, self.plan["l2"])))
        self.assertTrue(all(len(r["visible_characters"]) == 12 for r in papers))
        self.assertEqual(text.count("<summary>Stage 1"), 30)
        self.assertIn("b000002", text)
        self.assertIn("R 5 / T 4", text)
        self.assertEqual(len(requests), 60)
        for params in requests:
            self.assertEqual(params["model"], MODEL)
            if params["max_completion_tokens"] == 8192:
                self.assertFalse(params["extra_body"]["enable_thinking"])
                self.assertEqual(json.loads(params["messages"][1]["content"])["title"], "Synthetic paper")
            else:
                self.assertEqual(params["max_completion_tokens"], 32768)
                self.assertNotIn("enable_thinking", params.get("extra_body", {}))

    def test_partial_recovery_exceptions_and_editor_fallback(self):
        self.prepare()
        self.args.workers = 1
        (self.args.cache_dir/"parse-123-1"/"2612.10944v1"/"paper.md").write_text("modified")
        edits = iter(["bad", '{"methods":"保留局部内容"}', POLISH_EXAMPLE])
        def respond(**params):
            payload = json.loads(params["messages"][1]["content"])
            if "paper" not in payload:
                if "DO-NOT-EXPORT" in str(payload):
                    raise ValueError("unsafe content")
                return stream(next(edits, POLISH_EXAMPLE))
            pid = payload["paper"]["id"]
            raw = json.loads(EXAMPLE.read_bytes())
            if pid.endswith("11656"):
                raise RuntimeError("DO-NOT-EXPORT")
            if pid.endswith("11069"):
                return stream("bad")
            if pid.endswith("10741"):
                del raw["reassessment"]
                raw["analysis"]["methods"].append({"text": "DO-NOT-EXPORT", "block_ids": ["b999999"]})
            if pid.endswith("09925"):
                raw["extra"] = "DO-NOT-EXPORT"
            if pid.endswith("09794"):
                raw["analysis"]["methods"][0]["text"] = SECRET
            return stream(json.dumps(raw))

        summary, rows, text, calls = self.execute(respond)
        self.assertEqual(rows[0]["reason"], "private_input_invalid")
        self.assertEqual(rows[1]["reason"], "task_exception")
        self.assertEqual(rows[2]["stage1"], "unusable")
        self.assertEqual(rows[3]["stage1"], "partial")
        self.assertEqual(rows[3]["stage2"], "fallback")
        self.assertIn("R 未知 / T 未知", text)
        self.assertEqual(rows[4]["stage1"], "repaired")
        self.assertEqual(rows[4]["stage2"], "partial")
        self.assertEqual(rows[5]["reason"], "publication_withheld")
        self.assertEqual(summary["papers_with_reference_errors"], 1)
        self.assertEqual(summary["readable"], 26)
        self.assertEqual(len(calls), 29 + 26)
        self.assertTrue(any("DO-NOT-EXPORT" in p.read_text() for p in self.args.cache_dir.glob("*stage1.json")))

    def test_budget_refuses_generation(self):
        self.prepare()
        self.args.max_cost_cny = Decimal("0.01")
        summary, _, _, calls = self.execute(lambda **_: stream("unexpected"))
        self.assertEqual(calls, [])
        self.assertEqual(summary["stop_reason"], "cost_budget_exhausted")
        self.assertEqual(summary["readable"], 0)

    def test_shared_retry_and_auth_stop_retain_originals(self):
        self.prepare()
        self.args.workers = 1
        count = 0
        def respond(**params):
            nonlocal count
            count += 1
            if count == 1:
                raise provider_error(503, retry_after="0")
            if count == 32:
                raise provider_error(401)
            return stream(EXAMPLE.read_text())
        summary, _, text, calls = self.execute(respond)
        self.assertEqual(len(calls), 32)
        self.assertEqual(summary["retry_requests"], 1)
        self.assertEqual(summary["stage2"]["fallback"]["count"], 30)
        self.assertEqual(summary["readable"], 30)
        self.assertIn("原稿回退", text)

    def test_sample_drift_fails_closed(self):
        self.plan["l2"].reverse()
        with self.assertRaises(ValueError):
            selected_papers(self.plan, PIPELINE)

    def test_workflow_is_manual_and_private_outputs_are_excluded(self):
        workflow = (EXAMPLE.parents[2]/".github/workflows/l2-daily-validation.yml").read_text()
        self.assertIn("on:\n  workflow_dispatch:", workflow)
        self.assertNotIn("schedule:", workflow)
        self.assertIn("group: paper-fulltext-acquisition-experiment", workflow)
        self.assertEqual(workflow.count("secrets.DASHSCOPE_API_KEY"), 1)
        self.assertNotIn("actions/cache", workflow)
        allowlist = [s.strip() for s in workflow.split("path: |")[1].split("if-no-files-found")[0].splitlines() if s.strip()]
        self.assertEqual(allowlist, ["${{ runner.temp }}/l2-daily/public/" + name for name in ("reading.md", "validation.json")])
