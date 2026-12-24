"""External reading layer. Export is offline. Only explicit IDs can incur cost."""
import argparse
from dataclasses import replace
from collections import Counter, defaultdict
from datetime import date, datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from paper_discovery import SCHEMA, metadata, unified, read_json, write_json
from paper_signal_sources.resources import arxiv_identity, count

PROMPTS = Path(__file__).with_name("prompts")
PROMPT = (PROMPTS / "external-brief-v2.md").read_text()
LEGACY_PROMPT = (PROMPTS / "external-brief-v1.md").read_text()
OUTPUT_KEYS = ("title_zh", "research_question", "core_idea")
MODEL = "qwen3.8-flash"
CAP = 1024


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def binding(m, prompt=PROMPT):
    return digest([m["id"], m["version"], m["title_sha256"], m["abstract_sha256"],
                   MODEL, False, CAP, prompt, "main-body-v1"])


def valid_text(value):
    return (isinstance(value, str) and re.search(r"[一-鿿]", value)
            and not re.search(r"sk-[a-zA-Z0-9_-]{12,}|Bearer\s+\S+", value, re.I))


def cached(cache, m):
    # Different keys keep both versions intact. A valid V1 is never a paid upgrade job.
    for prompt, keys in ((PROMPT, OUTPUT_KEYS), (LEGACY_PROMPT, ("title_zh", "brief"))):
        record = cache.get(binding(m, prompt))
        if not isinstance(record, dict):
            continue
        fields = {k: record.get(k) for k in (*keys, "body_sha256")}
        if (digest(fields) == record.get("checksum") and all(valid_text(fields[k]) for k in keys)
                and isinstance(fields["body_sha256"], str)
                and re.fullmatch("[0-9a-f]{64}", fields["body_sha256"])):
            return fields


def brief_profile():
    from paper_l2_dashscope import load_profiles
    path = Path(__file__).with_name("configs") / "dashscope-l2-final-selection-cn-beijing.json"
    _, _, profiles = load_profiles(read_json(path, {}), models=[MODEL])
    return replace(profiles[MODEL], stream=False, thinking="off", send_search_flag=False)


