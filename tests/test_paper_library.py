from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from paper_fulltext_fetch import BASE, acquire
from paper_library import Library, admission, hashes, key, summary_row
from paper_signal_history import empty_state
from scripts.library_daily import run_l2, notify, screen, archive_day, supplement_titles
from test_l2_daily_validation import EXAMPLE, POLISH_EXAMPLE, SECRET, stream
from test_paper_fulltext_fetch import Clock, POLICY, Response, Session
from test_paper_html_parser import BODY, PRIVATE_MARKER
from test_paper_l2_analysis import target
from test_paper_l2_model_experiment import Client

DAY = "2026-12-08"
AT = DAY + "T00:00:00+00:00"


def rank(lib):
    lib.rank(empty_state(), {"run_id": "offline", "started_at": AT}, AT)


class LibraryTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.root = self.base / "library"
        self.lib = Library(self.root, DAY)
        self.paper = {"id": "2612.10001", "title": "Synthetic paper", "abstract": "synthetic abstract",
                      "version": 1, "announcement_type": "new", "announcement_date": DAY}
        self.client = Client(lambda **kw: stream(EXAMPLE.read_text()) if kw["max_completion_tokens"] == 32768
                             else stream(POLISH_EXAMPLE, False))
        self.addCleanup(archive_day.cache_clear)

    def populate(self, count=1):
        papers = [dict(self.paper, id=f"2612.{10001+i}") for i in range(count)]
        collection = {"papers": papers}
        (self.base / f"{DAY}.json").write_text(json.dumps(collection))
        self.lib.ingest(collection, {"ids": [], "first_date": DAY})
        self.lib.accept({"inputs": [{"id": p["id"], **hashes(p)} for p in papers],
                         "papers": [target(p["id"], 5, 3)["screening"] for p in papers]})
        rank(self.lib)

    def execute(self, limit=100, cost="30", responses=None):
        clock = Clock()
        session = Session(clock, [Response(POLICY, mime="text/plain")] + (responses if responses is not None else [
            Response(BODY, headers={"Link": f"<{BASE}/abs/{key(r)}>; rel=canonical"}) for r in self.lib.rows.values()]))
        from scripts.library_daily import load_profiles, FINAL_PROFILE, MODEL
        profile = load_profiles(json.loads(FINAL_PROFILE.read_bytes()), models=(MODEL,))[2][MODEL]

        def offline(targets, **kw):
            return acquire(targets, **kw, clock=clock, sleep=clock.sleep, gate_path=self.base/"gate",
                           session_factory=lambda: session)
        with patch("scripts.library_daily.acquire", side_effect=offline):
            run_l2(self.lib, self.client, profile, SECRET, self.base, self.base/"private", limit, Decimal(cost))
        self.lib.publish()
        return session.calls

    def title_client(self, response):
        self.client.api_key = SECRET
        self.client.with_options = lambda **kw: self.client
        self.client.callback = lambda **kw: SimpleNamespace(
            usage=SimpleNamespace(prompt_tokens=120, completion_tokens=24),
            choices=[SimpleNamespace(message=SimpleNamespace(content=response))])

    def titles(self):
        supplement_titles(self.lib, self.client, Decimal("15"), [Decimal("1"), Decimal("2")], self.base)

    def test_title_only_fallback_metered_and_version_bound(self):
        self.populate(2)
        self.lib.run["l1_request_limit"] = 2
        first, second = self.lib.rows.values()
        first["report"] = "available.md"
        self.title_client('{"0":"合成论文"}')
        self.titles()
        self.titles()
        self.assertEqual(len(self.client.requests), 1)
        self.assertEqual(self.client.requests[0]["model"], "qwen3.8-flash")
        self.assertEqual(json.loads(self.client.requests[0]["messages"][1]["content"]), {"0": first["title"]})
        self.assertEqual(self.lib.run["l1"]["paid_requests_attempted"], 1)
        self.assertEqual(summary_row(first)["title_zh"], "合成论文")
        self.assertFalse(first["l1"].get("title_zh"))
        self.assertFalse(summary_row(second)["title_zh"])
        self.lib.ingest({"papers": [dict(self.paper, id=first["id"], version=2)]}, {"ids": [], "first_date": DAY})
        self.assertFalse(summary_row(self.lib.rows[first["id"]])["title_zh"])

    def test_title_reuse_requires_same_id_and_english_title(self):
        self.populate(3)
        first, second, third = self.lib.rows.values()
        for row in (first, second, third):
            row["report"] = "available.md"
        third["l1"]["title_zh"] = "已有译名"
        (self.base / "legacy-filters.json").write_text(json.dumps({DAY: ["old.json"]}))
        (self.base / "paper-filter").mkdir()
        paper = dict(self.paper, id=first["id"], status="success", title_zh="历史译名")
        (self.base / "paper-filter/old.json").write_text(json.dumps({"papers": [
            paper, dict(paper, id=second["id"], title="Different"), dict(paper, id=third["id"])]}))
        self.titles()
        self.assertEqual(summary_row(first)["title_zh"], "历史译名")
        self.assertFalse(summary_row(second)["title_zh"])
        self.assertEqual(summary_row(third)["title_zh"], "已有译名")
        self.assertEqual(self.lib.run["events"]["titles"]["deferred"], 1)
        self.assertFalse(self.client.requests)

    def test_titles_respect_remaining_cost_and_do_not_retry_invalid_response(self):
        self.populate()
        row = next(iter(self.lib.rows.values()))
        row["report"] = "available.md"
        self.title_client('{"0":"Not a translation"}')
        self.lib.run.update(l1_request_limit=2, l2={"cost_charged_or_reserved_cny": "14.9999"})
        self.titles()
        self.assertFalse(self.client.requests)
        self.lib.run.pop("l2")
        self.titles()
        self.titles()
        self.assertEqual(len(self.client.requests), 1)
        self.assertFalse(summary_row(row)["title_zh"])

    def test_title_response_cannot_reassign_keys_or_publish_secrets(self):
        self.populate()
        row = next(iter(self.lib.rows.values()))
        row["report"] = "available.md"
        self.lib.run["l1_request_limit"] = 3
        for response in ('{"1":"错位"}', '{"0":"重复","0":"键"}', json.dumps({"0": "泄漏" + SECRET})):
            row.pop("title_attempted", None)
            self.title_client(response)
            self.titles()
            self.assertFalse(summary_row(row)["title_zh"])
            self.assertTrue(row["title_attempted"])
        self.assertNotIn(SECRET, self.lib.run_path.read_text())
        self.assertEqual(self.lib.run["events"]["titles"]["failed"], 3)

    def test_core_warning_distinguishes_missing_methods_from_missing_review_scores(self):
        for missing in ("methods", "difference", "reassessment"):
            with self.subTest(missing=missing):
                self.lib = Library(self.base / missing, DAY)
                self.populate()
                source = json.loads(EXAMPLE.read_text())
                (source if missing == "reassessment" else source["analysis"]).pop(missing)
                self.client.callback = lambda **kw: stream(
                    json.dumps(source)) if kw["max_completion_tokens"] == 32768 else stream("")
                self.execute()
                row = summary_row(next(iter(self.lib.rows.values())))
                self.assertEqual(row["stage1"], "partial")
                self.assertTrue(row["report"])
                self.assertEqual(row.get("core_incomplete", False), missing != "reassessment")

    def test_rules_require_valid_matched_signals(self):
        for r, t, heat, eligible in [(5, 0, 0, True), (0, 5, 0, True), (4, 4, 0, True),
                                     (4, 3, 2, True), (1, 4, 1, False), (3, 3, 2, False)]:
            row = dict(screening=target("2612.10001", r, t)["screening"], signal_match="matched", attention_level=heat)
            self.assertEqual(bool(admission(row)), eligible)
        row.update(screening=target("2612.10001", 4, 1)["screening"], signal_match="mismatch")
        self.assertIsNone(admission(row))
        row["screening"].update(excluded=True, category="D", decision="hard_excluded", recommended=False,
                                relevance=None, inspiration=None)
        self.assertIsNone(admission(row))

    def test_full_flow_idempotent_private_and_deferred(self):
        self.populate(2)
        self.execute(limit=1)
        self.assertEqual(len(self.client.requests), 2)
        self.assertEqual(self.lib.run["pending"], 1)
        self.assertEqual(self.lib.run["readable"], 1)
        self.lib = Library(self.root, DAY)
        self.assertFalse(self.execute(limit=1))
        self.assertEqual(len(self.client.requests), 2)
        self.lib = Library(self.root, "2026-12-09")
        self.execute(limit=1, responses=[Response(BODY, headers={"Link": f"<{BASE}/abs/2612.10001v1>; rel=canonical"})])
        self.assertEqual(len(self.client.requests), 4)
        public = "".join(p.read_text() for p in self.root.rglob("*") if p.is_file())
        for marker in (SECRET, "private thought", "private_raw_response", PRIVATE_MARKER):
            self.assertNotIn(marker, public)
        self.assertIn("Stage 1 完整分析", public)
        self.assertEqual(self.lib.run["pending"], 0)

    def test_retry_editor_only_after_interrupted_checkpoint(self):
        self.populate()
        with patch("scripts.library_daily.editor_jobs", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.execute()
        self.lib = Library(self.root, DAY)
        self.assertFalse(self.execute())
        self.assertEqual([r["max_completion_tokens"] for r in self.client.requests], [32768, 8192])
        self.assertEqual(self.lib.run["readable"], 1)

    def test_failed_edit_keeps_original_and_retries_without_download(self):
        self.populate()
        good = self.client.callback
        self.client.callback = lambda **kw: stream("") if kw["max_completion_tokens"] == 8192 else good(**kw)
        self.execute()
        row = self.lib.rows[self.paper["id"]]
        self.assertEqual((row["stage2"], row["status"]), ("fallback", "edit_pending"))
        self.assertTrue(row["report"])
        self.client.callback = good
        self.assertFalse(self.execute())
        self.assertEqual(row["status"], "complete")
        self.assertEqual(len(self.client.requests), 3)

    def test_budget_skip_reuses_private_parse(self):
        self.populate()
        self.execute(cost="0.0001")
        self.assertFalse(self.client.requests)
        self.assertEqual(self.lib.run["pending"], 1)
        self.lib = Library(self.root, "2026-12-09")
        with patch("scripts.library_daily.parse_outcome", side_effect=AssertionError):
            self.assertFalse(self.execute(responses=[]))
        self.assertEqual(len(self.client.requests), 2)

    def test_new_version_and_legacy_delivery(self):
        self.populate()
        self.execute()
        self.paper.update(version=2, announcement_type="replace")
        self.lib.ingest({"papers": [self.paper, dict(self.paper, id="2612.10002", announcement_type="new")]},
                        {"ids": ["2612.10001", "2612.10002"], "first_date": DAY})
        self.assertEqual(list(self.lib.rows), ["2612.10001"])
        row = self.lib.rows["2612.10001"]
        self.assertEqual(row["version"], 2)
        self.assertNotIn("l1", row)
        self.assertNotIn("report", row)

    def test_legacy_delivery_only_after_confirmation(self):
        self.populate()
        self.lib.publish()
        sent = self.base/"delivery.json"
        with patch("scripts.library_daily.requests.post") as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {"code": 1}
            with self.assertRaises(RuntimeError):
                notify(self.lib, self.base, "mock", "url")
            self.assertFalse(sent.exists())
            post.return_value.json.return_value = {"code": 0}
            for _ in range(2):
                notify(self.lib, self.base, "mock", "url")
            self.assertEqual(post.call_count, 2)
        self.assertEqual(json.loads(sent.read_bytes())["ids"], [self.paper["id"]])

    def test_screen_cost_and_once_only(self):
        self.populate()
        del self.lib.rows[self.paper["id"]]["l1"]
        def complete(**kw):
            data = {"papers": [dict(index=1, title_zh="测试论文", relevance=5, inspiration=4,
                topic="世界模型", contribution="方法", inspiration_reason="机制", uncertain=False,
                uncertainty_reason="", excluded=False, exclude_reason="")]}
            return SimpleNamespace(model="qwen3.8-flash", usage=SimpleNamespace(prompt_tokens=900, completion_tokens=100),
                                   choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(data)))])
        client = Client(complete)
        client.api_key = SECRET
        client.with_options = lambda **kw: client
        for _ in range(2):
            screen(self.lib, client, self.base, Decimal("1"), [Decimal(1), Decimal(2)])
        self.assertEqual(len(client.requests), 1)
        self.assertEqual(Decimal(self.lib.run["l1"]["cost_charged_or_reserved_cny"]), Decimal("0.0011"))

    def test_aging_and_no_cross_version_editor_reuse(self):
        self.populate(2)
        rows = list(self.lib.rows.values())
        rows[1]["waiting_since"] = "2026-11-20"
        self.assertEqual(self.lib.select(1), [rows[1]])
        self.assertEqual(rows[0]["status"], "pending")

    def test_private_cache_roundtrip_and_allowlist(self):
        import shutil
        from scripts.library_cache import transfer
        if not shutil.which("gpg"):
            self.skipTest("GnuPG not installed")
        folder = self.base / "library-private"
        folder.mkdir(mode=0o700)
        path = folder / ("a"*64 + ".parse")
        path.write_text(PRIVATE_MARKER)
        (folder / "answer.json").write_text("private")
        with patch.dict("os.environ", {"GNUPGHOME": str(self.base / "gpg")}):
            (self.base / "gpg").mkdir(mode=0o700)
            transfer(self.base, "save", "x"*40)
            self.assertNotIn(PRIVATE_MARKER.encode(), (self.base / "library.gpg").read_bytes())
            path.unlink()
            (folder / "answer.json").unlink()
            transfer(self.base, "restore", "x"*40)
            self.assertEqual(path.read_text(), PRIVATE_MARKER)
            self.assertFalse((folder / "answer.json").exists())

    def test_failure_isolated_and_next_day_recovered(self):
        self.populate(2)
        self.execute(responses=[Response(code=404), Response(BODY, headers={"Link": f"<{BASE}/abs/2612.10001v1>; rel=canonical"})])
        self.assertEqual(self.lib.run["readable"], 1)
        self.assertEqual(self.lib.run["pending"], 1)
        self.lib = Library(self.root, "2026-12-09")
        self.execute()
        self.assertEqual(self.lib.run["pending"], 0)
        self.assertEqual(len(self.client.requests), 4)

    def test_prior_full_input_report_does_not_trigger_new_paid_work(self):
        self.populate()
        with patch.dict("paper_library.FIRST", {
                "prompt_sha256": "1551614eaa06d8bec0d16de2342eff3689e833a197ca8a6e829520ef631641ca"}):
            self.execute()
        self.assertFalse(self.lib.select(1))
        self.assertEqual(len(self.client.requests), 2)

    def test_editor_upgrade_only_and_protocol_invalidation(self):
        self.populate()
        self.execute()
        with patch.dict("paper_library.SECOND", {"prompt": "future"}):
            self.assertFalse(self.execute())
            self.assertEqual(len(self.client.requests), 3)
        with patch.dict("paper_library.FIRST", {"parser": "future"}):
            self.assertEqual(self.lib.select(1)[0]["status"], "pending")

    def test_missing_or_modified_report_is_rebuilt_without_network_or_model(self):
        self.populate()
        self.execute()
        row = self.lib.rows[self.paper["id"]]
        report = self.root / "reports" / row["report"]
        original = report.read_bytes()
        for damaged in (None, b"changed"):
            if damaged is None:
                report.unlink()
            else:
                report.write_bytes(damaged)
            self.lib = Library(self.root, DAY)
            self.assertFalse(self.execute())
            self.assertEqual(report.read_bytes(), original)
        self.assertEqual(len(self.client.requests), 2)
        self.assertEqual(self.lib.run["events"]["cache"]["report_rebuilt"], 2)

    def test_missing_source_rebuilds_only_stage1_if_identical(self):
        from paper_library import source_path
        self.populate()
        self.execute()
        row = self.lib.rows[self.paper["id"]]
        original = source_path(self.lib, row).read_bytes()
        source_path(self.lib, row).unlink()
        self.lib = Library(self.root, DAY)
        self.assertFalse(self.execute())
        self.assertEqual(source_path(self.lib, row).read_bytes(), original)
        self.assertEqual([p["max_completion_tokens"] for p in self.client.requests], [32768, 8192, 32768])
        self.assertEqual(self.lib.rows[row["id"]]["status"], "complete")

    def test_cross_version_source_rejected_even_when_digest_updated(self):
        from paper_library import digest, source_binding, source_path
        self.populate()
        self.execute()
        row = self.lib.rows[self.paper["id"]]
        path = source_path(self.lib, row)
        wrong = json.loads(path.read_bytes())
        wrong["paper"]["version"] = 2
        path.write_text(json.dumps(wrong))
        row["source_hash"] = digest(wrong)
        row["binding"] = source_binding(row)
        self.lib.select(0)
        self.assertNotIn("report", row)
        self.assertNotIn("source_hash", row)
        self.assertEqual(row["status"], "pending")

    def test_editor_cache_and_report_both_damaged_only_editor_retries(self):
        from paper_library import edit_path
        self.populate()
        self.execute()
        row = self.lib.rows[self.paper["id"]]
        edit_path(self.lib, row).write_text("{}")
        (self.root / "reports" / row["report"]).write_text("corrupt")
        self.assertFalse(self.execute())
        self.assertEqual([p["max_completion_tokens"] for p in self.client.requests], [32768, 8192, 8192])
        self.assertEqual(row["status"], "complete")

    def test_safe_diagnostics_and_queue_when_api_code_throws(self):
        self.populate()
        with patch("scripts.library_daily.analyze", side_effect=RuntimeError(SECRET+PRIVATE_MARKER)):
            self.execute()
        run = self.lib.run
        self.assertEqual(run["events"]["stage1"]["task_exception"], 1)
        self.assertEqual(run["pending"], 1)
        for path in self.root.rglob("*.json"):
            self.assertNotIn(SECRET, path.read_text())
            self.assertNotIn(PRIVATE_MARKER, path.read_text())

    def test_same_day_ledger_exhausted_does_not_spend_or_mark_attempts(self):
        self.populate()
        row = self.lib.rows[self.paper["id"]]
        self.lib.run["l2"] = {"cost_charged_or_reserved_cny": "30"}
        self.lib.save()
        self.lib = Library(self.root, DAY)
        self.assertFalse(self.execute())
        self.assertFalse(self.lib.run["selected"])
        self.assertNotIn("last_attempt", self.lib.rows[row["id"]])
        self.assertEqual(self.lib.run["pending"], 1)
        self.assertEqual(len(self.client.requests), 0)

    def test_new_version_with_old_announcement_enters_ranking(self):
        self.populate()
        self.execute()
        self.lib = Library(self.root, "2027-02-01")
        new = dict(self.paper, announcement_type="replace", version=2, announcement_date=self.lib.today)
        self.lib.ingest({"papers": [new]}, {"ids": [new["id"]], "first_date": DAY})
        self.lib.accept({"inputs": [{"id": new["id"], **hashes(new)}],
                         "papers": [target(new["id"], 5, 3)["screening"]]})
        rank(self.lib)
        self.assertEqual([key(r) for r in self.lib.select(1)], ["2612.10001v2"])

    def test_unknown_webhook_outcome_blocks_same_day_duplicate(self):
        self.populate()
        self.lib.publish()
        with patch("scripts.library_daily.requests.post", side_effect=TimeoutError) as post:
            with self.assertRaises(TimeoutError):
                notify(self.lib, self.base, "mock", "url")
            with self.assertRaisesRegex(RuntimeError, "uncertain"):
                notify(Library(self.root, DAY), self.base, "mock", "url")
            post.assert_called_once()
        self.assertFalse((self.base/"delivery.json").exists())

    def test_batch_pushed_to_local_remote_before_runner_loss(self):
        import os
        import shutil
        import subprocess
        from contextlib import chdir
        from scripts.library_daily import checkpoint
        def git(*args):
            subprocess.run(["git", *args], cwd=self.base, capture_output=True, check=True)
        git("init", "-q", "-b", "main")
        git("config", "user.name", "Mock")
        git("config", "user.email", "mock@example.invalid")
        git("init", "-q", "--bare", "-b", "main", "remote.git")
        git("remote", "add", "origin", str(self.base/"remote.git"))
        (self.base/"scripts").mkdir()
        shutil.copy("scripts/library_checkpoint.sh", self.base/"scripts")
        self.populate(13)
        (self.root/"reports"/"2612.10001v1-stage1.json").write_text(SECRET)
        def interrupt(lib):
            checkpoint(lib)
            raise KeyboardInterrupt
        with (chdir(self.base), patch.dict(os.environ, LIBRARY_PERSIST="true", LIBRARY_DAY=DAY),
              patch("scripts.library_daily.checkpoint", side_effect=interrupt), self.assertRaises(KeyboardInterrupt)):
            self.execute()
        self.assertEqual(len(self.client.requests), 12)
        git("clone", "-q", "remote.git", "restart")
        self.root = self.base/"restart"/"library"
        self.lib = Library(self.root, DAY)
        self.assertEqual(self.lib.run["l2"]["paid_requests_attempted"], 12)
        self.assertEqual(self.lib.run["l2"]["requests_in_flight"], 0)
        self.assertFalse((self.root/"reports"/"2612.10001v1-stage1.json").exists())
        self.assertEqual(sum("source_hash" in r for r in self.lib.rows.values()), 12)
        self.assertTrue(all(SECRET not in p.read_text() for p in self.root.rglob("*") if p.is_file()))
        self.execute()
        self.assertEqual(len(self.client.requests), 26)
        self.assertEqual(self.lib.run["readable"], 13)
