"""Rank archived v3.0.3 results using offline rolling paper signals."""
import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from io import BytesIO
from itertools import combinations
import json
import math
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile, TemporaryDirectory
from zipfile import BadZipFile, ZipFile

import paper_signal_history as history
from paper_filter_v3 import classify
from paper_signal_sources.resources import arxiv_identity
from paper_priority_signals import (EFFECTIVE, SIGNALS, Observations, empty_resources,
                                    paper_observations, resource_events, resource_observations)
from scripts.signals_refresh_inputs import MANIFEST, unpack_artifact

SCHEMA = "paper-priority-v1"
PROMPT_VERSION = "paper-filter-v3.0.3"
HASH = re.compile(r"[0-9a-f]{64}")
HASH_FIELDS = ("title_sha256", "abstract_sha256")
HARD_EXCLUSION = "hard_excluded"
VARIANTS = {"hf_strong": ("hf_upvotes", (5, 10, 20)), "alphaxiv_top": ("alphaxiv_rank", (20, 50, 100)),
            "github_strong": ("github_stars", (10, 20, 50))}
REPOSITORY_ROOT = Path(__file__).resolve().parent


@dataclass(frozen=True)
class RankingConfig:
    freshness_hours: float = 48.0
    hf_positive: int = 1
    hf_strong: int = 5
    alphaxiv_top: int = 50
    radar_rating_strong: int = 1
    github_positive: int = 1
    github_strong: int = 10
    stars_delta_positive: int = 1
    stars_delta_strong: int = 10
    upvotes_delta_positive: int = 1
    upvotes_delta_strong: int = 5

    def __post_init__(self):
        if not math.isfinite(self.freshness_hours) or not 0 < self.freshness_hours <= 24 * 366:
            raise ValueError("freshness_hours must be positive and at most 366 days")
        for key, value in asdict(self).items():
            if key != "freshness_hours" and (type(value) is not int or value < 1):
                raise ValueError(f"{key} must be a positive integer")
        for name in ("hf", "github", "stars_delta", "upvotes_delta"):
            if getattr(self, name + "_strong") < getattr(self, name + "_positive"):
                raise ValueError(f"{name}_strong must be at least {name}_positive")


def read_bytes(path):
    if path.stat().st_size > history.STATE_LIMIT:
        raise ValueError(f"Input exceeds size limit: {path.name}")
    return path.read_bytes()


def verify_digest(content, expected):
    digest = history.sha(content)
    if expected is not None and (not isinstance(expected, str) or not HASH.fullmatch(expected) or digest != expected):
        raise ValueError("Artifact SHA-256 mismatch")
    return digest


def load_filter(path, expected_sha=None):
    path = Path(path)
    raw = read_bytes(path)
    artifact_sha = verify_digest(raw, expected_sha)
    if path.suffix.lower() == ".zip":
        with ZipFile(BytesIO(raw)) as archive:
            if archive.namelist() != ["result.json"] or archive.getinfo("result.json").file_size > history.STATE_LIMIT:
                raise ValueError("Filter Artifact must contain only a bounded result.json")
            raw = archive.read("result.json")
    result = json.loads(raw)
    if (not isinstance(result, dict) or result.get("prompt_version") != PROMPT_VERSION
            or not isinstance(result.get("run_id"), str)
            or not isinstance(result.get("inputs"), list) or not isinstance(result.get("papers"), list)):
        raise ValueError("Expected a paper-filter-v3.0.3 result with inputs and papers")
    return result, {"run_id": result["run_id"], "prompt_version": PROMPT_VERSION,
                    "artifact_sha256": artifact_sha, "result_sha256": history.sha(raw)}


def load_signals(path, expected_sha=None):
    path = Path(path)
    artifact_sha = None
    if path.is_dir():
        if expected_sha is not None:
            raise ValueError("--signals-sha256 requires a ZIP Artifact")
        state, summary, manifest = read_bundle(path)
    else:
        packed = read_bytes(path)
        artifact_sha = verify_digest(packed, expected_sha)
        with TemporaryDirectory() as temporary, ZipFile(BytesIO(packed)) as archive:
            if (archive.namelist().count(MANIFEST) != 1
                    or archive.getinfo(MANIFEST).file_size > 100_000):
                raise ValueError("Missing or invalid rolling Artifact manifest")
            manifest_raw = archive.read(MANIFEST)
            expected_run = json.loads(manifest_raw)["run_id"]
            destination = Path(temporary) / "verified"
            unpack_artifact(BytesIO(packed), destination, expected_run)
            (destination / MANIFEST).write_bytes(manifest_raw)
            state, summary, manifest = read_bundle(destination)
    return state, summary, {
        "run_id": summary["run_id"], "code_sha": summary["code_sha"], "finished_at": summary["finished_at"],
        "archive_ref": summary["archive_ref"], "artifact_sha256": artifact_sha, "files": manifest["files"],
        "previous_run_id": summary["previous_run_id"], "previous_state_source": summary["previous_state_source"],
    }


