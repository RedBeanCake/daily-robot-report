"""Collect external evidence from archived candidates without calling a model."""
import argparse
from collections import Counter
from dataclasses import asdict, dataclass
from hashlib import sha256
from itertools import combinations
import json
import math
import os
from pathlib import Path
import re
from statistics import median
from tempfile import NamedTemporaryFile
import time
from uuid import uuid4

from arxiv_collector import ordered_candidates
from paper_signal_sources import alphaxiv, arxiv, github, huggingface, project_page, radar
from paper_signal_sources.http_utils import HttpBudget, SourceError, utc_now
from paper_signal_sources.resources import combine_links, text_links

SOURCES = ("arxiv", "huggingface", "alphaxiv", "radar", "github")
PROVIDERS = SOURCES + (project_page.NAME,)
EXTERNAL = {"huggingface": "huggingface", "alphaxiv": "alphaxiv_hot", "radar": "radar_recent_picks"}


@dataclass(frozen=True)
class Config:
    limit: int | None = None
    hf_lookback_days: int = 7
    hf_max_paper_requests: int = 300
    max_requests: int = 1000
    max_runtime_seconds: float = 900
    request_timeout_seconds: float = 15
    max_workers: int = 5
    providers: tuple = SOURCES

    def __post_init__(self):
        if self.limit is not None and (type(self.limit) is not int or self.limit < 1):
            raise ValueError("limit must be a positive integer")
        for name, lo, hi in (("hf_lookback_days", 0, 31), ("hf_max_paper_requests", 0, 350),
                             ("max_requests", 1, 10000), ("max_workers", 1, 10)):
            value = getattr(self, name)
            if type(value) is not int or not lo <= value <= hi:
                raise ValueError(f"{name} must be an integer in [{lo}, {hi}]")
        for name in ("max_runtime_seconds", "request_timeout_seconds"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if not self.providers or set(self.providers) - set(PROVIDERS):
            raise ValueError("select one or more supported providers")


def digest(content):
    return sha256(content).hexdigest()


def load_archive(path):
    content = Path(path).read_bytes()
    archive = json.loads(content)
    fallback = archive.get("announcement_date")
    candidates = ordered_candidates([
        {**paper, "announcement_date": paper.get("announcement_date") or fallback}
        for paper in archive["papers"]
    ], include_metadata=True)
    return candidates, {"archive_date": fallback, "archive_sha256": digest(content),
                        "archive_candidate_count": len(candidates)}


def missing_record(source, status):
    if source == "arxiv":
        return {"comment": None, "comment_status": status, "journal_ref": None, "venue_claim": None,
                "observed_version": None, "version_mismatch": None}
    if source == "huggingface":
        return {"paper_status": status, "daily_feed_status": status, "upvotes": None}
    if source == "alphaxiv":
        return {"hot_feed_status": status, "hot_rank": None, "likes": None, "views": None, "comments_count": None}
    if source == "radar":
        return {"status": status, "in_curated": None, "in_recent_picks": None, "rating": None}
    if source == project_page.NAME:
        return {"status": "incomplete", "error": status, "pages": []}
    return {"status": status, "repository_candidates": []}


def number_stats(values, denominator):
    items = sorted(value for value in values if type(value) is int)
    return {"known": len(items), "denominator": denominator, "zero": items.count(0),
            "positive": sum(value > 0 for value in items), "max": max(items, default=None),
            "median": median(items) if items else None,
            "p90": items[math.ceil(len(items) * 0.9) - 1] if items else None}


def overlaps(index):
    return {f"{left}+{right}": len(index[left] & index[right]) for left, right in combinations(index, 2)}


def coverage_stats(papers, providers, repositories, extras):
    hits = {source: set() for source in SOURCES}
    resource_types = Counter()
    full = 0
    absent = 0
    new_resources = Counter()
    repo_discoveries = {}
    repo_states = Counter()
    roles = Counter()
    legacy_states, legacy_roles = Counter(), Counter()
    page_checks = Counter() if project_page.NAME in providers else None
    changes = []
    for p in papers:
        pid = p["id"]
        a, h, x, r, g = (p[source] for source in SOURCES)
        signals = {
            "arxiv": bool(a["comment"] or a["journal_ref"]),
            "huggingface": h["paper_status"] == "found",
            "alphaxiv": x["hot_feed_status"] == "found",
            "radar": r["status"] == "found",
            "github": any(repo["status"] == "accessible" for repo in g["repository_candidates"]),
        }
        for source, present in signals.items():
            if present:
                hits[source].add(pid)
        full_checks = {
            "arxiv": a["comment_status"] in {"found", "not_available"},
            "huggingface": h["paper_status"] in {"found", "not_found"}
                and h["daily_feed_status"] in {"found", "not_in_daily_feed"},
            "alphaxiv": x["hot_feed_status"] in {"found", "not_in_feed"},
            "radar": r["in_curated"] is not None and r["in_recent_picks"] is not None,
            "github": providers["github"]["status"] in {"success", "partial", "not_checked"}
                and all(repo["status"] == "accessible" and
                        repositories[repo["repository_key"]]["readme_status"] in {"found", "not_found"}
                        or repo["status"] == "not_found_or_inaccessible"
                        and repositories[repo["repository_key"]].get("error") == "not_found"
                        for repo in g["repository_candidates"]),
        }
        if page_checks is not None:
            project_status = p[project_page.NAME]["status"]
            page_checks[project_status] += 1
            full_checks[project_page.NAME] = project_status in {"complete", "no_candidates"}
        fully_checked = all(full_checks.values())
        full += fully_checked
        resource_types.update({link["type"] for link in p["resource_links"]})
        absent += fully_checked and not any(signals.values()) and not p["resource_links"]
        for link in p["resource_links"]:
            new_resources[f"{link['sources'][0]}:{link['type']}"] += 1
            if link["type"] == "github_repository":
                repo_discoveries.setdefault(link["normalized_url"], link["sources"][0])
        for repo in g["repository_candidates"]:
            repo_states[repo["association_status"]] += 1
            roles[repo["role"]] += 1
            legacy_states[repo["legacy_association_status"]] += 1
            legacy_roles[repo["legacy_role"]] += 1
            if (repo["association_status"], repo["role"]) != (repo["legacy_association_status"], repo["legacy_role"]):
                changes.append({"paper_id": pid, "repository_key": repo["repository_key"],
                                "previous_status": repo["legacy_association_status"],
                                "status": repo["association_status"], "previous_role": repo["legacy_role"],
                                "role": repo["role"], "evidence": repo["evidence"]})
    has_link = {p["id"] for p in papers if p["resource_links"]}
    any_hit = set().union(has_link, *hits.values())
    external_ids = {name: {entry["id"] for entry in rows} for name, rows in extras.items()}
    count_papers = len(papers)
    return {
        "candidate_count": count_papers, "signal_records": count_papers, "fully_checked": full,
        "at_least_one_signal": len(any_hit), "no_observed_signal": count_papers - len(any_hit),
        "fully_checked_no_signal": absent, "no_signal_incomplete": count_papers - len(any_hit) - absent,
        "coverage": {source: len(ids) for source, ids in hits.items()},
        "exclusive_coverage": {source: len(ids - set().union(*(other for key, other in hits.items() if key != source)))
                               for source, ids in hits.items()},
        "provider_intersections": overlaps(hits), "resource_paper_counts": dict(resource_types),
        **({"project_page_checks": {state: page_checks[state] for state in ("complete", "no_candidates", "incomplete")}}
           if page_checks is not None else {}),
        "new_resource_counts": dict(new_resources),
        "external_counts": {source: len(ids) for source, ids in external_ids.items()},
        "external_intersections": overlaps(external_ids),
        "arxiv": {
            "nonempty_comments": sum(bool(p["arxiv"]["comment"]) for p in papers),
            "venue_claims": sum(bool(p["arxiv"]["venue_claim"]) for p in papers),
            "version_mismatches": sum(p["arxiv"]["version_mismatch"] is True for p in papers),
            "comment_statuses": dict(Counter(p["arxiv"]["comment_status"] for p in papers)),
        },
        "huggingface": {"paper_statuses": dict(Counter(p["huggingface"]["paper_status"] for p in papers)),
                        "upvotes": number_stats((p["huggingface"]["upvotes"] for p in papers), count_papers)},
        "github": {
            "papers_with_candidates": sum(any(x["type"] == "github_repository" for x in p["resource_links"]) for p in papers),
            "unique_candidate_repositories": len(repo_discoveries), "known_repositories": len(repositories),
            "unique_repositories_by_first_source": dict(Counter(repo_discoveries.values())),
            "repository_statuses": dict(Counter(r["status"] for r in repositories.values())),
            "associations": dict(repo_states), "roles": dict(roles),
            "association_comparison": {
                "legacy_status_counts": dict(legacy_states), "legacy_role_counts": dict(legacy_roles),
                "changed": len(changes), "changes": changes,
            },
            "stars": number_stats((r["stars"] for r in repositories.values()), len(repositories)),
        },
        "alphaxiv": {"hot_rank": number_stats((p["alphaxiv"]["hot_rank"] for p in papers), count_papers),
                     "entry_statuses": dict(Counter(e["status"] for e in providers["alphaxiv"].get("entries", []))),
                     "extra_metric_coverage": {field: sum(p["alphaxiv"].get(field) is not None for p in papers)
                                               for field in ("likes", "views", "comments_count")}},
        "radar": {"ratings": number_stats((p["radar"]["rating"] for p in papers), len(hits["radar"]))},
    }


CREDENTIAL = re.compile(r"(?i)\bbearer\s+\S+|\b(?:gh[pousr]_|github_pat_|sk-)[a-z0-9_-]{12,}|\bhf_[a-z0-9]{12,}")


def redact(value, secrets, *, keys=False):
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[redacted]")
        return CREDENTIAL.sub("[redacted]", value)
    if isinstance(value, list):
        return [redact(item, secrets, keys=keys) for item in value]
    if isinstance(value, dict):
        return {redact(key, secrets) if keys else key: redact(item, secrets, keys=keys) for key, item in value.items()}
    return value


def collect_signals(papers, input_data, config=Config(), *, github_token=None, alpha_key=None, session_factory=None,
                    project_client_factory=project_page.ProjectClient):
    started = time.monotonic()
    at = utc_now()
    papers = papers[:config.limit]
    options = {"session_factory": session_factory} if session_factory is not None else {}
    budget = HttpBudget(config.max_requests, config.max_runtime_seconds, config.request_timeout_seconds, **options)
    links = {p["id"]: text_links(p["abstract"], "arxiv_abstract", p.get("collected_at") or at) for p in papers}
    records = {p["id"]: {"id": p["id"], "title": p["title"], "announcement_date": p["announcement_date"]}
               for p in papers}
    providers, extras, repositories = {}, {name: [] for name in EXTERNAL.values()}, {}
    caps = {"arxiv": max(3, 3 * math.ceil(len(papers) / 50)), "huggingface": 350, "alphaxiv": 10,
            "radar": 10, "github": 250}
    clients = {
        "arxiv": budget.source("arxiv", "export.arxiv.org", caps["arxiv"], interval=3),
        "huggingface": budget.source("huggingface", "huggingface.co", caps["huggingface"]),
        "alphaxiv": budget.source("alphaxiv", "api.alphaxiv.org", caps["alphaxiv"], alpha_key),
        "radar": budget.source("radar", radar.HOST, caps["radar"], redirect_hosts=(radar.LEGACY_HOST,)),
        "github": budget.source("github", "api.github.com", caps["github"], github_token),
    }
    if project_page.NAME in config.providers:
        github_http = clients.pop("github")
        clients[project_page.NAME] = budget.source(project_page.NAME, "", project_page.REQUEST_CAP)
        clients["github"] = github_http
    try:
        for source, http in clients.items():
            status = "disabled" if source not in config.providers else "not_checked"
            observed, info = {}, {"status": status}
            if papers and source in config.providers:
                try:
                    if source == "arxiv":
                        observed, info, _ = arxiv.collect(papers, http)
                    elif source == "huggingface":
                        observed, info, extras[EXTERNAL[source]] = huggingface.collect(
                            papers, http, days=config.hf_lookback_days,
                            paper_limit=config.hf_max_paper_requests, workers=config.max_workers,
                        )
                    elif source == "alphaxiv":
                        observed, info, extras[EXTERNAL[source]] = alphaxiv.collect(papers, http)
                    elif source == "radar":
                        observed, info, extras[EXTERNAL[source]] = radar.collect(papers, http)
                    elif source == project_page.NAME:
                        observed, info = project_page.collect(
                            papers, {pid: combine_links(rows) for pid, rows in links.items()},
                            project_client_factory(budget), config.max_workers,
                        )
                    else:
                        observed, info, repositories = github.collect(
                            papers, {pid: combine_links(rows) for pid, rows in links.items()}, http)
                except (SourceError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
                    info = {"status": "error", "error": getattr(error, "status", "invalid_payload")}
            providers[source] = {**info, **http.counts()}
            for pid, record in records.items():
                row = dict(observed.get(pid, missing_record(source, info["status"])))
                links[pid].extend(row.pop("links", []))
                record[source] = row
    finally:
        budget.close()

    for pid, record in records.items():
        record["resource_links"] = combine_links(links[pid])
        verification = {item["repository_key"]: item["association_status"]
                        for item in record["github"]["repository_candidates"]}
        # Source URLs retain their initial repository identity; a GitHub rename uses the alias map.
        for link in record["resource_links"]:
            if link["type"] == "github_repository":
                original = link["normalized_url"].removeprefix("https://github.com/")
                key = next((canonical for canonical in verification
                            if original in repositories[canonical]["requested_keys"]), original)
                link["verification_status"] = verification.get(key, "unverified")
                if key in verification and repositories[key]["status"] == "accessible":
                    link["normalized_url"] = f"https://github.com/{key}"
        record["resource_links"] = combine_links(record["resource_links"])
    rows = list(records.values())
    valid = any(row["status"] in {"success", "partial"} for row in providers.values())
    stats = coverage_stats(rows, providers, repositories, extras)
    if project_page.NAME in providers:
        stats["coverage"][project_page.NAME] = sum(
            any(page["status"] in project_page.PARSED_PAGE_STATUSES
                for page in row[project_page.NAME]["pages"])
            for row in rows
        )
    stats.update(budget.stats(), elapsed_seconds=round(time.monotonic() - started, 3),
                 provider_statuses=dict(Counter(p["status"] for p in providers.values())))
    result = {
        "schema_version": "paper-signals-v1", "run_id": uuid4().hex, "collected_at": at,
        "status": "empty_input" if not rows else "complete" if stats["fully_checked"] == len(rows)
                  else "partial" if valid else "no_valid_results",
        "config": asdict(config), "input": {**input_data, "candidate_count": len(rows)},
        "inputs": [{"id": p["id"], "title_sha256": digest(p["title"].encode()),
                    "abstract_sha256": digest(p["abstract"].encode())} for p in papers],
        "providers": providers, "repositories": repositories, "papers": rows,
        "external_candidates": extras, "stats": stats,
    }
    return redact(result, (github_token, alpha_key))


def save_signals(path, result):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(result, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.close()
            os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def summary(result):
    stats = result["stats"]
    lines = [
        "## Paper external signals", "",
        f"Status: **{result['status']}** · {stats['candidate_count']} candidates · {stats['signal_records']} signal records",
        f"Fully checked: {stats['fully_checked']} · At least one signal or link: {stats['at_least_one_signal']}",
        f"No observed signal: {stats['no_observed_signal']} ({stats['no_signal_incomplete']} incomplete)",
        "", "| Provider | Status | Paper coverage | Requests | Retries | Rate limits | Unfinished | Stop |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for name, source in result["providers"].items():
        stopped = source["stop_reason"] or ", ".join(f"{path}: {reason}" for path, reason in source["stopped_paths"].items())
        lines.append(f"| {name} | {source['status']} | {stats['coverage'][name]} | {source['http_requests']} | "
                     f"{source['retries']} | {source['rate_limits']} | {source['unfinished_queries']} | {stopped or 'none'} |")
    lines.extend(["", f"Total: {stats['http_requests']} HTTP requests, {stats['retries']} retries, "
                  f"{stats['rate_limits']} rate limits, {stats['elapsed_seconds']}s. "
                  f"Global budget stop: {stats['budget_exhausted'] or 'none'}.", ""])
    metrics = {
        "arXiv": {**stats["arxiv"], **{k: result["providers"]["arxiv"].get(k) for k in
                                     ("archived_comments", "api_supplemented", "queried_batches")}},
        "HF": {**stats["huggingface"], **{k: result["providers"]["huggingface"].get(k) for k in
                                        ("daily_total", "daily_matches", "paper_info_matches", "paper_info_unfinished", "query_dates")}},
        "GitHub": {**stats["github"], "association_comparison": {
            key: value for key, value in stats["github"]["association_comparison"].items() if key != "changes"
        }},
        "alphaXiv": {**stats["alphaxiv"], **{k: result["providers"]["alphaxiv"].get(k) for k in
                                            ("authentication", "requested_limit", "actual_returned_count",
                                             "verified_arxiv_ids", "hot_feed_status")}},
        "Radar": {**stats["radar"], **{k: result["providers"]["radar"].get(k) for k in
                                      ("curated_total", "picks_total", "curated_matches", "picks_matches",
                                       "curated_valid_ids", "picks_valid_ids", "picks_coverage",
                                       "picks_unmapped_entries", "picks_diagnostic")}},
        "Resource and overlap counts": {k: stats[k] for k in ("new_resource_counts", "resource_paper_counts",
                                                             "provider_intersections", "exclusive_coverage",
                                                             "external_counts", "external_intersections")},
    }
    if project_page.NAME in result["providers"]:
        metrics["Project pages"] = {"paper_checks": stats["project_page_checks"],
                                    **result["providers"][project_page.NAME]}
    for name, values in metrics.items():
        lines.extend([f"### {name}", "", "```json", json.dumps(values, ensure_ascii=False, indent=2), "```", ""])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--archive-ref")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--providers", nargs="+", choices=PROVIDERS, default=SOURCES)
    defaults = Config()
    for name in ("hf_lookback_days", "hf_max_paper_requests", "max_requests", "max_runtime_seconds",
                 "request_timeout_seconds", "max_workers"):
        parser.add_argument("--" + name.replace("_", "-"), type=type(getattr(defaults, name)),
                            default=getattr(defaults, name))
    args = parser.parse_args(argv)
    try:
        if args.output.exists():
            raise ValueError("output already exists; select a new file")
        config = Config(**{key: getattr(args, key) for key in asdict(defaults)})
        papers, provenance = load_archive(args.input)
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.error(str(error))
    result = collect_signals(papers, {**provenance, "archive_ref": args.archive_ref}, config,
                             github_token=os.getenv("GITHUB_TOKEN"), alpha_key=os.getenv("ALPHAXIV_API_KEY"))
    save_signals(args.output, result)
    print(f"{result['status']}: {result['stats']['signal_records']} records, "
          f"{result['stats']['http_requests']} HTTP requests")
    return int(result["status"] == "no_valid_results")


if __name__ == "__main__":
    raise SystemExit(main())
