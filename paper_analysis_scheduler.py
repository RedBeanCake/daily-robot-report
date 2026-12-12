"""Build deterministic fulltext analysis plans from pinned archive and C6 inputs."""
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import date, timedelta
import json
from pathlib import Path
import re

from arxiv_collector import NEW, normalize_id
from paper_priority import RankingConfig, SCHEMA as PRIORITY_SCHEMA, screening_status
from paper_priority_signals import Observations, paper_observations, timestamp
from paper_signal_history import SCHEMA as ROLLING_SCHEMA, sha

PLAN_SCHEMA = "paper-analysis-plan-v1"
STATE_SCHEMA = "paper-analysis-state-v1"
HASH_FIELDS = ("title_sha256", "abstract_sha256")
HASH = re.compile(r"[0-9a-f]{64}")
STATES = {"planned", "fetching", "acquired", "acquisition_failed", "parsed", "l2_completed", "l3_completed"}
SUCCESS_DEPTH = {"acquired": 0, "parsed": 1, "l2_completed": 2, "l3_completed": 3}
QUEUES = {"A": "core_reading_queue", "B": "inspiration_queue", "supplementary": "supplementary_review_queue"}
GROUP = {key: index for index, key in enumerate(QUEUES)}


@dataclass(frozen=True)
class ScheduleConfig:
    l2_a: int = 20
    l2_b: int = 4
    l2_supplementary: int = 3
    l2_history: int = 3
    l3_a: int = 4
    l3_b: int = 1
    history_days: int = 30

    def __post_init__(self):
        if any(type(value) is not int or value < 0 for value in asdict(self).values()):
            raise ValueError("Schedule quotas and history_days must be nonnegative integers")

    @property
    def l2_quotas(self):
        return dict(zip((*QUEUES, "history"), (self.l2_a, self.l2_b, self.l2_supplementary, self.l2_history)))

    @property
    def l3_quotas(self):
        return {"A": self.l3_a, "B": self.l3_b}


def day(value):
    if not isinstance(value, str):
        raise ValueError("Expected a canonical YYYY-MM-DD date")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Expected a canonical YYYY-MM-DD date")
    return parsed


def valid_hash(value):
    return isinstance(value, str) and bool(HASH.fullmatch(value))


def hashes_valid(hashes):
    return isinstance(hashes, dict) and all(valid_hash(hashes.get(field)) for field in HASH_FIELDS)


def content_hashes(row):
    return {field: row.get(field) for field in HASH_FIELDS}


def normalize_archive_row(row, archive_day):
    pid, embedded = normalize_id(row["id"])
    version = row.get("version")
    if version is None:
        version = embedded
    if (version is not None and (type(version) is not int or version < 1)) or embedded not in {None, version}:
        raise ValueError(f"Invalid arXiv version for {pid}")
    if (row.get("announcement_date") or archive_day) != archive_day:
        raise ValueError(f"Wrong announcement date for {pid}")
    title, abstract = row["title"], row["abstract"]
    if not isinstance(title, str) or not isinstance(abstract, str):
        raise ValueError(f"Invalid title or abstract for {pid}")
    return {
        "id": pid, "version": version, "title": title,
        "announcement_date": archive_day, "announcement_type": row["announcement_type"],
        "content_hashes": {"title_sha256": sha(title.encode()), "abstract_sha256": sha(abstract.encode())},
        "license": row.get("license") or None,
    }


def load_archives(directory, expected_hashes):
    """Read only explicitly pinned daily archive files, never delivery state."""
    if not isinstance(expected_hashes, dict) or not expected_hashes:
        raise ValueError("Explicit archive date and SHA-256 mapping required")
    papers, files = [], {}
    for archive_day, expected in sorted(expected_hashes.items()):
        day(archive_day)
        if not valid_hash(expected):
            raise ValueError(f"Invalid archive hash for {archive_day}")
        content = (Path(directory) / f"{archive_day}.json").read_bytes()
        if sha(content) != expected:
            raise ValueError(f"Archive SHA-256 mismatch for {archive_day}")
        data = json.loads(content)
        if data.get("announcement_date") != archive_day or not isinstance(data.get("papers"), list):
            raise ValueError(f"Invalid archive file for {archive_day}")
        files[archive_day] = expected
        papers.extend(normalize_archive_row(row, archive_day) for row in data["papers"])
    return {"files": files, "papers": papers}


