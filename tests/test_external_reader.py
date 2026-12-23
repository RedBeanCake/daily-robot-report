from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import paper_external as e
from paper_discovery import merge

PID = "2612.10001"
DAY = "2026-12-11"
NOW = "2026-12-15T00:00:00Z"
META = e.metadata(dict(id=PID, version=1, title="Test", abstract="Original abstract"))
BODY = b'<article class="ltx_document"><section><h2>Results</h2><p>Private body</p></section></article>'


class Reader(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.site = Path(tmp.name)
        self.root = self.site / "library"
        e.write_json(self.root / "index.json", {"days": []})
        self.state = {"schema_version": e.SCHEMA, "papers": {}}
        merge(self.state, [
            dict(id=PID, source="hot", observed_at=NOW, position=17),
            dict(id=PID, source="hf", observed_at=NOW, source_day=DAY, position=3, upvotes=0),
            dict(id=PID, source="radar", observed_at=NOW, source_day=DAY, rating=1, url="ignored")])
        self.paper = self.state["papers"][PID]
        self.paper["metadata"] = META.copy()
        self.path = self.site / "state.json"
        e.write_json(self.path, self.state)
        self.rows = e.inputs(self.site, self.path)
        self.cache = {}
        self.fetch = Mock(return_value={"results": [dict(id=PID, version=1, html=dict(
            status="available", version_status="confirmed", accepted_for_analysis=True,
            sha256=sha256(BODY).hexdigest(), final_url=f"https://arxiv.org/html/{PID}v1",
            verification_basis="confirmed"))]})
        self.message = SimpleNamespace(content='{"title_zh":"测试","research_question":"问题","core_idea":"核心思路"}')
        self.complete = Mock(return_value=SimpleNamespace(model=e.MODEL, usage=None, choices=[
            SimpleNamespace(finish_reason="stop", message=self.message)]))

    def generate(self):
        with patch("paper_fulltext_fetch.read_local_html", return_value=BODY):
            return e.generate(self.rows, {PID}, self.site, self.cache, lambda c: None,
                              fetch=self.fetch, complete=self.complete)

    def test_three_dates_and_one_cached_brief(self):
        self.assertEqual(self.generate()[PID], "generated")
        self.assertEqual(self.generate(), {})
        self.fetch.assert_called_once()
        self.complete.assert_called_once()
        args = self.complete.call_args.kwargs
        self.assertFalse(args["extra_body"]["enable_thinking"])
        self.assertEqual(args["max_completion_tokens"], 1024)
        self.assertIn("Private body", args["messages"][1]["content"])
        self.assertEqual(e.project(self.site, self.rows, self.cache)["published_briefs"], 1)
        folder = self.root / "external"
        events = e.read_json(folder / (DAY + ".json"), [])
        self.assertEqual({x["event"]["source"] for x in events}, {"hf", "radar"})
        hot, = e.read_json(folder / "2026-12-15.json", [])
        self.assertEqual(hot["event"]["position"], 17)
        self.assertEqual(hot["brief"], "问题\n核心思路")
        self.assertEqual(hot["brief_sections"], {"research_question":"问题", "core_idea":"核心思路"})
        self.assertNotIn("Private body", "".join(p.read_text() for p in folder.glob("*")))
        self.assertNotIn("category", hot)

    def test_v1_is_readable_without_regeneration(self):
        fields = dict(title_zh="标题", brief="原始速览", body_sha256="a"*64)
        self.cache[e.binding(META, e.LEGACY_PROMPT)] = dict(fields, checksum=e.digest(fields))
        self.assertEqual(self.generate(), {})
        self.fetch.assert_not_called()
        self.complete.assert_not_called()
        e.project(self.site, self.rows, self.cache)
        hot, = e.read_json(self.root / "external/2026-12-15.json", [])
        self.assertEqual(hot["brief"], "原始速览")
        self.assertNotIn("brief_sections", hot)

    def test_v2_requires_both_sections(self):
        self.message.content = '{"title_zh":"标题","research_question":"问题","brief":"旧稿"}'
        self.assertEqual(self.generate()[PID], "invalid_output")
        self.assertFalse(self.cache)

    def test_cached_version_and_tampering(self):
        self.generate()
        self.assertIsNone(e.cached(self.cache, dict(META, version=2)))
        self.cache[e.binding(META)]["core_idea"] = "变更"
        self.assertIsNone(e.cached(self.cache, META))

    def test_radar_history_keeps_zero_and_utc_days(self):
        merge(self.state, [
            dict(id=PID, source="radar", observed_at="2026-12-17T02:00:00+08:00",
                 source_day=DAY, rating=0, url="ignored"),
            dict(id=PID, source="hot", observed_at="2026-12-17T02:00:00+08:00", position=5)])
        e.write_json(self.path, self.state)
        e.project(self.site, e.inputs(self.site, self.path), {})
        folder = self.root / "external"
        events = [r["event"] for r in e.read_json(folder / (DAY + ".json"), [])]
        radar, = [r for r in events if r["source"] == "radar"]
        self.assertEqual([o[1] for o in radar["observations"]], [1, 0])
        self.assertEqual(radar["rating"], 0)
        hot, = e.read_json(folder / "2026-12-16.json", [])
        self.assertEqual(hot["event"]["position"], 5)
        self.assertEqual(hot["discovered"][:10], "2026-12-15")

    def test_no_paid_work_for_report_or_unresolved_version(self):
        for action in ("reuse_l2", "metadata_pending", "check_version"):
            self.rows[0]["action"] = action
            self.assertEqual(self.generate(), {})
        self.fetch.assert_not_called()
        self.complete.assert_not_called()

    def test_no_abstract_fallback(self):
        self.fetch.return_value["results"][0]["html"] = {}
        self.assertEqual(self.generate()[PID], "body_unavailable")
        self.complete.assert_not_called()

    def test_invalid_output_never_published(self):
        self.message.content = '{"title_zh":"测试","brief":"内容","brief":"重复"}'
        self.assertEqual(self.generate()[PID], "invalid_output")
        self.assertFalse(self.cache)

    def test_version_conflict_with_l1(self):
        e.write_json(self.root / "index.json", {"days": [{"date": DAY}]})
        e.write_json(self.root / "days" / (DAY+".json"), [dict(id=PID, version=2, title="Test", date=DAY)])
        self.rows = e.inputs(self.site, self.path)
        self.assertEqual(self.rows[0]["action"], "metadata_pending")
        self.assertFalse(self.generate())

    def test_corrupt_abstract(self):
        self.paper["metadata"]["abstract"] = "changed"
        e.write_json(self.path, self.state)
        with self.assertRaises(ValueError):
            e.inputs(self.site, self.path)

    def test_daily_end_to_end_reuses_verified_body_and_usage(self):
        from scripts import external_daily as daily
        self.fetch.return_value["budget"] = {}
        self.complete.return_value.usage = SimpleNamespace(prompt_tokens=2000, completion_tokens=300)
        account = daily.Account(self.site/"ledger.json", DAY, "1", float("inf"))
        with patch.object(daily, "ROOT", self.site), patch(
                "paper_fulltext_fetch.read_local_html", return_value=BODY):
            for day in (account, daily.Account(self.site/"next.json", NOW[:10], "1", float("inf"))):
                result = daily.process(self.rows, self.site, day, lambda: None,
                                       fetch=self.fetch, complete=self.complete)
                self.assertEqual(result["pending"], 0)
        self.fetch.assert_called_once()
        self.complete.assert_called_once()
        self.assertAlmostEqual(float(account.spent()), .00241)
        self.assertNotIn("Private body", (self.site/"briefs.json").read_text())

    def test_pilot_requires_matching_body(self):
        self.generate()
        old = self.cache.pop(e.binding(META))
        with patch("paper_fulltext_fetch.read_local_html", return_value=BODY):
            status = e.generate(self.rows, {PID}, self.site, self.cache, lambda c: None,
                                fetch=self.fetch, complete=self.complete, imports={PID+"v1":old})
        self.assertEqual(status[PID], "imported")
        self.complete.assert_called_once()

    def test_large_body_and_context_guard(self):
        with patch("paper_document.to_markdown", return_value="abc"*40000):
            self.assertEqual(self.generate()[PID], "generated")
        self.assertTrue(self.complete.call_args.kwargs["messages"][1]["content"].endswith("abc"*40000))
        self.cache.clear()
        with patch("paper_document.to_markdown", return_value="abc"*400000):
            self.assertEqual(self.generate()[PID], "context_limit")
        self.complete.assert_called_once()

    def test_real_parser_with_offline_transport(self):
        from test_paper_fulltext_fetch import Clock, POLICY, Response, Session, html
        from paper_fulltext_fetch import acquire
        import paper_document

        self.rows[0]["external"]["metadata"] = e.metadata(
            dict(id=PID, version=2, title="Example paper", abstract="A study."))
        clock = Clock()
        details = '<section class="ltx_bibliography">Hidden citation</section>'
        if hasattr(paper_document, "body_ids"):
            details += '<section class="ltx_appendix"><h3>Proof</h3><p>Hidden appendix</p></section>'
        session = Session(clock, [Response(POLICY, mime="text/plain"), Response(html(details=details))])

        def fetch(*args, **kwargs):
            return acquire(*args, **kwargs, session_factory=lambda: session,
                           gate_path=self.site / "gate", clock=clock, sleep=clock.sleep)

        result = e.generate(self.rows, {PID}, self.site / "private", self.cache, lambda c: None,
                            fetch=fetch, complete=self.complete)
        self.assertEqual(result, {PID: "generated"})
        message = self.complete.call_args.kwargs["messages"][1]["content"]
        self.assertIn("Scientific paragraph", message)
        self.assertNotIn("Hidden", message)

    def test_rate_limit_preserves_already_acquired_and_stops_next_batch(self):
        from scripts import external_daily as daily
        from test_external_daily import row
        account = daily.Account(self.site/"ledger.json", DAY, "1", float("inf"))
        rows = [self.rows[0], *[row(n) for n in range(10)]]
        def limited(targets, **kwargs):
            results = self.fetch.return_value["results"][:]
            self.assertEqual(targets[0]["id"], PID)
            for i, t in enumerate(targets[1:]):
                status = "rate_limited" if i == 0 else "budget_skipped"
                results.append(dict(id=t["id"], version=1, html=dict(status=status)))
            return dict(results=results, budget={"stop_reason":"http_429"})
        fetch = Mock(side_effect=limited)
        with patch.object(daily, "ROOT", self.site), patch(
                "paper_fulltext_fetch.read_local_html", return_value=BODY):
            result = daily.process(rows, self.site, account, lambda: None,
                                   fetch=fetch, complete=self.complete)
        self.complete.assert_called_once()
        fetch.assert_called_once()
        self.assertEqual(result["pending"], 10)
        self.assertEqual(result["outcomes"]["generated"], 1)
        self.assertEqual(len(account.today), 2)

    def test_public_recovery_survives_push_conflict(self):
        from scripts import external_daily as daily
        from subprocess import CalledProcessError
        self.fetch.return_value["budget"] = {}
        account = daily.Account(self.site/"ledger.json", DAY, "1", float("inf"))
        account.backup = self.site/"backup"
        account.today["old"] = {"raw": "PRIVATE"}
        self.complete.return_value.model = "PRIVATE"
        self.complete.return_value.usage = SimpleNamespace(prompt_tokens=500, completion_tokens=50, raw="PRIVATE")
        self.message.content = '{"title_zh":"测试","research_question":"问题","core_idea":"核心思路","extra":"PRIVATE"}'
        with patch.object(daily, "ROOT", self.site), patch(
                "paper_fulltext_fetch.read_local_html", return_value=BODY), self.assertRaises(CalledProcessError):
            daily.process(self.rows, self.site, account, Mock(side_effect=CalledProcessError(1, "git push")),
                          fetch=self.fetch, complete=self.complete)
        self.assertEqual({x.name for x in account.backup.iterdir()}, {"briefs.json", "ledger.json"})
        for path in account.backup.iterdir():
            self.assertNotIn("PRIVATE", path.read_text())
            self.assertNotIn("Private body", path.read_text())
        cache = e.read_json(account.backup/"briefs.json", {})
        self.assertEqual(e.cached(cache, META)["core_idea"], "核心思路")
        ledger = e.read_json(account.backup/"ledger.json", {})[DAY][PID]
        self.assertEqual(ledger["binding"], e.binding(META))
        self.assertAlmostEqual(float(ledger["charge"]), .000535)
        self.assertEqual(ledger["status"], "generated")
