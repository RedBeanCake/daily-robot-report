import base64
from dataclasses import replace
from datetime import date
import io
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit
from zipfile import ZipFile

import paper_signal_history as history
from paper_filter import load_candidates
from paper_signal_refresh import RefreshConfig, refresh, summary_markdown, task_order
from paper_signal_sources import alphaxiv, arxiv, github, huggingface, project_page, radar
from paper_signals import redact
from scripts.signals_refresh_inputs import extract_archive, unpack_artifact, restore_run
from test_paper_resource_discovery import WebConnection, WebReply, resolve
from test_paper_signals import P1, P2, P3, Reply, Transport, atom, paper, repo, rpc

PINNED = "2c54f2eb3c0c57fd8f0669fb5d8330e3a873e000"
AS_OF = date(2026, 12, 8)
ROOT = Path(__file__).resolve().parents[1]


def observations(paper_record, source):
    return paper_record["providers"][source]["last_known_value"]


def event_types(summary):
    return set(summary["events"])


class SimulatedSources:
    def __init__(self):
        self.now = "2026-12-10T12:00:00+00:00"
        self.arxiv_version = 1
        self.comments = {}
        self.hf_days = {}
        self.hf_fallback = {}
        self.hf_observed_times = []
        self.hot = []
        self.hot_status = None
        self.hot_partial = False
        self.curated = []
        self.picks = []
        self.picks_status = None
        self.repos = {}
        self.readmes = {}
        self.pages = {}
        self.web_calls = []
        self.transport = Transport(self.respond)

    def respond(self, _, url, kwargs):
        parts = urlsplit(url)
        host = parts.hostname
        if host == "export.arxiv.org":
            return Reply(atom([
                (pid if "v" in pid else f"{pid}v{self.arxiv_version}", self.comments.get(pid.split("v")[0]))
                for pid in kwargs["params"]["id_list"].split(",")
            ]))
        if host == "huggingface.co":
            if parts.path.endswith("/daily_papers"):
                params = kwargs["params"]
                result = self.hf_days.get((str(params["date"]), params["p"]), [])
                return result if isinstance(result, Reply) else Reply(result)
            payload = self.hf_fallback.get(parts.path.rsplit("/", 1)[-1])
            return Reply(payload) if payload else Reply(status=404)
        if host == "api.alphaxiv.org":
            request = kwargs["json"]
            method = request["method"]
            if method == "notifications/initialized":
                return Reply(b"", status=202)
            if method == "tools/call" and self.hot_status:
                return Reply(status=self.hot_status)
            values = {
                "initialize": {"protocolVersion": "2025-06-18", "capabilities": {}},
                "tools/list": {"tools": [{"name": "get_hot_feed"}]},
                "tools/call": {"structuredContent": {"items": [
                    item if isinstance(item, dict) else {"universal_paper_id": item} for item in self.hot
                ],
                                                     "partial": self.hot_partial}},
            }
            return rpc(request, values[method])
        if url == radar.CURATED:
            return Reply({"items": self.curated})
        if url == radar.PICKS:
            if self.picks_status:
                return Reply(status=self.picks_status)
            entries = "".join(f"<entry><id>{radar.BASE}e/arxiv-{pid}.html</id></entry>" for pid in self.picks)
            return Reply(f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'.encode())
        if host == "api.github.com":
            key = parts.path.removeprefix("/repos/")
            if key.endswith("/readme"):
                content = self.readmes.get(key.removesuffix("/readme"))
                if content:
                    return Reply({"encoding": "base64", "content": base64.b64encode(content.encode()).decode()})
                return Reply(status=404)
            value = self.repos.get(key)
            return Reply(value) if value else Reply(status=404)
        raise AssertionError(f"Unexpected mock request {url}")

    def page_client(self, budget):
        def web_reply(host, path):
            value = self.pages.get((host, path), b"<html/>")
            return value if isinstance(value, WebReply) else WebReply(value)

        return project_page.ProjectClient(budget, resolver=lambda *_a, **_kw: resolve(["93.184.216.34"]),
            connection_factory=lambda host, address, timeout: WebConnection(
                host, address, timeout, web_reply, self.web_calls,
            ))

    def calls(self, path):
        return sum(urlsplit(url).path == path for _, url, _ in self.transport.calls)

    def execute(self, archive, *, config=None, state=None, run_id="one", as_of=AS_OF):
        def hf_clock():
            return self.hf_observed_times.pop(0) if self.hf_observed_times else self.now

        with patch("paper_signal_sources.http_utils.time.sleep"), patch.multiple(
            alphaxiv, utc_now=lambda: self.now
        ), patch.multiple(arxiv, utc_now=lambda: self.now), patch.multiple(
            github, utc_now=lambda: self.now
        ), patch.multiple(huggingface, utc_now=hf_clock), patch.multiple(
            project_page, utc_now=lambda: self.now
        ), patch.multiple(radar, utc_now=lambda: self.now):
            return refresh(archive, as_of, config or RefreshConfig(hf_lookback_days=1), state=state, run_id=run_id,
                           archive_ref=PINNED, code_sha=PINNED, session_factory=lambda: self.transport,
                           alpha_key="mock-alpha", project_client_factory=self.page_client, clock=lambda: self.now)


class ArchiveAndHistoryTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.archive = self.root / "archives"
        self.archive.mkdir()

    def write_archive(self, day, *rows):
        content = {"announcement_date": day, "papers": [{**p, "announcement_date": day} for p in rows]}
        path = self.archive / f"{day}.json"
        path.write_text(json.dumps(content))
        return path

    def test_archives_deduplicate_versions_without_resetting_age(self):
        self.write_archive("2026-11-08", paper(version=1))
        self.write_archive("2026-11-09", paper(P2))
        self.write_archive("2026-12-07", paper(announcement_type="cross", version=2))
        self.write_archive("2026-12-08", paper(announcement_type="replace", version=4),
                           paper(P3, announcement_type="replace", version=3))
        rows, catalog, replacements, provenance = history.archive_window(self.archive, AS_OF, 30)
        self.assertEqual(list(rows), [P1, P2])
        self.assertEqual(catalog[P1]["first_eligible_date"], "2026-11-08")
        self.assertIsNone(catalog[P1]["first_eligible_date_lower_bound"])
        self.assertEqual((catalog[P1]["archive_version"], catalog[P1]["latest_archive_version"]), (2, 4))
        self.assertIn(P3, replacements)
        self.assertEqual(provenance["eligible_rows_before_dedup"], 2)
        state, report = SimulatedSources().execute(self.archive, config=RefreshConfig(providers=("github",)))
        self.assertEqual(report["archive"]["window_start"], "2026-11-09")
        self.assertEqual(list(state["papers"]), [P2])

    def test_expired_candidate_keeps_state_and_replacements_only_retain_known_papers(self):
        path = self.write_archive("2026-12-08", paper())
        raw = path.read_bytes()
        api = SimulatedSources()
        config = RefreshConfig(providers=("github",))
        first, _ = api.execute(self.archive, config=config)
        path.unlink()  # Simulate a subsequently incomplete archive input directory.
        self.write_archive("2027-01-07", paper(version=3, announcement_type="replace"),
                           paper(P2, announcement_type="replace"))
        second, report = api.execute(self.archive, config=config, state=first, run_id="two", as_of=date(2027, 1, 7))
        self.assertEqual(report["paper_scope"]["exited_active_window"], 1)
        self.assertFalse(second["papers"][P1]["active"])
        self.assertEqual(second["papers"][P1]["archive"]["latest_archive_version"], 3)
        self.assertEqual(first["runs"]["one"]["archive"]["files"][0]["sha256"], history.sha(raw))
        self.assertNotIn(P2, second["papers"])

    def test_partial_update_and_older_observations_preserve_last_values(self):
        slot = history.new_slot()
        history.observe(slot, "2026-12-10T10:00:00+00:00", {"stars": 5, "archived": False})
        history.observe(slot, "2026-12-11T10:00:00+00:00", {"stars": 8, "archived": None})
        history.attempt(slot, "2026-12-12T10:00:00+00:00", "timeout")
        history.observe(slot, "2026-12-10T11:00:00+00:00", {"stars": 1, "forks": 2})
        self.assertEqual(slot["last_known_value"], {"stars": 8, "archived": False, "forks": 2})
        self.assertEqual(slot["last_attempt_status"], "timeout")
        history.observe(slot, "2026-12-12T10:00:00+00:00", {"stars": 0})
        self.assertEqual(slot["last_known_value"]["stars"], 0)

    def test_same_day_latest_heat_and_non_exact_baseline_with_negative_delta(self):
        state = history.empty_state()
        for at, value in [("2026-12-01T06:00:00+00:00", 9), ("2026-12-02T06:00:00+00:00", 11),
                          ("2026-12-07T06:00:00+00:00", 99), ("2026-12-10T06:00:00+00:00", 7),
                          ("2026-12-10T07:00:00+00:00", 0), ("2026-12-10T06:30:00+00:00", 5)]:
            history.heat_sample(state, "github_stars", "github:1", at, value)
        samples = state["heat_history"]["github_stars"]["github:1"]
        delta = history.heat_delta(samples, history.utc_time("2026-12-18T06:00:00+00:00"), 7)
        self.assertEqual((delta["current_value"], delta["previous_value"], delta["delta"]), (0, 11, -11))
        self.assertEqual(delta["previous_observed_at"][:10], "2026-12-02")
        self.assertTrue(delta["stale"])
        self.assertIsNone(history.heat_delta({"2026-12-10": samples["2026-12-10"]},
                                           history.utc_time("2026-12-10T09:00:00+00:00"), 7)["delta"])
        history.prune_heat(state, date(2027, 1, 15), 45)
        self.assertNotIn("2026-12-01", state["heat_history"]["github_stars"]["github:1"])
        self.assertIn("2026-12-02", state["heat_history"]["github_stars"]["github:1"])

    def test_replay_same_run_is_a_no_op_and_bad_state_fails(self):
        path = self.write_archive("2026-12-08", paper(abstract="https://huggingface.co/lab/model"))
        original = path.read_bytes()
        api = SimulatedSources()
        state, report = api.execute(self.archive)
        restored, replay = api.execute(self.archive, state=state)
        self.assertEqual(restored, state)
        self.assertEqual((replay["status"], replay["cost"]["http_requests"]), ("already_applied", 0))
        self.assertEqual(path.read_bytes(), original)
        output = self.root / "state"
        history.save_output(output, state, report)
        self.assertEqual(history.load_state(output / "state.json"), json.loads(json.dumps(state)))
        with self.assertRaisesRegex(ValueError, "already exists"):
            history.save_output(output, state, report)
        broken = self.root / "broken.json"
        for content in ("{", '{"schema_version":"unknown"}', json.dumps({**state, "heat_history": {}})):
            broken.write_text(content)
            with self.assertRaisesRegex(ValueError, "Cannot restore"):
                history.load_state(broken)

    def test_artifact_restores_explicit_run_and_rejects_tampering(self):
        self.write_archive("2026-12-08", paper())
        api = SimulatedSources()
        state, report = api.execute(self.archive, run_id="42-2")
        output = self.root / "state"
        history.save_output(output, state, report)
        zipped = io.BytesIO()
        with ZipFile(zipped, "w") as archive:
            for path in output.iterdir():
                archive.write(path, path.name)
        with self.assertRaisesRegex(ValueError, "identity mismatch"):
            unpack_artifact(zipped, self.root / "incorrect", "42-1")

        repo_name = "RedBeanCake/daily-robot-report"
        repo_info = {"full_name": repo_name}
        run_info = {"id": 42, "path": ".github/workflows/signals-refresh-experiment.yml",
                    "event": "workflow_dispatch", "status": "completed", "run_attempt": 2,
                    "head_repository": repo_info, "repository": repo_info, "head_sha": PINNED}
        metadata = {"artifacts": [{"id": 97, "name": "paper-signals-state-42-2", "expired": False,
                                    "size_in_bytes": len(zipped.getvalue())}]}

        def download(args, *, check, stdout, stderr):
            self.assertTrue(check)
            self.assertEqual(args[-1], f"repos/{repo_name}/actions/artifacts/97/zip")
            stdout.write(zipped.getvalue())

        with patch("scripts.signals_refresh_inputs.github_json", side_effect=[run_info, metadata]), patch(
            "scripts.signals_refresh_inputs.subprocess.run", side_effect=download,
        ):
            state_path = restore_run(repo_name, "42", self.root / "restored")
        self.assertEqual(history.load_state(state_path)["last_run_id"], state["last_run_id"])

        with patch("scripts.signals_refresh_inputs.github_json", return_value={**run_info, "event": "push"}):
            with self.assertRaisesRegex(ValueError, "not a completed manual refresh"):
                restore_run(repo_name, "42", self.root / "untrusted")
        tampered = io.BytesIO()
        with ZipFile(tampered, "w") as archive:
            for path in output.iterdir():
                archive.writestr(path.name, b"damage" if path.name == "state.json" else path.read_bytes())
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            unpack_artifact(tampered, self.root / "untrusted", "42-2")

    def test_task_order_interleaves_fresh_with_oldest_due(self):
        jobs = {"recent": "2026-12-09", "oldest": "2026-12-03", "new1": None, "new2": None, "new3": None}
        self.assertEqual(task_order(jobs), ["new1", "oldest", "new2", "recent", "new3"])
        self.assertEqual(task_order(jobs, fresh_first=False)[:2], ["oldest", "new1"])

    def test_pinned_input_extraction_ignores_delivery_state_and_validates_ref(self):
        target = self.root / "pinned"
        extract_archive(PINNED, target)
        self.assertFalse((target / "delivery.json").exists())
        snapshot = target / "2026-12-08.json"
        self.assertEqual(len(load_candidates(snapshot)), 263)
        self.assertEqual(snapshot.read_bytes(),
                         subprocess.check_output(["git", "show", f"{PINNED}:data/arxiv/{snapshot.name}"]))
        with self.assertRaisesRegex(ValueError, "full commit SHA"):
            extract_archive("--not-a-commit", self.root / "invalid")

    def test_credentials_in_values_and_dynamic_keys_are_redacted_without_changing_event_names(self):
        secret = "mock-alpha"
        token = "hf_" + "ABC1" * 8
        data = {f"https://example.com/{secret}": token, "hf_upvotes_changed": "hf_paper_discovered"}
        cleaned = redact(data, (secret,), keys=True)
        self.assertEqual(cleaned, {"https://example.com/[redacted]": "[redacted]",
                                   "hf_upvotes_changed": "hf_paper_discovered"})


class RefreshProviderTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.archive = self.root / "archives"
        self.archive.mkdir()
        self.api = SimulatedSources()

    def write(self, *rows):
        path = self.archive / "2026-12-08.json"
        path.write_text(json.dumps({"announcement_date": "2026-12-08", "papers": list(rows)}))
        return path

    def test_partial_hf_pages_and_absent_papers_do_not_clear_known_values(self):
        self.write(paper(), paper(P2))
        api = self.api
        api.hf_days = {("2026-12-10", 0): [{"id": P1, "upvotes": 8, "projectPage": "https://robot.example/page"}],
                       ("2026-12-09", 0): [{"id": P1, "upvotes": 4, "linkedModels": [{"id": "lab/v1"}]}]}
        config = RefreshConfig(providers=("huggingface",), hf_lookback_days=2)
        old, first = api.execute(self.archive, config=config)
        self.assertEqual(first["providers"]["huggingface"]["global_feed_requests"], 4)
        self.assertEqual(api.calls("/api/papers/" + P2), 1)
        self.assertEqual(old["heat_history"]["hf_upvotes"][P1]["2026-12-10"]["value"], 8)
        self.assertEqual(set(observations(old["papers"][P1], "huggingface")["daily_appearances"]),
                         {"2026-12-09", "2026-12-10"})

        api.now = "2026-12-11T12:00:00+00:00"
        api.hf_days = {("2026-12-11", 0): [{"id": P2, "upvotes": 0}],
                       ("2026-12-11", 1): [{"id": P2, "upvotes": 0}], ("2026-12-10", 0): []}
        new, second = api.execute(self.archive, config=config, state=old, run_id="two")
        self.assertEqual(new["papers"][P1]["providers"]["hf_daily"]["last_attempt_status"], "error")
        self.assertEqual(observations(new["papers"][P1], "hf_daily")["matched_in_window"], True)
        self.assertEqual(observations(new["papers"][P1], "huggingface")["upvotes"], 8)
        self.assertEqual(observations(new["papers"][P1], "huggingface")["model_urls"], ["https://huggingface.co/lab/v1"])
        self.assertEqual(set(new["heat_history"]["hf_upvotes"][P1]), {"2026-12-10"})
        self.assertEqual(new["heat_history"]["hf_upvotes"][P2]["2026-12-11"]["value"], 0)
        self.assertEqual(second["providers"]["huggingface"]["status"], "partial")
        self.assertEqual(api.calls("/api/papers/" + P2), 1)

    def test_hf_latest_collection_time_wins_across_daily_dates_and_partial_pages(self):
        self.write(paper(), paper(P2))
        api = self.api
        config = RefreshConfig(providers=("huggingface",), hf_lookback_days=3, hf_paper_limit=0)
        api.hf_days = {("2026-12-10", 0): [{"id": P1, "upvotes": 8}, {"id": P2, "upvotes": 5}]}
        first, _ = api.execute(self.archive, config=config)
        api.now = "2026-12-11T13:00:00+00:00"
        api.hf_days = {
            ("2026-12-11", 0): [{"id": P1, "upvotes": 12}],
            ("2026-12-10", 0): [{"id": P1, "upvotes": 0}], ("2026-12-10", 1): Reply(status=503),
            ("2026-12-09", 0): [{"id": P1, "upvotes": 15}],
        }
        api.hf_observed_times = ["2026-12-11T10:00:00+00:00", "2026-12-11T13:00:00+01:00",
                                 "2026-12-11T11:00:00+00:00"]
        state, report = api.execute(self.archive, config=config, state=first, run_id="two")
        self.assertEqual(report["providers"]["huggingface"]["status"], "partial")
        self.assertEqual(observations(state["papers"][P1], "huggingface")["upvotes"], 0)
        self.assertEqual(set(observations(state["papers"][P1], "huggingface")["daily_appearances"]),
                         {"2026-12-09", "2026-12-10", "2026-12-11"})
        sample = state["heat_history"]["hf_upvotes"][P1]["2026-12-11"]
        self.assertEqual(sample, {"observed_at": "2026-12-11T12:00:00.000000+00:00", "value": 0})
        self.assertEqual(set(state["heat_history"]["hf_upvotes"][P2]), {"2026-12-10"})
        changes = [e for e in state["events"] if e["run_id"] == "two" and e["event_type"] == "hf_upvotes_changed"]
        self.assertEqual([(e["previous"], e["current"]) for e in changes], [(8, 0)])

    def test_hf_paper_info_and_daily_are_merged_before_emitting_changes(self):
        self.write(paper())
        api = self.api
        config = RefreshConfig(providers=("huggingface",), hf_lookback_days=1)
        api.hf_days[("2026-12-10", 0)] = [{"id": P1, "upvotes": 8}]
        first, _ = api.execute(self.archive, config=config)
        api.now = "2026-12-11T13:00:00+00:00"
        api.hf_days[("2026-12-11", 0)] = [{"id": P1, "upvotes": 11, "projectPage": "https://robot.example/code"}]
        # PaperInfo is merged last but was collected earlier than the Daily observation.
        api.hf_fallback[P1] = {"id": P1, "upvotes": 5}
        api.hf_observed_times = ["2026-12-11T12:00:00+00:00", "2026-12-11T11:00:00+00:00"]
        state, report = api.execute(self.archive, config=config, state=first, run_id="two")
        self.assertEqual(report["task_counts"]["hf_paper_info"]["queried"], 1)
        self.assertEqual(observations(state["papers"][P1], "huggingface")["upvotes"], 11)
        changes = [e for e in state["events"] if e["run_id"] == "two" and e["event_type"] == "hf_upvotes_changed"]
        self.assertEqual([(e["previous"], e["current"]) for e in changes], [(8, 11)])
        # A later PaperInfo value equal to the previous round's value produces no transient change.
        api.hf_fallback[P1]["upvotes"] = 8
        api.hf_observed_times = ["2026-12-11T11:00:00+00:00", "2026-12-11T12:00:00+00:00"]
        state, report = api.execute(self.archive, config=config, state=first, run_id="later-info")
        self.assertEqual(state["heat_history"]["hf_upvotes"][P1]["2026-12-11"]["value"], 8)
        self.assertNotIn("hf_upvotes_changed", event_types(report))

    def test_mixed_201_entry_hot_feed_preserves_unfiltered_positions_and_blocks_exits(self):
        self.write(paper(), paper(P2))
        api = self.api
        config = RefreshConfig(providers=("alphaxiv",))
        unknown = ["nonstandard-2612.10002", "preview:robot-science", "doi:10.1234/123", "unlinked/preprint"]
        valid = [f"2612.{number}" for number in range(20000, 20195)]
        api.hot = [unknown[0], P1, P2, *unknown[1:], *valid]
        first, report = api.execute(self.archive, config=config)
        details = report["providers"]["alphaxiv"]["details"]
        self.assertEqual((details["actual_returned_count"], details["verified_arxiv_ids"],
                          details["unresolved_identity_count"]), (201, 197, 4))
        self.assertTrue(details["feed_complete"])
        self.assertFalse(details["identity_complete"])
        self.assertEqual(first["heat_history"]["alphaxiv_rank"][P1]["2026-12-10"]["value"], 2)

        api.now = "2026-12-11T12:00:00+00:00"
        api.hot = [*unknown, "bad-5", "bad-6", "bad-7", P1, *valid[:193]]
        second, report = api.execute(self.archive, config=config, state=first, run_id="two")
        details = report["providers"]["alphaxiv"]["details"]
        self.assertEqual((details["actual_returned_count"], details["verified_arxiv_ids"],
                          details["unresolved_identity_count"]), (201, 194, 7))
        self.assertEqual(second["heat_history"]["alphaxiv_rank"][P1]["2026-12-11"]["value"], 8)
        self.assertTrue(observations(second["papers"][P2], "alphaxiv")["in_hot_feed"])
        self.assertEqual(second["papers"][P2]["providers"]["alphaxiv"]["last_attempt_status"], "incomplete_feed")
        self.assertNotIn("alphaxiv_hot_exited", event_types(report))
        self.assertIn("alphaxiv_rank_changed", event_types(report))

    def test_partial_hot_feed_saves_observed_position_without_rank_change_event(self):
        self.write(paper(), paper(P2))
        api = self.api
        config = RefreshConfig(providers=("alphaxiv",))
        api.hot = [P1, P2]
        first, _ = api.execute(self.archive, config=config)
        api.now = "2026-12-11T12:00:00+00:00"
        api.hot = ["2612.99999", P1]
        api.hot_partial = True
        second, report = api.execute(self.archive, config=config, state=first, run_id="two")
        sample = second["heat_history"]["alphaxiv_rank"][P1]["2026-12-11"]
        self.assertEqual(sample["value"], 2)
        self.assertTrue(sample["position_valid"])
        self.assertFalse(sample["rank_comparable"])
        self.assertFalse(sample["feed_complete"])
        self.assertNotIn("alphaxiv_rank_changed", event_types(report))
        self.assertNotIn("alphaxiv_hot_exited", event_types(report))
        api.now = "2026-12-12T12:00:00+00:00"
        api.hot = [P1, P2]
        api.hot_partial = False
        _, report = api.execute(self.archive, config=config, state=second, run_id="three")
        self.assertNotIn("alphaxiv_rank_changed", event_types(report))

    def test_hot_feed_complete_exit_and_reentry_and_radar_retains_original_picks(self):
        self.write(paper(), paper(P2))
        config = RefreshConfig(providers=("alphaxiv", "radar"))
        api = self.api
        api.hot, api.picks = [P1], [P1]
        api.curated = [{"arxiv": P1, "rating": 4}]
        old, report = api.execute(self.archive, config=config)
        self.assertTrue({"alphaxiv_hot_entered", "radar_picks_entered", "radar_curated_added"} <= event_types(report))
        self.assertTrue(next(e for e in old["events"] if e["event_type"] == "alphaxiv_hot_entered")["initial_observation"])
        api.now = "2026-12-11T12:00:00+00:00"
        api.hot, api.picks, api.curated = [P2], [], []
        new, report = api.execute(self.archive, config=config, state=old, run_id="two")
        self.assertFalse(observations(new["papers"][P1], "alphaxiv")["in_hot_feed"])
        self.assertIsNone(observations(new["papers"][P1], "alphaxiv")["current_rank"])
        self.assertEqual(observations(new["papers"][P1], "alphaxiv")["last_valid_rank"], 1)
        self.assertTrue(observations(new["papers"][P1], "radar")["ever_observed_in_picks"])
        self.assertFalse(observations(new["papers"][P1], "radar")["in_recent_picks"])
        self.assertEqual(observations(new["papers"][P1], "radar")["rating"], 4)
        self.assertTrue({"alphaxiv_hot_entered", "alphaxiv_hot_exited"} <= event_types(report))
        self.assertEqual(set(new["heat_history"]["alphaxiv_rank"][P1]), {"2026-12-10"})
        api.now = "2026-12-12T12:00:00+00:00"
        api.hot = ["2612.99999", P1]
        new, report = api.execute(self.archive, config=config, state=new, run_id="three")
        self.assertEqual(observations(new["papers"][P1], "alphaxiv")["previous_valid_rank"], 1)
        self.assertIn("alphaxiv_rank_changed", event_types(report))
        self.assertNotIn("2612.99999", new["papers"])

    def test_hot_feed_failure_partial_response_and_radar_failure_do_not_imply_exit(self):
        self.write(paper())
        api = self.api
        config = RefreshConfig(providers=("alphaxiv", "radar"))
        api.hot, api.picks = [P1], [P1]
        first, _ = api.execute(self.archive, config=config)
        api.now = "2026-12-11T12:00:00+00:00"
        api.hot, api.hot_status, api.picks_status = [], 503, 503
        second, report = api.execute(self.archive, config=config, state=first, run_id="two")
        self.assertTrue(observations(second["papers"][P1], "alphaxiv")["in_hot_feed"])
        self.assertTrue(observations(second["papers"][P1], "radar")["in_recent_picks"])
        self.assertNotIn("alphaxiv_hot_exited", event_types(report))
        api.now = "2026-12-12T12:00:00+00:00"
        api.hot_status = None
        api.hot_partial = True
        third, report = api.execute(self.archive, config=config, state=second, run_id="three")
        self.assertTrue(observations(third["papers"][P1], "alphaxiv")["in_hot_feed"])
        self.assertEqual(report["providers"]["alphaxiv"]["status"], "partial")
        self.assertNotIn("alphaxiv_hot_exited", event_types(report))

    def test_shared_repository_rename_one_lookup_and_readme_only_when_due(self):
        self.write(paper(abstract="Code: https://github.com/org/old"),
                   paper(P2, abstract="Code: https://github.com/org/old/tree/main"))
        config = RefreshConfig(providers=("github",))
        api = self.api
        api.repos["org/old"] = repo("org/old", 9, pushed_at="2026-12-09")
        api.readmes["org/old"] = f"Official implementation for https://arxiv.org/abs/{P1}"
        first, report = api.execute(self.archive, config=config)
        self.assertEqual((report["resources"]["metadata_refreshes"], report["resources"]["readme_checks"]), (1, 1))
        self.assertEqual(first["papers"][P1]["associations"]["github:314"]["association_status"], "verified")
        self.assertEqual(first["papers"][P2]["associations"]["github:314"]["association_status"], "unverified")
        api.now = "2026-12-11T12:00:00+00:00"
        api.repos["org/old"] = repo("org/new", 0, pushed_at="2026-12-09")
        second, report = api.execute(self.archive, config=config, run_id="two", state=first)
        self.assertEqual(report["resources"]["readme_checks"], 0)
        self.assertEqual(second["repository_aliases"], {"org/old": "github:314", "org/new": "github:314"})
        self.assertEqual(second["repositories"]["github:314"]["key"], "org/new")
        self.assertEqual(second["heat_history"]["github_stars"]["github:314"]["2026-12-11"]["value"], 0)
        self.assertIn("github_stars_changed", event_types(report))
        api.now = "2026-12-12T12:00:00+00:00"
        third, report = api.execute(self.archive, config=config, run_id="three", state=second)
        self.assertIn("github_repository_inaccessible", event_types(report))
        self.assertEqual(third["repositories"]["github:314"]["metadata"]["last_known_value"]["stars"], 0)
        self.assertNotIn("2026-12-12", third["heat_history"]["github_stars"]["github:314"])
        api.now = "2026-12-13T12:00:00+00:00"
        _, not_due = api.execute(self.archive, config=config, run_id="four", state=third)
        self.assertEqual(not_due["resources"]["metadata_refreshes"], 0)
        api.now = "2026-12-19T12:00:00+00:00"
        api.repos["org/new"] = repo("org/new", 12, pushed_at="2026-12-18")
        api.readmes["org/new"] = f"Unofficial implementation for https://arxiv.org/abs/{P1}"
        last, report = api.execute(self.archive, config=config, run_id="five", state=third)
        self.assertTrue({"github_repository_accessible", "github_stars_changed", "github_association_changed"} <= event_types(report))
        self.assertEqual(last["papers"][P1]["associations"]["github:314"]["official_identity"], "third_party_claimed")
        self.assertEqual(last["repositories"]["github:314"]["stars_change"]["delta"], 12)

    def test_project_pages_recheck_after_seven_days_and_share_new_repo_lookup(self):
        self.write(paper(abstract="Project page: https://robot.example/page/"),
                   paper(P2, abstract="Project page: https://robot.example/page"))
        config = RefreshConfig(providers=("project_page", "github"))
        api = self.api
        first, report = api.execute(self.archive, config=config)
        self.assertEqual(report["resources"]["project_page_first_checks"], 1)
        api.now = "2026-12-16T12:00:00+00:00"
        new, refresh_report = api.execute(self.archive, config=config, state=first, run_id="early")
        self.assertEqual(refresh_report["task_counts"]["project_page"]["not_due"], 1)
        self.assertEqual(len(api.web_calls), 1)
        api.now = "2026-12-17T12:00:00+00:00"
        api.pages[("robot.example", "/page/")] = (
            f'<meta name="citation_arxiv_id" content="{P1}"><a href="https://github.com/org/code">Code</a>'
            '<a href="https://huggingface.co/datasets/lab/new">Dataset</a>'
        ).encode()
        api.pages[("robot.example", "/page")] = api.pages[("robot.example", "/page/")]
        api.repos["org/code"] = repo("org/code", 1)
        api.readmes["org/code"] = f"Implementation for https://arxiv.org/abs/{P1}"
        last, report = api.execute(self.archive, config=config, state=new, run_id="due")
        self.assertEqual(report["resources"]["project_page_rechecks"], 1)
        self.assertEqual(api.calls("/repos/org/code"), 1)
        self.assertIn("dataset_discovered", report["events"])
        self.assertEqual(last["papers"][P1]["associations"]["github:314"]["association_status"], "verified")
        self.assertEqual(last["papers"][P2]["associations"]["github:314"]["association_evidence_level"], "conflicting")

    def test_verified_association_retains_prior_evidence_until_bounded_readme_revalidation(self):
        self.write(paper(abstract="Code: https://github.com/org/code"),
                   paper(P2, abstract="Code: https://github.com/org/code"))
        api = self.api
        config = RefreshConfig(providers=("huggingface", "project_page", "github"), hf_lookback_days=1)
        api.repos["org/code"] = repo("org/code", 9)
        api.readmes["org/code"] = (f"Official implementation for https://arxiv.org/abs/{P1}\n\n"
                                   f"# Second\nImplementation for https://arxiv.org/abs/{P2}")
        initial, _ = api.execute(self.archive, config=config)
        original = initial["papers"][P1]["associations"]["github:314"]
        self.assertEqual(original["association_status"], "verified")
        self.assertEqual(initial["papers"][P2]["associations"]["github:314"]["association_status"], "verified")
        # Simulate restoring an association written before reviewed evidence keys were stored.
        original.pop("evaluated_evidence_keys")
        api.now = "2026-12-11T12:00:00+00:00"
        api.hf_days[("2026-12-11", 0)] = [{"id": P1, "projectPage": "https://robot.example/conflict"}]
        api.pages[("robot.example", "/conflict")] = (
            f'<meta name="citation_arxiv_id" content="{P3}"><a href="https://github.com/org/code">Code</a>'
        ).encode()
        early, report = api.execute(self.archive, config=config, state=initial, run_id="early")
        waiting = early["papers"][P1]["associations"]["github:314"]
        self.assertEqual(waiting["association_status"], "pending_revalidation")
        self.assertEqual((waiting["role"], waiting["association_evidence_level"]), ("paper_related", "conflicting"))
        self.assertEqual(waiting["revalidation_reason"], "not_due")
        self.assertEqual(waiting["last_valid_association"]["evidence"], original["evidence"])
        self.assertEqual(waiting["pending_evidence"][0]["paper_match"], "conflicting_arxiv_id")
        self.assertEqual(early["papers"][P2]["associations"]["github:314"]["association_status"], "verified")
        self.assertEqual(report["resources"]["associations_pending_revalidation"], 1)
        self.assertEqual(api.calls("/repos/org/code/readme"), 1)

        api.now = "2026-12-17T12:00:00+00:00"
        blocked, report = api.execute(self.archive, config=replace(config, github_readme_limit=0),
                                      state=early, run_id="limited")
        waiting = blocked["papers"][P1]["associations"]["github:314"]
        self.assertEqual(waiting["revalidation_reason"], "budget_exhausted")
        self.assertEqual(waiting["last_valid_association"]["association_status"], "verified")
        self.assertEqual(report["task_counts"]["github_readme"]["budget_skipped"], 1)
        self.assertEqual(api.calls("/repos/org/code/readme"), 1)

        api.now = "2026-12-18T12:00:00+00:00"
        resolved, report = api.execute(self.archive, config=config, state=blocked, run_id="resolved")
        association = resolved["papers"][P1]["associations"]["github:314"]
        self.assertEqual((association["association_status"], association["association_evidence_level"]),
                         ("unverified", "conflicting"))
        self.assertEqual(report["resources"]["associations_pending_revalidation"], 0)
        self.assertEqual(api.calls("/repos/org/code/readme"), 2)
        self.assertEqual(resolved["repositories"]["github:314"]["metadata"]["last_known_value"]["stars"], 9)

    def test_new_dependency_description_and_third_party_sources_mark_pending(self):
        self.write(paper(abstract="Code: https://github.com/org/code"))
        api = self.api
        config = RefreshConfig(providers=("huggingface", "project_page", "github"), hf_lookback_days=1)
        api.repos["org/code"] = repo("org/code", 9)
        api.readmes["org/code"] = f"Official implementation for https://arxiv.org/abs/{P1}"
        initial, _ = api.execute(self.archive, config=config)
        api.now = "2026-12-11T12:00:00+00:00"
        api.repos["org/code"]["description"] = "Upstream dependency only"
        api.hf_days[("2026-12-11", 0)] = [{"id": P1, "projectPage": "https://robot.example/repro"}]
        api.pages[("robot.example", "/repro")] = b'<a href="https://github.com/org/code">Third-party implementation</a>'
        waiting, _ = api.execute(self.archive, config=config, state=initial, run_id="early")
        association = waiting["papers"][P1]["associations"]["github:314"]
        self.assertEqual(association["association_status"], "pending_revalidation")
        self.assertEqual({row["link_role_hint"] for row in association["pending_evidence"]},
                         {"dependency", "third_party"})
        self.assertEqual(api.calls("/repos/org/code/readme"), 1)

    def test_arxiv_refresh_uses_latest_version_and_keeps_original_input_hash(self):
        archive = self.write(paper())
        api = self.api
        config = RefreshConfig(providers=("arxiv", "github"))
        first, report = api.execute(self.archive, config=config)
        self.assertEqual(api.transport.calls[0][2]["params"]["id_list"], P1 + "v1")
        api.now = "2026-12-17T12:00:00+00:00"
        api.arxiv_version = 3
        api.comments[P1] = "Accepted at ICRA 2027. Code: https://github.com/org/code"
        api.repos["org/code"] = repo("org/code", 9)
        second, new_report = api.execute(self.archive, config=config, state=first, run_id="two")
        self.assertEqual(api.transport.calls[1][2]["params"]["id_list"], P1)
        self.assertEqual(observations(second["papers"][P1], "arxiv")["observed_version"], 3)
        self.assertEqual(second["papers"][P1]["archive"]["archive_version"], 1)
        self.assertIn("venue_claim_discovered", new_report["events"])
        self.assertIn("arxiv_version_changed", new_report["events"])
        self.assertEqual(api.calls("/repos/org/code"), 1)
        self.assertEqual(new_report["inputs"], report["inputs"])
        self.assertEqual(history.sha(archive.read_bytes()), report["archive"]["files"][0]["sha256"])

    def test_undated_archived_comment_does_not_forge_recent_success(self):
        self.write(paper(comment="Code: https://github.com/org/archived"))
        api = self.api
        config = RefreshConfig(providers=("arxiv",))
        first, _ = api.execute(self.archive, config=config)
        slot = first["papers"][P1]["providers"]["arxiv"]
        self.assertIsNone(slot["last_successful_observation_at"])
        self.assertEqual(api.transport.calls, [])
        self.assertEqual(first["papers"][P1]["resource_links"][0]["normalized_url"], "https://github.com/org/archived")
        api.now = "2026-12-17T12:00:00+00:00"
        api.arxiv_version = 2
        second, _ = api.execute(self.archive, config=config, state=first, run_id="two")
        self.assertEqual(api.transport.calls[0][2]["params"]["id_list"], P1)
        self.assertEqual(observations(second["papers"][P1], "arxiv")["observed_version"], 2)

    def test_bounded_requests_leave_pending_without_losing_observations(self):
        self.write(paper(abstract="Code: https://github.com/org/code"),
                   paper(P2, abstract="Code: https://github.com/org/other"))
        api = self.api
        api.repos["org/code"] = repo("org/code", 6)
        cfg = RefreshConfig(providers=("alphaxiv", "github"), max_requests=5)
        state, report = api.execute(self.archive, config=cfg)
        self.assertEqual(report["providers"]["alphaxiv"]["global_feed_requests"], 4)
        self.assertEqual(report["cost"]["http_requests"], 5)
        self.assertEqual(report["cost"]["budget_exhausted"], "requests")
        self.assertGreater(report["cost"]["pending_tasks"], 0)
        self.assertEqual(state["heat_history"]["github_stars"]["github:314"]["2026-12-10"]["value"], 6)
        self.assertIsNone(state["repositories"]["alias:org/other"]["metadata"]["last_attempt_at"])

    def test_second_round_on_pinned_263_archive(self):
        raw = subprocess.check_output(["git", "show", f"{PINNED}:data/arxiv/2026-12-08.json"], cwd=ROOT)
        archive = self.archive / "2026-12-08.json"
        archive.write_bytes(raw)
        expected = load_candidates(archive)
        ids = [p["id"] for p in expected]
        first_id, second_id, third_id = ids[:3]
        api = self.api
        api.now = "2026-12-10T12:00:00+00:00"
        api.comments = {
            first_id: "Project page: https://robot.example/main. Code: https://github.com/refresh/shared",
            second_id: "Code: https://github.com/refresh/shared. Also code: https://github.com/refresh/future",
            third_id: "Project page: https://robot.example/future",
        }
        api.pages[("robot.example", "/main")] = (
            f'<meta name="citation_arxiv_id" content="{first_id}"><a href="https://github.com/refresh/shared">Code</a>'
        ).encode()
        api.hot = ["nonstandard-entry-1", first_id, third_id]
        api.hf_days[("2026-12-10", 0)] = [{"paper": {"id": first_id, "upvotes": 8}},
                                          {"paper": {"id": third_id, "upvotes": 3}}]
        api.repos["refresh/shared"] = {**repo("refresh/shared", 9), "id": 1}
        api.readmes["refresh/shared"] = f"Implementation for https://arxiv.org/abs/{first_id}"
        original, first = api.execute(self.archive, config=RefreshConfig(), run_id="mock-1")
        first_output = self.root / "first"
        history.save_output(first_output, original, first)
        state = history.load_state(first_output / "state.json")
        self.assertEqual(len(first["inputs"]), 263)
        self.assertEqual(first["inputs"], [
            {"id": p["id"], "title_sha256": history.sha(p["title"].encode()),
             "abstract_sha256": history.sha(p["abstract"].encode())} for p in expected
        ])
        self.assertEqual(first["heat"]["stars"]["insufficient_history"], 1)
        self.assertNotIn("github_stars_changed", first["events"])
        self.assertEqual(original["repositories"]["alias:refresh/future"]["metadata"]["last_known_value"]["status"], "inaccessible")

        api.now = "2026-12-18T12:00:00+00:00"
        api.hot = ["nonstandard-entry-2", second_id, first_id]
        api.picks_status = 503
        api.hf_days[("2026-12-18", 0)] = [{"paper": {"id": first_id, "upvotes": 14}}]
        api.hf_days[("2026-12-10", 0)] = Reply(status=503)
        api.repos["refresh/shared"] = {**repo("refresh/shared", 17), "id": 1}
        api.repos["refresh/future"] = {**repo("refresh/future", 4), "id": 2}
        api.readmes["refresh/future"] = f"Implementation for https://arxiv.org/abs/{second_id}"
        api.pages[("robot.example", "/future")] = b'<a href="https://huggingface.co/datasets/refresh/new">Dataset</a>'
        final, second = api.execute(self.archive, config=RefreshConfig(), state=state, run_id="mock-2")
        history.save_output(self.root / "second", final, second)
        self.assertEqual(archive.read_bytes(), raw)
        self.assertEqual(first["inputs"], second["inputs"])
        self.assertEqual(final["repositories"]["github:1"]["stars_change"]["delta"], 8)
        self.assertEqual(final["papers"][first_id]["upvotes_change"]["delta"], 6)
        self.assertEqual(final["repositories"]["github:1"]["stars_change"]["span_days"], 8)
        self.assertEqual(second["providers"]["radar"]["status"], "partial")
        self.assertEqual(second["providers"]["huggingface"]["status"], "partial")
        self.assertEqual(set(final["heat_history"]["hf_upvotes"][third_id]), {"2026-12-10"})
        self.assertEqual(final["heat_history"]["alphaxiv_rank"][first_id]["2026-12-10"]["value"], 2)
        self.assertEqual(final["heat_history"]["alphaxiv_rank"][first_id]["2026-12-18"]["value"], 3)
        self.assertTrue(observations(final["papers"][third_id], "alphaxiv")["in_hot_feed"])
        self.assertNotIn("alphaxiv_hot_exited", event_types(second))
        self.assertEqual(api.calls("/repos/refresh/shared"), 2)
        self.assertEqual(api.calls("/repos/refresh/shared/readme"), 1)
        self.assertEqual(sum(call[4] == "/main" for call in api.web_calls), 1)
        self.assertGreater(second["task_counts"]["project_page"]["not_due"], 0)
        self.assertTrue({"alphaxiv_hot_entered", "github_repository_accessible", "dataset_discovered"}
                        <= event_types(second))
        self.assertIn("Heat", summary_markdown(second))
        self.assertIn("hf_paper_discovered", first["events"])
        self.assertIn("hf_upvotes_changed", second["events"])
        for report in (first, second):
            print(f"PINNED MOCK {report['run_id']} " + json.dumps({key: report[key] for key in (
                "paper_scope", "resources", "heat", "events", "cost"
            )}, sort_keys=True))
