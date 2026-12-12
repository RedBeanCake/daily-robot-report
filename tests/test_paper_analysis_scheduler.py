from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from paper_analysis_scheduler import (
    PLAN_SCHEMA, ScheduleConfig, analysis_key, build_plan, empty_analysis_state, load_archives,
    normalize_archive_row, record_attempt, validate_analysis_state,
)
from paper_priority import SCHEMA as PRIORITY_SCHEMA
from paper_signal_history import SCHEMA as ROLLING_SCHEMA, sha

TODAY = "2026-12-08"
OLDER = "2026-12-07"
NOW = "2026-12-10T12:00:00+00:00"


def paper(number, announced=TODAY, *, version=1, kind="new"):
    return {"id": f"2612.{number:05d}", "version": version, "announcement_type": kind,
            "announcement_date": announced, "title": f"Title {number}", "abstract": f"Abstract {number}"}


def arxiv_id(number):
    return paper(number)["id"]


def report(rows):
    queues = {"A": "core_reading_queue", "B": "inspiration_queue", "supplementary": "supplementary_review_queue"}
    evaluations = {
        "A": (5, 4, "A", "core_relevant", True),
        "B": (3, 5, "B", "technical_inspiration", True),
        "supplementary": (3, 3, "C", "general_or_uncertain", False),
        "low_priority": (2, 1, "D", "low_priority", False),
        "hard_excluded": (None, None, "D", "hard_excluded", False),
    }
    result = {**{queue: [] for queue in queues.values()}, "schema_version": PRIORITY_SCHEMA,
              "paper_priorities": [], "evaluation_at": NOW}
    inputs = []
    for row, group in rows:
        r, t, category, decision, recommended = evaluations[group]
        pid = row["id"]
        result["paper_priorities"].append({
            "id": pid, "screening_status": "valid",
            "screening": {"id": pid, "title": row["title"], "relevance": r, "inspiration": t, "category": category,
                          "decision": decision, "recommended": recommended, "status": "success", "uncertain": False,
                          "announcement_date": row["announcement_date"]},
        })
        if group in queues:
            queue = result[queues[group]]
            queue.append({"id": pid, "position": len(queue) + 1})
        inputs.append({"id": pid, "title_sha256": sha(row["title"].encode()), "abstract_sha256": sha(row["abstract"].encode())})
    return result, inputs


def rolling(papers=(), events=(), *, previous="run-before"):
    return {"schema_version": ROLLING_SCHEMA, "last_run_id": "run",
            "runs": {"run": {"previous_run_id": previous}}, "papers": {
                row["id"]: {"archive": {
                    "first_eligible_date": row["announcement_date"], "latest_eligible_date": row["announcement_date"],
                    "archive_version": row["version"], "title_sha256": sha(row["title"].encode()),
                    "abstract_sha256": sha(row["abstract"].encode()),
                },
                    "resource_links": [], "providers": {}, "associations": {},
                } for row in papers
            }, "events": [{"run_id": "run", "observed_at": NOW, **event} for event in events]}


def archive(rows):
    return {"files": {TODAY: "1" * 64, OLDER: "2" * 64},
            "papers": [normalize_archive_row(row, row["announcement_date"]) for row in rows]}


def schedule(rows, assignments=(), *, state=None, **kwargs):
    priority, inputs = report(assignments)
    return build_plan([priority], archive(rows), state or rolling(), TODAY, priority_inputs=[inputs], **kwargs)


def completed_state(row, depth=2):
    target = normalize_archive_row(row, row["announcement_date"])
    state = empty_analysis_state()
    key = analysis_key(target["id"], target["version"])
    state["records"][key] = {
        "id": target["id"], "version": target["version"], "content_hashes": target["content_hashes"],
        "last_success": {"status": f"l{depth}_completed", "body_sha256": "a" * 64},
    }
    return state