def read_bundle(directory):
    manifest = json.loads(read_bytes(directory / MANIFEST))
    if manifest["schema_version"] != history.SCHEMA or set(manifest["files"]) != set(history.FILES):
        raise ValueError("Invalid rolling Artifact manifest")
    for name in history.FILES:
        expected = manifest["files"][name]
        if not isinstance(expected, str) or not HASH.fullmatch(expected):
            raise ValueError(f"Missing or invalid SHA-256 for {name}")
        verify_digest(read_bytes(directory / name), expected)
    state = history.load_state(directory / "state.json")
    summary = json.loads(read_bytes(directory / "refresh_summary.json"))
    run_id = manifest["run_id"]
    if (not isinstance(run_id, str) or summary["schema_version"] != history.SCHEMA
            or state["last_run_id"] != run_id or summary["run_id"] != run_id):
        raise ValueError("State, summary and manifest describe different runs")
    run = state["runs"][run_id]
    for field in ("code_sha", "archive_ref", "inputs", "started_at", "previous_run_id", "previous_state_source"):
        if summary[field] != run[field]:
            raise ValueError(f"State and summary differ on {field}")
    if history.utc_time(summary["finished_at"]) < history.utc_time(run["started_at"]):
        raise ValueError("Summary finished_at precedes started_at")
    if not isinstance(run["inputs"], list):
        raise ValueError("Invalid rolling input list")
    seen = set()
    for item in run["inputs"]:
        pid = item["id"]
        if pid in seen or pid not in state["papers"] or not all(
            HASH.fullmatch(item[field]) and item[field] == state["papers"][pid]["archive"].get(field)
            for field in HASH_FIELDS
        ):
            raise ValueError(f"Rolling input hashes disagree with state for {pid}")
        seen.add(pid)
    return state, summary, manifest


def by_paper(rows):
    grouped = defaultdict(list)
    invalid_indexes = []
    for index, row in enumerate(rows):
        identity = arxiv_identity(row.get("id")) if isinstance(row, dict) else None
        if identity:
            grouped[identity[0]].append(row)
        else:
            invalid_indexes.append(index)
    return grouped, invalid_indexes


def screening_status(row):
    if row is None:
        return "missing"
    if row.get("status") in {"failed", "not_processed"}:
        return "failed"
    if row.get("status") != "success":
        return "invalid"
    r, t, uncertain = row.get("relevance"), row.get("inspiration"), row.get("uncertain")
    hard = row.get("decision") == HARD_EXCLUSION
    if (type(uncertain) is not bool or type(row.get("recommended")) is not bool
            or row.get("prompt_version", PROMPT_VERSION) != PROMPT_VERSION
            or ("excluded" in row and row["excluded"] is not hard)):
        return "invalid"
    if hard:
        if "relevance" not in row or "inspiration" not in row or r is not None or t is not None:
            return "invalid"
    elif not all(type(value) is int and 0 <= value <= 5 for value in (r, t)):
        return "invalid"
    category, decision = classify({"excluded": hard, "relevance": r, "inspiration": t, "uncertain": uncertain})
    if ((row.get("category"), row.get("decision")) != (category, decision)
            or row["recommended"] is not (category in {"A", "B"})):
        return "invalid"
    return "valid"


def match_status(input_row, result, signal_paper):
    if signal_paper is None:
        return "missing", []
    if not input_row or not all(isinstance(input_row.get(field), str) and HASH.fullmatch(input_row[field])
                                for field in HASH_FIELDS):
        return "hash_unavailable", []
    archive = signal_paper["archive"]
    if not all(isinstance(archive.get(field), str) and HASH.fullmatch(archive[field]) for field in HASH_FIELDS):
        return "hash_unavailable", []
    mismatches = {field for field in HASH_FIELDS if input_row[field] != archive[field]}
    for row, hashes in ((result or {}, input_row), (archive, archive)):
        if isinstance(row.get("title"), str) and history.sha(row["title"].encode()) != hashes["title_sha256"]:
            mismatches.add("title_sha256")
    return ("mismatch" if mismatches else "matched"), sorted(mismatches)


