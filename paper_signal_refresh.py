"""Roll forward archived paper signals using the existing bounded providers."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from itertools import zip_longest
import json
import math
import os
from pathlib import Path
import re
import time
from uuid import uuid4

import paper_signal_history as history
from paper_signal_sources import alphaxiv, arxiv, github, huggingface, project_page, radar
from paper_signal_sources.http_utils import HttpBudget, utc_now
from paper_signal_sources.resources import github_key, text_links
from paper_signals import Config as SignalConfig, PROVIDERS, redact

TERMINAL_SKIP = {"budget_exhausted", "provider_stopped", "not_checked", "page_limit"}
OUTCOMES = ("queried", "success", "failure", "partial", "not_due", "budget_skipped", "provider_skipped",
            "valid", "carried_forward")
EXTERNAL_ASSOCIATION_ROLES = {"third_party", "dependency", "reference", "base_model"}


def adverse_association_evidence(item):
    return (item.get("paper_match") == "conflicting_arxiv_id"
            or item.get("link_role_hint") in EXTERNAL_ASSOCIATION_ROLES
            or item.get("resource_role") in EXTERNAL_ASSOCIATION_ROLES)


def significant_association_evidence(evidence):
    """Key evidence by what it says and where it came from, independent of collection time."""
    items = {}
    for item in evidence:
        if (adverse_association_evidence(item) or item.get("link_role_hint") in {"code", "official_code"}
                or item.get("paper_match") in {"citation_arxiv_id", "page_title_match"}):
            facts = {key: item[key] for key in ("source", "url", "project_page_url", "paper_match",
                                               "link_role_hint", "resource_role") if key in item}
            items.setdefault(history.sha(json.dumps(facts, sort_keys=True).encode()), item)
    return items


@dataclass(frozen=True)
class RefreshConfig:
    active_window_days: int = 30
    hf_lookback_days: int = 21
    heat_history_days: int = 45
    resource_recheck_days: int = 7
    heat_delta_days: int = 7
    github_refresh_days: int = 1
    max_requests: int = 1000
    max_runtime_seconds: float = 900.0
    request_timeout_seconds: float = 15.0
    max_workers: int = 5
    hf_paper_limit: int = 300
    github_repository_limit: int = 200
    github_readme_limit: int = 50
    project_page_limit: int = 100
    providers: tuple = PROVIDERS

    def __post_init__(self):
        SignalConfig(hf_lookback_days=self.hf_lookback_days, max_requests=self.max_requests,
                     max_runtime_seconds=self.max_runtime_seconds, request_timeout_seconds=self.request_timeout_seconds,
                     max_workers=self.max_workers, providers=self.providers)
        for key, minimum, maximum in (
            ("active_window_days", 1, 365), ("heat_history_days", 1, 365), ("resource_recheck_days", 1, 90),
            ("heat_delta_days", 1, 90), ("github_refresh_days", 0, 30), ("hf_paper_limit", 0, 300),
            ("github_repository_limit", 0, 250), ("github_readme_limit", 0, 250),
            ("project_page_limit", 0, project_page.PAGE_CAP),
        ):
            value = getattr(self, key)
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"{key} must be an integer in [{minimum}, {maximum}]")


def task_order(jobs, *, fresh_first=True):
    """Interleave newly due and historical objects so repeated arrivals do not starve old work."""
    fresh = sorted(key for key, last_at in jobs.items() if not last_at)
    old = [key for _, key in sorted((last_at, key) for key, last_at in jobs.items() if last_at)]
    queues = (fresh, old) if fresh_first else (old, fresh)
    return [key for pair in zip_longest(*queues) for key in pair if key is not None]


class Refresh:
    def __init__(self, state, active, config, run_id, budget, clock, today, project_client_factory, github_token, alpha_key):
        self.state, self.active, self.config = state, active, config
        self.run_id, self.budget, self.clock = run_id, budget, clock
        self.today = today
        self.project_client_factory = project_client_factory
        self.tasks = defaultdict(Counter)
        self.task_results = defaultdict(dict)
        self.details = {}
        self.feed_requests = Counter()
        self.resource_counts = Counter()
        self.new_link_types = defaultdict(set)
        self.hf_upvote_samples = defaultdict(dict)
        self.clients = {
            "arxiv": budget.source("arxiv", "export.arxiv.org", max(3, 3 * math.ceil(len(active) / 50)), interval=3),
            "huggingface": budget.source("huggingface", "huggingface.co", 350),
            "alphaxiv": budget.source("alphaxiv", "api.alphaxiv.org", 10, alpha_key),
            "radar": budget.source("radar", radar.HOST, 10, redirect_hosts=(radar.LEGACY_HOST,)),
            "github": budget.source("github", "api.github.com", 250, github_token),
        }

    def paper_slot(self, pid, provider):
        return self.state["papers"][pid]["providers"].setdefault(provider, history.new_slot())

    def due(self, slot, days):
        checked = slot["last_attempt_at"] or slot["last_successful_observation_at"] or slot.get("archive_initialized_at")
        return not checked or (self.today - history.utc_time(checked).date()).days >= days

    def schedule(self, jobs):
        return task_order(jobs, fresh_first=len(self.state["runs"]) % 2 == 1)

    def event(self, name, at, source, previous, current, **subject):
        history.emit(self.state, self.run_id, name, at, source, previous, current,
                     initial=previous is None, **subject)

    def add_links(self, pid, links, at):
        paper = self.state["papers"][pid]
        paper["resource_links"], fresh = history.merge_resources(paper["resource_links"], links)
        for link in fresh:
            kind = link["type"]
            self.resource_counts["new_resources"] += 1
            self.new_link_types[pid].add(kind)
            event = {"model": "model_discovered", "dataset": "dataset_discovered"}.get(kind)
            evidence = link["evidence"]
            # Links to reference/base resources remain in state. A discovery event describes its role.
            if event:
                self.event(event, at, link["sources"][0], None, link["normalized_url"],
                           paper_id=pid, evidence=evidence)
        return fresh

    def outcome(self, phase, key, status):
        task = self.tasks[phase]
        self.task_results[phase][key] = status
        if status == "not_due":
            task["not_due"] += 1
        elif status in {"budget_exhausted", "page_limit"}:
            task["budget_skipped"] += 1
        elif status in TERMINAL_SKIP:
            task["provider_skipped"] += 1
        else:
            task["queried"] += 1
            task["success" if status in {"found", "not_available", "not_found", "accessible", "parsed", "no_resources"}
                 else "partial" if status == "possible_dynamic" else "failure"] += 1

    def hf_update(self, pid, entry, at):
        slot = self.paper_slot(pid, "huggingface")
        observed_before = slot["last_known_value"]
        dates = deepcopy(observed_before.get("daily_appearances", {}))
        daily = entry.get("daily_observations", [])
        for finding in daily:
            day = finding["hf_daily_date"]
            seen_at = history.canonical_time(finding["collected_at"])
            appearance = dates.setdefault(day, {"first_observed_at": seen_at})
            appearance["first_observed_at"] = min(seen_at, appearance["first_observed_at"])
            appearance["last_observed_at"] = max(seen_at, appearance.get("last_observed_at", ""))
            if finding["upvotes"] is not None and seen_at > appearance.get("upvotes_observed_at", ""):
                appearance.update(last_observed_upvotes=finding["upvotes"], upvotes_observed_at=seen_at)
            self.add_links(pid, finding["links"], seen_at)
        for key in ("model_urls", "dataset_urls"):
            entry[key] = sorted(set(observed_before.get(key, [])) | set(entry.get(key, [])) |
                                {url for row in daily for url in row.get(key, [])})
        known = {key: entry.get(key) for key in ("published_at", "paper_url", "title", "version",
                                                "githubRepo", "projectPage", "model_urls", "dataset_urls")}
        if daily:
            for key in ("published_at", "title", "version", "githubRepo", "projectPage"):
                if known[key] is None:
                    older_entry = next((row for row in daily if row[key] is not None), None)
                    if older_entry:
                        history.observe(slot, older_entry["collected_at"], {key: older_entry[key]})
            # These entries already merge per date, so an older newly found date is safe to retain.
            metadata_at = max(history.canonical_time(row["collected_at"]) for row in daily)
            appearance_at = max(metadata_at, slot["field_observed_at"].get("daily_appearances", ""))
            history.observe(slot, appearance_at, {"daily_appearances": dates, "hf_daily_date": max(dates)})
        changed = history.observe(slot, at, {"found": True, **known})
        if "found" in changed:
            self.event("hf_paper_discovered", at, "huggingface", None, True, paper_id=pid)
        samples = self.hf_upvote_samples[pid]
        for row in daily or [entry]:
            value = row["upvotes"]
            if type(value) is int and value >= 0 and row.get("collected_at"):
                observed_at = history.canonical_time(row["collected_at"])
                day = observed_at[:10]
                if day not in samples or observed_at > samples[day][0]:
                    samples[day] = observed_at, value
        self.add_links(pid, entry["links"], at)

    def commit_hf_upvotes(self):
        for pid, samples in self.hf_upvote_samples.items():
            if not samples:
                continue
            existing = self.state["heat_history"]["hf_upvotes"].get(pid, {})
            for day, (at, value) in samples.items():
                if at > existing.get(day, {}).get("observed_at", ""):
                    history.heat_sample(self.state, "hf_upvotes", pid, at, value)
            at, value = max(samples.values(), key=lambda sample: sample[0])
            self.tasks["huggingface"]["heat_observed"] += len(samples)
            slot = self.paper_slot(pid, "huggingface")
            if at <= slot["field_observed_at"].get("upvotes", ""):
                continue
            changed = history.observe(slot, at, {"upvotes": value})
            if (change := changed.get("upvotes")) and change[0] is not None:
                self.event("hf_upvotes_changed", at, "huggingface", *change, paper_id=pid)

    def update_feeds(self):
        for name in ("alphaxiv", "radar", "huggingface"):
            if name not in self.config.providers:
                continue
            http = self.clients[name]
            initial = self.budget.counts[name]
            if name == "alphaxiv":
                rows, info, _ = alphaxiv.collect(self.active, http, strict_coverage=True)
            elif name == "radar":
                rows, info, _ = radar.collect(self.active, http, separate_observations=True)
            else:
                rows, info, _ = huggingface.collect(
                    self.active, http, days=self.config.hf_lookback_days, paper_limit=0,
                    workers=self.config.max_workers, today=self.today, retain_daily_observations=True,
                )
            self.details[name] = {key: value for key, value in info.items() if key != "entries"}
            requests = self.budget.counts[name] - initial
            self.feed_requests[name] = requests
            for pid, row in rows.items():
                at = row.get("collected_at") or info.get("collected_at") or self.clock()
                if name == "huggingface":
                    slot = self.paper_slot(pid, "hf_daily")
                    status = row["daily_feed_status"]
                    if requests:
                        history.attempt(slot, at, status)
                        history.attempt(self.paper_slot(pid, name), at, "daily_feed:" + status)
                    if status in {"found", "not_in_daily_feed"}:
                        history.observe(slot, at, {"matched_in_window": status == "found",
                                                  "window_end": self.today.isoformat()})
                    if status == "found":
                        self.hf_update(pid, row, at)
                    valid = status in {"found", "not_in_daily_feed"}
                elif name == "alphaxiv":
                    status = row["hot_feed_status"]
                    if requests:
                        history.attempt(self.paper_slot(pid, name), at, status)
                    valid = self.alpha_update(pid, row, at)
                else:
                    status = row["status"]
                    if requests:
                        history.attempt(self.paper_slot(pid, name), at, status if info["status"] == "success" else info["status"])
                    valid = self.radar_update(pid, row, at)
                if requests:
                    self.tasks[name]["queried"] += 1
                    self.tasks[name]["partial" if valid and info["status"] == "partial" else "success" if valid else "failure"] += 1
                elif info["status"] not in {"skipped_missing_credentials", "not_checked"}:
                    self.tasks[name]["budget_skipped"] += status == "budget_exhausted" or self.budget.exhausted is not None
                self.tasks[name]["valid"] += valid
                cached_values = self.paper_slot(pid, name)["last_known_value"]
                if cached_values:
                    self.tasks[name]["carried_forward"] += not valid or (
                        name == "huggingface" and status != "found"
                    ) or (name == "radar" and info["status"] == "partial")

    def alpha_update(self, pid, row, at):
        status = row["hot_feed_status"]
        slot = self.paper_slot(pid, "alphaxiv")
        coverage = {key: row[key] for key in (
            "feed_complete", "identity_complete", "unresolved_identity_count", "duplicate_identity_count",
            "absence_confirmed", "actual_returned_count", "position_valid", "rank_comparable",
            "requested_limit", "feed_window_days",
        )}
        observed_at = history.canonical_time(at)
        if row["collected_at"] and observed_at >= slot.get("last_feed_coverage", {}).get("observed_at", ""):
            slot["last_feed_coverage"] = {**coverage, "observed_at": observed_at}
        if status not in {"found", "not_in_feed"}:
            return False
        known = slot["last_known_value"]
        member = status == "found"
        scope = [row["requested_limit"], row["feed_window_days"]]
        comparable = known.get("scope") == scope
        comparable_rank = known.get("rank_scope") == scope
        has_rank = member and row["position_valid"]
        rank_comparable = row["rank_comparable"]
        previous_rank_comparable = known.get("last_rank_comparable", True)
        values = {"in_hot_feed": member, "scope": scope, "returned_count": row["actual_returned_count"],
                  "feed_complete": row["feed_complete"], "current_rank": row["hot_rank"] if has_rank else None}
        if member:
            values["last_seen_in_feed_at"] = at
            if "first_seen_in_feed_at" not in known:
                values["first_seen_in_feed_at"] = at
            self.tasks["alphaxiv"]["current_matches"] += 1
            self.add_links(pid, row["links"], at)
        if has_rank:
            previous_rank = known.get("last_valid_rank") if comparable_rank else None
            values.update(last_valid_rank=row["hot_rank"], previous_valid_rank=previous_rank,
                          last_rank_observed_at=at, rank_scope=scope, last_rank_comparable=rank_comparable)
            history.heat_sample(self.state, "alphaxiv_rank", pid, at, row["hot_rank"], in_hot_feed=True,
                                scope=scope, **coverage)
        changed = history.observe(slot, at, values, nullable=("current_rank", "previous_valid_rank"))
        if (movement := changed.get("in_hot_feed")) and (member or movement[0] is True and comparable):
            self.event("alphaxiv_hot_entered" if member else "alphaxiv_hot_exited", at, "alphaxiv",
                       *movement, paper_id=pid, scope=scope)
        if (has_rank and comparable_rank and rank_comparable and previous_rank_comparable
                and (rank_change := changed.get("last_valid_rank")) and rank_change[0] is not None):
            self.event("alphaxiv_rank_changed", at, "alphaxiv", *rank_change, paper_id=pid, scope=scope)
        return True

    def radar_update(self, pid, row, at):
        if row["in_curated"] is None and row["in_recent_picks"] is None:
            return False
        slot = self.paper_slot(pid, "radar")
        for label, field, event in (
            ("curated", "in_curated", "radar_curated_added"), ("picks", "in_recent_picks", "radar_picks_entered"),
        ):
            member = row[field]
            if member is None:
                continue
            seen_at = row[label + "_observed_at"] or at
            values = {field: member, label + "_added_date": row[label + "_added_date"]}
            if member:
                values["ever_observed_in_" + label] = True
                values["last_seen_in_" + label + "_at"] = seen_at
            if label == "curated":
                values.update(rating=row["rating"], topics=row["topics"])
            changed = history.observe(slot, seen_at, values)
            if field in changed and member:
                self.event(event, seen_at, "radar", *changed[field], paper_id=pid, source_url=row["source_url"])
        self.add_links(pid, row["links"], at)
        return True

    def refresh_arxiv(self):
        if "arxiv" not in self.config.providers:
            return
        order, initial = {}, {}
        for paper in self.active:
            pid = paper["id"]
            slot = self.paper_slot(pid, "arxiv")
            if self.due(slot, self.config.resource_recheck_days):
                order[pid] = slot["last_attempt_at"] or slot["last_successful_observation_at"] or slot.get("archive_initialized_at")
                initial[pid] = paper
            else:
                self.outcome("arxiv", pid, "not_due")
                self.tasks["arxiv"]["carried_forward"] += bool(slot["last_known_value"])
        pending = self.schedule(order)
        # Keep fair ordering across first-time and repeated lookups within each bounded batch.
        for start in range(0, len(pending), 50):
            batch = pending[start:start + 50]
            first_is_historical = bool(order[batch[0]])
            for latest in (first_is_historical, not first_is_historical):
                targets = [initial[pid] for pid in batch if bool(order[pid]) == latest]
                if not targets:
                    continue
                rows, _, _ = arxiv.collect(targets, self.clients["arxiv"], latest_version=latest)
                for pid, row in rows.items():
                    at = row["collected_at"] or self.clock()
                    slot = self.paper_slot(pid, "arxiv")
                    status = row["comment_status"]
                    if row["source"] != "archive":
                        self.outcome("arxiv", pid, status)
                        if status not in TERMINAL_SKIP:
                            history.attempt(slot, at, status)
                    else:
                        self.task_results["arxiv"][pid] = "archive_metadata"
                        slot.setdefault("archive_initialized_at", history.canonical_time(self.clock()))
                    if status not in {"found", "not_available"}:
                        self.tasks["arxiv"]["carried_forward"] += bool(slot["last_known_value"])
                        continue
                    if row["source"] == "archive" and not row["collected_at"]:
                        # Preserve dated links without dating a cached value as a live observation.
                        self.add_links(pid, row["links"], at)
                        continue
                    changed = history.observe(slot, at, {key: row[key] for key in (
                        "observed_version", "comment", "journal_ref", "venue_claim", "source"
                    )})
                    self.tasks["arxiv"]["valid"] += 1
                    if (version := changed.get("observed_version")) and version[0] is not None:
                        self.event("arxiv_version_changed", at, "arxiv", *version, paper_id=pid)
                        self.new_link_types[pid].add("arxiv_version_changed")
                    if "venue_claim" in changed:
                        self.event("venue_claim_discovered", at, "arxiv", *changed["venue_claim"], paper_id=pid)
                    self.add_links(pid, row["links"], at)

    def refresh_hf_paper_info(self):
        if "huggingface" not in self.config.providers:
            return
        order = {}
        for paper in self.active:
            pid = paper["id"]
            slot = self.paper_slot(pid, "hf_paper_info")
            hf = self.paper_slot(pid, "huggingface")
            need = bool(self.new_link_types[pid] & {"project", "arxiv_version_changed"}) and not any(
                link["type"] in {"model", "dataset"} for link in self.state["papers"][pid]["resource_links"]
            )
            if need:
                slot["resource_refresh_pending"] = True
            uninitialized = not hf["last_known_value"].get("found") and not slot["last_successful_observation_at"]
            retry = slot["last_attempt_status"] not in {None, "found", "not_found"}
            if (uninitialized or retry or slot.get("resource_refresh_pending")) and self.due(slot, self.config.resource_recheck_days):
                order[pid] = slot["last_attempt_at"]
            else:
                self.outcome("hf_paper_info", pid, "not_due")
                self.tasks["hf_paper_info"]["carried_forward"] += bool(hf["last_known_value"])
        pending = self.schedule(order)
        limit = self.config.hf_paper_limit
        for pid in pending[limit:]:
            self.outcome("hf_paper_info", pid, "budget_exhausted")
        if not pending[:limit]:
            return
        with ThreadPoolExecutor(max_workers=self.config.max_workers) as pool:
            results = list(pool.map(lambda pid: huggingface.fetch_paper_info(pid, self.clients["huggingface"]), pending[:limit]))
        for pid, row in results:
            status = row["paper_status"]
            at = row.get("collected_at") or self.clock()
            slot = self.paper_slot(pid, "hf_paper_info")
            self.outcome("hf_paper_info", pid, row.get("error") if status == "not_checked" else status)
            if status not in TERMINAL_SKIP:
                history.attempt(slot, at, status)
                history.attempt(self.paper_slot(pid, "huggingface"), at, "paper_info:" + status)
            if status in {"found", "not_found"}:
                history.observe(slot, at, {"found": status == "found"})
                slot["resource_refresh_pending"] = False
                self.tasks["hf_paper_info"]["valid"] += 1
            if status == "found":
                self.hf_update(pid, row, at)
            else:
                self.tasks["hf_paper_info"]["carried_forward"] += bool(self.paper_slot(pid, "huggingface")["last_known_value"])

    def refresh_projects(self):
        if "project_page" not in self.config.providers:
            return
        grouped, due = defaultdict(dict), {}
        for pid, paper in self.active_records():
            for link in paper["resource_links"]:
                if project_page.candidate_reason(link) is None:
                    continue
                key, _, _ = project_page.page_identity(link)
                grouped[key].setdefault(pid, []).append(link)
        for key, memberships in grouped.items():
            eligible = []
            for pid, links in memberships.items():
                paper = self.state["papers"][pid]
                slot = paper["project_pages"].setdefault(key, history.new_slot())
                current_signature = self.page_evidence_signature(links)
                known = slot["last_known_value"]
                has_implementation = any(
                    assoc["association_status"] == "verified" and assoc["role"] == "paper_implementation_candidate"
                    and self.state["repositories"][rid]["metadata"]["last_known_value"].get("status") == "accessible"
                    for rid, assoc in paper["associations"].items()
                )
                if (not slot["last_attempt_at"] or slot.get("checked_evidence") != current_signature
                        or not (known and has_implementation) and self.due(slot, self.config.resource_recheck_days)):
                    eligible.append(slot["last_attempt_at"])
            if eligible:
                due[key] = min(eligible, key=lambda at: at or "")
            else:
                self.outcome("project_page", key, "not_due")
                self.tasks["project_page"]["carried_forward"] += any(
                    self.state["papers"][pid]["project_pages"][key]["last_known_value"] for pid in memberships
                )
        queued = self.schedule(due)
        limit = self.config.project_page_limit
        for key in queued[limit:]:
            self.outcome("project_page", key, "page_limit")
        self.details["project_page"] = {"first_checks": 0, "rechecks": 0, "unique_pages": len(grouped)}
        if not queued[:limit]:
            return
        links_by_paper = {p["id"]: [] for p in self.active}
        keys_by_url = {}
        for key in queued[:limit]:
            for pid, links in grouped[key].items():
                links_by_paper[pid].extend(links)
                keys_by_url.update({(pid, link["url"]): key for link in links})
        rows, info = project_page.collect(self.active, links_by_paper,
                                          self.project_client_factory(self.budget), self.config.max_workers)
        self.details["project_page"].update(info, discovered_page_count=len(grouped))
        page_status = {}
        for pid, row in rows.items():
            self.add_links(pid, row["links"], self.clock())
            for page in row["pages"]:
                key = keys_by_url[pid, page["project_page_url"]]
                status = page["status"]
                page_status[key] = status
                if status in TERMINAL_SKIP:
                    continue
                slot = self.state["papers"][pid]["project_pages"][key]
                at = page["collected_at"] or self.clock()
                history.attempt(slot, at, status)
                slot["checked_evidence"] = self.page_evidence_signature(grouped[key][pid])
                if status in project_page.PARSED_PAGE_STATUSES:
                    history.observe(slot, at, page)
                else:
                    self.tasks["project_page"]["carried_forward"] += bool(slot["last_known_value"])
        for key, status in page_status.items():
            self.outcome("project_page", key, status)
            if status in project_page.PARSED_PAGE_STATUSES:
                self.tasks["project_page"]["valid"] += 1
            if status not in TERMINAL_SKIP:
                self.details["project_page"]["rechecks" if due[key] else "first_checks"] += 1

    @staticmethod
    def page_evidence_signature(links):
        signals = {json.dumps({k: v for k, v in e.items() if k != "collected_at"}, sort_keys=True)
                   for link in links for e in link["evidence"]}
        return history.sha(json.dumps(sorted(signals)).encode())

    def active_records(self):
        return ((p["id"], self.state["papers"][p["id"]]) for p in self.active)

    def repo_memberships(self):
        grouped = defaultdict(lambda: defaultdict(list))
        for pid, paper in self.active_records():
            for link in paper["resource_links"]:
                if link["type"] != "github_repository":
                    continue
                key = github_key(link["normalized_url"])
                if key is None:
                    continue
                aliases = self.state["repository_aliases"]
                identity = aliases.setdefault(key, "alias:" + key)
                self.state["repositories"].setdefault(identity, {"key": key, "repository_id": None,
                                                                 "metadata": history.new_slot(), "readme": history.new_slot()})
                grouped[identity][pid].extend(link["evidence"])
        return grouped

    def seed_previous_association_evidence(self):
        # Older states lacked per-paper reviewed evidence keys. Keep their known positive links
        # as a baseline and surface adverse evidence whose review cannot be established.
        if "github" not in self.config.providers:
            return
        aliases = self.state["repository_aliases"]
        for _, paper in self.active_records():
            previous = {rid: assoc for rid, assoc in paper["associations"].items()
                        if "evaluated_evidence_keys" not in assoc}
            if not previous:
                continue
            by_repo = defaultdict(list)
            for link in paper["resource_links"]:
                if link["type"] == "github_repository":
                    rid = aliases.get(github_key(link["normalized_url"]))
                    by_repo[rid].extend(item for item in link["evidence"] if not adverse_association_evidence(item))
            for rid, association in previous.items():
                association["evaluated_evidence_keys"] = sorted(significant_association_evidence(by_repo[rid]))

    def resolve_repo(self, identity, canonical, new_id):
        stable = f"github:{new_id}"
        aliases = self.state["repository_aliases"]
        repositories = self.state["repositories"]
        old = repositories[identity]
        if stable not in repositories:
            repositories[stable] = deepcopy(old) if old["repository_id"] is None else {
                "metadata": history.new_slot(), "readme": history.new_slot(),
            }
        row = repositories[stable]
        row.update(key=canonical, repository_id=new_id)
        if identity != stable and old["repository_id"] is None:
            for alias, linked in list(aliases.items()):
                if linked == identity:
                    aliases[alias] = stable
            for paper in self.state["papers"].values():
                association = paper["associations"].pop(identity, None)
                if association:
                    paper["associations"].setdefault(stable, association)
            del repositories[identity]
        elif identity != stable:
            # A name can be reused after deletion. Preserve the old stable identity.
            aliases[old["key"]] = stable
        aliases[canonical] = stable
        return stable, row

    def refresh_github(self):
        if "github" not in self.config.providers:
            return
        http = self.clients["github"]
        grouped = self.repo_memberships()
        repositories = self.state["repositories"]
        due, revived, anonymous, looked_up = {}, set(), {}, set()
        for rid in grouped:
            slot = repositories[rid]["metadata"]
            if not slot["last_attempt_at"]:
                due[rid] = None
            else:
                days = (self.config.github_refresh_days if slot["last_attempt_status"] == "accessible"
                        else self.config.resource_recheck_days)
                if self.due(slot, days):
                    due[rid] = slot["last_attempt_at"]
                else:
                    self.outcome("github", rid, "not_due")
                    self.tasks["github"]["carried_forward"] += bool(slot["last_known_value"])
        ordered = self.schedule(due)
        limit = self.config.github_repository_limit
        for rid in ordered[limit:]:
            self.outcome("github", rid, "budget_exhausted")
        for rid in ordered[:limit]:
            if rid not in repositories or rid in looked_up:
                continue
            row = repositories[rid]
            key = row["key"]
            canonical, values, used_anonymous = github.lookup(key, http, fallback_not_found=False)
            status = values.get("error", values["status"])
            if values["status"] == "accessible":
                rid, row = self.resolve_repo(rid, canonical, values["id"])
                if rid in looked_up:
                    continue
                anonymous[rid] = used_anonymous
            looked_up.add(rid)
            at = values["collected_at"]
            slot = row["metadata"]
            self.outcome("github", rid, status)
            if status not in TERMINAL_SKIP:
                history.attempt(slot, at, status)
            actual = {k: values[k] for k in ("id", "description", "full_name", "html_url", "stars", "forks_count",
                                            "pushed_at", "updated_at", "created_at", "archived", "fork", "language", "license")}
            if status == "accessible":
                changed = history.observe(slot, at, {**actual, "status": "accessible", "anonymous": used_anonymous})
                self.tasks["github"]["valid"] += 1
                history.heat_sample(self.state, "github_stars", rid, at, actual["stars"])
                self.tasks["github"]["heat_observed"] += actual["stars"] is not None
                if (change := changed.get("stars")) and change[0] is not None:
                    self.event("github_stars_changed", at, "github", *change, repository_id=rid)
                if (change := changed.get("status")) and change[0] == "inaccessible":
                    revived.add(rid)
                    self.event("github_repository_accessible", at, "github", *change, repository_id=rid)
            elif status == "not_found":
                changed = history.observe(slot, at, {"status": "inaccessible"})
                self.tasks["github"]["valid"] += 1
                if (change := changed.get("status")) and change[0] == "accessible":
                    self.event("github_repository_inaccessible", at, "github", *change, repository_id=rid)
                self.tasks["github"]["carried_forward"] += "stars" in slot["last_known_value"]
            else:
                self.tasks["github"]["carried_forward"] += bool(slot["last_known_value"])

        grouped = self.repo_memberships()
        self.refresh_readmes(grouped, revived, anonymous)

    def refresh_readmes(self, grouped, revived, anonymous):
        repositories = self.state["repositories"]
        due = {}
        for rid, members in grouped.items():
            repository = repositories[rid]
            metadata = repository["metadata"]["last_known_value"]
            slot = repository["readme"]
            description = metadata.get("description") or ""
            dependency = bool(github.DEPENDENCY_ONLY.search(description))
            if dependency or github.AGGREGATE.search(description):
                for evidence in members.values():
                    evidence.append({"source": "github_metadata", "url": f"https://github.com/{repository['key']}",
                                     "link_role_hint": "dependency" if dependency else "reference",
                                     "context_excerpt": github.safe_excerpt(description),
                                     "collected_at": repository["metadata"]["field_observed_at"].get("description")})
            if metadata.get("status") != "accessible":
                continue
            new_pair = any(not self.state["papers"][pid]["associations"].get(rid, {}).get("readme_checked")
                           for pid in members)
            pending = any(self.state["papers"][pid]["associations"].get(rid, {}).get("association_status")
                          == "pending_revalidation" for pid in members)
            evidence = self.page_evidence_signature([{"evidence": links} for links in members.values()])
            if (rid in revived or not slot["last_attempt_at"]
                    or self.due(slot, self.config.resource_recheck_days) and (
                        new_pair or pending or slot.get("checked_evidence") != evidence
                        or slot["last_attempt_status"] not in {"found", "not_found"}
                        or slot.get("checked_push") != metadata.get("pushed_at")
                    )):
                due[rid] = slot["last_attempt_at"]
            else:
                self.outcome("github_readme", rid, "not_due")
                self.tasks["github_readme"]["carried_forward"] += bool(slot["last_known_value"])
        ordered = self.schedule(due)
        limit = self.config.github_readme_limit
        for rid in ordered[limit:]:
            self.outcome("github_readme", rid, "budget_exhausted")
        readmes = {}
        for rid in ordered[:limit]:
            repo = repositories[rid]
            use_anonymous = anonymous.get(rid, repo["metadata"]["last_known_value"].get("anonymous", False))
            value, status = github.fetch_readme(repo["key"], self.clients["github"], use_anonymous)
            at = self.clock()
            self.outcome("github_readme", rid, status)
            slot = repo["readme"]
            if status not in TERMINAL_SKIP:
                history.attempt(slot, at, status)
            if status in {"found", "not_found"}:
                history.observe(slot, at, {"status": status})
                slot["checked_push"] = repo["metadata"]["last_known_value"].get("pushed_at")
                slot["checked_evidence"] = self.page_evidence_signature(
                    [{"evidence": e} for e in grouped[rid].values()]
                )
                readmes[rid] = value
                self.tasks["github_readme"]["valid"] += 1
            else:
                self.tasks["github_readme"]["carried_forward"] += bool(slot["last_known_value"])
        for rid, members in grouped.items():
            for pid, evidence in members.items():
                self.update_association(pid, rid, evidence, readmes)

    def update_association(self, pid, rid, evidence, readmes):
        paper = self.state["papers"][pid]
        current = paper["associations"].get(rid)
        repository = self.state["repositories"][rid]
        if not current:
            self.event("github_repository_discovered", self.clock(), "github_link", None, repository["key"],
                       paper_id=pid, repository_id=rid, evidence=evidence)
        significant = significant_association_evidence(evidence)
        previous = current.get("last_valid_association", current) if current else None
        pending = [item for key, item in significant.items()
                   if previous and key not in previous.get("evaluated_evidence_keys", ())]
        if current and (rid not in readmes or (readmes[rid] is None and (current["readme_checked"] or pending))):
            if not pending:
                return
            at = self.clock()
            reason = self.task_results["github_readme"].get(rid, "repository_not_accessible")
            updated = {
                **previous, "association_status": "pending_revalidation", "role": "paper_related",
                "association_evidence_level": "conflicting" if any(map(adverse_association_evidence, pending)) else "unknown",
                "official_identity": "unknown", "last_valid_association": previous, "pending_evidence": pending,
                "pending_since": current.get("pending_since", at), "revalidation_reason": reason,
            }
            self.resource_counts["associations_pending_revalidation"] += 1
        else:
            updated = self.evaluate_association(pid, rid, paper, repository, evidence, significant, readmes)
            at = updated["observed_at"]
            self.resource_counts["associations_checked"] += 1
        paper["associations"][rid] = updated
        fields = ("association_status", "role", "association_evidence_level", "official_identity")
        if current and any(updated[key] != current[key] for key in fields):
            self.event("github_association_changed", at, "github", current, updated,
                       paper_id=pid, repository_id=rid, evidence=evidence)

    def evaluate_association(self, pid, rid, paper, repository, evidence, significant, readmes):
        metadata = repository["metadata"]["last_known_value"]
        base = {"id": pid, "title": paper["archive"]["title"]}
        readme = readmes.get(rid)
        legacy_status, legacy_role, _ = github.legacy_relation(base, readme, metadata)
        status, role, level, identity, used = github.enhanced_relation(base, readme, metadata, evidence)
        adverse = [item for item in significant.values() if adverse_association_evidence(item)]
        if adverse and role == "paper_implementation_candidate":
            status, role, level, identity = "unverified", "paper_related", "conflicting", "unknown"
            used.append({"type": "conflicting_link_roles"})
        return {"association_status": status, "role": role, "association_evidence_level": level,
                "official_identity": identity, "legacy_association_status": legacy_status,
                "legacy_role": legacy_role, "observed_at": self.clock(), "evidence": used,
                "evaluated_evidence_keys": sorted(significant), "adverse_link_evidence": adverse,
                "readme_checked": rid in readmes}

    def summarize(self, started):
        metrics = {}
        for name in self.config.providers:
            counts = self.tasks[name]
            info = self.details.get(name, {})
            status = info.get("status")
            if status is None:
                status = ("partial" if counts["valid"] else "error") if (
                    counts["failure"] or counts["budget_skipped"] or counts["provider_skipped"] or counts["partial"]
                ) else "success" if counts["valid"] else "not_checked"
            if name in {"huggingface", "github"}:
                secondary = self.tasks["hf_paper_info" if name == "huggingface" else "github_readme"]
                secondary_incomplete = secondary["failure"] or secondary["budget_skipped"] or secondary["provider_skipped"]
                if secondary["valid"] and status == "error":
                    status = "partial"
                elif name == "huggingface" and status == "not_checked":
                    status = ("partial" if secondary["valid"] else "error") if secondary_incomplete else (
                        "success" if secondary["valid"] else status
                    )
                elif secondary_incomplete:
                    status = "partial" if status == "success" else status
            metrics[name] = {"status": status, "global_feed_requests": self.feed_requests[name],
                             **{key: counts[key] for key in OUTCOMES},
                             **(self.clients[name].counts() if name in self.clients else {
                                 "http_requests": self.budget.counts[name], "retries": self.budget.retries[name],
                                 "rate_limits": self.budget.rate_limits[name],
                             }), "details": info}
        increments = self.summarize_heat()
        repos = self.state["repositories"]
        events = Counter(e["event_type"] for e in self.state["events"] if e["run_id"] == self.run_id)
        pending = sum(
            counts["failure"] + counts["partial"] + counts["budget_skipped"] + counts["provider_skipped"]
            for phase, counts in self.tasks.items() if phase not in {"huggingface", "radar", "alphaxiv"}
        )
        pending += sum(not day["complete"] for day in self.details.get("huggingface", {}).get("query_dates", []))
        if radar_stats := self.details.get("radar"):
            pending += sum(radar_stats[field] != "success" for field in ("curated_status", "picks_status"))
        if alpha_stats := self.details.get("alphaxiv"):
            pending += alpha_stats["status"] != "success"
        return {
            "providers": metrics,
            "task_counts": {name: dict(counts) for name, counts in self.tasks.items()},
            "task_outcomes": dict(self.task_results),
            "resources": {
                "tracked_unique_repositories": len(repos), "identified_repositories": sum(
                    row["repository_id"] is not None for row in repos.values()
                ), "metadata_refreshes": self.tasks["github"]["queried"], "readme_checks": self.tasks["github_readme"]["queried"],
                "project_page_first_checks": self.details.get("project_page", {}).get("first_checks", 0),
                "project_page_rechecks": self.details.get("project_page", {}).get("rechecks", 0),
                "new_resources": self.resource_counts["new_resources"],
                "repositories_became_accessible": events["github_repository_accessible"],
                "associations_changed": events["github_association_changed"],
                "associations_pending_revalidation": self.resource_counts["associations_pending_revalidation"],
            },
            "heat": {
                "stars_observed": self.tasks["github"]["heat_observed"],
                "upvotes_observed": self.tasks["huggingface"]["heat_observed"],
                "alphaxiv_current_matches": self.tasks["alphaxiv"]["current_matches"],
                **increments,
            },
            "events": dict(events),
            "cost": {
                **self.budget.stats(),
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "pending_tasks": pending,
            },
        }

    def summarize_heat(self):
        now = history.utc_time(self.clock())
        metrics = {}
        for metric, kind, entries, field in (
            ("github_stars", "stars", self.state["repositories"], "stars"),
            ("hf_upvotes", "upvotes", self.state["papers"], "upvotes"),
        ):
            counts = Counter()
            for key, row in entries.items():
                slot = row["metadata"] if kind == "stars" else row["providers"].get("huggingface", history.new_slot())
                known = slot["last_known_value"]
                last = None
                if field in known:
                    last = {"value": known[field], "observed_at": slot["field_observed_at"][field]}
                snapshots = self.state["heat_history"][metric].get(key, {})
                delta = history.heat_delta(snapshots, now, self.config.heat_delta_days, last)
                row[kind + "_change"] = delta
                if last:
                    counts["calculable" if delta["delta"] is not None else "insufficient_history"] += 1
                    counts["stale"] += delta["stale"]
            metrics[kind] = {key: counts[key] for key in ("calculable", "insufficient_history", "stale")}
        return metrics


def refresh(archive_dir, as_of, config=RefreshConfig(), *, state=None, run_id=None, archive_ref=None, code_sha=None,
            previous_state_source=None, github_token=None, alpha_key=None, session_factory=None,
            project_client_factory=project_page.ProjectClient, clock=utc_now):
    """Return a new complete state and per-run report, without mutating the input."""
    started = time.monotonic()
    at = history.canonical_time(clock())
    today = history.utc_time(at).date()
    run_id = run_id or uuid4().hex
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", run_id):
        raise ValueError("Invalid run_id")
    prior = deepcopy(state) if state is not None else history.empty_state()
    if run_id in prior["runs"]:
        current_run = prior["last_run_id"]
        return prior, {**prior["runs"][current_run], "schema_version": history.SCHEMA, "run_id": current_run,
                       "replayed_run_id": run_id,
                       "status": "already_applied", "cost": {"http_requests": 0, "elapsed_seconds": 0},
                       "events": {}}
    if prior["last_run_id"] and as_of.isoformat() < prior["runs"][prior["last_run_id"]]["archive"]["as_of_date"]:
        raise ValueError("as_of_date precedes the input state's archive window")

    rows, catalog, replacements, provenance = history.archive_window(archive_dir, as_of, config.active_window_days)
    old_active = {pid for pid, record in prior["papers"].items() if record["active"]}
    newly_tracked = set()
    for pid, info in catalog.items():
        if pid not in prior["papers"]:
            if info["first_eligible_date"] < provenance["window_start"]:
                continue
            newly_tracked.add(pid)
            prior["papers"][pid] = {"archive": info, "active": False, "providers": {}, "resource_links": [],
                                    "project_pages": {}, "associations": {}}
        else:
            archived = prior["papers"][pid]["archive"]
            info["first_eligible_date"] = min(info["first_eligible_date"], archived["first_eligible_date"])
            merge_archive_metadata(archived, info)
    for pid, info in replacements.items():
        if pid in prior["papers"]:
            merge_archive_metadata(prior["papers"][pid]["archive"], info)
    active = []
    for pid, paper in prior["papers"].items():
        archived = paper["archive"]
        paper["active"] = provenance["window_start"] <= archived["first_eligible_date"] <= as_of.isoformat()
        if paper["active"]:
            row = rows.get(pid)
            if row and row["announcement_date"] == archived["latest_eligible_date"] and row["version"] == archived["archive_version"]:
                active.append(row)
            else:
                active.append({"id": pid, "title": archived["title"], "version": archived["archive_version"],
                               "announcement_date": archived["latest_eligible_date"]})
    active.sort(key=lambda p: (p["announcement_date"], p["id"], p["version"] or 0), reverse=True)
    active_ids = {p["id"] for p in active}
    run = {
        "started_at": at, "reference_utc_date": today.isoformat(), "archive_ref": archive_ref, "code_sha": code_sha,
        "previous_state_source": previous_state_source, "previous_run_id": prior["last_run_id"],
        "config": asdict(config), "archive": provenance,
        "inputs": [{"id": p["id"], **{name: prior["papers"][p["id"]]["archive"][name]
                                     for name in ("title_sha256", "abstract_sha256")}} for p in active],
        "paper_scope": {"active": len(active), "new_to_state": len(newly_tracked),
                        "exited_active_window": len(old_active - active_ids), "tracked": len(prior["papers"])},
    }
    prior["runs"][run_id] = run
    prior["last_run_id"] = run_id
    options = {"session_factory": session_factory} if session_factory is not None else {}
    budget = HttpBudget(config.max_requests, config.max_runtime_seconds, config.request_timeout_seconds, **options)
    collector = Refresh(prior, active, config, run_id, budget, clock, today, project_client_factory, github_token, alpha_key)
    try:
        collector.seed_previous_association_evidence()
        for paper in active:
            if "abstract" in paper:
                collector.add_links(paper["id"], text_links(paper["abstract"], "arxiv_abstract",
                                    paper.get("collected_at") or at), at)
        if active:
            collector.update_feeds()
            collector.refresh_arxiv()
            collector.refresh_hf_paper_info()
            collector.commit_hf_upvotes()
            collector.refresh_projects()
            collector.refresh_github()
    finally:
        budget.close()
    history.prune_heat(prior, today, config.heat_history_days)
    stats = collector.summarize(started)
    status = "empty_window" if not active else "complete"
    if active and (stats["cost"]["pending_tasks"] or any(
        provider["status"] in {"partial", "error", "skipped_missing_credentials"}
        for provider in stats["providers"].values()
    )):
        status = "partial"
    report = {**run, **stats, "schema_version": history.SCHEMA, "run_id": run_id, "status": status,
              "finished_at": history.canonical_time(clock())}
    return redact(prior, (github_token, alpha_key), keys=True), redact(report, (github_token, alpha_key), keys=True)


def merge_archive_metadata(previous, current):
    if "latest_eligible_date" in current and (current["latest_eligible_date"], current["archive_version"] or 0) >= (
        previous["latest_eligible_date"], previous["archive_version"] or 0
    ):
        for key in ("latest_eligible_date", "archive_version", "title", "title_sha256", "abstract_sha256"):
            previous[key] = current[key]
    if "first_eligible_date" in current:
        previous["first_eligible_date"] = min(previous["first_eligible_date"], current["first_eligible_date"])
    previous["latest_archive_version"] = max(previous["latest_archive_version"] or 0, current["latest_archive_version"] or 0) or None
    previous["latest_announcement_date"] = max(previous["latest_announcement_date"], current["latest_announcement_date"])


def summary_markdown(report):
    scope = {**report["paper_scope"], **{key: report["archive"][key] for key in (
        "window_start", "as_of_date", "first_scanned_date", "last_scanned_date",
        "eligible_rows_before_dedup", "eligible_ids_after_dedup_in_window",
    )}}
    metrics = {"Scope": scope, "Providers": report.get("providers"), "Task counts": report.get("task_counts"),
               "Resources": report.get("resources"), "Heat": report.get("heat"), "Events": report.get("events"),
               "Cost": report.get("cost")}
    lines = ["## Paper signals refresh", "", f"`{report['run_id']}` · **{report['status']}**", ""]
    for name, data in metrics.items():
        if data is not None:
            compact = data
            if name == "Providers":
                compact = {key: {k: v for k, v in val.items() if k != "details"} for key, val in data.items()}
            lines.extend([f"### {name}", "", "```json", json.dumps(compact, ensure_ascii=False, indent=2), "```", ""])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, required=True)
    parser.add_argument("--as-of-date", type=date.fromisoformat, required=True)
    parser.add_argument("--archive-ref", required=True)
    parser.add_argument("--code-sha", required=True)
    parser.add_argument("--previous-state", type=Path)
    parser.add_argument("--previous-state-source")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--run-id")
    parser.add_argument("--providers", choices=PROVIDERS, nargs="+", default=PROVIDERS)
    defaults = RefreshConfig()
    for name, default in asdict(defaults).items():
        if name != "providers":
            parser.add_argument("--" + name.replace("_", "-"), type=type(default), default=default)
    args = parser.parse_args(argv)
    try:
        if args.output_dir.exists():
            raise ValueError("Output directory already exists")
        if not all(history.COMMIT.fullmatch(ref) for ref in (args.archive_ref, args.code_sha)):
            raise ValueError("archive_ref and code_sha must be full Git commit SHAs")
        if args.previous_state_source and not args.previous_state:
            raise ValueError("previous_state_source requires previous_state")
        root = Path(__file__).resolve().parent
        protected = (args.archive_dir.resolve(), root / "data", root / "archive")
        if any(args.output_dir.resolve().is_relative_to(path) for path in protected):
            raise ValueError("Output must be separate from production data and input archives")
        state = history.load_state(args.previous_state) if args.previous_state else None
        source = None
        if args.previous_state:
            source = {"label": args.previous_state_source or "explicit_local_state",
                      "sha256": history.sha(args.previous_state.read_bytes())}
        config = RefreshConfig(**{name: getattr(args, name) for name in asdict(defaults)})
        state, report = refresh(
            args.archive_dir, args.as_of_date, config, state=state, run_id=args.run_id,
            archive_ref=args.archive_ref, code_sha=args.code_sha, previous_state_source=source,
            github_token=os.getenv("GITHUB_TOKEN"), alpha_key=os.getenv("ALPHAXIV_API_KEY"),
        )
        history.save_output(args.output_dir, state, report)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(f"{report['status']}: {report['paper_scope']['active']} active papers, "
          f"{report['cost']['http_requests']} HTTP requests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