class PaperAnalysisSchedulerTests(unittest.TestCase):
    def test_default_budgets_l2_and_l3_and_full_experiment_cohort(self):
        today = [(paper(n), "A") for n in range(1, 26)]
        today += [(paper(n), "B") for n in range(31, 37)]
        today += [(paper(n), "supplementary") for n in range(41, 46)]
        old = [(paper(n, OLDER), "A") for n in range(51, 56)]
        p1, a1 = report(today)
        p2, a2 = report(old)
        plan = build_plan([p1, p2], archive([p for p, _ in today + old]), rolling(), TODAY,
                          priority_inputs=[a1, a2], extended=True)
        self.assertEqual(plan["schema_version"], PLAN_SCHEMA)
        self.assertEqual(len(plan["l2"]), 30)
        self.assertEqual(len(plan["l3"]), 5)
        self.assertEqual(plan["allocations"]["l2"]["selected_by_source"], {"A": 20, "B": 4, "supplementary": 3, "history": 3})
        self.assertEqual(Counter(row["category"] for row in plan["l3"]), {"A": 4, "B": 1})
        self.assertTrue({row["id"] for row in plan["l3"]} <= {row["id"] for row in plan["l2"]})
        self.assertEqual(len(plan["extended_targets"]), len(today))
        self.assertEqual([row["id"] for row in plan["extended_targets"][:27]],
                         [row["id"] for row in plan["l2"][:27]])

    def test_cross_list_and_replacements_do_not_create_new_day_members(self):
        cross = paper(1, kind="cross")
        earlier = paper(1, OLDER)
        new_cross = paper(2, kind="cross")
        replace = paper(3, kind="replace")
        stale_input = paper(3)
        plan = schedule([cross, earlier, new_cross, replace], [(cross, "A"), (new_cross, "A"), (stale_input, "A")])
        self.assertEqual([(row["id"], row["source"]) for row in plan["l2"]], [(arxiv_id(2), "A"), (arxiv_id(1), "history")])
        self.assertIn({"id": arxiv_id(3), "reason": "screening_archive_mismatch"}, plan["diagnostics"]["skipped_inputs"])
        incompletely_archived = schedule([cross], [(cross, "A")], state=rolling([earlier]))
        self.assertEqual(incompletely_archived["l2"][0]["source"], "history")
        self.assertFalse(incompletely_archived["announcement_history_complete"])

    def test_refill_prioritizes_a_then_b_then_supplementary_and_history(self):
        assignments = [(paper(1), "A"), (paper(2), "A"), (paper(3), "B"), (paper(4), "supplementary"),
                       (paper(5, OLDER), "A")]
        plan = schedule([p for p, _ in assignments], assignments,
                        config=ScheduleConfig(l2_a=1, l2_b=0, l2_supplementary=0, l2_history=4))
        selected = plan["l2"]
        self.assertEqual([(r["id"], r["original_quota"], r["refill_reason"]) for r in selected],
                         [(arxiv_id(1), "A", None), (arxiv_id(5), "history", None),
                          (arxiv_id(2), "history", "history_quota_unfilled"),
                          (arxiv_id(3), "history", "history_quota_unfilled"),
                          (arxiv_id(4), "history", "history_quota_unfilled")])

    def test_history_requires_screening_and_orders_verified_changes_before_backlog(self):
        rows = [paper(n, OLDER) for n in range(1, 6)]
        assignments = [(rows[0], "A"), (rows[1], "low_priority"), (rows[2], "B"), (rows[3], "A")]
        state = rolling(rows, [
            {"event_type": "alphaxiv_hot_entered", "paper_id": arxiv_id(2), "current": True, "previous": False},
            {"event_type": "alpha", "paper_id": arxiv_id(5), "current": True, "previous": False},
            {"event_type": "radar_picks_entered", "paper_id": arxiv_id(3), "current": True, "previous": False},
            {"event_type": "radar_picks_entered", "paper_id": arxiv_id(4), "current": True, "previous": None,
             "initial_observation": True},
        ])
        plan = schedule(rows, assignments, state=state, config=ScheduleConfig(l2_a=0, l2_b=0, l2_supplementary=0))
        self.assertEqual([r["id"] for r in plan["l2"]], [arxiv_id(3), arxiv_id(2), arxiv_id(1)])
        self.assertEqual([r["history_trigger_level"] for r in plan["l2"]], [2, 2, 0])
        self.assertEqual(plan["diagnostics"]["history_without_valid_screening"], 1)

    def test_initial_repo_observation_never_counts_as_growth(self):
        old = paper(1, OLDER)
        state = rolling([old], [
            {"event_type": "github_stars_changed", "paper_id": old["id"], "current": 2000, "previous": None,
             "initial_observation": True},
        ])
        plan = schedule([old], [(old, "low_priority")], state=state)
        self.assertEqual(plan["l2"], [])

    def test_prior_l2_is_not_repeated_and_can_be_upgraded_to_l3(self):
        row = paper(1)
        plan = schedule([row], [(row, "A")], prior_state=completed_state(row))
        self.assertEqual(plan["l2"], [])
        self.assertEqual(plan["l3"][0]["selection_reason"], "existing_l2_upgrade")
        self.assertEqual(plan["diagnostics"]["already_completed_l2"], [row["id"]])
        final = schedule([row], [(row, "A")], prior_state=completed_state(row, depth=3))
        self.assertEqual(final["l3"], [])

    def test_new_version_and_retry_do_not_erase_prior_success(self):
        older = paper(1, OLDER)
        revised = paper(1, version=2, kind="cross")
        state = completed_state(older)
        plan = schedule([older, revised], [(revised, "A")], prior_state=state)
        target = plan["l2"][0]
        self.assertEqual((target["version"], target["version_changed"], target["prior_versions"]), (2, True, [1]))
        previous = deepcopy(state["records"][analysis_key(older["id"], 1)])
        record_attempt(state, target, "fetching")
        record_attempt(state, target, "acquisition_failed", details={"reason": "timeout"})
        validate_analysis_state(state)
        self.assertEqual(state["records"][analysis_key(older["id"], 1)], previous)
        retry = schedule([older, revised], [(revised, "A")], prior_state=state)
        self.assertEqual(retry["l2"][0]["id"], target["id"])
        with self.assertRaisesRegex(ValueError, "only record acquisition"):
            record_attempt(state, target, "l2_completed")

    def test_manual_unclassified_l3_checked_against_l2_and_l3_budgets(self):
        unrestricted, second = paper(1), paper(2)
        manual = [{"id": unrestricted["id"] + "v1", "depth": 3}]
        config = ScheduleConfig(l2_a=1, l2_b=0, l2_supplementary=0, l2_history=0, l3_a=1, l3_b=0)
        plan = schedule([unrestricted, second], [(second, "A")], config=config, manual=manual)
        self.assertEqual([row["id"] for row in plan["l2"] + plan["l3"]], [unrestricted["id"]] * 2)
        self.assertTrue(plan["l3"][0]["manual_override"])
        self.assertIsNone(plan["l2"][0]["relevance"])
        self.assertIsNone(plan["l2"][0]["category"])
        with self.assertRaisesRegex(ValueError, "L2 budget"):
            schedule([unrestricted, second], config=config, manual=manual + [{"id": second["id"] + "v1", "depth": 2}])
        with self.assertRaisesRegex(ValueError, "L3 budget"):
            schedule([unrestricted], config=ScheduleConfig(l3_a=0, l3_b=0), manual=manual)

    def test_hard_exclusion_never_automatic_and_requires_explicit_manual_override(self):
        excluded = paper(1)
        rankings = [(excluded, "hard_excluded")]
        self.assertEqual(schedule([excluded], rankings)["l2"], [])
        entry = {"id": excluded["id"], "version": 1, "depth": 2}
        with self.assertRaisesRegex(ValueError, "override_exclusion"):
            schedule([excluded], rankings, manual=[entry])
        plan = schedule([excluded], rankings, manual=[{**entry, "override_exclusion": True}])
        self.assertEqual(plan["l2"][0]["decision"], "hard_excluded")

    def test_hash_mismatch_blocks_screening_and_unknown_version_is_not_latest_version(self):
        row = paper(1, version=None)
        ranked, inputs = report([(row, "A")])
        state = rolling([row])
        state["papers"][row["id"]]["archive"]["latest_archive_version"] = 5
        plan = build_plan([ranked], archive([row]), state, TODAY, priority_inputs=[inputs])
        self.assertEqual((plan["l2"][0]["version"], plan["l2"][0]["version_status"]), (None, "version_unresolved"))
        state["papers"][row["id"]]["archive"]["archive_version"] = 2
        bound = build_plan([ranked], archive([row]), state, TODAY, priority_inputs=[inputs])
        self.assertEqual(bound["l2"][0]["version"], 2)
        inputs[0]["abstract_sha256"] = "a" * 64
        invalid = build_plan([ranked], archive([row]), state, TODAY, priority_inputs=[inputs])
        self.assertEqual(invalid["l2"], [])

    def test_plan_is_deterministic_and_does_not_mutate_inputs(self):
        rows = [paper(3), paper(1), paper(2)]
        assignments = [(row, "A") for row in rows]
        prior = completed_state(rows[0])
        originals = deepcopy((rows, assignments, prior))
        self.assertEqual(schedule(rows, assignments, prior_state=prior), schedule(rows, assignments, prior_state=prior))
        self.assertEqual((rows, assignments, prior), originals)

    def test_archive_checks_hash_before_planning_and_does_not_write_fixtures(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / f"{TODAY}.json"
            raw = json.dumps({"announcement_date": TODAY, "papers": [paper(1)]}).encode()
            path.write_bytes(raw)
            self.assertEqual(load_archives(tmp, {TODAY: sha(raw)})["papers"][0]["id"], arxiv_id(1))
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                load_archives(tmp, {TODAY: "0" * 64})
            self.assertEqual(path.read_bytes(), raw)