def analysis_key(paper_id, version):
    return f"{paper_id}v{version}" if version is not None else f"{paper_id}:unknown"


def empty_analysis_state():
    return {"schema_version": STATE_SCHEMA, "records": {}}


def parsed_hashes_valid(record):
    return all(valid_hash(record.get(field)) for field in ("body_sha256", "paper_document_sha256", "markdown_sha256"))


def validate_analysis_state(state):
    if not isinstance(state, dict) or state.get("schema_version") != STATE_SCHEMA or not isinstance(state.get("records"), dict):
        raise ValueError("Invalid paper analysis state schema")
    for key, record in state["records"].items():
        pid, version = record["id"], record.get("version")
        if (normalize_id(pid) != (pid, None)
                or (version is not None and (type(version) is not int or version < 1))
                or key != analysis_key(pid, version) or not hashes_valid(record.get("content_hashes"))):
            raise ValueError(f"Invalid analysis state record for {key}")
        attempt = record.get("latest_attempt")
        if attempt is not None and (not isinstance(attempt, dict) or attempt.get("status") not in STATES):
            raise ValueError(f"Invalid analysis attempt for {key}")
        if attempt and attempt["status"] == "parsed" and (version is None or not parsed_hashes_valid(attempt)):
            raise ValueError(f"Invalid parsed attempt for {key}")
        successes = record.get("success_history", [])
        if not isinstance(successes, list):
            raise ValueError(f"Invalid analysis success history for {key}")
        if record.get("last_success") is not None:
            successes = [*successes, record["last_success"]]
        for result in successes:
            if (not isinstance(result, dict) or result.get("status") not in SUCCESS_DEPTH
                    or not hashes_valid(result.get("content_hashes", record["content_hashes"]))
                    or (result["status"] == "parsed" and (version is None or not parsed_hashes_valid(result)))
                    or (result["status"] in {"l2_completed", "l3_completed"}
                        and (version is None or not valid_hash(result.get("body_sha256"))))):
                raise ValueError(f"Invalid analysis success for {key}")
    return state


def completion_depth(state, target):
    if target["version"] is None:
        return 0
    record = state["records"].get(analysis_key(target["id"], target["version"]), {})
    return max((SUCCESS_DEPTH.get(success.get("status"), 0)
                for success in [record.get("last_success") or {}, *record.get("success_history", [])]
                if success.get("content_hashes", record.get("content_hashes")) == target["content_hashes"]
                and valid_hash(success.get("body_sha256"))), default=0)


def record_attempt(state, target, status, *, observed_at=None, details=None):
    """Write acquisition or validated parsing status without replacing a stronger completion."""
    if status not in {"planned", "fetching", "acquired", "acquisition_failed", "parsed"}:
        raise ValueError("This stage can only record acquisition or parsing status")
    pid, version, hashes = (target[field] for field in ("id", "version", "content_hashes"))
    if status == "parsed" and (version is None or not parsed_hashes_valid(details or {})):
        raise ValueError("Parsed status requires a version and validated document hashes")
    key = analysis_key(pid, version)
    record = state["records"].setdefault(key, {"id": pid, "version": version, "content_hashes": hashes,
                                                "latest_attempt": None, "last_success": None})
    result = {"status": status, "observed_at": observed_at, "content_hashes": hashes, **(details or {})}
    result["status"] = status
    result["content_hashes"] = hashes
    record["latest_attempt"] = result
    previous = record.get("last_success")
    if status in {"acquired", "parsed"} and (not previous or SUCCESS_DEPTH[status] >= SUCCESS_DEPTH[previous["status"]]):
        if previous and previous.get("content_hashes", record["content_hashes"]) != hashes:
            success = {**previous, "content_hashes": previous.get("content_hashes", record["content_hashes"])}
            record.setdefault("success_history", []).append(success)
        record["last_success"] = result
    return record