def generate(rows, selected, private, cache, save, *, fetch=None, complete=None,
             account=None, imports=None):
    """One bounded acquisition batch, no automatic retry of paid requests."""
    from paper_fulltext_fetch import acquire, accepted_document, read_local_html
    from paper_html_parser import parse_html
    from paper_document import to_markdown
    from paper_l2_model_experiment import folded, safe_to_publish, unique_json_object
    from paper_l2_dashscope import token_usage
    profile = brief_profile()
    jobs = {r["id"]: r["external"]["metadata"] for r in rows
            if r.get("action") == "brief_candidate" and r["id"] in selected
            and not cached(cache, r["external"]["metadata"])}
    if not jobs:
        return {}
    if len(jobs) > 10:
        raise ValueError("Select at most ten papers")
    if complete is None:
        import paper_document
        if not hasattr(paper_document, "body_ids"):
            raise RuntimeError("Body-only parser required (PR #44). No requests sent.")
        from openai import OpenAI
        from paper_l2_dashscope import BASE_URLS
        client = OpenAI(api_key=os.environ["DASHSCOPE_API_KEY"], base_url=BASE_URLS["cn-beijing"],
                        max_retries=0, timeout=90)
        complete = client.chat.completions.create
    targets = [dict(m, expected_abstract=m["abstract"]) for m in jobs.values()]
    results = (fetch or acquire)(targets, cache_dir=private, require_local_body=True)["results"]
    statuses = dict.fromkeys(jobs, "not_attempted")
    for t, result in zip(targets, results, strict=True):
        pid = t["id"]
        html = result.get("html") or {}
        statuses[pid] = "body_unavailable"
        if (result["id"], result["version"]) != (pid, t["version"]):
            statuses[pid] = "version_mismatch"
            continue
        if not accepted_document(html):
            reason = html.get("status") or result.get("status")
            if reason in {"not_available", "size_limit", "version_mismatch", "version_unverified",
                          "rate_limited", "access_denied", "timeout", "network_error", "budget_skipped",
                          "invalid_content"}:
                statuses[pid] = reason
            continue
        try:
            doc = parse_html(read_local_html(private, t, html), arxiv_id=pid, arxiv_version=t["version"],
                             title=t["title"], source_url=html["final_url"], source_sha256=html["sha256"],
                             verification_basis=html["verification_basis"])
            body = to_markdown(doc, include_references=False, include_appendix=False)
            if not body.strip():
                statuses[pid] = "empty_body"
                continue
            body_hash = sha256(body.encode()).hexdigest()
            # Earlier pilots saved body hashes, not the complete metadata binding.
            prior = (imports or {}).get(f"{pid}v{t['version']}")
            if prior and prior.get("body_sha256") == body_hash and cached({binding(t): prior}, t):
                cache[binding(t)] = prior
                save(cache)
                statuses[pid] = "imported"
                continue
            messages = [{"role": "system", "content": PROMPT},
                        {"role": "user", "content": t["title"]+"\n"+body}]
            try:
                estimate = profile.request_estimate(messages, CAP)
            except ValueError as error:
                if str(error) != "input_exceeds_conservative_context_prescreen":
                    raise
                statuses[pid] = "context_limit"
                continue
            if account and not account.reserve(pid, estimate.cost_cny, binding=binding(t)):
                statuses[pid] = "budget_skipped"
                continue
            statuses[pid] = "api_error"
            reply = complete(**profile.request_payload(messages, CAP))
            if account:
                usage = token_usage(reply)
                account.settle(pid, profile.estimate(usage), usage)
            statuses[pid] = "invalid_output"
            answer = reply.choices[0]
            if answer.finish_reason != "stop":
                continue
            raw = json.loads(answer.message.content, object_pairs_hook=unique_json_object)
            fields = {k: raw[k] for k in OUTPUT_KEYS}
            if (not all(valid_text(v) for v in fields.values())
                    or fields["research_question"].strip() == fields["core_idea"].strip()
                    or not safe_to_publish(fields, folded(body))):
                continue
            fields["body_sha256"] = body_hash
            cache[binding(t)] = dict(fields, checksum=digest(fields), model=reply.model,
                                     usage=token_usage(reply))
        except Exception as exc:
            if getattr(exc, "status_code", None) in (401, 403, 429):
                statuses[pid] = "provider_stop"
                break
            continue
        save(cache)
        statuses[pid] = "generated"
    return statuses


def events(paper):
    # Keep one latest observation for each platform date. Hot has no publication day.
    for source, history in paper["sources"].items():
        if source not in {"hf", "hot", "radar"}:
            raise ValueError("Invalid source")
        latest = {}
        for e in sorted(history.values(), key=lambda x: x["at"]):
            at = datetime.fromisoformat(e["at"])
            day = at.date() if source == "hot" else date.fromisoformat(e["source_day"])
            latest[day.isoformat()] = dict(source=source, at=at.isoformat(),
                                           position=count(e.get("position")), rating=count(e.get("rating")),
                                           upvotes=count(e.get("upvotes")), version=count(e.get("version")))
        for day, event in latest.items():
            yield dict(event, day=day)


