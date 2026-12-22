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

    def test_local_exhaustion_is_not_a_global_stop(self):
        for reason in ("request", "byte", "time"):
            history = [dict(http_requests=100, downloaded_bytes=1024**3, elapsed_seconds=1500,
                            exhausted=reason, stop_reason=None)]
            self.assertEqual(remaining_fetch_budget(history).max_requests, 100)
            self.assertIsNone(remaining_fetch_budget(history * 4))
            history[0]["restricted"] = True
            self.assertIsNone(remaining_fetch_budget(history))


class CollectionGuardTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        from scripts import library_daily as daily
        self.daily = daily
        self.day = "2026-12-22"
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(self.root, "2026-12-23", ledger_day=self.day)
        self.collect = self.enterContext(patch.object(daily, "collect"))
        self.sleep = self.enterContext(patch.object(daily.time, "sleep"))
        self.row = dict(id="2612.00001", announcement_date=self.day,
                        announcement_type="new", categories=["cs.RO"])
        self.empty = dict(dates=[self.day], papers=[], warnings=["RSS cs.RO: PRIVATE"])

    def test_cross_day_excludes_future_queue_and_retries_empty(self):
        self.collect.side_effect = [self.empty, dict(dates=[self.day], papers=[self.row])]
        self.lib.rows["later"] = dict(date=self.day, archive="2026-12-23")
        self.assertFalse(self.lib.working_rows())
        self.assertEqual(self.daily.checked_collection(self.lib)["papers"], [self.row])
        self.sleep.assert_called_once_with(60)
        for call in self.collect.call_args_list:
            self.assertEqual(call.kwargs["through"], self.day)
        self.assertNotIn("PRIVATE", str(self.lib.run))

    def test_empty_day_blocks_archive_models_and_delivery(self):
        from unittest.mock import patch
        self.collect.return_value = self.empty
        self.lib.run["selected"] = ["2612.00001v1"]
        with patch.dict("os.environ", DASHSCOPE_API_KEY="mock"), \
                patch.object(self.daily, "save_collection") as save, \
                patch.object(self.daily, "model_client") as client:
            with self.assertRaises(self.daily.CollectionError):
                self.daily.daily(self.lib, self.root)
            save.assert_not_called()
            client.assert_not_called()
        with patch.object(self.daily.requests, "post") as send:
            self.daily.notify(self.lib, self.root, "unused", "unused")
            send.assert_not_called()
        self.assertEqual(self.collect.call_count, 2)
        self.assertNotIn("PRIVATE", self.lib.run_path.read_text())
        self.assertEqual(self.lib.run["collection_attempts"][-1]["status"], "empty_day")

    def test_stale_or_replacement_only_does_not_pass(self):
        for row in (dict(self.row, announcement_date="2026-12-21"),
                    dict(self.row, announcement_type="replace")):
            self.collect.return_value = dict(dates=[row["announcement_date"]], papers=[row])
            with self.assertRaises(self.daily.CollectionError):
                self.daily.checked_collection(self.lib)

    def test_future_day_is_rejected_without_retry(self):
        self.collect.return_value = dict(dates=["2026-12-23"], papers=[self.row])
        with self.assertRaises(self.daily.CollectionError):
            self.daily.checked_collection(self.lib)
        self.sleep.assert_not_called()

    def test_no_extra_poll_after_restriction(self):
        def restricted(client, *args, **kwargs):
            client.restricted = True
            return self.empty
        self.collect.side_effect = restricted
        with self.assertRaises(self.daily.CollectionError):
            self.daily.checked_collection(self.lib)
        self.sleep.assert_not_called()

    def test_weekend_accepts_previous_announcement(self):
        lib = Library(self.root, "2026-12-26")
        self.collect.return_value = dict(dates=[self.day, lib.today], papers=[self.row])
        self.assertEqual(self.daily.checked_collection(lib)["dates"], [self.day])
        self.sleep.assert_not_called()