def archive_candidates(archives, rolling_state, analysis_date):
    by_id = defaultdict(list)
    first = {}
    for row in archives["papers"]:
        announced = row["announcement_date"]
        if announced > analysis_date:
            continue
        pid = row["id"]
        by_id[pid].append(row)
        if row["announcement_type"] in NEW:
            first[pid] = min(first.get(pid, announced), announced)
    for pid, row in rolling_state["papers"].items():
        earliest = row["archive"].get("first_eligible_date")
        if earliest and earliest <= analysis_date and pid in by_id:
            day(earliest)
            first[pid] = min(first.get(pid, earliest), earliest)
    return by_id, first


def screening_inputs(inputs):
    if inputs is None:
        return None
    by_id = {}
    for input_row in inputs:
        pid, embedded = normalize_id(input_row["id"])
        if pid in by_id or not hashes_valid(input_row):
            raise ValueError(f"Duplicate or malformed original screening input for {pid}")
        version = input_row.get("version", embedded)
        if version is not None and (type(version) is not int or version < 1 or embedded not in {None, version}):
            raise ValueError(f"Invalid original screening version for {pid}")
        by_id[pid] = (content_hashes(input_row), version)
    return by_id


def lookup_screened_archive(rows, *, announced, hashes, version):
    if not hashes or not announced:
        return None, "screening_content_unconfirmed"
    possible = {
        row["version"]: row for row in rows
        if row["announcement_date"] == announced and row["announcement_type"] in NEW
        and row["content_hashes"] == hashes and (version is None or row["version"] in {None, version})
    }
    if not possible:
        return None, "screening_archive_mismatch"
    if version is not None and version in possible:
        return {**possible[version], "version_source": "archive"}, None
    if len(possible) > 1:
        return None, "ambiguous_archive_version"
    row = next(iter(possible.values()))
    return {**row, "version": row["version"] or version,
            "version_source": "archive" if row["version"] else "bound_screening_metadata" if version else None}, None


def collect_priority_candidates(priorities, priority_inputs, by_id, first, rolling_state, *, verified_signal_run_id):
    candidates, hard_excluded, skipped = defaultdict(list), set(), []
    if priority_inputs is None:
        priority_inputs = [None] * len(priorities)
    if len(priority_inputs) != len(priorities):
        raise ValueError("priority_inputs must correspond one-to-one with C6 results")
    for priority, inputs in zip(priorities, priority_inputs):
        if priority.get("schema_version") != PRIORITY_SCHEMA:
            raise ValueError("Expected paper-priority-v1 priorities")
        source_hashes = screening_inputs(inputs)
        positions = {}
        for group, queue in QUEUES.items():
            for entry in priority[queue]:
                pid, _ = normalize_id(entry["id"])
                position = entry["position"]
                if pid in positions or type(position) is not int or position < 1:
                    raise ValueError(f"Invalid C6 queue position for {pid}")
                positions[pid] = (group, position)
        seen = set()
        for item in priority["paper_priorities"]:
            pid, _ = normalize_id(item["id"])
            if pid in seen:
                raise ValueError(f"Duplicate C6 paper {pid}")
            seen.add(pid)
            screening = item.get("screening")
            if item.get("screening_status") != "valid" or screening_status(screening) != "valid":
                skipped.append({"id": pid, "reason": "invalid_or_missing_screening"})
                continue
            if normalize_id(screening["id"])[0] != pid:
                raise ValueError(f"C6 screening ID mismatch for {pid}")
            if screening["decision"] == "hard_excluded":
                hard_excluded.add(pid)
            known = rolling_state["papers"].get(pid, {}).get("archive", {})
            if source_hashes is not None:
                hashes, version = source_hashes.get(pid, (None, None))
            elif (verified_signal_run_id and verified_signal_run_id == rolling_state.get("last_run_id")
                  and priority.get("input_provenance", {}).get("signals", {}).get("run_id") == verified_signal_run_id
                  and item.get("signal_match") == "matched" and hashes_valid(known)):
                hashes, version = content_hashes(known), known.get("archive_version")
            else:
                hashes, version = None, None
            if hashes is not None and sha(screening["title"].encode()) != hashes["title_sha256"]:
                skipped.append({"id": pid, "reason": "screening_title_hash_mismatch"})
                continue
            _, embedded_version = normalize_id(screening["id"])
            explicit = screening.get("version", embedded_version)
            if explicit is not None and (type(explicit) is not int or explicit < 1 or version not in {None, explicit}):
                skipped.append({"id": pid, "reason": "screening_version_mismatch"})
                continue
            if (version is None and hashes == content_hashes(known)
                    and screening.get("announcement_date") == known.get("latest_eligible_date")):
                archive_version = known.get("archive_version")
                if type(archive_version) is int and archive_version > 0:
                    version = archive_version
            archived, error = lookup_screened_archive(by_id.get(pid, ()), announced=screening.get("announcement_date"),
                                                      hashes=hashes, version=explicit or version)
            if error:
                skipped.append({"id": pid, "reason": error})
                continue
            category = screening["category"]
            group = category if category in {"A", "B"} else "supplementary"
            queue_group, position = positions.get(pid, (group, None))
            if queue_group != group:
                raise ValueError(f"C6 queue and screening category differ for {pid}")
            candidates[pid].append({
                **archived,
                "first_known_eligible_announcement": first.get(pid),
                "announcement_evidence": "earliest_seen_in_available_archives_and_rolling_state",
                "screening": deepcopy(screening),
                "screening_status": "valid",
                "relevance": screening["relevance"],
                "inspiration": screening["inspiration"],
                "category": category,
                "decision": screening["decision"],
                "c6_queue": queue_group if position is not None else None,
                "c6_position": position,
                "c6_input_order": item.get("input_order"),
                "c6_ranking_key": deepcopy(item.get("ranking_key")),
                "c6_evaluation_at": priority.get("evaluation_at"),
                "c6_filter_run_id": priority.get("input_provenance", {}).get("filter", {}).get("run_id"),
                "attention_level": item.get("attention_level", 0),
                "resource_level": item.get("resource_level", 0),
                "group": group,
            })
    return candidates, hard_excluded, skipped


