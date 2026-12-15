"""Build the static reader's public files from a clean checkout, without running the pipeline."""
import json
from pathlib import Path
import re
import shutil
import sys


def fields(row, names):
    return {name: row[name] for name in names if name in row}


def prepare(root, output, *, require_history=True):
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
    if (require_history and not archives) or len(archives) != history.count("(archive/"):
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

    for entry in read("library/index.json")["days"]:
        date = day(entry["date"])
        index = f"library/days/{date}.json"
        copy(index)  # Public summary rows produced by paper_library.write_index.
        for row in read(index):
            dates.add(day(row.get("archive") or date))
            for report in (row.get("report"), row.get("l3")):
                if report:
                    if not re.fullmatch(r"[\w.-]+\.md", report):
                        raise ValueError("Invalid reading report filename")
                    copy(f"library/reports/{report}")

        records = f"library/records/{date}.json"
        keys = ("contribution", "inspiration_reason", "exclude_reason", "uncertainty_reason")
        write(records, [{**fields(p, ("id", "version")), "l1": fields(p.get("l1") or {}, keys)}
                        for p in read(records)])

    for date in sorted(dates):
        path = f"data/arxiv/{date}.json"
        write(path, {"papers": [fields(p, ("id", "version", "abstract"))
                                for p in read(path)["papers"]]})
    print(f"Prepared {len(archives)} historical reports and {len(dates)} abstract archives.")


if __name__ == "__main__":
    prepare(Path.cwd(), Path(sys.argv[1]))
