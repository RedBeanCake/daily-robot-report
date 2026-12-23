from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import time

from scripts import external_daily as daily
import paper_external as ext
from paper_discovery import merge, SCHEMA


def row(n, version=1):
    pid = f"2612.{n:05}"
    item = ext.metadata(dict(id=pid, title="Paper", version=version, abstract="Abstract"))
    return dict(id=pid, action="brief_candidate", library=None,
                external=dict(metadata=item, first_discovered_at="2026-12-16T00:00:00Z"))


class Daily(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "ledger.json"
        self.today = daily.Account(self.path, "2026-12-16", "1", time.monotonic()+1000)

    def test_charge_and_resume(self):
        a = self.today
        self.assertTrue(a.reserve("a", Decimal("0.8")))
        a.settle("a", Decimal("0.1"), {})
        self.assertTrue(a.reserve("b", Decimal("0.9")))
        fresh = daily.Account(self.path, "2026-12-16", "1", time.monotonic()+1000)
        self.assertFalse(fresh.reserve("a", Decimal("0.01")))
        self.assertFalse(fresh.reserve("c", Decimal("0.01")))
        tomorrow = daily.Account(self.path, "2026-12-17", "1", time.monotonic()+1000)
        self.assertTrue(tomorrow.reserve("c", Decimal("0.01")))

    def test_more_than_ten_no_rank_limit_and_resume(self):
        rows = [row(i) for i in range(26)]
        rows[0]["action"] = "reuse_l2"
        rows[1]["action"] = "metadata_pending"
        def batch(items, ids, private, cache, save, **kwargs):
            self.assertLessEqual(len(items), 10)
            return dict.fromkeys(ids, "body_unavailable")
        with patch.object(daily, "ROOT", self.root), patch.object(ext, "generate", side_effect=batch) as gen:
            result = daily.process(rows, self.root, self.today, lambda: None)
            self.assertEqual(result["pending"], 24)
            self.assertEqual(gen.call_count, 3)
            daily.process(rows, self.root, self.today, lambda: None)
            self.assertEqual(gen.call_count, 3)
        self.assertEqual(len(daily.pending(rows, {}, daily.Account(self.path, "2026-12-17", "1", 0))), 24)

    def test_cached_version_and_source_overlap(self):
        state = dict(schema_version=SCHEMA, papers={})
        pid = row(1)["id"]
        for day in [15,16]:
            merge(state, [dict(id=pid, source=source, position=187, observed_at=f"2026-12-{day}T00:00:00Z",
                               source_day=f"2026-12-{day}") for source in ("hf","hot")])
        self.assertEqual(len(state["papers"]), 1)
        self.assertEqual(len(list(ext.events(state["papers"][pid]))), 4)
        m = row(1)["external"]["metadata"]
        fields = dict(brief="中文", title_zh="标题", body_sha256="a"*64)
        cache = {ext.binding(m, ext.LEGACY_PROMPT):dict(fields,checksum=ext.digest(fields))}
        self.assertFalse(daily.pending([row(1)],cache,self.today))
        self.assertEqual(daily.pending([row(1,2)],cache,self.today),[row(1,2)])

    def test_retry_by_failure_and_input(self):
        rows = [row(i) for i in range(5)]
        for r, status in zip(rows, ("network_error", "not_available", "context_limit",
                                    "size_limit", "invalid_output"), strict=True):
            self.today.today[r["id"]] = dict(status=status, retry_key=daily.retry_key(r["external"]["metadata"]))
        self.today.save()
        next_day = daily.Account(self.path, "2026-12-17", "1", 0)
        week = daily.Account(self.path, "2026-12-23", "1", 0)
        self.assertEqual(daily.pending(rows, {}, next_day), [rows[0]])
        self.assertEqual(daily.pending(rows, {}, week), [rows[0], rows[1], rows[4]])
        changed = [row(i, 2) for i in range(5)]
        self.assertEqual(daily.pending(changed, {}, next_day), changed)
        with patch.object(daily, "limits_hash", return_value="new limits"):
            self.assertEqual(daily.pending(rows, {}, next_day), rows)

    def test_budget_does_not_mark_attempt(self):
        pid = row(1)["id"]
        self.assertFalse(self.today.reserve(pid, Decimal("2")))
        self.assertEqual(self.today.stop, "cost")
        self.assertNotIn(pid, self.today.today)
        self.assertEqual(daily.pending([row(1)], {}, self.today), [row(1)])

    def test_mixed_library_skips_arxiv_only_in_queue_and_counts(self):
        rows = [dict(id="2612.12345", library={"status": "l1"}, external=None), row(1)]
        with patch.object(daily, "ROOT", self.root), patch.object(
                ext, "generate", return_value={rows[1]["id"]: "not_attempted"}) as generate:
            result = daily.process(rows, self.root, self.today, lambda: None)
        self.assertEqual(generate.call_args.args[0], [rows[1]])
        self.assertEqual(result["pending"], 1)

    def mixed_inputs(self):
        site = self.root / "site"
        day = "2026-12-16"
        papers = [row(i)["external"]["metadata"] for i in range(4)]
        report = b"Verified L2"
        name = f'{papers[3]["id"]}v1-{ext.sha256(report).hexdigest()[:16]}.md'
        library = site / "library"
        (library / "reports").mkdir(parents=True)
        (library / "reports" / name).write_bytes(report)
        ext.write_json(library / "index.json", {"days": [{"date": day}]})
        ext.write_json(library / "days" / f"{day}.json", [
            dict(papers[0], date=day), dict(papers[2], date=day),
            dict(papers[3], date=day, report=name)])
        ext.write_json(site / "data/arxiv" / f"{day}.json", {"papers": papers})
        state = dict(schema_version=SCHEMA, papers={})
        for i, sources in [(1, ["hf"]), (2, ["hf", "hot", "radar"]), (3, ["hot"])]:
            pid = papers[i]["id"]
            merge(state, [dict(id=pid, source=source, observed_at=day+"T08:00:00Z",
                               position=2, source_day=day, url="ignored") for source in sources])
            state["papers"][pid]["metadata"] = papers[i]
        path = self.root / "discovery.json"
        ext.write_json(path, state)
        return ext.inputs(site, path)

    def test_unified_external_only_overlap_and_verified_l2(self):
        rows = self.mixed_inputs()
        self.assertNotIn("action", rows[0])
        self.assertIsNone(rows[1]["library"])
        self.assertEqual(set(rows[2]["external"]["sources"]), {"hf", "hot", "radar"})
        self.assertEqual(rows[3]["action"], "reuse_l2")
        self.assertEqual(daily.pending(rows, {}, self.today), rows[1:3])
        with patch.object(daily, "ROOT", self.root), patch.object(ext, "generate") as generate:
            generate.return_value = {r["id"]: "not_attempted" for r in rows[1:3]}
            result = daily.process(rows, self.root, self.today, lambda: None)
        generate.assert_called_once()
        self.assertEqual(generate.call_args.args[0], rows[1:3])
        self.assertEqual(result["pending"], 2)
        stats = ext.project(self.root / "site", rows, {})
        self.assertEqual(stats, {"brief_candidate": 2, "reuse_l2": 1})

    def test_zero_budget_mixed_library_is_read_only(self):
        rows = self.mixed_inputs()
        account = daily.Account(self.path, "2026-12-16", "0", time.monotonic()+1000)
        path = self.root / "discovery.json"
        before = path.read_bytes()
        with patch.object(daily, "ROOT", self.root), patch.object(ext, "generate") as generate:
            result = daily.process(rows, self.root, account, self.fail, fetch=self.fail, complete=self.fail)
        generate.assert_not_called()
        self.assertEqual(result["pending"], 2)
        self.assertEqual(result["charged_or_reserved"], "0")
        self.assertEqual(account.today, {})
        self.assertFalse(self.path.exists())
        self.assertEqual(path.read_bytes(), before)