def c6_order(row):
    return row["c6_position"] is None, row["c6_position"] or 0, row["id"]


def history_order(row):
    r, t = row["relevance"], row["inspiration"]
    group = row["group"]
    return (
        -row["history_trigger_level"], GROUP[group], row["c6_position"] is None,
        row["c6_position"] or 0,
        -(r if group == "A" else t if group == "B" else max(r, t)),
        -(t if group == "A" else r),
        -day(row["first_known_eligible_announcement"]).toordinal(), row["id"],
    )


def history_triggers(row, rolling_state, events, evaluation_at):
    pid = row["id"]
    latest = rolling_state.get("last_run_id")
    run = rolling_state.get("runs", {}).get(latest, {})
    tracked = rolling_state["papers"].get(pid, {})
    archive = tracked.get("archive", {})
    # Never use rolling observations of a different version or different screening content.
    if (not tracked or archive.get("archive_version") != row["version"]
            or content_hashes(archive) != row["content_hashes"]):
        return 0, []
    relevant = []
    repositories, facts = {}, {}
    started = timestamp(run.get("started_at"))
    if evaluation_at and started:
        facts, rows, _ = paper_observations(pid, tracked, rolling_state, Observations(evaluation_at, started, 48.0))
        repositories = {repo["key"]: repo for repo in rows if not repo["exclusion_reasons"]}
    for event in events:
        kind = event["event_type"]
        event_repo = event.get("repository_id")
        current, previous = event.get("current"), event.get("previous")
        if event["run_id"] != latest or (evaluation_at and timestamp(event["observed_at"]) > evaluation_at):
            continue
        if event.get("paper_id") != pid and (event.get("paper_id") or event_repo not in repositories):
            continue
        if kind in {"alphaxiv_hot_entered", "radar_picks_entered"}:
            if previous is False and current is True and not event.get("initial_observation"):
                relevant.append((2, kind, event))
        elif kind in {"model_discovered", "dataset_discovered"} and run.get("previous_run_id"):
            if any(link["normalized_url"] == current and link["type"] == kind.removesuffix("_discovered")
                   for link in tracked.get("resource_links", ())):
                relevant.append((1, "new_" + kind.removesuffix("_discovered") + "_candidate", event))
        elif kind == "github_association_changed" and event_repo in repositories and isinstance(current, dict):
            old = previous if isinstance(previous, dict) else {}
            if (current.get("association_status") == "verified" and current.get("role") == "paper_implementation_candidate"
                    and not (old.get("association_status") == "verified" and old.get("role") == "paper_implementation_candidate")):
                relevant.append((2, "new_verified_implementation_candidate", event))
        elif kind == "github_repository_discovered" and event_repo in repositories and run.get("previous_run_id"):
            relevant.append((2, "new_verified_implementation_candidate", event))
        elif kind == "github_repository_accessible" and event_repo in repositories:
            if previous == "inaccessible" and current == "accessible" and not event.get("initial_observation"):
                relevant.append((2, "implementation_candidate_became_accessible", event))
        elif kind in {"hf_upvotes_changed", "github_stars_changed"} and not event.get("initial_observation"):
            if type(previous) is int and type(current) is int and current > previous:
                defaults = RankingConfig()
                fact = facts.get("hf_upvotes_delta_7d", {}) if kind == "hf_upvotes_changed" else (
                    repositories.get(event_repo, {}).get("stars_delta_7d", {})
                )
                minimum = defaults.upvotes_delta_strong if kind == "hf_upvotes_changed" else defaults.stars_delta_strong
                if (fact.get("validity") == "observed" and fact["value"] >= minimum
                        and fact.get("current_value") == current and fact.get("span_days", 0) >= 7):
                    relevant.append((2, "strong_confirmed_7d_growth", event))
    reasons = [{"reason": reason, "observed_at": event["observed_at"], "event_id": event.get("event_id"),
                "event_type": event["event_type"], "source": event.get("source"),
                "previous": event.get("previous"), "current": event.get("current")}
               for _, reason, event in relevant]
    return max((level for level, _, _ in relevant), default=0), reasons


