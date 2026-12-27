"""Build the static reader's public files from a clean checkout, without running the pipeline."""
from datetime import date as calendar_date
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory


def fields(row, names):
    return {name: row[name] for name in names if name in row}


SUMMARY_FIELDS = ("id", "version", "date", "archive", "title", "title_zh", "topic", "tags", "heat", "code",
                  "signals", "status", "report", "stage1", "stage2", "reason", "r", "t", "category", "core_incomplete")


SIGNALS = ("signals", "heat", "code")
REPORT = ("report", "stage1", "stage2", "status", "core_incomplete", "tags")
REVIEW = ("r", "t", "category", "topic", "reason", *REPORT)


def summary_hash(row):
    return sha256(json.dumps(row, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def merge_edition(item, current, detail):
    """Resolve a single public row. A reading report is independent of mutable signals."""
    saved = fields(item["summary"], SUMMARY_FIELDS)
    saved_detail = {**fields(saved, ("id", "version")), "l1": item["l1"]}
    if current is None:
        return saved, saved_detail

    # Never attach a historical analysis to another version or changed input.
    hashes = detail.get("content_hashes", {})
    if (not saved.get("title") or not saved.get("version")
            or fields(current, ("id", "version", "title")) != fields(saved, ("id", "version", "title"))
            or detail.get("version") != saved["version"]
            or hashes.get("title_sha256") != sha256(saved["title"].encode()).hexdigest()
            or hashes.get("abstract_sha256") != item.get("abstract_sha256")
            or not hashes.get("abstract_sha256")):
        return current, detail

    # A newer official report wins. Its absence alone must not erase the historical one.
    row = dict(current)
    if not row.get("title_zh"):
        row["title_zh"] = saved.get("title_zh")
    if row.get("report") and row["report"] != item.get("base_report"):
        return row, detail

    if item.get("base_review_sha256") == summary_hash(fields(current, REVIEW)):
        # The replay supersedes the initial review, but not later production changes.
        row = {**saved, **fields(row, ("title_zh", "l3"))}
        detail = saved_detail
        if item.get("base_signals_sha256") != summary_hash(fields(current, SIGNALS)):
            for name in SIGNALS:
                row.pop(name, None)
            row.update(fields(current, SIGNALS))
    elif saved.get("report"):
        # A newly ingested L1 row can still display a matching historical report.
        for name in REPORT:
            row.pop(name, None)
        row.update(fields(saved, REPORT))
    return row, detail


def public_records(rows):
    keys = ("contribution", "inspiration_reason", "exclude_reason", "uncertainty_reason")
    return [{**fields(p, ("id", "version")), "l1": fields(p.get("l1") or {}, keys)} for p in rows]


def digest_sections(markdown):
    """Extract only visible sections from an already validated public report."""
    sections = {}
    field = None
    names = {"研究问题": "question", "核心思路": "idea", "**Task**": "question",
             "**Motivation**": "question", "**Core Idea**": "idea"}
    for line in markdown.splitlines():
        line = line.strip()
        if line.startswith("<details"):
            break
        if line.startswith("#") or re.fullmatch(r"\*\*[^*]+\*\*", line):
            field = names.get(line.lstrip("# "))
        elif field and line:
            sections.setdefault(field, []).append(line.removeprefix("- "))
    return sections


def historical_rating(text):
    """Only explicit, unambiguous scores from the full-paper review are eligible."""
    marker = "<summary>R/T 评分依据与证据</summary>"
    if text.count(marker) != 1:
        return None
    section = text.split(marker)[1].split("</details>")[0]
    scores = re.findall(r"^- \*\*([RT]) ([0-5])\*\* ", section, re.M)
    flags = re.findall(r"^- \*\*(硬排除|不确定)\*\* (是|否)(?: |$)", section, re.M)
    if ([k for k, _ in scores] != ["R", "T"] or
            [k for k, _ in flags] != ["硬排除", "不确定"]):
        return None
    return dict(r=int(scores[0][1]), t=int(scores[1][1]),
                excluded=flags[0][1] == "是", uncertain=flags[1][1] == "是")


def prepare(root, output, *, require_digest=False):
    root = root.resolve()
    output.mkdir()  # Never publish stale files from an existing directory.

    def source(name):
        path = root / name
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"Missing or symlinked site file: {name}")
        return path

    def target(name):
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def copy(name):
        shutil.copyfile(source(name), target(name))

    def read(name):
        return json.loads(source(name).read_bytes())

    def write(name, data):
        target(name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def day(value):
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError("Invalid archive date")
        return value

    for name in ("index.html", "history.html", "library.js", "library.css", "reader.webp", "background-anpu.webp", "background-mikasa.webp", "background-qin.webp", "avatar.png",
                 "library/index.json", "data/legacy-filters.json"):
        copy(name)
    if os.getenv("OHANA_PLATES_PAUSED")!="true" and (root/"preview/plates.js").is_file():
        # Share the viewer, never copy Preview's catalog, routes or preferences.
        from scripts.build_preview import illustrated, vendor_files
        try:
            reader=source("preview/source.js").read_text()+"\n"+source("preview/plates.js").read_text()
            js = illustrated(source("library.js").read_text(), reader, production=True).replace('++currentRead','advanceReader()')
            vendor_files(output)
            css = source("library.css").read_text()+"\n"+source("preview/plates.css").read_text()
        except (OSError, ValueError):
            shutil.rmtree(output/"pdfjs",ignore_errors=True)
            print("::warning::Using the bundled reader without incremental illustrations")
        else:
            target("library.js").write_text(js)
            target("library.css").write_text(css)
            version = sha256((js+css).encode()).hexdigest()[:16]
            target("index.html").write_text(re.sub(r'(library\.(?:js|css)\?v=)[^"]+', r'\g<1>'+version, source("index.html").read_text()))
    history = source("history.html").read_text(encoding="utf-8")
    archives = re.findall(r"\((archive/[\w-]+\.html)\)", history)
    if not archives or len(archives) != history.count("(archive/"):
        raise ValueError("Missing or unsupported history links")
    for name in archives:
        copy(name)

    # Only include files reachable from the reader's manifests. Strip run logs,
    # delivery state, queues and model intermediates from mixed-purpose JSON.
    legacy = read("data/legacy-filters.json")
    dates = {day(d) for d in legacy}
    for filename in {f for files in legacy.values() for f in files}:
        if not re.fullmatch(r"[0-9]{8}T[0-9]{6}-[a-f0-9]{32}\.json", filename):
            raise ValueError("Invalid legacy run filename")
        path = f"data/paper-filter/{filename}"
        keys = ("id", "title", "title_zh", "score", "reason", "status", "announcement_date")
        write(path, {"papers": [fields(p, keys) for p in read(path)["papers"]
                                if p["status"] == "success"]})

    manifest = read("library/index.json")
    catalog = {entry["date"]: entry for entry in manifest["days"]}
    published = {}
    for entry in manifest["days"]:
        date = day(entry["date"])
        index = f"library/days/{date}.json"
        copy(index)  # Public summary rows produced by paper_library.write_index.
        for row in read(index):
            if row.get("id"):
                published[row["id"]] = date
            dates.add(day(row.get("archive") or date))
            for report in (row.get("report"), row.get("l3")):
                if report:
                    if not re.fullmatch(r"[\w.-]+\.md", report):
                        raise ValueError("Invalid reading report filename")
                    copy(f"library/reports/{report}")

        records = f"library/records/{date}.json"
        write(records, public_records(read(records)))

    # Read-only historical editions never enter Library.rows, delivery, paid queues or caches.
    # Merge at packaging time, retaining the original files and deferring to later production updates.
    for snapshot in sorted((root / "library/editions").glob("*.json")):
        date = day(snapshot.stem)
        index = f"library/days/{date}.json"
        records = f"library/records/{date}.json"
        rows = {r["id"]: r for r in read(index)} if date in catalog else {}
        details = {p["id"]: p for p in read(records)} if date in catalog else {}
        for item in read(f"library/editions/{date}.json"):
            row = item["summary"]
            pid = row["id"]
            if row["date"] != date or not re.fullmatch(r"[0-9]{4}\.[0-9]{4,5}", pid):
                raise ValueError("Invalid reading edition")
            # Preserve old direct Markdown links even after a new revision takes priority.
            for report in {row.get("report"), item.get("base_report")} - {None}:
                path = f"library/reports/{report}"
                prefix = f'{pid}v{row["version"]}-'
                if (not re.fullmatch(re.escape(prefix) + r"[0-9a-f]{16}\.md", report)
                        or report != prefix + sha256(source(path).read_bytes()).hexdigest()[:16] + ".md"):
                    raise ValueError("Invalid edition report")
                copy(path)
            if published.get(pid, date) != date:
                continue
            published[pid] = date
            dates.add(day(row["archive"]))
            rows[pid], details[pid] = merge_edition(item, rows.get(pid), details.get(pid, {}))
        write(index, list(rows.values()))
        write(records, public_records(details.values()))
        catalog[date] = {"date": date, "count": len(rows)}
    if (root / "library/editions").is_dir():
        write("library/index.json", {**manifest, "days": [catalog[d] for d in sorted(catalog, reverse=True)]})

    # Resolve scores after overlays, so mutable signals cannot attach a stale assessment.
    for date in catalog:
        index = f"library/days/{date}.json"
        rows = json.loads((output / index).read_bytes())
        changed = False
        digest = {}
        for row in rows:
            report = row.get("report")
            if not report:
                continue
            if row.get("id") and row.get("version"):
                body = (output / "library/reports" / report).read_bytes()
                prefix = f"{row['id']}v{row['version']}-"
                if not body.strip() or report != prefix + sha256(body).hexdigest()[:16] + ".md":
                    for field in ("report", "fulltext_rt", "protocol"):
                        row.pop(field, None)
                    row["status"] = "report_invalid"
                    changed = True
                    continue
                if sections := digest_sections(body.decode()):
                    digest[report] = sections
            if not row.get("id") or not row.get("version") or row.get("protocol") or row.get("fulltext_rt"):
                continue
            scores = historical_rating(body.decode())
            if scores:
                row["fulltext_rt"] = scores
                changed = True
        if digest:
            write(f"library/digest/{date}.json", digest)
        if changed:
            write(index, rows)

    for date in sorted(dates):
        path = f"data/arxiv/{date}.json"
        write(path, {"papers": [fields(p, ("id", "version", "abstract"))
                                for p in read(path)["papers"]]})
    if require_digest and not (root / "data/external/discovery.json").is_file():
        raise ValueError("Missing external discovery data")
    if (root / "data/external/discovery.json").exists():
        # Stage the optional layer separately. Commit the index last. Core validation
        # errors above must still abort publication.
        try:
            from paper_external import inputs, project
            rows = inputs(output, source("data/external/discovery.json"))
            cache = read("data/external/briefs.json") if (root / "data/external/briefs.json").exists() else {}
            with TemporaryDirectory(dir=output.parent) as tmp:
                stage = Path(tmp)
                index = Path("library/index.json")
                external = Path("library/external")
                (stage / external).mkdir(parents=True)
                shutil.copyfile(output / index, stage / index)
                discovery = read("data/external/discovery.json")
                # Allow-list public fields. Never export diagnostics or provider responses.
                checks = {day(k): fields(v, ("at", "radar", "hot", "hf"))
                          for k, v in discovery.get("source_checks", {}).items()}
                for day_key, snapshot in discovery.get("hot_snapshots", {}).items():
                    check = checks.setdefault(day(day_key), {})
                    check.setdefault("hot", snapshot.get("status"))
                    check["hotAt"] = snapshot.get("collected_at")
                project(stage, rows, cache, checks=checks)
                from scripts.digest import assemble
                overlays = {path.stem[7:]: read(path.relative_to(root).as_posix())
                            for path in (root / "data/external").glob("digest-????-??-??.json")}
                failures = assemble(output, stage, discovery, overlays)
                if failures:
                    print(f"::warning::Incomplete digest pairs ({len(failures)}): {failures[:10]}")
                    if require_digest:
                        raise ValueError("External digest has unresolved evidence")
                (stage / external).replace(output / external)
                (stage / index).replace(output / index)
        except Exception as error:
            if require_digest:
                raise RuntimeError("External digest validation failed. Keep the previous site.") from error
            shutil.rmtree(output / "library/external", ignore_errors=True)
            print(f"::warning::External layer skipped ({type(error).__name__}); publishing core library only.")
    seed = root / "library/plates"
    if seed.is_dir():
        from scripts.plates import build
        build(output, sources=[seed])
    print(f"Prepared {len(archives)} historical reports and {len(dates)} abstract archives.")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import argparse
    cli = argparse.ArgumentParser()
    cli.add_argument('output', type=Path)
    cli.add_argument('--require-digest', action='store_true')
    args = cli.parse_args()
    prepare(Path.cwd(), args.output, require_digest=args.require_digest)