def signal_level(name, fact, config):
    value = fact["value"]
    if fact["validity"] not in EFFECTIVE:
        return 0, "observation_" + fact["validity"]
    if name == "alphaxiv_rank":
        if not fact["comparable"]:
            return 0, "feed_position_not_comparable"
        return (2, f"comparable_returned_position_at_most_{config.alphaxiv_top}") if value <= config.alphaxiv_top else (
            0, "position_outside_strong_range"
        )
    if name in {"alphaxiv_member", "radar_curated", "radar_picks"}:
        return (2 if name == "radar_picks" else 1, "current_membership") if value is True else (0, "no_current_membership")
    if name == "radar_rating":
        return (2, f"current_curated_rating_at_least_{config.radar_rating_strong}") if (
            fact["current_curated"] and value >= config.radar_rating_strong
        ) else (0, "requires_current_curated_and_strong_rating")
    minimum, strong = {
        "hf_upvotes": (config.hf_positive, config.hf_strong),
        "github_stars": (config.github_positive, config.github_strong),
        "github_stars_delta_7d": (config.stars_delta_positive, config.stars_delta_strong),
        "hf_upvotes_delta_7d": (config.upvotes_delta_positive, config.upvotes_delta_strong),
    }[name]
    if value >= strong:
        return 2, f"at_least_{strong}"
    if value >= minimum:
        return 1, f"at_least_{minimum}"
    return 0, "below_positive_minimum"


def rank(priorities, category, dimensions):
    pool = [row for row in priorities if row["screening_status"] == "valid"
            and row["screening"]["category"] == category]
    keys = ("relevance", "inspiration") if category == "A" else ("inspiration", "relevance")
    return sorted(pool, key=lambda row: (
        *(-row["screening"][key] for key in keys), *(-row[name] for name in dimensions),
        row["input_order"], row["id"],
    ))


def supplementary_key(row):
    r, t = row["screening"]["relevance"], row["screening"]["inspiration"]
    return (-row["attention_level"], -max(r, t), -r, -t, -row["resource_level"], row["input_order"], row["id"])


def audit_key(row):
    return (-row["attention_level"], -row["resource_level"], row["input_order"], row["id"])


def review_ids(priorities, levels):
    supplementary, audit = set(), set()
    for row in priorities:
        if row["screening_status"] != "valid" or levels[row["id"]] != 2:
            continue
        if row["screening"]["decision"] == HARD_EXCLUSION:
            audit.add(row["id"])
        elif row["screening"]["category"] in {"C", "D"}:
            supplementary.add(row["id"])
    return supplementary, audit


def queue(rows):
    return [{"id": row["id"], "position": position} for position, row in enumerate(rows, 1)]


def sensitivity(priorities, config, baseline_groups):
    results = {}
    for key, (signal, thresholds) in VARIANTS.items():
        rows = []
        for threshold in thresholds:
            try:
                alternate = replace(config, **{key: threshold})
            except ValueError as error:
                rows.append({"threshold": threshold, "error": str(error)})
                continue
            levels, strong_source = {}, set()
            for row in priorities:
                facts = row["signals"]
                level = signal_level(signal, facts[signal], alternate)[0] if signal in facts else 0
                levels[row["id"]] = max(
                    (fact["level"] if name != signal else level for name, fact in facts.items()), default=0,
                )
                if level == 2 and row["screening_status"] == "valid":
                    strong_source.add(row["id"])
            supplement, audit = review_ids(priorities, levels)
            all_strong = {row["id"] for row in priorities if levels[row["id"]] == 2 and row["screening_status"] == "valid"}
            groups = {"source_strong": strong_source, "any_strong": all_strong,
                      "supplementary_review": supplement, "exclusion_audit": audit}
            rows.append({"threshold": threshold, **{name: {
                "count": len(ids), "added_ids": sorted(ids - baseline_groups[key][name]),
                "removed_ids": sorted(baseline_groups[key][name] - ids),
            } for name, ids in groups.items()}})
        results[key] = rows
    return results


