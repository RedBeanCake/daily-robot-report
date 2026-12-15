"""Hugging Face Daily Papers and exact-ID PaperInfo fallback."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import re

from .http_utils import SourceError, utc_now
from .resources import arxiv_identity, clean_url, combine_links, count, links_from_fields, make_link, text

BASE = "https://huggingface.co"
FIELDS = {"githubRepo": "github_repository", "projectPage": "project", "modelUrls": "model",
          "datasetUrls": "dataset", "model_urls": "model", "dataset_urls": "dataset"}


def unpack(payload):
    if not isinstance(payload, dict):
        return {}
    nested = payload.get("paper")
    if not isinstance(nested, dict):
        return payload
    result = {**nested, **{key: value for key, value in payload.items() if key != "paper" and value is not None}}
    for field in ("upvotes", "publishedAt"):
        if nested.get(field) is not None:
            result[field] = nested[field]
    return result


def metadata(row, pid, version, at):
    links = links_from_fields(row, FIELDS, "huggingface", at)
    for field, kind, prefix in (("linkedModels", "model", ""), ("linkedDatasets", "dataset", "datasets/")):
        items = row.get(field)
        if isinstance(items, list):
            for item in items:
                repo = item.get("id") if isinstance(item, dict) else None
                if isinstance(repo, str) and re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)?", repo):
                    link = make_link(f"{BASE}/{prefix}{repo}", "huggingface", at, kind, field=field)
                    if link:
                        links.append(link)
    links = combine_links(links)
    return {"paper_url": f"{BASE}/papers/{pid}", "upvotes": count(row.get("upvotes")),
            "title": text(row.get("title")), "published_at": text(row.get("publishedAt")),
            "version": version, "collected_at": at, "links": links,
            "githubRepo": next((x["url"] for x in links if x["type"] == "github_repository"), None),
            "projectPage": clean_url(row.get("projectPage")),
            "model_urls": [x["url"] for x in links if x["type"] == "model"],
            "dataset_urls": [x["url"] for x in links if x["type"] == "dataset"]}


def fetch_paper_info(pid, http):
    try:
        payload = http.json(f"{BASE}/api/papers/{pid}", query_path="paper_info")
        if not isinstance(payload, dict):
            raise SourceError("invalid_payload")
        row = unpack(payload)
        identity = arxiv_identity(row.get("id"))
        if not identity or identity[0] != pid:
            raise SourceError("id_mismatch")
        return pid, {"paper_status": "found", "source": "paper_info", **metadata(row, pid, identity[1], utc_now())}
    except SourceError as error:
        status = error.status if error.status in {"not_found", "rate_limited", "budget_exhausted"} else "error"
        if error.status == "provider_stopped":
            return pid, {"paper_status": "not_checked", "error": error.status, "stop_reason": error.reason}
        return pid, {"paper_status": status, "error": error.status, "collected_at": utc_now()}


def collect(papers, http, *, days, paper_limit, workers, today=None, retain_daily_observations=False, on_daily=None):
    today = today or datetime.now(timezone.utc).date()
    dates = []
    daily, appearances = {}, {}
    daily_observations = {}
    for offset in range(days):
        day = (today - timedelta(days=offset)).isoformat()
        seen = set()
        page_status = "success"
        end_reason = "empty_page"
        pages = 0
        position = 0
        for page in range(5):
            try:
                items = http.json(f"{BASE}/api/daily_papers", params={"date": day, "limit": 100, "p": page},
                                  query_path="daily_feed")
                if not isinstance(items, list):
                    raise SourceError("invalid_payload")
                pages += 1
                if not items:
                    break
                new = 0
                at = utc_now()
                for item in items:
                    position += 1
                    row = unpack(item)
                    identity = arxiv_identity(row.get("id"))
                    if not identity:
                        continue
                    pid, version = identity
                    if pid in seen:
                        continue
                    new += 1
                    seen.add(pid)
                    observation = {**metadata(row, pid, version, at), "hf_daily_date": day}
                    if on_daily is not None:
                        on_daily(pid, observation, position)
                    daily.setdefault(pid, observation)
                    appearances.setdefault(pid, []).append(day)
                    if retain_daily_observations:
                        daily_observations.setdefault(pid, []).append(observation)
                if not new:
                    end_reason = page_status = "repeated_page" if seen else "invalid_payload"
                    break
            except SourceError as error:
                end_reason = page_status = error.status
                break
        else:
            end_reason = page_status = "page_limit"
        dates.append({"date": day, "pages": pages, "status": page_status, "valid_ids": len(seen),
                      "complete": page_status == "success", "end_reason": end_reason})

    complete = bool(dates) and all(d["status"] == "success" for d in dates)
    unmatched_status = "not_in_daily_feed" if complete else "not_checked" if not dates else "error"
    if dates and not complete:
        states = {entry["status"] for entry in dates}
        if states <= {"budget_exhausted", "success"}:
            unmatched_status = "budget_exhausted"
        elif states <= {"rate_limited", "success"}:
            unmatched_status = "rate_limited"

    pending = [p["id"] for p in papers if p["id"] not in daily][:paper_limit]
    fallback = {}
    if pending:
        with ThreadPoolExecutor(max_workers=min(workers, len(pending))) as pool:
            fallback = dict(pool.map(lambda pid: fetch_paper_info(pid, http), pending))
    records = {}
    for p in papers:
        pid = p["id"]
        result = {"paper_status": "not_checked", "upvotes": None, "daily_feed_status": unmatched_status,
                  "hf_daily_date": None, "paper_url": None, "published_at": None, "githubRepo": None,
                  "projectPage": None, "model_urls": [], "dataset_urls": [], "collected_at": None, "links": []}
        if pid in daily:
            result.update(daily[pid], paper_status="found", daily_feed_status="found", source="daily_feed",
                          daily_dates=appearances[pid])
            if retain_daily_observations:
                result["daily_observations"] = daily_observations[pid]
        elif pid in fallback:
            result.update(fallback[pid])
        records[pid] = result
    ids = {p["id"] for p in papers}
    outside = [{"id": pid, "source": "huggingface_daily", "daily_dates": appearances[pid], **entry}
               for pid, entry in daily.items() if pid not in ids]
    good = bool(daily) or any(d["status"] == "success" for d in dates) or any(
        r["paper_status"] in {"not_found", "found"} for r in records.values()
    )
    incomplete = any(d["status"] != "success" for d in dates) or not retain_daily_observations and any(
        r["paper_status"] not in {"not_found", "found"} for r in records.values()
    )
    status = "partial" if good and incomplete else "success" if good else "error"
    if retain_daily_observations and not dates:
        status = "not_checked"
    info = {"status": status,
            "query_dates": dates, "daily_total": len(daily), "daily_entries": sum(d["valid_ids"] for d in dates),
            "daily_matches": len(ids & daily.keys()), "paper_info_matches": sum(
                r["paper_status"] == "found" for r in fallback.values()
            ), "paper_info_candidates": len(pending), "paper_info_unfinished": sum(
                r["paper_status"] not in {"not_found", "found"} for r in records.values()
            ), "source_url": f"{BASE}/api/daily_papers"}
    return records, info, outside
