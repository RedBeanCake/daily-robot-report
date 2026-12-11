"""Read field-level observations from rolling state without refreshing providers."""
from collections import defaultdict
from datetime import timedelta

import paper_signal_history as history
from paper_signal_sources.resources import github_key

EFFECTIVE = {"observed", "carried_forward"}
SIGNALS = ("hf_upvotes", "alphaxiv_member", "alphaxiv_rank", "radar_curated", "radar_picks",
           "radar_rating", "github_stars", "github_stars_delta_7d", "hf_upvotes_delta_7d")
EVENT_TYPES = {"github_repository_discovered", "model_discovered", "dataset_discovered",
               "github_repository_accessible"}


def timestamp(value):
    try:
        return history.utc_time(value)
    except (TypeError, ValueError):
        return None


def count(value):
    return type(value) is int and value >= 0


def member(value):
    return type(value) is bool


class Observations:
    def __init__(self, evaluation_at, started_at, freshness_hours):
        self.now = evaluation_at
        self.started = started_at
        self.ttl = timedelta(hours=freshness_hours)

    def fact(self, source, value=None, at=None, *, valid=True, not_found=False, **extra):
        time = timestamp(at)
        if not valid or time is None:
            validity, reason = "unknown", "missing_value_or_field_observation_time"
        elif time > self.now:
            validity, reason = "unknown", "observation_after_evaluation"
        elif self.now - time > self.ttl:
            validity, reason = "stale", "observation_exceeds_freshness_window"
        elif not_found:
            validity, reason = "not_found", "confirmed_absence"
        elif time < self.started:
            validity, reason = "carried_forward", "valid_observation_from_before_this_refresh"
        else:
            validity, reason = "observed", "valid_observation_from_this_refresh"
        return {"source": source, "value": value, "observed_at": at, "validity": validity,
                "validity_reason": reason, **extra}

    def field(self, slot, key, source, valid, *, absence=()):
        value = slot.get("last_known_value", {}).get(key)
        return self.fact(source, value, slot.get("field_observed_at", {}).get(key),
                         valid=valid(value), not_found=value in absence,
                         last_attempt_status=slot.get("last_attempt_status"))

    def delta(self, observation, samples, source):
        value, at = observation["value"], observation["observed_at"]
        observed_at = timestamp(at)
        if not count(value) or observed_at is None or observed_at > self.now:
            return self.fact(source, valid=False, current_value=value, previous_value=None, span_days=None,
                             current_observed_at=at, previous_observed_at=None, delta=None)
        # Recompute to retain the C5-C baseline selection and elapsed time at this evaluation.
        latest = {"value": value, "observed_at": at}
        delta = history.heat_delta(samples, self.now, 7, latest)
        return self.fact(source, delta["delta"], at, valid=delta["delta"] is not None,
                         **{**delta, "stale": observation["validity"] == "stale"})


def hot_feed_signals(slot, obs):
    known = slot.get("last_known_value", {})
    coverage = slot.get("last_feed_coverage", {})
    membership = obs.field(slot, "in_hot_feed", "alphaxiv", member, absence=(False,))
    position = obs.field(slot, "current_rank", "alphaxiv", lambda n: type(n) is int and n > 0)
    scope = known.get("scope")
    returned = known.get("returned_count")
    member_at = timestamp(membership["observed_at"])
    comparable = (
        membership["value"] is True and membership["validity"] in EFFECTIVE
        and position["validity"] in EFFECTIVE and member_at == timestamp(position["observed_at"])
        and member_at == timestamp(coverage.get("observed_at"))
        and isinstance(scope, list) and len(scope) == 2 and all(type(n) is int and n > 0 for n in scope)
        and scope == known.get("rank_scope") == [coverage.get("requested_limit"), coverage.get("feed_window_days")]
        and type(returned) is int and position["value"] <= returned == coverage.get("actual_returned_count")
        and known.get("last_rank_comparable") is True and coverage.get("feed_complete") is True
        and coverage.get("position_valid") is True and coverage.get("rank_comparable") is True
    )
    position.update(comparable=comparable, scope=scope, returned_count=returned,
                    position_kind="one_based_returned_list_position", feed_coverage=coverage)
    return membership, position


