from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts.prepare_ohana import REVIEW, SIGNALS, fields, merge_edition, prepare, summary_hash


class PublicSiteTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.site = self.root / "_site"
        self.run = "20261209T141712-" + "a" * 32 + ".json"
        self.report = "2612.12345v1-" + sha256(b"public report").hexdigest()[:16] + ".md"
        for name in ("index.html", "library.js", "library.css", "reader.webp", "background-anpu.webp", "background-mikasa.webp", "background-qin.webp", "avatar.png", "archive/old.html"):
            self.put(name, "public")
        self.put("history.html", "[old](archive/old.html)")
        self.put("data/legacy-filters.json", {"2026-12-09": [self.run]})
        self.put("data/paper-filter/" + self.run, {"request_errors": ["PRIVATE"], "papers": [
            {"status": "success", "score": 8}, {"status": "failed", "reason": "PRIVATE"}]})
        self.put("library/index.json", {"days": [{"date": "2026-12-08"}]})
        self.put("library/days/2026-12-08.json", [{"archive": "2026-12-10", "report": self.report}])
        self.put("library/reports/" + self.report, "public report")
        self.put("library/records/2026-12-08.json", [{"id": "2612.12345", "version": 1,
                 "history": "PRIVATE", "l1": {"contribution": "public", "extra": "PRIVATE"}}])
        for day in ("09", "10"):
            self.put(f"data/arxiv/2026-12-{day}.json", {"papers": [{"abstract": "abstract",
                                                                 "extra": "PRIVATE"}]})

    def put(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def test_only_reader_dependencies_and_projected_fields(self):
        for path in ("data/arxiv/delivery.json", "library/runs/2026-12-08.json",
                     "library/reports/source.json", "library/reports/unlisted.md",
                     "archive/unlisted.html", "scripts/main.py", ".env"):
            self.put(path, "PRIVATE")
        prepare(self.root, self.site)
        files = {p.relative_to(self.site).as_posix(): p.read_text()
                 for p in self.site.rglob("*") if p.is_file()}
        self.assertEqual(len(files), 18)
        for name in ("background-anpu.webp", "background-mikasa.webp", "background-qin.webp"):
            self.assertIn(name, files)
        self.assertIn("avatar.png", files)
        self.assertNotIn("PRIVATE", "".join(files.values()))
        self.assertEqual(files["library/reports/" + self.report], "public report")
        self.assertEqual(json.loads(files["library/records/2026-12-08.json"])[0]["l1"],
                         {"contribution": "public"})
        self.assertEqual(json.loads(files["data/paper-filter/" + self.run])["papers"][0]["score"], 8)
        self.assertIn("abstract", files["data/arxiv/2026-12-10.json"])
        self.assertIn("PRIVATE", (self.root / "data/paper-filter" / self.run).read_text())

    def test_wrong_version_and_corrupt_reports_do_not_count(self):
        row = dict(id="2612.12345", version=2, report=self.report, archive="2026-12-10",
                   protocol="v61", fulltext_rt={"r": 5})
        self.put("library/days/2026-12-08.json", [row])
        prepare(self.root, self.site)
        out = json.loads((self.site / "library/days/2026-12-08.json").read_text())[0]
        self.assertNotIn("report", out)
        self.assertNotIn("fulltext_rt", out)
        self.assertEqual(out["status"], "report_invalid")
        self.assertTrue((self.root / "library/reports" / self.report).exists())
        self.put("library/days/2026-12-08.json", [dict(row, version=1)])
        self.put("library/reports/" + self.report, "tampered")
        prepare(self.root, self.root / "other")
        self.assertNotIn("report", json.loads((self.root / "other/library/days/2026-12-08.json").read_text())[0])

    def test_refuses_unsafe_report_path(self):
        self.put("library/days/2026-12-08.json", [{"report": "../../private.md"}])
        with self.assertRaisesRegex(ValueError, "report filename"):
            prepare(self.root, self.site)

    def test_rejects_symlink_and_stale_output(self):
        (self.root / "index.html").rename(self.root / "private")
        (self.root / "index.html").symlink_to("private")
        with self.assertRaisesRegex(ValueError, "symlinked"):
            prepare(self.root, self.site)
        with self.assertRaises(FileExistsError):
            prepare(self.root, self.site)

    def test_missing_historical_report_blocks_publication(self):
        self.put("history.html", "[missing](archive/missing.html)")
        with self.assertRaisesRegex(ValueError, "missing.html"):
            prepare(self.root, self.site)

    def test_edition_is_read_only_and_respects_later_production_updates(self):
        old = {"id": "2612.12345", "version": 1, "date": "2026-12-08", "archive": "2026-12-10",
               "title": "Original", "report": self.report, "status": "complete"}
        self.put("library/days/2026-12-08.json", [old])
        new = dict(old, id="2612.12346", report=None, status="l1", secret="PRIVATE")
        self.put("library/editions/2026-12-08.json", [
            {"summary": dict(old, report=None), "l1": {}},
            {"summary": new, "l1": {"contribution": "New", "secret": "PRIVATE"}}])
        prepare(self.root, self.site)
        original = self.root / "library/days/2026-12-08.json"
        self.assertEqual(json.loads(original.read_bytes()), [old])
        rows = json.loads((self.site / "library/days/2026-12-08.json").read_bytes())
        self.assertEqual(rows[0], old)
        self.assertEqual(len(rows), 2)
        self.assertNotIn("secret", rows[1])
        self.assertNotIn("PRIVATE", (self.site / "library/records/2026-12-08.json").read_text())
        self.assertFalse((self.site / "library/editions").exists())

    def test_edition_rejects_unbound_reports(self):
        self.put("library/reports/" + self.report, "wrong body")
        self.put("library/editions/2026-12-09.json", [{"summary": {
            "id": "2612.12345", "version": 1, "date": "2026-12-09", "report": self.report}}])
        with self.assertRaisesRegex(ValueError, "edition report"):
            prepare(self.root, self.site)

    def test_edition_never_masks_updated_title_or_cross_date_version(self):
        baseline = {"id": "2612.12345", "date": "2026-12-08", "version": 1, "title": "Old",
                    "archive": "2026-12-10"}
        current = [dict(baseline, title="Changed"), dict(baseline, id="2612.12346", version=2)]
        self.put("library/days/2026-12-08.json", current)
        self.put("library/editions/2026-12-08.json", [
            {"summary": baseline, "l1": {}}])
        self.put("library/editions/2026-12-09.json", [
            {"summary": dict(baseline, id="2612.12346", date="2026-12-09"), "l1": {}},
            {"summary": dict(baseline, id="2612.12347", date="2026-12-09"), "l1": {}}])
        prepare(self.root, self.site)
        days = self.site / "library/days"
        self.assertEqual(json.loads((days / "2026-12-08.json").read_bytes()), current)
        self.assertEqual([x["id"] for x in json.loads((days / "2026-12-09.json").read_bytes())],
                         ["2612.12347"])

    def fixture(self):
        current = {"id": "2612.12345", "version": 1, "date": "2026-12-08", "archive": "2026-12-10",
                   "title": "Paper", "heat": 0, "signals": {}, "code": False, "status": "pending", "r": 4}
        hashes = {"abstract_sha256": sha256(b"abstract").hexdigest(), "title_sha256": sha256(b"Paper").hexdigest()}
        detail = {"id": current["id"], "version": 1, "content_hashes": hashes, "l1": {"contribution": "live"}}
        report = "2612.12345v1-" + sha256(b"edited").hexdigest()[:16] + ".md"
        self.put("library/reports/" + report, "edited")
        item = {"summary": dict(current, report=report, title_zh="论文", stage1="partial", stage2="edited",
                                core_incomplete=True, status="partial", r=5, heat=1),
                "l1": {"contribution": "saved"}, "abstract_sha256": hashes["abstract_sha256"],
                "base_review_sha256": summary_hash(fields(current, REVIEW)),
                "base_signals_sha256": summary_hash(fields(current, SIGNALS))}
        return current, detail, item

    def test_signal_refresh_preserves_edition_report_and_uses_live_signals(self):
        current, detail, item = self.fixture()
        self.assertEqual(merge_edition(item, current, detail)[0], item["summary"])
        current.update(heat=2, signals={"hf_upvotes": {"value": 5}}, code=True, l3="future.md")
        row, record = merge_edition(item, current, detail)
        self.assertEqual(row, dict(item["summary"], l3="future.md", **fields(current, SIGNALS)))
        self.assertEqual(record["l1"], item["l1"])
        self.assertNotIn("report", current)

    def test_new_l1_keeps_its_scores_and_reuses_only_matching_edition(self):
        current, detail, item = self.fixture()
        item.pop("base_review_sha256")
        row, record = merge_edition(item, current, detail)
        self.assertEqual(row["report"], item["summary"]["report"])
        self.assertEqual(row["r"], 4)
        self.assertEqual(record, detail)
        self.assertEqual(row["title_zh"], "论文")
        self.assertTrue(row["core_incomplete"])
        for overrides, record in [
            ({"title": "Other"}, detail),
            ({"version": 2}, dict(detail, version=2)),
            ({}, dict(detail, content_hashes=dict(detail["content_hashes"], abstract_sha256="0"*64))),
            ({}, dict(detail, content_hashes={})),
        ]:
            live = dict(current, **overrides)
            self.assertEqual(merge_edition(item, live, record), (live, record))

    def test_new_production_report_wins_but_both_historical_links_survive(self):
        current, detail, item = self.fixture()
        original = "2612.12345v1-" + sha256(b"original").hexdigest()[:16] + ".md"
        self.put("library/reports/" + original, "original")
        item["base_report"] = original
        self.assertEqual(merge_edition(item, dict(current, report=original), detail)[0]["report"],
                         item["summary"]["report"])
        current.update(report=self.report, status="complete")
        self.put("library/days/2026-12-08.json", [current])
        self.put("library/records/2026-12-08.json", [detail])
        self.put("library/editions/2026-12-08.json", [item])
        prepare(self.root, self.site)
        row = json.loads((self.site / "library/days/2026-12-08.json").read_bytes())[0]
        self.assertEqual(row["report"], self.report)
        self.assertNotIn("core_incomplete", row)
        self.assertEqual({p.name for p in (self.site / "library/reports").iterdir()},
                         {original, item["summary"]["report"], self.report})

    def test_external_rebuild_projects_only_reader_fields(self):
        from paper_external import SCHEMA, metadata
        from paper_discovery import merge
        pid = "2612.00001"
        self.put("library/days/2026-12-08.json", [])
        state = dict(schema_version=SCHEMA, papers={})
        merge(state, [dict(id=pid, source="hf", position=15, source_day="2026-12-14",
                           observed_at="2026-12-15T00:00:00Z")])
        merge(state, [dict(id=pid, source="radar", source_day="2026-12-14", url="https://embodied-ai-radar.com/",
                           observed_at="2026-12-16T00:00:00Z")])
        state["papers"][pid]["metadata"] = metadata(dict(id=pid, title="Title", version=1, abstract="Text"))
        self.put("data/external/discovery.json", state)
        self.put("data/external/ledger.json", {"secret": "PRIVATE"})
        self.put("data/external/briefs.json", {"hidden": "PRIVATE"})
        prepare(self.root, self.site)
        folder = self.site / "library/external"
        first = json.loads((folder/"2026-12-15.json").read_text())[0]
        self.assertTrue(first["discoveryOnly"])
        self.assertEqual(first["observedSources"], ["hf"])
        self.assertEqual(json.loads((folder/"2026-12-14.json").read_text())[0]["event"]["position"], 15)
        self.assertFalse((self.site/"data/external").exists())
        self.assertNotIn("PRIVATE", "".join(p.read_text() for p in folder.glob("*")))

    def test_broken_external_state_preserves_core(self):
        self.put("data/external/discovery.json", "PRIVATE broken json")
        prepare(self.root, self.site)
        self.assertTrue((self.site/"library/reports"/self.report).exists())
        self.assertTrue((self.site/"archive/old.html").exists())
        self.assertNotIn("external_days", json.loads((self.site/"library/index.json").read_text()))
        self.assertFalse((self.site/"library/external").exists())

    def test_publication_requires_valid_external_layer(self):
        with self.assertRaisesRegex(ValueError, "Missing external"):
            prepare(self.root, self.site, require_digest=True)
        self.put("data/external/discovery.json", "broken json")
        with self.assertRaisesRegex(RuntimeError, "External digest validation failed"):
            prepare(self.root, self.root/"another", require_digest=True)

    def test_external_partial_writes_never_published(self):
        from unittest.mock import patch
        self.put("data/external/discovery.json", {})
        def broken(stage, *args, **kwargs):
            (stage/"library/external/bad.json").write_text("PRIVATE")
            (stage/"library/index.json").write_text("broken")
            raise ValueError("PRIVATE")
        with patch("paper_external.inputs", return_value=[]), patch("paper_external.project", broken):
            prepare(self.root, self.site)
        self.assertFalse((self.site/"library/external").exists())
        self.assertTrue(json.loads((self.site/"library/index.json").read_text())["days"])


class DigestTests(TestCase):
    def test_visible_sections_only(self):
        from scripts.prepare_ohana import digest_sections
        self.assertEqual(digest_sections("#### 研究问题\n问题\n第二段\n#### 核心思路\n思路\n<details>\n证据"),
                         {"question": ["问题", "第二段"], "idea": ["思路"]})

    def test_historical_report(self):
        from scripts.prepare_ohana import digest_sections
        self.assertEqual(digest_sections("**Task**\n- A\n**Motivation**\n- B\n**Core Idea**\n- C\n**Methods**\n- D"),
                         {"question": ["A", "B"], "idea": ["C"]})
