from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from paper_fulltext_fetch import BASE, acquire
from paper_library import Library, admission, hashes, key
from paper_signal_history import empty_state
from scripts.library_daily import run_l2, notify, screen, archive_day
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
            return SimpleNamespace(model="qwen3.7-flash", usage=SimpleNamespace(prompt_tokens=900, completion_tokens=100),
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

    def test_editor_upgrade_only_and_protocol_invalidation(self):
        self.populate()
        self.execute()
        with patch.dict("paper_library.SECOND", {"prompt": "future"}):
            self.assertFalse(self.execute())
            self.assertEqual(len(self.client.requests), 3)
        with patch.dict("paper_library.FIRST", {"parser": "future"}):
            self.assertEqual(self.lib.select(1)[0]["status"], "pending")