def manual_candidates(manual, by_id, candidates, hard_excluded, first, analysis_date):
    selected = []
    seen = set()
    for entry in manual:
        pid, embedded = normalize_id(entry["id"])
        version = entry.get("version", embedded)
        depth = entry.get("depth")
        override = entry.get("override_exclusion", False)
        if (type(version) is not int or version < 1 or embedded not in {None, version}
                or type(depth) is not int or depth not in {2, 3} or type(override) is not bool or pid in seen):
            raise ValueError("Manual entries require distinct IDs, an exact positive version and depth 2 or 3")
        seen.add(pid)
        choices = [row for row in candidates.get(pid, ()) if row["version"] == version]
        ranked = max(choices, key=candidate_preference, default=None)
        if ((ranked and ranked["decision"] == "hard_excluded") or (not ranked and pid in hard_excluded)) and not override:
            raise ValueError(f"Explicit override_exclusion is required for {pid}")
        if not ranked:
            archived = [row for row in by_id.get(pid, ()) if row["version"] == version]
            signatures = {tuple(row["content_hashes"].values()) for row in archived}
            if len(signatures) != 1:
                raise ValueError(f"Manual version missing or ambiguous in the pinned archive for {pid}")
            ranked = {
                **max(archived, key=lambda row: row["announcement_date"]),
                "first_known_eligible_announcement": first.get(pid),
                "announcement_evidence": "earliest_seen_in_available_archives_and_rolling_state",
                "screening": None, "screening_status": "manual_override", "relevance": None,
                "inspiration": None, "category": None, "decision": None, "c6_queue": None, "c6_position": None,
                "c6_ranking_key": None, "c6_evaluation_at": None, "c6_filter_run_id": None, "group": None,
            }
        source = ranked["group"] if first.get(pid) == analysis_date else "history" if first.get(pid) else None
        if source == "supplementary" and ranked["decision"] == "hard_excluded":
            source = None
        selected.append({**ranked, "manual_override": True, "override_exclusion": override,
                         "requested_depth": depth, "source": source})
    return selected


def candidate_preference(row):
    observed = timestamp(row.get("c6_evaluation_at"))
    return (row["version"] or 0, row["announcement_date"], observed.timestamp() if observed else 0,
            row.get("c6_filter_run_id") or "")


def choose_quota(quotas, preferred):
    if preferred in quotas and quotas[preferred] > 0:
        return preferred
    return next((key for key, count in quotas.items() if count), None)