def repository_observations(paper, state, obs):
    candidates = []
    memberships = defaultdict(list)
    for key, association in sorted(paper["associations"].items()):
        repo = state["repositories"][key]
        rid = repo.get("repository_id")
        meta = repo["metadata"]
        access = obs.field(meta, "status", "github", lambda v: v in ("accessible", "inaccessible"),
                           absence=("inaccessible",))
        stars = obs.field(meta, "stars", "github", count)
        gain = obs.delta(stars, state["heat_history"]["github_stars"].get(key, {}), "github")
        exclusions = []
        if association.get("association_status") != "verified":
            exclusions.append("association_" + (association.get("association_status") or "unknown"))
        if association.get("role") != "paper_implementation_candidate":
            exclusions.append("role_" + (association.get("role") or "unknown"))
        association_at = timestamp(association.get("observed_at"))
        if association_at and association_at > obs.now:
            exclusions.append("association_after_evaluation")
        if not count(rid) or rid == 0:
            exclusions.append("missing_stable_repository_id")
        if access["validity"] not in EFFECTIVE or access["value"] != "accessible":
            exclusions.append("access_" + access["validity"])
        if stars["validity"] not in EFFECTIVE:
            exclusions.append("stars_" + stars["validity"])
        candidate = {"key": key, "repository": repo["key"], "repository_id": rid,
                     "association": association, "access": access, "stars": stars,
                     "stars_delta_7d": gain, "exclusion_reasons": exclusions}
        candidates.append(candidate)
        if not exclusions:
            memberships[rid].append(candidate)
    for aliases in memberships.values():
        aliases.sort(key=lambda row: (timestamp(row["stars"]["observed_at"]), row["key"]), reverse=True)
        for duplicate in aliases[1:]:
            duplicate["exclusion_reasons"].append("duplicate_repository_id")
    eligible = [row for row in candidates if not row["exclusion_reasons"]]

    def strongest(field):
        available = [row for row in eligible if row[field]["validity"] in EFFECTIVE]
        best = min(available, key=lambda row: (-row[field]["value"], row["repository_id"], row["key"]),
                   default=None)
        if best is None:
            extra = {"delta": None, "span_days": None} if field == "stars_delta_7d" else {}
            return obs.fact("github", valid=False, eligibility_reason="no_eligible_repository_observation", **extra)
        return {**best[field], "repository_id": best["repository_id"], "repository": best["repository"],
                "association_evidence": best["association"].get("evidence", []),
                "availability_observed_at": best["access"]["observed_at"]}
    return candidates, eligible, strongest("stars"), strongest("stars_delta_7d")


def empty_resources():
    return {key: [] for key in ("verified_implementation_candidates", "unverified_code_candidates",
                                "project_pages", "model_candidates", "dataset_candidates",
                                "unavailable_repositories", "pending_associations", "venue_claims")}


def paper_observations(pid, paper, state, obs):
    hf = paper["providers"].get("huggingface", {})
    upvotes = obs.field(hf, "upvotes", "huggingface", count)
    fallback = paper["providers"].get("hf_paper_info", {})
    if upvotes["validity"] == "unknown" and upvotes["value"] is None:
        existence = obs.field(fallback, "found", "huggingface", member, absence=(False,))
        if existence["validity"] == "not_found":
            upvotes = {**existence, "value": None, "lookup": "paper_info"}
    hf_gain = obs.delta(upvotes, state["heat_history"]["hf_upvotes"].get(pid, {}), "huggingface")
    membership, position = hot_feed_signals(paper["providers"].get("alphaxiv", {}), obs)
    radar = paper["providers"].get("radar", {})
    curated = obs.field(radar, "in_curated", "radar", member, absence=(False,))
    picks = obs.field(radar, "in_recent_picks", "radar", member, absence=(False,))
    rating = obs.field(radar, "rating", "radar", count)
    rating["current_curated"] = curated["validity"] in EFFECTIVE and curated["value"] is True
    repositories, eligible, stars, stars_gain = repository_observations(paper, state, obs)
    resources = empty_resources()
    resources["verified_implementation_candidates"] = [r["key"] for r in eligible]
    resources["unverified_code_candidates"] = [{"repository_key": r["key"]} for r in repositories
        if r["association"].get("association_status") in {"unverified", "unknown", None}]
    resources["unavailable_repositories"] = [r["key"] for r in repositories if r["access"]["value"] == "inaccessible"]
    resources["pending_associations"] = [r["key"] for r in repositories
        if r["association"].get("association_status") == "pending_revalidation"]
    for link in paper["resource_links"]:
        if link["type"] == "github_repository":
            alias = github_key(link["normalized_url"])
            if state["repository_aliases"].get(alias) not in paper["associations"]:
                resources["unverified_code_candidates"].append({"resource_link": link})
        kinds = {link["type"]} | {item.get("candidate_resource_type") for item in link["evidence"]}
        for kind, field in (("project", "project_pages"), ("model", "model_candidates"), ("dataset", "dataset_candidates")):
            if kind in kinds:
                resources[field].append(link)
    venue = obs.field(paper["providers"].get("arxiv", {}), "venue_claim", "arxiv", lambda v: isinstance(v, dict))
    if venue["value"] is not None:
        resources["venue_claims"].append(venue)
    facts = dict(zip(SIGNALS, (upvotes, membership, position, curated, picks, rating, stars, stars_gain, hf_gain)))
    return facts, repositories, resources


def resource_events(state, summary, evaluation_at):
    by_paper, by_repository = defaultdict(list), defaultdict(list)
    for event in state["events"]:
        if (event["run_id"] != summary["run_id"] or event["event_type"] not in EVENT_TYPES
                or history.utc_time(event["observed_at"]) > evaluation_at):
            continue
        event = {**event, "initial_refresh": summary.get("previous_run_id") is None}
        if event.get("paper_id"):
            by_paper[event["paper_id"]].append(event)
        elif event.get("repository_id"):
            by_repository[event["repository_id"]].append(event)
    return by_paper, by_repository


def resource_observations(paper, obs):
    arxiv = obs.field(paper["providers"].get("arxiv", {}), "observed_version", "arxiv",
                      lambda value: type(value) is int and value > 0)
    pages = {
        url: obs.field(slot, "status", "project_page", lambda status: status in {"parsed", "no_resources"})
        for url, slot in sorted(paper["project_pages"].items())
    }
    return {"arxiv": arxiv, "project_page": pages}