def experiment_summary(priorities, config, supplementary, audit):
    orders = {
        label: {category: [row["id"] for row in rank(priorities, category, dimensions)] for category in ("A", "B")}
        for label, dimensions in (("P1", ()), ("P2", ("attention_level",)), ("P3", ("attention_level", "resource_level")))
    }
    modes = tuple(orders)
    lookup = {row["id"]: row for row in priorities}
    positions = {mode: {pid: position for order in orders[mode].values() for position, pid in enumerate(order, 1)}
                 for mode in modes}
    groups, movement = {}, {}
    for category in ("A", "B"):
        by_group = defaultdict(list)
        for pid in orders["P1"][category]:
            result = lookup[pid]["screening"]
            by_group[result["relevance"], result["inspiration"]].append(pid)
        groups[category] = [{
            "relevance": r, "inspiration": t,
            "orders": {mode: sorted(ids, key=positions[mode].__getitem__) for mode in modes},
        } for (r, t), ids in by_group.items()]
        movement[category] = []
        for pid in orders["P1"][category]:
            a, b, c = (positions[mode][pid] for mode in modes)
            if len({a, b, c}) == 1:
                continue
            row = lookup[pid]
            movement[category].append({"id": pid, "positions": dict(zip(modes, (a, b, c))),
                "reason": {**({"P1_to_P2": "attention_within_same_rt_group"} if a != b else {}),
                           **({"P2_to_P3": "implementation_within_same_rt_and_attention_group"} if b != c else {})},
                "attention_level": row["attention_level"], "resource_level": row["resource_level"],
                "positive_signals": row["trigger_signals"]})
    top_k = {}
    for k in (10, 20, 30):
        top = {mode: orders[mode]["A"][:k] for mode in modes}
        overlap = {}
        for left, right in combinations(modes, 2):
            common = len(set(top[left]) & set(top[right]))
            overlap[f"{left}:{right}"] = {"common": common, "ratio": common / len(top[left]) if top[left] else None}
        top_k[str(k)] = {"orders": top, "overlap": overlap}

    valid = [row for row in priorities if row["screening_status"] == "valid"]
    coverage = {}
    for name in SIGNALS:
        facts = [row["signals"].get(name, {"validity": "unknown", "level": 0}) for row in valid]
        counts = Counter(fact["validity"] for fact in facts)
        coverage[name] = {**{state: counts[state] for state in ("observed", "carried_forward", "stale", "unknown", "not_found")},
                          "effective": sum(counts[state] for state in EFFECTIVE),
                          "positive": sum(fact["level"] > 0 for fact in facts),
                          "strong": sum(fact["level"] == 2 for fact in facts)}
    baseline_groups = {key: {
        "source_strong": {row["id"] for row in valid if row["signals"].get(signal, {}).get("level") == 2},
        "any_strong": {row["id"] for row in valid if row["attention_level"] == 2},
        "supplementary_review": supplementary, "exclusion_audit": audit,
    } for key, (signal, _) in VARIANTS.items()}
    filtered = [{"id": row["id"], "repository": repo["repository"], "stars": repo["stars"]["value"],
                 "observed_at": repo["stars"]["observed_at"], "association_status": repo["association"].get("association_status"),
                 "role": repo["association"].get("role"), "reasons": repo["exclusion_reasons"]}
                for row in valid for repo in row["repositories"] if repo["exclusion_reasons"]
                and type(repo["stars"]["value"]) is int and repo["stars"]["value"] >= config.github_strong]
    filtered.sort(key=lambda item: (-item["stars"], item["id"], item["repository"]))
    resource_coverage = {
        "arxiv_version_observed": sum(row["resource_observations"].get("arxiv", {}).get("validity") in EFFECTIVE
                                      for row in valid),
        "project_page_checked": sum(any(item["validity"] in EFFECTIVE for item in
                                          row["resource_observations"].get("project_page", {}).values()) for row in valid),
        **{key: sum(bool(row["resources"][key]) for row in valid) for key in empty_resources()},
    }
    return {
        "P1_P2_P3_orders": orders, "A_top_k": top_k, "rt_groups": groups, "rank_movements": movement,
        "provider_coverage": coverage, "resource_coverage": resource_coverage,
        "filtered_high_stars_repositories": filtered,
        "sensitivity": sensitivity(priorities, config, baseline_groups),
        "valid_by_category": dict(Counter(row["screening"]["decision"] for row in valid)),
        "no_positive_signal_recommended": sum(
            row["attention_level"] == 0 and row["screening"]["recommended"] for row in valid
        ),
        "no_effective_observation_recommended": sum(
            row["screening"]["recommended"] and not any(fact["validity"] in EFFECTIVE for fact in row["signals"].values())
            for row in valid
        ),
    }


