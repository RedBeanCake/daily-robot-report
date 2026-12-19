import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from paper_library import Library
from scripts.library_daily import remaining_fetch_budget
from scripts.library_day import ledger_day


class LibraryDayTests(unittest.TestCase):
    def test_delayed_runs_and_manual(self):
        first = datetime.fromisoformat("2026-12-15T21:12:33+00:00")
        second = datetime.fromisoformat("2026-12-16T13:11:15+00:00")
        self.assertEqual(str(ledger_day(first, "schedule")), "2026-12-15")
        self.assertEqual(str(ledger_day(second, "schedule")), "2026-12-16")
        self.assertEqual(str(ledger_day(first, "workflow_dispatch")), "2026-12-16")

    def test_weekend_and_boundary(self):
        for stamp, expected in [("2026-12-14T01:59:59Z", "2026-12-11"),
                                ("2026-12-14T02:00:00Z", "2026-12-14")]:
            self.assertEqual(str(ledger_day(datetime.fromisoformat(stamp), "schedule")), expected)

    def test_retry_reuses_ledger_not_observation_date(self):
        with TemporaryDirectory() as root:
            lib = Library(Path(root), "2026-12-16", ledger_day="2026-12-15")
            lib.run.update(sent=True, selected=["2612.12345v1"])
            lib.save()
            retry = Library(root, "2026-12-17", ledger_day="2026-12-15")
            self.assertEqual(retry.today, "2026-12-17")
            self.assertEqual(retry.run, lib.run)
            current = Library(root, "2026-12-16")
            self.assertFalse(current.run["sent"])
            self.assertEqual(current.run["selected"], [])

    def test_four_batches_and_limits(self):
        batch = dict(http_requests=31, downloaded_bytes=100, elapsed_seconds=450,
                     stop_reason=None, exhausted=None, restricted=False)
        previous = [batch]*3 + [dict(batch, http_requests=2)]
        self.assertEqual(remaining_fetch_budget(previous).max_requests, 100)
        for name, cap, metric in [("http_requests", 400, "max_requests"),
                                  ("downloaded_bytes", 4*1024**3, "max_total_bytes"),
                                  ("elapsed_seconds", 6000, "max_runtime_seconds")]:
            history = [dict(batch, **{name: cap//4}) for _ in range(4)]
            self.assertIsNone(remaining_fetch_budget(history))
            history[-1][name] -= 10
            self.assertEqual(getattr(remaining_fetch_budget(history), metric), 10)
        for key in ("stop_reason", "restricted", "exhausted"):
            self.assertIsNone(remaining_fetch_budget([dict(batch, **{key: True})]))