def project(site, rows, cache, *, checks=None):
    root = site / "library"
    index = read_json(root / "index.json", {})
    shards = defaultdict(list)
    texts = defaultdict(dict)
    counts = Counter()
    latest_hot = max((datetime.fromisoformat(e["at"]).isoformat() for r in rows if r["external"]
                      for e in r["external"]["sources"].get("hot", {}).values()), default=None)
    for r in rows:
        ext, orig, pid = r["external"], r["library"], r["id"]
        action = r.get("action")
        if not ext or not action:
            continue
        counts[action] += 1
        m = ext.get("metadata")
        if not orig and (not m or action == "metadata_pending"):
            continue
        item = dict(id=pid, discovered=datetime.fromisoformat(ext["first_discovered_at"]).isoformat())
        if orig:
            item["libraryDay"] = orig["date"]
        else:
            item.update(version=m["version"], title=m["title"], tags=[], externalOnly=True)
        same = not orig or (m and orig.get("version") == m["version"] and orig["title"] == m["title"])
        if same and m and action not in ("check_version", "metadata_pending"):
            item["published"] = m["published_at"]
            saved = cached(cache, m) if action == "brief_candidate" else None
            if saved:
                item["title_zh"] = saved["title_zh"]
                if "brief" in saved:
                    item["brief"] = saved["brief"]
                else:
                    # Keep the searchable text projection readable by older clients.
                    item["brief_sections"] = {k: saved[k] for k in ("research_question", "core_idea")}
                    item["brief"] = saved["research_question"] + "\n" + saved["core_idea"]
                counts["published_briefs"] += 1
            if not orig:
                item["textDay"] = item["discovered"][:10]
                texts[item["textDay"]][pid+"v"+str(m["version"])] = m["abstract"]
        if action in ("check_version", "metadata_pending") or not same:
            item["checkVersion"] = True
        if orig and item.get("brief"):
            # Keep an announcement-day permalink readable outside the observation window.
            shards[orig["date"]].append(dict(item, event=None))
        first_day = item["discovered"][:10]
        appearances = list(events(ext))
        if not any(e["day"] == first_day for e in appearances):
            shards[first_day].append(dict(item, event=None, discoveryOnly=True,
                                          observedSources=sorted(
                                              k for k, history in ext["sources"].items()
                                              if any(x["at"][:10] <= first_day for x in history.values()))))
        for e in appearances:
            # Retain earlier observations so an as-of view never uses a later rating.
            if e["source"] in ("radar", "hf"):
                e["observations"] = sorted(
                    [[x["at"], count(x.get("rating" if e["source"] == "radar" else "upvotes")),
                      count(x.get("version")), count(x.get("position"))]
                     for x in ext["sources"][e["source"]].values() if x["source_day"] == e["day"]])
            shards[e["day"]].append(dict(item, event=e))
    for day, items in shards.items():
        write_json(root / "external" / (day+".json"), items)
    for day, items in texts.items():
        write_json(root / "external" / ("text-"+day+".json"), items)
    index["source_checks"] = checks or {}
    index["latest_hot"] = latest_hot[:10] if latest_hot else None
    index["latest_hot_at"] = latest_hot
    index["external_days"] = sorted(shards, reverse=True)
    index["external_pending"] = counts["metadata_pending"]
    write_json(root / "index.json", index)
    return dict(counts)


def inputs(site, path):
    state = read_json(path, {})
    if state.get("schema_version") != SCHEMA:
        raise ValueError("Invalid discovery state")
    for pid, p in state["papers"].items():
        datetime.fromisoformat(p["first_discovered_at"])
        if arxiv_identity(pid) != (pid, None):
            raise ValueError("Invalid ID")
        if not list(events(p)):
            raise ValueError("Missing observation")
        if "metadata" in p:
            m = p["metadata"]
            checked = metadata(m)
            if m.get("published_at"):
                datetime.fromisoformat(m["published_at"])
            if checked["id"] != pid or any(checked[k] != m[k] for k in ("title_sha256", "abstract_sha256")):
                raise ValueError("Invalid metadata binding")
    rows = list(unified(site, state))
    archives = {}
    for r in rows:
        if r.get("action") == "brief_candidate" and r["library"]:
            row, m = r["library"], r["external"]["metadata"]
            day = date.fromisoformat(row.get("archive") or row["date"])
            if day not in archives:
                archives[day] = read_json(site / "data/arxiv" / f"{day}.json", {})
            archive = archives[day]
            if not any(x.get("id") == r["id"] and x.get("version") == row.get("version") == m["version"]
                       and x.get("abstract") == m["abstract"] and row["title"] == m["title"]
                       for x in archive.get("papers", [])):
                r["action"] = "check_version"
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("site", "state", "private"):
        parser.add_argument("--"+name, required=True, type=Path)
    parser.add_argument("--generate", nargs="+", default=[], help="Explicit base IDs only. Paid.")
    args = parser.parse_args()
    site, private = args.site.resolve(), args.private.resolve()
    if (site == Path(__file__).resolve().parent or site == Path.cwd() or (site / ".git").exists() or not (site / "library/index.json").is_file()
            or private.is_relative_to(site) or args.state.resolve().is_relative_to(site)):
        parser.error("Use a prepared site with separate private files")
    rows = inputs(site, args.state)
    path = private / "briefs.json"
    cache = read_json(path, {})
    if args.generate:
        from paper_fulltext_fetch import private_cache
        print(generate(rows, set(args.generate), private_cache(private), cache, lambda c: write_json(path, c)))
    print(project(site, rows, cache))


if __name__ == "__main__":
    main()
