import json, time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from scripts import plate_queue as q


class Recovery(TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.folder = self.root / "illustrations"
        self.folder.mkdir()
        (self.folder / "index.json").write_text("{}")
        self.maps = json.loads(Path("preview/locations.json").read_bytes())
        self.key = next(iter(self.maps))
        self.rows = {
            r: dict(
                report=r,
                id=r.split("v")[0],
                version=int(r.split("-")[0].split("v")[1]),
                day="2026-01-10",
                date="2026-01-10",
                title="demo",
            )
            for r in self.maps
        }
        p = self.root / "data/arxiv"
        p.mkdir(parents=True)
        (p / "2026-01-10.json").write_bytes(
            q.encode(
                dict(papers=[dict(x, abstract="demo") for x in self.rows.values()])
            )
        )
        self.body, self.meta = q.cache_paths(self.root, self.key.split("-")[0], "pdf")
        self.body.write_bytes(b"bad")
        for mock in (
            patch.object(q, "reports", return_value=self.rows),
            patch.object(q, "check_body", return_value=b"ok"),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def runjob(self, **kw):
        b = SimpleNamespace(
            stop_reason=None,
            exhausted=False,
            deadline=time.monotonic() + 60,
            stats=lambda: {},
        )
        return q.update(self.root, 57, install=False, batch=b, cache=self.root, **kw)

    def test_zero(self):
        with patch.object(
            q, "use_private_cache", return_value=dict(status="download")
        ) as call:
            self.runjob(network_limit=0)
            self.assertEqual(call.call_count, 0)

    def test_57(self):
        with patch.object(
            q, "use_private_cache", return_value=dict(status="download")
        ) as call:
            result = self.runjob(network_limit=56)
            self.assertEqual(call.call_count, 56)
            self.assertEqual(result["cached"], 0)
            self.assertEqual(result["network"], 56)

    def test_upgrade(self):
        q.store_location(self.folder, ledger := {}, self.maps[self.key])
        (self.folder / "index.json").write_bytes(q.encode(ledger))
        with patch.object(
            q,
            "use_private_cache",
            return_value=dict(status="rate_limited", retry_after_seconds=7200),
        ) as call:
            for i in range(2):
                self.runjob(only=self.key, upgrade=True)
            self.assertEqual(call.call_count, 1)
            self.assertEqual(
                q.validate(self.folder)[self.key]["location"],
                ledger[self.key]["location"],
            )
            with patch.object(time, "time", return_value=time.time() + 7300):
                self.runjob(only=self.key, upgrade=True)
            self.assertEqual(call.call_count, 2)

    def test_interrupt(self):
        with patch.object(
            q, "use_private_cache", return_value=dict(status="download")
        ), patch.object(q, "acquire", return_value=(b"x", None, None)), patch.object(
            q, "make", return_value=self.maps[self.key]
        ):
            original = q.store_location

            def stop(*args):
                original(*args)
                raise KeyboardInterrupt()

            with patch.object(q, "store_location", side_effect=stop):
                self.assertRaises(KeyboardInterrupt, self.runjob, only=self.key)
            self.runjob(only=self.key)
            self.assertIn(self.key, q.validate(self.folder))

    def test_checkpoint_boundaries(self):
        for stage in ["before_blob", "before_index", "after_index"]:
            with self.subTest(stage=stage):
                self.setUp()
                orig = q.atomic

                def interrupt(path, data):
                    if (
                        stage == "before_blob"
                        and path == q.journal(self.folder)
                        and data != b"[]"
                    ):
                        raise KeyboardInterrupt
                    commit = path.name == "index.json" and data != b"{}"
                    if commit and stage == "before_index":
                        raise KeyboardInterrupt
                    orig(path, data)
                    if commit and stage == "after_index":
                        raise KeyboardInterrupt

                with patch.object(
                    q, "acquire", return_value=(b"x", None, None)
                ), patch.object(q, "make", return_value=self.maps[self.key]):
                    with patch.object(q, "atomic", side_effect=interrupt):
                        self.assertRaises(KeyboardInterrupt, self.runjob, only=self.key)
                    self.assertEqual(
                        bool(json.loads((self.folder / "index.json").read_bytes())),
                        stage == "after_index",
                    )
                    self.runjob(only=self.key)
                    self.assertIn(self.key, q.validate(self.folder))

    def test_bad_handoff_and_tampering(self):
        d = self.root / "input"
        d.mkdir()
        (d / (self.key + ".json")).write_bytes(b"{")
        k = list(self.rows)[1]
        (d / (k + ".json")).write_bytes(q.encode(self.maps[k]))
        self.runjob(staged=d, network_limit=0)
        self.assertIn(k, q.validate(self.folder))
        (self.folder / "unknown").write_text("data")
        self.assertRaises(ValueError, self.runjob, network_limit=0)
        self.assertTrue((self.folder / "unknown").exists())

    def test_history_and_invalid_cache(self):
        for x in self.rows.values():
            x["day"] = "2025-01-01"
        self.rows[list(self.rows)[1]]["day"] = "2026-01-10"
        self.meta.write_bytes(b"{}")
        with patch.object(
            q, "use_private_cache", return_value=dict(status="download")
        ) as call:
            stats = self.runjob()
            self.assertEqual(stats["history_network"], 8)
            self.assertEqual(call.call_count, 9)

    def test_403_interrupted_then_fresh_batch(self):
        def stop(*args):
            args[3].offline_until = int(time.time() + 7200)
            raise KeyboardInterrupt

        with patch.object(q, "acquire", side_effect=stop) as call:
            self.assertRaises(KeyboardInterrupt, self.runjob, only=list(self.rows)[1])
            self.runjob(only=list(self.rows)[2])
            self.assertEqual(call.call_count, 1)
        with patch.object(q, "acquire", return_value=(b"x", None, None)), patch.object(
            q, "make", return_value=self.maps[self.key]
        ):
            self.assertEqual(self.runjob(only=self.key)["cached"], 1)

    def test_identity_and_checksum_before_hit(self):
        from paper_fulltext_fetch import DIAGNOSTICS_VERSION

        k = self.key.split("-")[0]
        digest = q.sha256(b"demo").hexdigest()
        row = dict(
            requested_id=k,
            document_kind="pdf",
            target_version=self.rows[self.key]["version"],
            final_url="https://arxiv.org/pdf/" + k,
            diagnostics_version=DIAGNOSTICS_VERSION,
            expected_title_sha256=digest,
            expected_abstract_sha256=digest,
            bytes=3,
            sha256=q.sha256(self.body.read_bytes()).hexdigest(),
            status="available",
            version_status="confirmed",
            accepted_for_analysis=True,
        )
        with patch.object(q, "use_private_cache") as net, patch.object(
            q, "make", return_value=self.maps[self.key]
        ):
            for key, value in [
                ("target_version", 999),
                ("returned_version", 999),
                ("expected_title_sha256", ""),
                ("expected_abstract_sha256", ""),
                ("sha256", ""),
                ("final_url", "https://arxiv.org/pdf/other"),
                ("accepted_for_analysis", False),
            ]:
                self.meta.write_bytes(q.encode(dict(row, **{key: value})))
                stats = self.runjob(only=self.key, network_limit=0)
                self.assertEqual(
                    (stats["cache_candidates"], stats["cached"], stats["network"]),
                    (1, 0, 0),
                )
            self.meta.write_bytes(q.encode(row))
            stats = self.runjob(only=self.key, network_limit=0)
            self.assertEqual(
                (stats["cached"], stats["documents"], stats["http_requests"]), (1, 1, 0)
            )
            net.assert_not_called()

    def test_http_cooldown_survives_clean_snapshot(self):
        for status, code in [
            ("rate_limited", 429),
            ("access_denied", 403),
            ("failed", 503),
        ]:
            with self.subTest(status=status):
                with patch.object(
                    q,
                    "use_private_cache",
                    return_value=dict(
                        status=status, http_status=code, retry_after_seconds=7200
                    ),
                ) as net:
                    with patch.object(
                        time,
                        "time",
                        return_value=100000 * {429: 1, 403: 2, 503: 3}[code],
                    ):
                        self.runjob(only=self.key, upgrade=True)
                        (self.root / ".arxiv-until").unlink()
                        self.runjob(only=list(self.rows)[1], upgrade=True)
                        self.assertEqual(net.call_count, 1)
