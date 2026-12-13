"""Build the static reader's public files from a clean checkout, without running the pipeline."""
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sys


def fields(row, names):
    return {name: row[name] for name in names if name in row}


SUMMARY_FIELDS = ("id", "version", "date", "archive", "title", "title_zh", "topic", "tags", "heat", "code",
                  "signals", "status", "report", "stage1", "stage2", "reason", "r", "t", "category", "core_incomplete")


def summary_hash(row):
    return sha256(json.dumps(row, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def public_records(rows):
    keys = ("contribution", "inspiration_reason", "exclude_reason", "uncertainty_reason")
    return [{**fields(p, ("id", "version")), "l1": fields(p.get("l1") or {}, keys)} for p in rows]


def prepare(root, output):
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

    for name in ("index.html", "history.html", "library.js", "library.css",
                 "library/index.json", "data/legacy-filters.json"):
        copy(name)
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
            if published.get(pid, date) != date:
                continue
            if pid in rows:
                old = rows[pid]
                if (item.get("base_sha256") != summary_hash(old) or old.get("l3")
                        or old.get("report") and not row.get("report")):
                    continue
            if row.get("report"):
                path = f'library/reports/{row["report"]}'
                prefix = f'{pid}v{row["version"]}-'
                if (not re.fullmatch(re.escape(prefix) + r"[0-9a-f]{16}\.md", row["report"])
                        or row["report"] != prefix + sha256(source(path).read_bytes()).hexdigest()[:16] + ".md"):
                    raise ValueError("Invalid edition report")
                copy(path)
            published[pid] = date
            dates.add(day(row["archive"]))
            rows[pid] = fields(row, SUMMARY_FIELDS)
            details[pid] = {**fields(row, ("id", "version")), "l1": item["l1"]}
        write(index, list(rows.values()))
        write(records, public_records(details.values()))
        catalog[date] = {"date": date, "count": len(rows)}
    if (root / "library/editions").is_dir():
        write("library/index.json", {**manifest, "days": [catalog[d] for d in sorted(catalog, reverse=True)]})

    for date in sorted(dates):
        path = f"data/arxiv/{date}.json"
        write(path, {"papers": [fields(p, ("id", "version", "abstract"))
                                for p in read(path)["papers"]]})
    print(f"Prepared {len(archives)} historical reports and {len(dates)} abstract archives.")


if __name__ == "__main__":
    prepare(Path.cwd(), Path(sys.argv[1]))