def updates(priorities):
    output = {"current_strong_signals": [], "alphaxiv_hot": [], "hf_high_upvotes": [], "github_high_stars": [],
              "stars_growth_7d": [], "upvotes_growth_7d": [], "new_resources": [], "repositories_became_accessible": []}
    mapping = {
        "alphaxiv_member": ("alphaxiv_hot", 1), "hf_upvotes": ("hf_high_upvotes", 2),
        "github_stars": ("github_high_stars", 2),
    }
    seen_event = set()
    for row in priorities:
        if row["screening_status"] != "valid" or row["screening"]["decision"] == HARD_EXCLUSION:
            continue
        pid = row["id"]
        facts = row["signals"]
        for signal, (field, required) in mapping.items():
            fact = facts.get(signal)
            if fact and fact["level"] >= required:
                output[field].append({"id": pid, "observation": fact,
                    **({"position": facts["alphaxiv_rank"]} if signal == "alphaxiv_member" else {})})
        for signal, field in (("github_stars_delta_7d", "stars_growth_7d"), ("hf_upvotes_delta_7d", "upvotes_growth_7d")):
            if signal in facts and facts[signal]["validity"] in EFFECTIVE:
                output[field].append({"id": pid, "observation": facts[signal]})
        if row["attention_level"] == 2:
            output["current_strong_signals"].append({"id": pid, "signals": {
                name: facts[name] for name in row["trigger_signals"] if facts[name]["level"] == 2
            }})
        for event in row["resource_events"]:
            field = "repositories_became_accessible" if event["event_type"] == "github_repository_accessible" else "new_resources"
            if field == "repositories_became_accessible" and (event["initial_observation"] or event["previous"] != "inaccessible"):
                continue
            key = field, event["event_id"]
            if key not in seen_event:
                seen_event.add(key)
                output[field].append(event)
    for field in ("hf_high_upvotes", "github_high_stars", "stars_growth_7d", "upvotes_growth_7d"):
        output[field].sort(key=lambda item: (-item["observation"]["value"], item["id"]))
    output["alphaxiv_hot"].sort(key=lambda item: (
        not item["position"]["comparable"],
        item["position"]["value"] if item["position"]["comparable"] else 0, item["id"],
    ))
    return output


