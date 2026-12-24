"""Resolve and check both reading fields for every external issue, without inference."""
from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
import json
import re

FIELDS = ("research_question", "core_idea")
METHOD = re.compile(
    r"^(?:为此|对此|针对(?:这|上述)|本(?:文|工作|研究)|作者|我们|该方法|该框架|"
    r"[A-Za-z0-9 -]{2,32}(?:提出|采用|将|引入|通过|利用|设计|使用)|"
    r"(?:to (?:address|tackle|overcome|solve)|here[, ]|in this (?:work|paper)|"
    r"we (?:introduce|propose|develop|present|construct|build|design|use|provide|study|derive|investigate)|our (?:approach|method)))", re.I)
RESULT = re.compile(r"^(?:实验(?:表明|结果|显示)|结果(?:表明|显示)|评测结果|our results|experiments|we (?:find|show) that)", re.I)


def complete(pair):
    return (isinstance(pair, dict) and all(isinstance(pair.get(k), str) and pair[k].strip() for k in FIELDS)
            and pair[FIELDS[0]].strip() != pair[FIELDS[1]].strip())


def checked_edit(edit, text, kind):
    if (not complete(edit) or edit.get("source") != kind or not text
            or edit.get("sha256") != sha256(text.encode()).hexdigest()):
        return None
    result = {k: edit[k].strip() for k in FIELDS}
    if isinstance(edit.get("title_zh"), str):
        result["title_zh"] = edit["title_zh"]
    return dict(result, source=kind)


def excerpts(text, title, kind):
    """Copy evidence, never generate a method or classify numbers as the question."""
    text = " ".join(text.split())
    if not text or not title:
        return None
    chunks = [s.strip() for s in re.split(r"(?<=[。！？])|(?<=[.?!])\s+(?=[A-Z])", text) if s.strip()]
    start = next((i for i, s in enumerate(chunks[:7]) if METHOD.search(s)), None)
    if start is None:
        # Prefer an explicit transition over a fixed first-sentence split.
        cue = r"提出|设计|构建|引入|采用|利用|通过|架构|将.+转化|we propose|our method|we introduce|our approach"
        start = next((i for i, s in enumerate(chunks[1:6], 1)
                      if re.search(cue, s, re.I) and not RESULT.search(s)), None)
    if start is None:
        start = 1 if len(chunks) > 1 and not RESULT.search(chunks[1]) else 0

    # When the abstract opens with its contribution the title is the safest topic.
    def join(parts):
        return re.sub(r"(?<=[。！？]) ", "", " ".join(parts))

    question = join(chunks[:start]) if start else title.strip()
    end = next((i for i in range(start+1, len(chunks)) if RESULT.search(chunks[i])), len(chunks))
    idea = join(chunks[start:min(start+3, end)])
    pair = dict(research_question=question, core_idea=idea, source=kind, excerpt=True,
                title_as_question=not start)
    return pair if complete(pair) else None


def relevant(item, day):
    event = item.get("event") or {}
    return bool(event or item.get("discoveryOnly")) and (
        event.get("source") == "hf" or item["discovered"][:10] == day)


def assemble(output, stage, discovery, overlays):
    """Join using the same snapshot, HF, first-seen and base-report rules as externalDigest."""
    library = output / "library"
    external = stage / "library/external"
    days = {}
    reports = {}
    for path in (library / "days").glob("*.json"):
        days[path.stem] = {r["id"]: r for r in json.loads(path.read_bytes()) if "id" in r}
    for path in (library / "digest").glob("*.json"):
        reports[path.stem] = json.loads(path.read_bytes())
    archives = {}
    failures = []
    def archive_pair(base, day):
        archive = base.get("archive") or day
        if archive not in archives:
            data = json.loads((output / "data/arxiv" / (archive + ".json")).read_bytes())
            archives[archive] = {(p["id"], p["version"]): p["abstract"] for p in data["papers"]}
        text = archives[archive].get((base["id"], base["version"]), "")
        return excerpts(text, base["title"], "abstract")

    for path in sorted(external.glob("????-??-??.json")):
        day = path.stem
        issue = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        edits = overlays.get(issue, {})
        items = json.loads(path.read_bytes())
        counts, resolved = Counter(), {}
        conflicts = set()
        for item in items:
            event = item.get("event") or {}
            row = days.get(item.get("libraryDay"), {}).get(item["id"], item)
            versions = [event.get("version"), *(x[2] for x in event.get("observations", []))]
            if item.get("checkVersion") or any(v and v != row.get("version") for v in versions):
                conflicts.add(item["id"])
        for item in items:
            pid = item["id"]
            if not relevant(item, day) or days.get(issue, {}).get(pid, {}).get("report"):
                continue
            if pid not in resolved:
                base_day = item.get("libraryDay")
                base = days.get(base_day, {}).get(pid, {})
                meta = discovery["papers"][pid].get("metadata") or {}
                report = base.get("report")
                parts = reports.get(base_day, {}).get(report) or {}
                fields = {k: " ".join(parts.get(col, [])).strip()
                          for k, col in zip(FIELDS, ("question", "idea"))}
                mode, pair = "unresolved", None
                fields_out = {}
                if report and complete(fields):
                    mode = "L2"
                elif not item.get("checkVersion") and complete(item.get("brief_sections")):
                    mode = "V2"
                elif (not item.get("checkVersion") and meta and
                      (base or item).get("version") == meta["version"] and
                      (base or item).get("title") == meta["title"]):
                    kind = "brief" if item.get("brief") else "abstract"
                    text = item.get("brief") or meta["abstract"]
                    edit = edits.get(f"{pid}v{meta['version']}")
                    pair = checked_edit(edit, text, kind)
                    if pair:
                        mode = "edited_" + kind
                    else:
                        pair = excerpts(text, meta["title"], kind)
                        if pair:
                            mode = "excerpt_" + kind
                if pair:
                    fields_out["issue_brief"] = pair
                # Source filters can hide a report or brief on version conflict.
                # Never replace a verified pair with the filtered view's fallback.
                if (base and mode == "unresolved") or pid in conflicts:
                    local = archive_pair(base, base_day) if base else None
                    if (not base and meta and not item.get("checkVersion")
                            and meta["version"] == item.get("version") and meta["title"] == item.get("title")):
                        local = excerpts(meta["abstract"], meta["title"], "abstract")
                    if local:
                        fields_out["library_excerpt"] = dict(local, edition=f"{pid}v{(base or item)['version']}")
                        if mode == "unresolved":
                            mode = "library_abstract"
                    elif pid in conflicts:
                        mode = "unresolved"
                if mode == "unresolved":
                    failures.append((issue, pid))
                counts[mode] += 1
                resolved[pid] = fields_out
            item.update(resolved[pid])
        if counts:
            print("External digest", issue, sum(counts.values()), dict(counts))
        path.write_text(json.dumps(items, ensure_ascii=False))
    return failures
