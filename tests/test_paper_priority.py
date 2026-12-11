from contextlib import redirect_stderr
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import paper_priority as priority
import paper_signal_history as history
from paper_filter_v3 import classify
from paper_signal_sources.resources import make_link

NOW = "2026-12-10T12:00:00+00:00"
START = "2026-12-10T10:00:00+00:00"
FRESH = "2026-12-10T10:30:00+00:00"
CARRIED = "2026-12-09T12:00:00+00:00"
STALE = "2026-12-08T11:59:59+00:00"
P1, P2, P3, P4, P5, P6 = ("2612.10001", "2612.10002", "2612.10003", "2612.10004", "2612.10005", "2612.10006")


def ids(output, queue):
    return [row["id"] for row in output[queue]]


def lookup(result, pid):
    return next(row for row in result["paper_priorities"] if row["id"] == pid)


def observed(values, at=FRESH, attempt_status="found"):
    slot = history.new_slot()
    history.observe(slot, at, values)
    history.attempt(slot, at, attempt_status)
    return slot


class PriorityTests(TestCase):
    def setUp(self):
        self.ratings = {"run_id": "screen-1", "prompt_version": priority.PROMPT_VERSION, "inputs": [], "papers": []}
        self.state = history.empty_state()
        self.summary = {
            "schema_version": history.SCHEMA, "run_id": "refresh-2", "started_at": START, "finished_at": NOW,
            "code_sha": "a" * 40, "archive_ref": "b" * 40, "previous_run_id": "refresh-1",
            "previous_state_source": None, "archive": {"as_of_date": "2026-12-08"}, "inputs": [],
        }
        self.state["last_run_id"] = "refresh-2"
        self.state["runs"]["refresh-2"] = self.summary
        self.state["runs"]["refresh-1"] = {**self.summary, "started_at": CARRIED}

    def paper(self, pid, r=4, t=1, *, hard=False, uncertain=False, state=True, screened=True):
        title = f"Fixture {pid}"
        hashes = {"title_sha256": history.sha(title.encode()), "abstract_sha256": history.sha(b"abstract")}
        if screened:
            category, decision = classify({"relevance": r, "inspiration": t, "excluded": hard, "uncertain": uncertain})
            self.ratings["inputs"].append({"id": pid, **hashes})
            self.ratings["papers"].append({
                "id": pid, "title": title, "relevance": r, "inspiration": t, "uncertain": uncertain,
                "category": category, "decision": decision, "recommended": category in {"A", "B"},
                "excluded": hard, "contribution": "original contribution",
                "exclude_reason": "原始硬排除理由" if hard else "", "status": "success",
            })
        if state:
            self.summary["inputs"].append({"id": pid, **hashes})
            self.state["papers"][pid] = {
                "archive": {"title": title, **hashes, "first_eligible_date": "2026-12-08",
                            "latest_eligible_date": "2026-12-08", "latest_announcement_date": "2026-12-08"},
                "active": True, "project_pages": {}, "resource_links": [], "associations": {}, "providers": {},
            }

    def hf(self, pid, value, at=FRESH):
        providers = self.state["papers"][pid]["providers"]
        providers["huggingface"] = observed({"upvotes": value}, at)

    def alpha(self, pid, rank, *, membership=True, comparable=True, at=FRESH):
        slot = observed({"current_rank": rank, "in_hot_feed": membership, "returned_count": 201,
                         "scope": [200, 30], "rank_scope": [200, 30], "last_rank_comparable": comparable,
                         "last_valid_rank": rank or 2}, at)
        slot["last_feed_coverage"] = {
            "observed_at": at, "requested_limit": 200, "feed_window_days": 30, "actual_returned_count": 201,
            "feed_complete": comparable, "position_valid": rank is not None, "rank_comparable": comparable,
            "identity_complete": False, "unresolved_identity_count": 7,
        }
        self.state["papers"][pid]["providers"]["alphaxiv"] = slot
        return slot

    def repository(self, pid, rid, stars, *, state_key=None, role="paper_implementation_candidate",
                   status="verified", stars_at=FRESH, access_at=FRESH, access="accessible"):
        state_key = state_key or f"github:{rid}"
        metadata = observed({"status": access}, access_at)
        history.observe(metadata, stars_at, {"stars": stars})
        self.state["repositories"][state_key] = {"key": "test/" + state_key.replace(":", "-"),
            "repository_id": rid, "metadata": metadata, "readme": history.new_slot()}
        self.state["papers"][pid]["associations"][state_key] = {"association_status": status, "role": role,
                                                               "evidence": [{"type": "fixture"}]}
        return state_key

    def rank(self, config=priority.RankingConfig()):
        return priority.prioritize(self.ratings, self.state, self.summary, NOW, config)

    def test_a_prefers_relevance_and_b_prefers_inspiration(self):
        self.paper(P1, 4, 5)
        self.paper(P2, 5, 1)
        self.paper(P3, 3, 4)
        self.paper(P4, 1, 5)
        self.hf(P1, 100)
        self.hf(P3, 100)
        result = self.rank()
        self.assertEqual(ids(result, "core_reading_queue"), [P2, P1])
        self.assertEqual(ids(result, "inspiration_queue"), [P4, P3])

    def test_attention_can_only_reorder_the_same_rt_group(self):
        self.paper(P1, 5, 5)
        self.paper(P2, 4, 1)
        self.paper(P3, 4, 1)
        self.hf(P3, 5)
        self.assertEqual(ids(self.rank(), "core_reading_queue"), [P1, P3, P2])

    def test_resource_level_breaks_ties_without_reclassifying(self):
        self.paper(P1)
        self.paper(P2)
        self.paper(P3, 2, 2)
        self.repository(P2, 25, 0)
        self.repository(P3, 42, 1000)
        result = self.rank()
        self.assertEqual(ids(result, "core_reading_queue"), [P2, P1])
        self.assertEqual(lookup(result, P2)["resource_level"], 1)
        self.assertEqual(lookup(result, P3)["screening"], self.ratings["papers"][2])
        self.assertEqual(ids(result, "supplementary_review_queue"), [P3])

    def test_positive_signals_take_maximum_without_adding(self):
        self.paper(P1)
        self.hf(P1, 1)
        self.alpha(P1, 99)
        self.repository(P1, 4, 2)
        result = lookup(self.rank(), P1)
        self.assertEqual(result["attention_level"], 1)
        self.assertEqual(set(result["trigger_signals"]), {"hf_upvotes", "alphaxiv_member", "github_stars"})

    def test_zero_stale_and_missing_remain_distinct(self):
        for pid in (P1, P2, P3, P4):
            self.paper(pid)
        self.hf(P1, 0)
        self.hf(P2, 500, STALE)
        self.state["papers"][P4]["providers"]["hf_paper_info"] = observed({"found": False}, attempt_status="not_found")
        result = self.rank()
        expected = [(P1, "observed", 0), (P2, "stale", 500), (P3, "unknown", None), (P4, "not_found", None)]
        for pid, validity, value in expected:
            row = lookup(result, pid)
            self.assertEqual((row["signals"]["hf_upvotes"]["validity"], row["signals"]["hf_upvotes"]["value"]),
                             (validity, value))
            self.assertEqual(row["attention_level"], 0)
        self.assertEqual(ids(result, "core_reading_queue"), [P1, P2, P3, P4])

    def test_carried_values_use_field_time_even_after_failed_attempts(self):
        self.paper(P1)
        self.paper(P2)
        self.hf(P1, 9, CARRIED)
        self.hf(P2, 9, STALE)
        for pid in (P1, P2):
            history.attempt(self.state["papers"][pid]["providers"]["huggingface"], NOW, "paper_info:error")
        result = self.rank()
        self.assertEqual(lookup(result, P1)["signals"]["hf_upvotes"]["validity"], "carried_forward")
        self.assertEqual(lookup(result, P1)["attention_level"], 2)
        self.assertEqual(lookup(result, P2)["attention_level"], 0)
        result = self.rank(priority.RankingConfig(freshness_hours=12))
        self.assertEqual(lookup(result, P1)["signals"]["hf_upvotes"]["validity"], "stale")

    def test_alphaxiv_positive_member_survives_partial_feed_without_promoting_old_rank(self):
        for pid in (P1, P2, P3, P4):
            self.paper(pid)
        self.alpha(P1, 35)
        self.alpha(P2, 1, comparable=False)
        self.alpha(P3, None, membership=False)
        slot = self.alpha(P4, 1, at=CARRIED)
        slot["last_feed_coverage"].update(observed_at=FRESH, position_valid=False)
        result = self.rank()
        self.assertEqual([lookup(result, pid)["attention_level"] for pid in (P1, P2, P3, P4)], [2, 1, 0, 1])
        self.assertEqual(lookup(result, P2)["signals"]["alphaxiv_rank"]["value"], 1)
        self.assertIsNone(lookup(result, P3)["signals"]["alphaxiv_rank"]["value"])
        self.assertFalse(lookup(result, P4)["signals"]["alphaxiv_rank"]["comparable"])

    def test_radar_historical_membership_and_rating_do_not_create_current_attention(self):
        self.paper(P1)
        self.paper(P2)
        providers = self.state["papers"][P1]["providers"]
        providers["radar"] = observed({"in_curated": False, "in_recent_picks": False, "rating": 8,
                                        "ever_observed_in_picks": True, "ever_observed_in_curated": True})
        self.state["papers"][P2]["providers"]["radar"] = observed({"in_curated": True, "rating": 1})
        result = self.rank()
        self.assertEqual([lookup(result, p)["attention_level"] for p in (P1, P2)], [0, 2])

    def test_high_star_dependency_pending_and_unavailable_repositories_do_not_contribute(self):
        self.paper(P1)
        for rid, role, association, access, access_at in (
            (1, "dependency", "verified", "accessible", FRESH),
            (2, "paper_implementation_candidate", "pending_revalidation", "accessible", FRESH),
            (3, "unknown", "unverified", "accessible", FRESH),
            (4, "paper_implementation_candidate", "verified", "inaccessible", FRESH),
            (5, "paper_implementation_candidate", "verified", "accessible", STALE),
        ):
            self.repository(P1, rid, 993, status=association, role=role, access=access, access_at=access_at)
        self.repository(P1, 6, 993, stars_at=STALE)
        result = lookup(self.rank(), P1)
        self.assertEqual((result["attention_level"], result["resource_level"]), (0, 0))
        self.assertEqual(len(result["repositories"]), 6)
        self.assertEqual(result["repositories"][-1]["exclusion_reasons"], ["stars_stale"])
        self.assertEqual(result["resources"]["pending_associations"], ["github:2"])
        self.assertEqual(result["resources"]["unavailable_repositories"], ["github:4"])

    def test_dedupe_stable_ids_and_choose_stars_and_growth_independently(self):
        self.paper(P1)
        self.repository(P1, 7, 70)
        self.repository(P1, 7, 88, state_key="alias:duplicate", stars_at=CARRIED)
        second = self.repository(P1, 8, 42)
        history.heat_sample(self.state, "github_stars", "github:7", "2026-12-02T10:00:00+00:00", 69)
        history.heat_sample(self.state, "github_stars", second, "2026-12-03T10:30:00+00:00", 2)
        result = lookup(self.rank(), P1)
        self.assertEqual(result["resources"]["verified_implementation_candidates"], ["github:7", "github:8"])
        self.assertEqual((result["signals"]["github_stars"]["value"], result["signals"]["github_stars"]["repository_id"]), (70, 7))
        growth = result["signals"]["github_stars_delta_7d"]
        self.assertEqual((growth["value"], growth["repository_id"], growth["span_days"]), (40, 8, 7.0))

    def test_first_or_short_history_never_counts_as_growth(self):
        self.paper(P1)
        self.hf(P1, 80)
        self.repository(P1, 7, 400)
        history.heat_sample(self.state, "hf_upvotes", P1, "2026-12-04T08:00:00+00:00", 1)
        result = self.rank()
        row = lookup(result, P1)
        self.assertIsNone(row["signals"]["hf_upvotes_delta_7d"]["delta"])
        self.assertIsNone(row["signals"]["github_stars_delta_7d"]["delta"])
        self.assertEqual(result["attention_and_resource_updates"]["stars_growth_7d"], [])
        self.assertEqual(result["attention_and_resource_updates"]["upvotes_growth_7d"], [])

    def test_supplementary_and_exclusion_audit_preserve_original_outcomes(self):
        self.paper(P1, 3, 0)
        self.paper(P2, 2, 1)
        self.paper(P3, None, None, hard=True)
        self.paper(P4, 3, 3)
        for pid in (P1, P2, P3):
            self.hf(pid, 7)
        self.hf(P4, 3)
        history.emit(self.state, "refresh-2", "model_discovered", FRESH, "huggingface", None,
                     "https://huggingface.co/lab/model", paper_id=P1, initial=True)
        history.emit(self.state, "refresh-2", "dataset_discovered", FRESH, "huggingface", None,
                     "https://huggingface.co/datasets/lab/fake", paper_id=P3, initial=True)
        result = self.rank()
        self.assertEqual(ids(result, "supplementary_review_queue"), [P1, P2])
        self.assertEqual(ids(result, "exclusion_audit_queue"), [P3])
        self.assertEqual(lookup(result, P3)["screening"]["exclude_reason"], "原始硬排除理由")
        self.assertTrue(lookup(result, P1)["new_resources"])
        self.assertFalse(lookup(result, P1)["screening"]["recommended"])
        self.assertEqual(ids(result["attention_and_resource_updates"], "hf_high_upvotes"), [P1, P2])
        self.assertEqual([e["paper_id"] for e in result["attention_and_resource_updates"]["new_resources"]], [P1])

    def test_model_project_and_dataset_candidates_do_not_raise_resource_level(self):
        self.paper(P1)
        links = self.state["papers"][P1]["resource_links"]
        links.append(make_link("https://example.org/project", "arxiv", FRESH, "project"))
        links.append(make_link("https://huggingface.co/lab/weights", "huggingface", FRESH))
        links.append(make_link("https://huggingface.co/datasets/lab/data", "huggingface", FRESH))
        row = lookup(self.rank(), P1)
        self.assertEqual(row["resource_level"], 0)
        self.assertEqual([len(row["resources"][key]) for key in ("project_pages", "model_candidates", "dataset_candidates")],
                         [1, 1, 1])

    def test_matches_base_id_and_handles_mismatch_missing_invalid_and_failed(self):
        self.paper(P1)
        self.paper(P2)
        self.paper(P3, state=False)
        self.paper(P4)
        self.paper(P5)
        self.paper(P6, screened=False)
        self.ratings["papers"][0]["id"] += "v2"
        self.ratings["papers"][3].update(status="failed")
        self.ratings["papers"][4].update(relevance=True)
        self.ratings["inputs"][1]["abstract_sha256"] = "0" * 64
        self.hf(P2, 99)
        self.hf(P6, 99)
        result = self.rank()
        self.assertEqual(result["matching_diagnostics"]["matched"], 3)
        self.assertEqual(result["matching_diagnostics"]["mismatch"], 1)
        self.assertEqual(result["matching_diagnostics"]["missing"], 1)
        self.assertEqual(result["matching_diagnostics"]["history_without_screening_ids"], [P6])
        self.assertEqual(ids(result, "core_reading_queue"), [P1, P2, P3])
        self.assertEqual(lookup(result, P2)["mismatched_hash_fields"], ["abstract_sha256"])
        self.assertEqual(lookup(result, P2)["signals"], {})
        self.assertEqual(lookup(result, P4)["screening_status"], "failed")
        self.assertEqual(lookup(result, P5)["screening_status"], "invalid")

    def test_duplicate_candidates_fail_match_and_ties_keep_original_order(self):
        self.paper(P3)
        self.paper(P2)
        self.paper(P1)
        self.ratings["papers"].append({**self.ratings["papers"][1], "id": P2 + "v2"})
        first = self.rank()
        self.assertEqual(first, self.rank())
        self.assertEqual(ids(first, "core_reading_queue"), [P3, P1])
        self.assertEqual(lookup(first, P2)["signal_match"], "conflict")

    def test_expected_zip_digests_and_manifest_keep_inputs_immutable(self):
        self.paper(P1)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            filter_file = root / "ratings.zip"
            with ZipFile(filter_file, "w") as archive:
                archive.writestr("result.json", json.dumps(self.ratings))
            rolling = root / "rolling"
            history.save_output(rolling, self.state, self.summary)
            signals_file = root / "signals.zip"
            with ZipFile(signals_file, "w") as archive:
                for item in sorted(rolling.iterdir()):
                    archive.write(item, item.name)
            before = {p: p.read_bytes() for p in (filter_file, signals_file, *rolling.iterdir())}
            args = ["--filter", str(filter_file), "--signals", str(signals_file), "--evaluation-at", NOW,
                    "--filter-sha256", history.sha(before[filter_file]), "--signals-sha256", history.sha(before[signals_file])]
            protected = priority.REPOSITORY_ROOT / "data" / "priority-test.json"
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                priority.main(args + ["--output", str(protected)])
            first = root / "one.json"
            second = root / "two.json"
            for output in (first, second):
                self.assertEqual(priority.main(args + ["--output", str(output)]), 0)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(before, {p: p.read_bytes() for p in before})
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                priority.main(args + ["--output", str(filter_file)])
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                priority.load_filter(filter_file, "f" * 64)
            raw = deepcopy(self.summary)
            raw["inputs"] = []
            (rolling / "refresh_summary.json").write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                priority.load_signals(rolling)
