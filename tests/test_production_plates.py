"""Operational acceptance of immutable pointers, cache-only handoff and storage guards."""

from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import time
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from scripts import plate_queue as q
from scripts.plate_refs import resolve, validate_map


class Operations(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "illustrations"
        self.out.mkdir()
        (self.out / "index.json").write_bytes(b"{}")
        self.maps = json.loads(Path("preview/locations.json").read_bytes())
        self.r = next(iter(self.maps))
        self.m = self.maps[self.r]
        self.rows = {k: dict(day="2026-01-02", title="title") for k in self.maps}

    def test_old_pointer_and_stale_reference(self):
        ledger = {}
        q.store_location(self.out, ledger, self.m)
        h = ledger[self.r]["location"]
        code = self.m["plates"][0]["code"]
        q.store_location(self.out, ledger, dict(self.m, rule=q.RULE + 1))
        (self.out / "index.json").write_bytes(q.encode(ledger))
        self.assertIn(h, q.validate(self.out)[self.r]["prior"])
        ref = resolve(self.out, self.r, code, h)
        self.assertEqual(ref["plate"], self.m["plates"][0])
        self.assertNotIn("plate", resolve(self.out, self.r, code, "0" * 64))
        self.assertRaises(ValueError, resolve, self.out, list(self.maps)[1], code, h)
        (self.out / (h + ".json")).write_bytes(b"{}")
        self.assertRaises(ValueError, q.validate, self.out)

    def test_static_and_dynamic_share_a_reference(self):
        ledger = {}
        q.seed(self.out, ledger, self.rows)
        (self.out / "index.json").write_bytes(q.encode(ledger))
        matched = 0
        for r, state in ledger.items():
            if not state.get("digest"):
                continue
            for p in self.maps[r]["plates"]:
                ref = resolve(self.out, r, p["code"], state["location"])
                if ref.get("images"):
                    self.assertTrue(ref["caption"] and ref["authors"])
                    matched += 1
        self.assertGreater(matched, 0)

    def test_cap_zero_keeps_all_positions(self):
        ledger = {}
        q.seed(self.out, ledger, self.rows, 0)
        (self.out / "index.json").write_bytes(q.encode(ledger))
        self.assertEqual(len(q.validate(self.out)), len(self.maps))
        self.assertEqual(q.capacity(self.root)["static"], 0)
        with patch.object(q, "MAX_SITE", q.size(self.root)):
            self.assertEqual(q.capacity(self.root)["available"], 0)
            self.assertRaises(ValueError, q.update, self.root, 1)

    def test_retention_dry_run_only(self):
        ledger = {}
        q.seed(self.out, ledger, self.rows)
        (self.out / "index.json").write_bytes(q.encode(ledger))
        initial = q.size(self.out)
        with patch.object(q, "reports", return_value=self.rows):
            self.assertFalse(q.retention(self.root, "2026-02-01")["candidate_bytes"])
            old = q.retention(self.root, "2026-04-01")
            self.assertGreater(old["candidate_bytes"], 0)
            self.assertFalse(
                q.retention(self.root, "2026-04-01", self.maps.keys())[
                    "candidate_bytes"
                ]
            )
            h = old["candidate_hashes"][0]
            (self.root / "other.json").write_text(json.dumps([h]))
            self.assertNotIn(
                h, q.retention(self.root, "2026-04-01")["candidate_hashes"]
            )
        self.assertEqual(initial, q.size(self.out))

    def test_handoff_no_raw_material(self):
        for key in ("bytes", "images", "caption", "local_file"):
            m = deepcopy(self.m)
            m["plates"][0][key] = "not allowed"
            self.assertRaises(ValueError, validate_map, m, self.r)

    def test_no_automatic_retry_after_remote_stop(self):
        b = SimpleNamespace(
            stop_reason=None,
            exhausted=False,
            deadline=time.monotonic() + 60,
            stats=lambda: {},
        )

        def limited(*args):
            b.offline_until = int(time.time() + 7200)
            return None, "download", None

        with patch.object(q, "reports", return_value=self.rows), patch.object(
            q, "check_body", return_value=b"plain"
        ), patch.object(q, "acquire", side_effect=limited) as call:
            q.update(self.root, 10, install=False, batch=b)
            q.update(self.root, 10, install=False, batch=b)
            self.assertEqual(call.call_count, 1)

    def test_interrupted_worker_resumes_at_next_document(self):
        keys = list(q.schedule(self.rows, {}, date.today().isoformat(), 3))
        with patch.object(q, "reports", return_value=self.rows), patch.object(
            q, "check_body", return_value=b"plain"
        ), patch.object(
            q, "make", side_effect=lambda _, row, *a: self.maps[row["report"]]
        ), patch.object(
            q,
            "acquire",
            side_effect=[(b"x", None, None), KeyboardInterrupt(), (b"y", None, None)],
        ) as call:
            for k in self.rows:
                self.rows[k]["report"] = k
            self.assertRaises(KeyboardInterrupt, q.update, self.root, 2, install=False)
            self.assertEqual(set(q.validate(self.out)), {keys[0]})
            q.update(self.root, 1, install=False)
            self.assertEqual(set(q.validate(self.out)), set(keys[:2]))
            self.assertEqual(call.call_count, 3)

    def test_failed_upgrade_keeps_reference(self):
        ledger = {}
        q.store_location(self.out, ledger, self.m)
        (self.out / "index.json").write_bytes(q.encode(ledger))
        with patch.object(q, "reports", return_value=self.rows), patch.object(
            q, "check_body", return_value=b"plain"
        ), patch.object(q, "acquire", return_value=(b"x", None, None)), patch.object(
            q, "make", return_value=dict(self.m, pdf="0" * 64)
        ):
            stats = q.update(self.root, 1, only=self.r, install=False, upgrade=True)
            self.assertEqual(stats["failures"], 1)
            self.assertEqual(ledger, q.validate(self.out))
