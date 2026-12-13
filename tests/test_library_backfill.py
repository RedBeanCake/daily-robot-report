"""Real announcement archive, simulated providers, full text and models. No network."""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from arxiv_collector import ARCHIVE, ordered_candidates
from paper_fulltext_fetch import BASE, acquire
from paper_library import Library, key
from scripts import library_daily as daily
from scripts.prepare_ohana import prepare
from test_l2_daily_validation import EXAMPLE, POLISH_EXAMPLE, SECRET, stream
from test_paper_fulltext_fetch import Clock, POLICY, Response, Session
from test_paper_html_parser import BODY, PRIVATE_MARKER
from test_paper_l2_model_experiment import Client
from test_paper_signal_refresh import SimulatedSources

DAY = "2026-12-11"
TODAY = "2026-12-13"


class BackfillTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = self.root / "data/arxiv"
        self.archive.mkdir(parents=True)
        self.private = self.root / "private"
        self.private.mkdir(mode=0o700)
        self.delivery = self.archive / "delivery.json"
        self.path = self.archive / f"{DAY}.json"
        shutil.copy(ARCHIVE / "delivery.json", self.delivery)
        shutil.copy(ARCHIVE / self.path.name, self.path)
        self.original = self.path.read_bytes()
        self.candidates = ordered_candidates(json.loads(self.original)["papers"], include_metadata=True)
        self.lib = Library(self.root / "library", TODAY)
        self.client = Client(self.respond)
        self.client.api_key = SECRET
        self.client.with_options = lambda **kw: self.client
        self.addCleanup(daily.archive_day.cache_clear)
        self.enterContext(patch.object(daily, "ARCHIVE", self.archive))
        self.enterContext(patch.dict("os.environ", DASHSCOPE_API_KEY=SECRET, L1_INPUT_CNY="1", L1_OUTPUT_CNY="2",
                                     L2_LIMIT="100", DAILY_CNY="30", LIBRARY_PERSIST="false"))
        self.enterContext(patch.object(daily, "model_client", return_value=self.client))
        self.collect = self.enterContext(patch.object(daily, "collect", side_effect=AssertionError))
        self.fetch = self.enterContext(patch.object(daily, "acquire", side_effect=self.offline))
        self.signals = self.enterContext(patch.object(daily, "refresh", side_effect=self.refresh))

    @staticmethod
    def respond(**params):
        if params["model"] == "qwen3.7-flash":
            papers = json.loads(params["messages"][0]["content"].split("待处理数据：\n")[-1])
            result = [dict(index=p["index"], title_zh="合成测试", relevance=4, inspiration=3,
                           topic="世界模型", contribution="模拟方法", inspiration_reason="模拟机制",
                           uncertain=False, uncertainty_reason="", excluded=False, exclude_reason="") for p in papers]
            return SimpleNamespace(model=params["model"], usage=SimpleNamespace(prompt_tokens=900, completion_tokens=100),
                                   choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"papers": result})))])
        return stream(EXAMPLE.read_text()) if params["max_completion_tokens"] == 32768 else stream(POLISH_EXAMPLE, False)

    def refresh(self, directory, as_of, config, **kwargs):
        simulated = SimulatedSources()
        simulated.now = datetime.now(timezone.utc).isoformat()
        simulated.hot = [p["id"] for p in self.candidates[:12]]
        return simulated.execute(directory, config=config, as_of=as_of)

    def offline(self, targets, **kwargs):
        clock = Clock()
        session = Session(clock, [Response(POLICY, mime="text/plain")] + [
            Response(BODY, headers={"Link": f"<{BASE}/abs/{key(t)}>; rel=canonical"}) for t in targets])
        return acquire(targets, **kwargs, clock=clock, sleep=clock.sleep, gate_path=self.root / "gate",
                       session_factory=lambda: session)

    def execute(self):
        daily.daily(self.lib, self.private, DAY)
        self.lib.publish()
        self.collect.assert_not_called()

    def test_real_archive_paid_stages_mocked_repeat_and_site(self):
        delivery = self.delivery.read_bytes()
        self.assertEqual(len(self.candidates), 99)
        self.assertTrue({p["id"] for p in self.candidates} <= set(json.loads(delivery)["ids"]))
        self.lib.run.update(notification="confirmed", sent=True)
        signals = self.private / "signals.json"
        signals.write_text("daily cache untouched")
        self.execute()
        self.assertEqual(self.lib.batch["matched"], 99)
        self.assertEqual(len(self.lib.batch["new"]), 99)
        self.assertEqual(self.lib.batch["signals"], "complete")
        self.assertEqual(sum(r.get("reason") == "strong_signal" for r in self.lib.rows.values()), 12)
        self.assertEqual(len(self.lib.batch["selected"]), 10)
        self.assertEqual(self.lib.batch["readable"], 10)
        self.assertEqual(self.lib.batch["daily_cny"], "15")
        self.assertEqual(self.lib.run["new"], [])
        self.assertEqual(self.lib.run["selected"], [])
        self.assertEqual(self.lib.run["notification"], "confirmed")
        self.assertEqual(Counter(r["max_completion_tokens"] for r in self.client.requests),
                         {daily.SCREEN_CAP: 20, 32768: 10})
        self.assertEqual(self.lib.run["l1"]["paid_requests_attempted"], 10)
        self.assertEqual(self.lib.run["l2"]["paid_requests_attempted"], 20)
        self.lib = Library(self.lib.root, TODAY)
        self.execute()
        self.assertEqual(len(self.client.requests), 30)
        self.fetch.assert_called_once()
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.delivery.read_bytes(), delivery)
        self.assertEqual(signals.read_text(), "daily cache untouched")
        for name in ("index.html", "library.css", "library.js"):
            shutil.copy(name, self.root / name)
        (self.root / "archive").mkdir()
        (self.root / "archive/old.html").write_text("old")
        (self.root / "history.html").write_text("[old](archive/old.html)")
        (self.root / "data/legacy-filters.json").write_text("{}")
        site = self.root / "_site"
        prepare(self.root, site)
        papers = json.loads((site / f"library/days/{DAY}.json").read_bytes())
        self.assertEqual(len(papers), 99)
        self.assertEqual(sum(bool(p.get("report")) for p in papers), 10)
        for p in papers:
            if p.get("report"):
                text = (site / "library/reports" / p["report"]).read_text()
                self.assertIn("Stage 1 完整分析", text)
                self.assertNotIn(PRIVATE_MARKER, text)
                self.assertNotIn(SECRET, text)
        self.assertFalse((site / "data/arxiv/delivery.json").exists())

    def test_clean_daily_replay_uses_real_versions_and_does_not_publish_to_production(self):
        from scripts.ohana_three_days import replay
        from paper_signal_refresh import RefreshConfig
        self.signals.side_effect = lambda folder, as_of, **kw: self.refresh(folder, as_of, RefreshConfig())
        root = self.root / "trial"
        with patch.dict("os.environ", L2_LIMIT="11"), patch.object(daily, "notify") as notify:
            replay(root)
        self.collect.assert_not_called()
        notify.assert_not_called()
        data = json.loads((root / "public/metrics.json").read_bytes())
        days = list(data["days"].values())
        self.assertEqual([d["new_ids"] for d in days], [126, 112, 99])
        self.assertEqual([len(d["revisions"]) for d in days], [0, 4, 12])
        self.assertEqual([d["screen_success"] for d in days], [126, 116, 111])
        self.assertEqual([d["ledger"]["l1"]["paid_requests_attempted"] for d in days], [13, 12, 12])
        self.assertEqual(days[-1]["bilingual"]["all"][1], 337)
        self.assertEqual(len(days[-1]["ledger"]["selected"]), 11)
        self.assertNotIn("backfills", days[-1]["ledger"])
        self.assertNotIn(SECRET, json.dumps(data))
        self.assertFalse((root / "public/data/arxiv/delivery.json").exists())
        self.assertFalse((root / "public/private").exists())
        self.assertTrue((root / "private/signals.json").exists())
        with self.assertRaises(FileExistsError):
            replay(root)

    def test_resume_only_unfinished_under_same_daily_ledger(self):
        from scripts.ohana_three_days import replay
        from scripts.ohana_finish import BASE, finish
        from paper_signal_refresh import RefreshConfig
        self.signals.side_effect = lambda folder, as_of, **kw: self.refresh(folder, as_of, RefreshConfig())
        root, extra = self.root / "first", self.root / "extra"
        with patch.dict("os.environ", GITHUB_SHA=BASE, L2_LIMIT="2"):
            replay(root)
            previous = root / "public"
            first = json.loads((previous / "metrics.json").read_bytes())["days"][DAY]["ledger"]
            self.assertEqual(len(first["selected"]), 2)
            n = len(self.client.requests)
            finish(extra, previous)
        self.assertEqual(len(self.client.requests) - n, 20)
        self.assertEqual(self.signals.call_count, 3)
        self.collect.assert_not_called()
        final = extra / "public"
        for path in (previous / "library/reports").glob("*.md"):
            self.assertEqual(path.read_bytes(), (final / "library/reports" / path.name).read_bytes())
        self.assertEqual(len(list((final / "library/reports").glob("*.md"))), 12)
        data = json.loads((final / "metrics.json").read_bytes())
        day = data["continuation"]["days"][DAY]
        self.assertEqual(day["added_to_queue"], 10)
        self.assertEqual(day["ledger_including_first_run"]["l2"]["paid_requests_attempted"], 24)
        self.assertEqual(day["ledger_including_first_run"]["l1"], first["l1"])
        self.assertFalse((final / "private").exists())
        with self.assertRaises(ValueError):
            finish(self.root / "repeat", final)

    def test_invalid_dates_and_archives_fail_before_network(self):
        for day in ("../delivery", "20261211", "2026-12-12", "2026-12-14", "2026-11-31"):
            with self.subTest(day=day), self.assertRaises(ValueError):
                daily.daily(self.lib, self.private, day)
        for archive in ({"announcement_date": TODAY, "papers": []},
                        {"announcement_date": DAY, "papers": [dict(self.candidates[0], announcement_date=TODAY)]},
                        {"announcement_date": DAY, "papers": [dict(self.candidates[0], announcement_type="replace")]}):
            self.path.write_text(json.dumps(archive))
            with self.assertRaises(ValueError):
                daily.daily(self.lib, self.private, DAY)
        self.assertFalse(self.lib.rows)
        self.collect.assert_not_called()
        self.signals.assert_not_called()
        self.assertFalse(self.client.requests)

    def test_shared_daily_cost_and_selection_existing_newer_version(self):
        first = self.candidates[0]
        latest = dict(first, announcement_date=TODAY, version=first["version"] + 1)
        self.lib.ingest({"papers": [latest]}, {"first_date": TODAY, "ids": []})
        self.lib.run["l2"] = {"cost_charged_or_reserved_cny": "15"}
        self.execute()
        self.assertFalse(self.client.requests)
        self.assertEqual(self.lib.batch["matched"], 98)
        self.assertEqual(self.lib.rows[first["id"]]["version"], latest["version"])
        self.assertNotIn("l1", self.lib.rows[first["id"]])
        self.assertFalse(self.lib.batch["selected"])
        self.assertNotIn("backfill_only", self.lib.rows[first["id"]])

    def test_daily_capacity_is_shared_but_delivery_and_queues_are_not(self):
        current = dict(self.candidates[-1], id="2612.99999", announcement_date=TODAY)
        self.lib.ingest({"papers": [current]}, {"first_date": TODAY, "ids": []})
        self.lib.run["selected"] = [key(current)]
        with patch.dict("os.environ", L2_LIMIT="2", DAILY_CNY="3"):
            self.execute()
        self.assertEqual(len(self.lib.batch["selected"]), 1)
        self.assertEqual(self.lib.batch["daily_cny"], "3")
        self.assertNotIn("l1", self.lib.rows[current["id"]])
        with patch("scripts.library_daily.requests.post") as post:
            daily.notify(self.lib, self.archive, "mock", "url")
            post.assert_not_called()
        normal = Library(self.lib.root, "2026-12-14")
        normal.ingest(json.loads(self.original), json.loads(self.delivery.read_bytes()))
        self.assertEqual([r["id"] for r in normal.working_rows()], [current["id"]])
        self.assertEqual(normal.select(10), [])
        self.assertFalse(normal.run["new"])
        self.assertFalse(normal.run["selected"])

    def test_next_day_explicit_resume_only_analyzes_remaining_papers(self):
        self.execute()
        completed = set(self.lib.batch["selected"])
        self.lib = Library(self.lib.root, "2026-12-14")
        self.execute()
        self.assertEqual(self.lib.batch["new"], [])
        self.assertFalse(completed.intersection(self.lib.batch["selected"]))
        self.assertEqual(self.lib.batch["readable"], 2)
        self.assertEqual(len(self.client.requests), 34)
        self.assertEqual(len(self.lib.batch["selected"]), 2)

    def test_resume_after_stage1_only_edits_and_keeps_daily_l1_quota(self):
        self.lib.run.update(l1_request_limit=3, l1={"paid_requests_attempted": 3,
                            "cost_charged_or_reserved_cny": "0.03"})
        with patch.dict("os.environ", L2_LIMIT="1"):
            with patch.object(daily, "editor_jobs", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self.execute()
            self.lib = Library(self.lib.root, TODAY)
            self.execute()
        self.assertEqual(self.lib.run["l1_request_limit"], 3)
        self.assertEqual(self.lib.batch["l1_requests"], 10)
        self.assertEqual(self.lib.run["l1"]["paid_requests_attempted"], 13)
        self.assertEqual(self.lib.batch["readable"], 1)
        self.assertEqual(len(self.client.requests), 12)
        self.fetch.assert_called_once()

    def test_normal_increment_after_backfill_filters_and_delivers_only_new_paper(self):
        self.delivery.write_text(json.dumps({"first_date": TODAY, "ids": ["2612.00000"]}))
        with patch.dict("os.environ", L2_LIMIT="1"):
            self.execute()
        calls = len(self.client.requests)
        normal = Library(self.lib.root, TODAY)
        fresh = dict(self.candidates[0], id="2612.99998", announcement_date=TODAY)
        self.collect.side_effect = None
        self.collect.return_value = {"papers": [fresh], "dates": [TODAY]}
        with patch.object(daily, "update_signals", side_effect=lambda lib, *_: lib.rank(
                daily.empty_state(), {"run_id": "mock", "started_at": TODAY+"T00:00:00+00:00"},
                TODAY+"T00:00:01+00:00")):
            daily.daily(normal, self.private)
        normal.publish()
        self.collect.assert_called_once()
        self.assertEqual(len(self.client.requests), calls + 1)
        self.assertEqual(normal.run["new"], [fresh["id"]])
        self.assertFalse(normal.run["selected"])
        self.assertEqual(normal.run["l1_request_limit"], 3)
        with patch("scripts.library_daily.requests.post") as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {"code": 0}
            daily.notify(normal, self.archive, "mock", "url")
            post.assert_called_once()
        self.assertEqual(json.loads(self.delivery.read_bytes())["ids"], ["2612.00000", fresh["id"]])
