from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from paper_library import Library
import paper_discovery as d

DAY = "2026-12-15"
NOW = DAY + "T12:00:00Z"
PID = "2612.12345"
HF = dict(source="hf", id=PID, observed_at=NOW, source_day="2026-12-14", position=1, upvotes=0)
PAPER = dict(id=PID, version=1, title="Title", abstract="Full abstract", submitted_at="2026-12-10",
             announcement_date=DAY, announcement_type="new")


class Discovery(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.site = Path(temp.name) / "site"
        self.out = Path(temp.name) / "external"
        self.archive = self.site / "data/arxiv"
        self.index = self.site / "library"
        self.rows = self.index / "days" / (DAY + ".json")
        d.write_json(self.index / "index.json", {"days": [{"date": DAY}]})
        d.write_json(self.rows, [])
        self.path = self.out / "discovery.json"

    def replay(self, *rows):
        with patch.object(d.HttpBudget, "session", side_effect=AssertionError):
            return d.run(self.site, self.archive, self.out, {"observations": list(rows)})

    def paper(self):
        return d.read_json(self.path, {})["papers"][PID]

    def test_three_sources_one_identity_no_fake_classification(self):
        data = {"items": [dict(arxiv=PID, added=DAY, rating=1)]}
        pick, = d.picks(data, date.fromisoformat(DAY), NOW)
        hot, = d.hot([{"id": None}, dict(id=PID, feed_position=2)], NOW)
        result = self.replay(dict(HF, id=PID+"v1"), hot, pick)
        self.assertEqual(result["unique"], 1)
        self.assertEqual(result["actions"], {"metadata_pending": 1})
        self.assertEqual(set(self.paper()["sources"]), {"hf", "hot", "radar"})
        self.assertEqual(hot["position"], 2)
        self.assertNotIn("category", self.paper())
        self.assertNotIn("source_day", hot)

    def test_idempotent_and_late_observation(self):
        self.replay(HF)
        raw = self.path.read_bytes()
        self.assertEqual(self.replay(HF)["new_discoveries"], 0)
        self.assertEqual(self.path.read_bytes(), raw)
        self.replay(dict(HF, observed_at=DAY+"T09:00:00Z", upvotes=7),
                    dict(HF, observed_at=DAY+"T13:00:00Z", upvotes=None))
        self.assertEqual(self.paper()["last_hf_votes"]["value"], 0)
        self.assertIn("09:00", self.paper()["first_discovered_at"])
        self.replay(dict(HF, source_day=DAY))
        self.assertEqual(len(self.paper()["sources"]["hf"]), 2)

    def test_pagination_and_raw_position(self):
        http = Mock()
        http.json.side_effect = [[{"paper": {"id": PID}}], [{"id": PID}, {"id": "2612.12346"}], []]
        rows = []
        d.huggingface.collect([], http, days=1, paper_limit=0, workers=1,
                              on_daily=lambda *args: rows.append(d.daily(*args)))
        self.assertEqual([r["position"] for r in rows], [1, 3])

    def test_added_window_not_rating(self):
        items = [dict(arxiv=f"2612.1111{i}", added=day, rating=0)
                 for i, day in enumerate(["2026-12-08", "2026-12-09", "2026-12-16", None])]
        result, = d.picks({"items": items}, date.fromisoformat(DAY), NOW)
        self.assertEqual(result["id"], "2612.11111")

    def test_external_first_does_not_block_l1(self):
        delivery = {"first_date": DAY, "ids": []}
        d.write_json(self.archive / "delivery.json", delivery)
        self.replay(HF)
        self.assertEqual(d.read_json(self.archive / "delivery.json", {}), delivery)
        self.assertFalse((self.index / "records").exists())
        lib = Library(self.index, DAY)
        lib.ingest({"papers": [PAPER]}, delivery)
        self.assertEqual(lib.rows[PID]["status"], "screen_pending")
        self.assertNotIn("l1", lib.rows[PID])

    def test_version_bound_reuse_and_corruption(self):
        name = PID+"v1-"+d.sha256(b"report").hexdigest()[:16]+".md"
        f = self.index / "reports" / name
        f.parent.mkdir()
        f.write_bytes(b"report")
        d.write_json(self.rows, [dict(id=PID, version=1, title="Title", date=DAY, report=name)])
        archive = self.archive / (DAY+".json")
        d.write_json(archive, {"papers": [PAPER]})
        self.assertEqual(self.replay(HF)["actions"], {"reuse_l2": 1})
        f.write_bytes(b"broken")
        self.assertEqual(self.replay(HF)["actions"], {"check_version": 1})
        self.assertEqual(self.replay(dict(HF, version=2))["actions"], {"metadata_pending": 1})
        d.write_json(archive, {"papers": [dict(PAPER, version=2)]})
        self.assertEqual(self.replay()["actions"], {"check_version": 1})
        self.assertEqual(self.paper()["metadata"]["version"], 2)

    def test_retry_only_missing_metadata(self):
        self.replay(HF)
        state = d.read_json(self.path, {})
        client = Mock()
        client.request.side_effect = d.SourceError("rate_limited")
        self.assertEqual(d.enrich(state, self.archive, client), "rate_limited")
        client.request.side_effect = None
        client.request.return_value = (f"""<feed xmlns="http://www.w3.org/2005/Atom">
          <entry><id>https://arxiv.org/abs/{PID}v2</id><title>Title</title>
          <summary>Full abstract</summary><published>2026-12-10</published></entry></feed>""".encode(), {})
        d.enrich(state, self.archive, client)
        d.enrich(state, self.archive, client)
        self.assertEqual(client.request.call_count, 2)
        self.assertEqual(state["papers"][PID]["metadata"]["published_at"], "2026-12-10")
        self.assertEqual(next(d.unified(self.site, state))["action"], "brief_candidate")

    def test_bad_input_never_clobbers_state(self):
        self.replay(HF)
        raw = self.path.read_bytes()
        for fields in (dict(id="2612.some-slug"), dict(position=True), dict(id=PID+"v1", version=2)):
            with self.assertRaises(ValueError):
                self.replay(dict(HF, **fields))
            self.assertEqual(self.path.read_bytes(), raw)

    def test_gap_and_incomplete_days(self):
        today = date.fromisoformat(DAY)
        self.assertEqual(d.hf_window({}, today), 7)
        for stamp, expected in [("2026-12-14", 3), ("2026-12-11", 5), ("2026-11-30", 7)]:
            self.assertEqual(d.hf_window({"hf_complete_through": stamp}, today), expected)
        payload = {"observations": [HF], "diagnostics": {"hf": {
            "query_dates": [{"date": DAY, "complete": False}]}}}
        d.run(self.site, self.archive, self.out, payload)
        self.assertNotIn("hf_complete_through", d.read_json(self.path, {}))

    def test_empty_success_and_failed_collection_are_distinct(self):
        for status in ("success", "invalid_payload"):
            snapshot = {"observations": [], "diagnostics": {"hf": {"query_dates": []},
                        "hot": {"status": "partial"}, "radar": status}}
            with patch.object(d, "discover", return_value=snapshot):
                d.run(self.site, self.archive, self.out)
            state = d.read_json(self.path, {})
            self.assertEqual(list(state["source_checks"].values())[-1]["radar"], status)
            self.assertFalse(state["papers"])

    def test_unavailable_sources_are_explicit(self):
        budget = d.HttpBudget(100, 600, 20)
        self.addCleanup(budget.close)
        with patch.object(d.huggingface, "collect", return_value=({}, {"status": "error"}, [])), \
                patch.object(d.radar, "fetch_export", side_effect=d.SourceError("timeout")):
            data = d.discover(budget, date.fromisoformat(DAY), 7, None)
        self.assertEqual(data["observations"], [])
        self.assertEqual(data["diagnostics"]["hot"]["authentication"], "missing")
        self.assertEqual(data["diagnostics"]["radar"], "timeout")

    def test_corrupt_metadata_rejected(self):
        d.write_json(self.archive / (DAY + ".json"), {"papers": [PAPER]})
        self.replay(HF)
        state = d.read_json(self.path, {})
        state["papers"][PID]["metadata"]["abstract"] = "changed"
        d.write_json(self.path, state)
        with self.assertRaisesRegex(ValueError, "Corrupt"):
            self.replay()
