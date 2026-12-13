from contextlib import chdir
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

with patch("openai.OpenAI"):
    import main


class LibraryBrowserTests(TestCase):
    def test_history_keeps_all_published_daily_links(self):
        root = Path(__file__).resolve().parents[1]
        history = (root / "history.html").read_text(encoding="utf-8")
        links = re.findall(r"\((archive/[^)]+\.html)\)", history)
        self.assertIn("archive/Sat_12_Dec_2026.html", links)
        self.assertCountEqual(links, [f"archive/{p.name}" for p in (root / "archive").glob("*.html")])

    def test_legacy_archive_writer_preserves_homepage(self):
        with TemporaryDirectory() as temp, chdir(temp), patch("main.requests.post"):
            homepage = Path("index.html")
            homepage.write_text("reader")
            main.generate_archive_and_index({"prefix": "Tue, 8 Dec 2026", "total": 1}, "### Synthetic")
            self.assertEqual(homepage.read_text(), "reader")
            self.assertIn("archive/Tue_8_Dec_2026.html", Path("history.html").read_text())

    def test_index_uses_successful_announcement_dates_not_run_date(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp) / "paper-filter"
            folder.mkdir()
            rows = [{"announcement_date": "2026-12-08", "status": "success"},
                    {"announcement_date": "2026-12-07", "status": "failed"}]
            for version in ("v2.1", "v3.0.3"):
                path = folder / f"20261209-{version}.json"
                path.write_text(json.dumps({"prompt_version": f"paper-filter-{version}", "papers": rows}))
            for _ in range(2):
                main.update_legacy_index(folder.parent)
            manifest = json.loads((folder.parent / "legacy-filters.json").read_bytes())
            self.assertEqual(manifest, {"2026-12-08": ["20261209-v2.1.json"]})