def build_plan(priorities, archives, rolling_state, analysis_date, *, config=ScheduleConfig(), prior_state=None,
               manual=(), priority_inputs=None, extended=False, verified_signal_run_id=None,
               signal_evaluation_at=None):
    """Schedule bounded L2 and L3 work without acquiring or analyzing a paper."""
    today = day(analysis_date)
    if analysis_date not in archives["files"]:
        raise ValueError("The analysis_date must be present in the pinned archives")
    if rolling_state.get("schema_version") != ROLLING_SCHEMA:
        raise ValueError("Expected rolling-paper-signals-v1 state")
    prior = validate_analysis_state(prior_state) if prior_state is not None else empty_analysis_state()
    by_id, first = archive_candidates(archives, rolling_state, analysis_date)
    candidates, hard_excluded, skipped = collect_priority_candidates(
        priorities, priority_inputs, by_id, first, rolling_state, verified_signal_run_id=verified_signal_run_id,
    )
    manual_rows = manual_candidates(manual, by_id, candidates, hard_excluded, first, analysis_date)
    if len(manual_rows) > sum(config.l2_quotas.values()) + sum(config.l3_quotas.values()):
        raise ValueError("Manual analysis exceeds capacity")
    version_sets = defaultdict(set)
    for record in prior["records"].values():
        if record["version"] is not None:
            version_sets[record["id"]].add(record["version"])
    latest = rolling_state.get("last_run_id")
    events = [event for event in rolling_state.get("events", ()) if event["run_id"] == latest]
    if signal_evaluation_at is None:
        dates = [timestamp(priority.get("evaluation_at")) for priority in priorities]
        evaluation_at = max((value for value in dates if value is not None), default=None)
    else:
        evaluation_at = timestamp(signal_evaluation_at)
        if evaluation_at is None:
            raise ValueError("signal_evaluation_at must have a timezone")
    rows = []
    for pid, versions in sorted(candidates.items()):
        row = max(versions, key=candidate_preference)
        if row["decision"] == "hard_excluded":
            continue
        first_known = row["first_known_eligible_announcement"]
        if first_known is None:
            continue
        if first_known == analysis_date:
            if (row["announcement_date"] != analysis_date or row["announcement_type"] not in {"new", "cross"}
                    or row["c6_position"] is None):
                continue
            rows.append({**row, "source": row["group"], "history_trigger_level": 0, "history_triggers": []})
        elif today - timedelta(days=config.history_days) <= day(first_known) < today:
            level, reasons = history_triggers(row, rolling_state, events, evaluation_at)
            if level or (row["category"] in {"A", "B"} and row["c6_position"] is not None):
                rows.append({**row, "source": "history", "history_trigger_level": level, "history_triggers": reasons})
    by_source = {source: sorted((row for row in rows if row["source"] == source),
                               key=history_order if source == "history" else c6_order)
                 for source in (*QUEUES, "history")}

    l2, l3, used_l2, used_l3 = [], [], set(), set()
    quota2, quota3 = config.l2_quotas, config.l3_quotas

    def add(row, depth, quota, reason, fill=None):
        remaining, used, queue = (quota2, used_l2, l2) if depth == 2 else (quota3, used_l3, l3)
        remaining[quota] -= 1
        used.add(row["id"])
        earlier = sorted(version_sets[row["id"]] - {row["version"]})
        queue.append({
            "manual_override": False, **row, "depth": depth, "original_quota": quota,
            "selection_reason": reason, "refill_reason": fill,
            "version_changed": row["version"] is not None and row["version"] not in version_sets[row["id"]] and bool(earlier),
            "prior_versions": earlier, "version_status": "version_unresolved" if row["version"] is None else "pinned",
        })

    for row in manual_rows:
        completed = completion_depth(prior, row)
        if completed >= row["requested_depth"]:
            skipped.append({"id": row["id"], "reason": "manual_target_already_completed"})
            continue
        if completed < 2:
            quota = choose_quota(quota2, row["source"])
            if quota is None:
                raise ValueError("Manual selections exceed the L2 budget")
            add(row, 2, quota, "manual_override",
                "manual_override_uses_available_slot" if row["source"] != quota else None)
        if row["requested_depth"] == 3:
            quota = choose_quota(quota3, row["category"])
            if quota is None:
                raise ValueError("Manual selections exceed the L3 budget")
            add(row, 3, quota, "manual_override",
                "manual_override_uses_available_slot" if row["category"] != quota else None)

    manual_ids = {row["id"] for row in manual_rows}
    eligible_l2 = {source: [row for row in pool if row["id"] not in manual_ids and completion_depth(prior, row) < 2]
                   for source, pool in by_source.items()}

    def l2_reason(row):
        if row["source"] != "history":
            return "announcement_day_c6_queue"
        return "new_historical_signal" if row["history_trigger_level"] else "previous_ab_l2_incomplete"

    for source in quota2:
        for row in eligible_l2[source][:quota2[source]]:
            add(row, 2, source, l2_reason(row))
    overflow = (row for source in (*QUEUES, "history") for row in eligible_l2[source] if row["id"] not in used_l2)
    for quota in quota2:
        for _ in range(quota2[quota]):
            row = next(overflow, None)
            if row is None:
                break
            add(row, 2, quota, l2_reason(row), f"{quota}_quota_unfilled")

    upgrade_pool = {row["id"]: row for row in rows if completion_depth(prior, row) == 2}
    upgrade_pool.update({row["id"]: row for row in l2})
    upgrade_pool = [row for row in upgrade_pool.values() if row.get("category") in {"A", "B"}
                    and row["id"] not in manual_ids and completion_depth(prior, row) < 3]

    def l3_order(row):
        return (row["source"] == "history", *c6_order(row))

    for group in ("A", "B"):
        pool = sorted((row for row in upgrade_pool if row["category"] == group), key=l3_order)
        for row in pool[:quota3[group]]:
            reason = "existing_l2_upgrade" if row["id"] not in used_l2 else "planned_l2_upgrade"
            add(row, 3, group, reason)
    if quota3["B"]:
        overflow_a = sorted((row for row in upgrade_pool if row["category"] == "A" and row["id"] not in used_l3),
                            key=l3_order)
        for row in overflow_a[:quota3["B"]]:
            reason = "existing_l2_upgrade" if row["id"] not in used_l2 else "planned_l2_upgrade"
            add(row, 3, "B", reason, "B_l3_quota_unfilled")

    plan = {
        "schema_version": PLAN_SCHEMA,
        "analysis_date": analysis_date,
        "config": asdict(config),
        "archive_files": archives["files"],
        "announcement_history_complete": False,
        "announcement_uncertainty": "Earlier unarchived announcements cannot be ruled out",
        "ranking_policy": {
            "historical": "trigger_level_then_A_B_supplementary_then_existing_C6_order_then_announcement_and_id",
            "l2_refill": "A_then_B_then_supplementary_then_history",
            "l3": "select_from_validated_l2_reassessment_results",
            "l3_preview": "prefer_announcement_day_A4_B1_by_default_then_fill_unused_B_with_A",
        },
        "l2": l2, "l3": l3, "l3_status": "preview_pending_l2",
        "allocations": {level: {"quota": quotas, "unused": remaining,
                                "selected_by_source": dict(Counter(row.get("source") or "manual" for row in entries)),
                                "selected_by_original_quota": dict(Counter(row["original_quota"] for row in entries)),
                                "refilled": sum(row["refill_reason"] is not None for row in entries)}
                        for level, quotas, remaining, entries in (
                            ("l2", config.l2_quotas, quota2, l2), ("l3", config.l3_quotas, quota3, l3),
                        )},
        "diagnostics": {
            "history_without_valid_screening": sum(pid not in candidates for pid in rolling_state["papers"]),
            "skipped_inputs": skipped,
            "already_completed_l2": sorted(row["id"] for row in rows if completion_depth(prior, row) >= 2),
        },
    }
    if extended:
        # Compare the full fixed C6 cohort regardless of prior acquisition. The runner decides what is reusable.
        population = {}
        for pid, versions in sorted(candidates.items()):
            row = max(versions, key=candidate_preference)
            if (row["announcement_date"] == analysis_date and row["c6_position"] is not None
                    and row["decision"] != "hard_excluded"):
                population[pid] = row
        prefix = [population.pop(row["id"]) for row in l2 if row["id"] in population
                  and population[row["id"]]["version"] == row["version"]]
        remainder = sorted(population.values(), key=lambda row: (GROUP[row["group"]], *c6_order(row)))
        plan["extended_targets"] = prefix + remainder
    return plan
