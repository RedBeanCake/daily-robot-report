from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from xml.sax.saxutils import escape

import requests

from arxiv_collector import (API, ArxivClient, collect, date_info, normalize_id,
                             report_candidates, save_collection, write_json)

LONG = "Robot context. " + "完整摘要 " * 400 + "End."
DAYS = {
    "2026-12-08": ("Tue, 8 Dec 2026", "2612.00008"),
    "2026-12-07": ("Mon, 7 Dec 2026", "2612.00007"),
    "2026-12-04": ("Fri, 4 Dec 2026", "2612.00004"),
}


def rss(day, rows):
    stamp = DAYS[day][0] + " 00:00:00 -0500"
    items = []
    for pid, version, kind, title, categories in rows:
        cats = "".join(f"<category>{c}</category>" for c in categories)
        items.append(f"""<item><title>{title}</title><guid>oai:arXiv.org:{pid}v{version}</guid>
          <pubDate>{stamp}</pubDate>{cats}<arxiv:announce_type>{kind}</arxiv:announce_type>
          <description>arXiv:{pid}v{version} Announce Type: {kind}
Abstract: {escape(LONG)}</description></item>""")
    return f'<rss xmlns:arxiv="http://arxiv.org/schemas/atom"><channel><pubDate>{stamp}</pubDate>{"".join(items)}</channel></rss>'


def recent(rows):
    blocks = []
    for day, entries in rows.items():
        items = ['<dt><a title="Abstract" href="/abs/' + pid + '">paper</a></dt>'
                 '<dd><div class="list-title"><span class="descriptor">Title:</span>' + title +
                 '</div><div class="list-subjects">(cs.RO)</div></dd>' for pid, title in entries]
        blocks.append(f'<dl id="articles"><h3>{DAYS[day][0]} (showing {len(items)} of {len(items)} entries )</h3>'
                      + "".join(items) + "</dl>")
    return "".join(blocks).encode()


class Fixtures:
    def __init__(self, latest="2026-12-08", fail_api=False, fail_all=False):
        self.latest = latest
        self.fail_api = fail_api
        self.fail_all = fail_all
        self.api_ids = []

    def get(self, url, params=None):
        if self.fail_all:
            raise requests.Timeout("offline")
        if url == API:
            if self.fail_api:
                raise requests.Timeout("API offline")
            return self.atom(params)
        category = url.rsplit("/", 2)[-2] if url.endswith("/recent") else url.rsplit("/", 1)[-1]
        if url.endswith("/recent"):
            return recent({d: [(pid, "A paper")] if category == "cs.RO" else []
                           for d, (_, pid) in DAYS.items() if d <= self.latest})
        today_id = DAYS[self.latest][1]
        entries = {
            "cs.RO": [(today_id, 1, "new", "A paper", ["cs.RO", "cs.AI"]),
                      (today_id, 2, "replace", "A paper", ["cs.RO"])],
            "cs.AI": [(today_id, 1, "cross", "A paper", ["cs.RO"]),
                      ("2612.01000", 1, "new", "Robot foundation models", ["cs.AI"]),
                      ("2612.01001", 1, "new", "Unrelated systems", ["cs.AI"])],
        }
        return rss(self.latest, entries.get(category, [])).encode()

    def atom(self, params):
        items = []
        for raw in params["id_list"].split(","):
            self.api_ids.append(raw)
            pid, version = normalize_id(raw)
            items.append(f"""<entry><id>https://arxiv.org/abs/{pid}v{version or 1}</id>
              <published>2026-12-01T00:00:00Z</published>
              <updated>2026-12-02T02:00:00Z</updated><summary>{escape(LONG)}</summary></entry>""")
        return ('<feed xmlns="http://www.w3.org/2005/Atom">' + "".join(items) + "</feed>").encode()


class CollectorTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.archive = Path(directory.name)

    def test_merge_with_versions_dates_full_abstract_and_rules(self):
        result = collect(Fixtures(), self.archive)
        self.assertEqual(result["dates"], sorted(DAYS))
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["duplicate_source_entries"], 2)
        self.assertEqual(len(result["papers"]), 5)
        recent_only, _, first, replacement, cross = result["papers"]
        self.assertEqual(first["abstract"], LONG)
        self.assertEqual(recent_only["abstract"], LONG)
        self.assertIsNone(recent_only["rss_announcement_date"])
        self.assertIsNone(recent_only["announcement_version"])
        self.assertEqual(first["rss_announcement_date"], "2026-12-08")
        self.assertEqual(first["submitted_at"], "2026-12-01T00:00:00Z")
        self.assertEqual(first["updated_at"], "2026-12-02T02:00:00Z")
        self.assertEqual(first["sources"], ["api", "recent:cs.RO", "rss:cs.AI", "rss:cs.RO"])
        self.assertEqual((first["id"], first["version"]), (replacement["id"], 1))
        self.assertEqual(replacement["version"], 2)
        self.assertEqual(cross["categories"], ["cs.AI"])
        self.assertEqual(date_info(result), {"prefix": "Tue, 8 Dec 2026", "total": "1"})

    def test_bootstrap_and_recovery_after_missing_a_run(self):
        first = collect(Fixtures("2026-12-04"), self.archive)
        save_collection(self.archive, first)
        papers, delivery = report_candidates(first, self.archive)
        self.assertIn("2612.00004", {paper["id"] for paper in papers})
        delivery["ids"] = sorted(set(delivery["ids"]) | {p["id"] for p in papers})
        write_json(self.archive / "delivery.json", delivery)
        later = collect(Fixtures(), self.archive)
        save_collection(self.archive, later)
        papers, delivery = report_candidates(later, self.archive)
        self.assertEqual({p["id"] for p in papers}, {"2612.00007", "2612.00008"})
        delivery["ids"] = sorted(set(delivery["ids"]) | {p["id"] for p in papers})
        write_json(self.archive / "delivery.json", delivery)
        client = Fixtures()
        repeat = collect(client, self.archive)
        self.assertEqual(report_candidates(repeat, self.archive)[0], [])
        self.assertEqual(client.api_ids, [])
        self.assertEqual(repeat["papers"], later["papers"])

    def test_api_outage_preserves_rss_then_recovers_history(self):
        result = collect(Fixtures(fail_api=True), self.archive)
        self.assertTrue(any("API batch" in warning for warning in result["warnings"]))
        self.assertTrue(any("2612.00007" in warning for warning in result["warnings"]))
        self.assertEqual(len(result["papers"]), 3)
        save_collection(self.archive, result)
        recovered = collect(Fixtures(), self.archive)
        self.assertEqual(len(recovered["papers"]), 5)
        self.assertEqual(recovered["warnings"], [])
        with self.assertRaisesRegex(RuntimeError, "no announcement dates.*offline"):
            collect(Fixtures(fail_all=True), self.archive)

    def test_normalization(self):
        self.assertEqual(normalize_id(" https://arxiv.org/abs/hep-th/9901001v2 "), ("hep-th/9901001", 2))
        self.assertEqual(normalize_id("arXiv:2612.12345"), ("2612.12345", None))
        with self.assertRaises(ValueError):
            normalize_id("not a paper")

    @patch("arxiv_collector.time.sleep")
    def test_retry_after_and_permanent_error(self, sleep):
        client = ArxivClient()
        limited = Mock(status_code=429, headers={"Retry-After": "5"})
        limited.raise_for_status.side_effect = requests.HTTPError(response=limited)
        okay = Mock(content=b"ok")
        client.session.get = Mock(side_effect=[limited, okay])
        self.assertEqual(client.get(API), b"ok")
        self.assertGreater(sleep.call_args.args[0], 4)
        forbidden = Mock(status_code=403, headers={})
        forbidden.raise_for_status.side_effect = requests.HTTPError(response=forbidden)
        client.session.get = Mock(return_value=forbidden)
        with self.assertRaises(requests.HTTPError):
            client.get(API)
        client.session.get.assert_called_once()


if __name__ == "__main__":
    unittest.main()
