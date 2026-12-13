import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts.prepare_ohana import prepare


class PublicSiteTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.site = self.root / "_site"
        self.run = "20261209T141712-" + "a" * 32 + ".json"
        self.report = "2612.12345v1-0123456789abcdef.md"
        for name in ("index.html", "library.js", "library.css", "archive/old.html"):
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
        self.assertEqual(len(files), 13)
        self.assertNotIn("PRIVATE", "".join(files.values()))
        self.assertEqual(files["library/reports/" + self.report], "public report")
        self.assertEqual(json.loads(files["library/records/2026-12-08.json"])[0]["l1"],
                         {"contribution": "public"})
        self.assertEqual(json.loads(files["data/paper-filter/" + self.run])["papers"][0]["score"], 8)
        self.assertIn("abstract", files["data/arxiv/2026-12-10.json"])
        self.assertIn("PRIVATE", (self.root / "data/paper-filter" / self.run).read_text())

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