def prioritize(ratings, state, summary, evaluation_at, config=RankingConfig(), *, provenance=None):
    now = history.utc_time(evaluation_at)
    obs = Observations(now, history.utc_time(summary["started_at"]), config.freshness_hours)
    inputs, invalid_inputs = by_paper(ratings["inputs"])
    filtered, invalid_results = by_paper(ratings["papers"])
    by_pid, by_repo = resource_events(state, summary, now)
    priorities = []
    for position, pid in enumerate(dict.fromkeys([*inputs, *filtered])):
        input_rows, result_rows = inputs.get(pid, []), filtered.get(pid, [])
        duplicate = len(result_rows) > 1 or len(input_rows) > 1
        result = result_rows[0] if len(result_rows) == 1 else None
        paper = state["papers"].get(pid)
        matched, mismatch_fields = ("conflict", []) if duplicate else match_status(
            input_rows[0] if input_rows else None, result, paper,
        )
        status = "conflict" if duplicate else screening_status(result)
        facts, repositories, resources, events, resource_checks = {}, [], empty_resources(), [], {}
        if matched == "matched":
            facts, repositories, resources = paper_observations(pid, paper, state, obs)
            resource_checks = resource_observations(paper, obs)
            for name, fact in facts.items():
                fact["level"], fact["trigger_reason"] = signal_level(name, fact, config)
            events = list(by_pid[pid])
            for key in sorted(paper["associations"]):
                events.extend(by_repo[key])
        triggers = [name for name, fact in facts.items() if fact["level"] > 0]
        attention = max((facts[name]["level"] for name in triggers), default=0)
        resource = int(bool(resources["verified_implementation_candidates"]))
        row = {"id": pid, "input_order": position, "screening": result, "screening_status": status,
               "signal_match": matched, "mismatched_hash_fields": mismatch_fields, "signals": facts,
               "trigger_signals": triggers, "repositories": repositories, "resource_observations": resource_checks,
               "resources": resources, "attention_level": attention, "resource_level": resource,
               "new_resources": any(e["event_type"] != "github_repository_accessible" for e in events),
               "resource_events": events, "ranking_key": None, "ranking_reason": None}
        if duplicate:
            row["conflicting_screening_records"] = result_rows
        if status == "valid":
            category, decision, r, t = (result[key] for key in ("category", "decision", "relevance", "inspiration"))
            if category in {"A", "B"}:
                values = [r, t] if category == "A" else [t, r]
                row.update(ranking_key=[*values, attention, resource, position, pid],
                           ranking_reason="relevance_then_inspiration" if category == "A" else "inspiration_then_relevance")
            elif attention == 2 and decision == HARD_EXCLUSION:
                row.update(ranking_key=[attention, resource, position, pid],
                           ranking_reason="strong_attention_for_exclusion_audit")
            elif attention == 2:
                row.update(ranking_key=[attention, max(r, t), r, t, resource, position, pid],
                           ranking_reason="strong_attention_for_supplementary_review")
        priorities.append(row)

    levels = {row["id"]: row["attention_level"] for row in priorities}
    supplement, audit = review_ids(priorities, levels)
    summary_counts = Counter(row["signal_match"] for row in priorities)
    return {
        "schema_version": SCHEMA, "ranking_config": asdict(config), "evaluation_at": now.isoformat(),
        "input_provenance": provenance or {}, "matching_diagnostics": {
            **{key: summary_counts[key] for key in ("matched", "missing", "mismatch", "hash_unavailable", "conflict")},
            "screening_counts": dict(Counter(row["screening_status"] for row in priorities)),
            "invalid_input_indexes": invalid_inputs, "invalid_result_indexes": invalid_results,
            "history_without_screening_count": len(state["papers"].keys() - filtered.keys()),
            "history_without_screening_ids": sorted(state["papers"].keys() - filtered.keys()),
        },
        "paper_priorities": priorities,
        "core_reading_queue": queue(rank(priorities, "A", ("attention_level", "resource_level"))),
        "inspiration_queue": queue(rank(priorities, "B", ("attention_level", "resource_level"))),
        "supplementary_review_queue": queue(sorted((row for row in priorities if row["id"] in supplement), key=supplementary_key)),
        "exclusion_audit_queue": queue(sorted((row for row in priorities if row["id"] in audit), key=audit_key)),
        "attention_and_resource_updates": updates(priorities),
        "experiment_summary": experiment_summary(priorities, config, supplement, audit),
    }


def save_result(result, destination):
    if destination.exists():
        raise ValueError("Output already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent) as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
        handle.flush()
        os.link(handle.name, destination)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--filter", type=Path, required=True, help="result.json or its Artifact ZIP")
    parser.add_argument("--signals", type=Path, required=True, help="rolling Artifact ZIP or extracted directory")
    parser.add_argument("--evaluation-at", required=True, help="ISO 8601 evaluation timestamp with timezone")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--filter-sha256")
    parser.add_argument("--signals-sha256")
    defaults = asdict(RankingConfig())
    for key, value in defaults.items():
        parser.add_argument("--" + key.replace("_", "-"), type=type(value), default=value)
    args = parser.parse_args(argv)
    try:
        output = args.output.resolve()
        protected = [REPOSITORY_ROOT / name for name in ("data", "archive", ".github", "prompts")]
        if args.signals.is_dir():
            protected.append(args.signals.resolve())
        if output.exists() or any(output.is_relative_to(path) for path in protected):
            raise ValueError("Output must be new and outside input and production directories")
        ratings, filter_source = load_filter(args.filter, args.filter_sha256)
        state, summary, signal_source = load_signals(args.signals, args.signals_sha256)
        config = RankingConfig(**{key: getattr(args, key) for key in defaults})
        report = prioritize(ratings, state, summary, args.evaluation_at, config,
                            provenance={"filter": filter_source, "signals": signal_source})
        save_result(report, output)
    except (OSError, BadZipFile, ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
