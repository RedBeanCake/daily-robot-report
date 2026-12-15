"""Fixed, clean-start three-day run. Only the static-site projection leaves the runner."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import time

from arxiv_collector import ARCHIVE, ordered_candidates, write_json
from paper_fulltext_fetch import private_cache
from paper_library import Library, key, reader_title
from scripts.library_daily import daily
from scripts.prepare_ohana import prepare


INPUTS = {
    "2026-12-09": "f003fc948893630bbef9559ad2a5d48fb9f9620ddf19b394ec8e17d9359dd5bf",
    "2026-12-10": "ed848633f589a06f997f38d3624b336921d7c75ddee3095155651c30605352bb",
    "2026-12-11": "b1d86727394d11495b278c91631653eb895a5a5efc8547069eea2760139eeb02",
}


def inputs():
    archives = {}
    for day, digest in INPUTS.items():
        raw = (ARCHIVE / f"{day}.json").read_bytes()
        archive = json.loads(raw)
        if sha256(raw).hexdigest() != digest or archive["announcement_date"] != day:
            raise ValueError("Unexpected archived input")
        for p in archive["papers"]:
            if (p["announcement_date"] != day or p["rss_announcement_date"] != day
                    or p["announcement_version"] != p["version"] or not p["version"]
                    or not p["title"].strip() or not p["abstract"].strip()):
                raise ValueError("Missing or inconsistent announcement metadata")
        archives[day] = archive
    return archives


def stats(lib, archive, before, previous_eligible):
    rows = list(lib.rows.values())
    screened = [r for r in rows if r["id"] in lib.run["new"]]
    eligible = {key(r) for r in rows if r.get("reason")}
    selected = [r for r in rows if key(r) in lib.run["selected"]]
    readable = [r for r in rows if r.get("report")]
    related = [r for r in rows if r.get("l1", {}).get("category") in ("A", "B")]
    return {
        "records": len(archive["papers"]), "candidates": len(ordered_candidates(archive["papers"])),
        "new_ids": len(lib.rows.keys() - before.keys()),
        "revisions": [key(r) for r in rows if r["id"] in before and before[r["id"]] != key(r)],
        "screen_attempted_or_pending": len(screened) + sum("l1" not in r for r in rows),
        "screen_success": len(screened), "categories": Counter(r["l1"]["category"] for r in screened),
        "eligible_new": len(eligible - previous_eligible), "eligible_total": len(eligible),
        "selected_status": {key(r): r["status"] for r in selected},
        "backlog": sum(r.get("reason") is not None and not r.get("second_key") for r in rows),
        "current_categories": Counter(r.get("l1", {}).get("category", "unknown") for r in rows),
        "bilingual": {k: [sum(bool(reader_title(r)) for r in group), len(group)]
                      for k, group in (("all", rows), ("ab", related), ("reports", readable))},
        "ledger": lib.run,
    }


def replay(root):
    archives = inputs()  # Verify all three before the first paid request.
    root.mkdir(mode=0o700, exist_ok=False)
    work = root / "work"
    archive = work / "data/arxiv"
    archive.mkdir(parents=True)
    private = private_cache(root / "private")
    for filename in ("index.html", "library.css", "library.js"):
        shutil.copyfile(filename, work / filename)
    write_json(work / "data/legacy-filters.json", {})
    days = {}
    metrics = {"source": os.getenv("GITHUB_SHA"), "archives": INPUTS, "days": days,
               "daily_cny": str(Decimal(os.getenv("DAILY_CNY") or "30")),
               "l2_limit": int(os.getenv("L2_LIMIT") or "100"),
               "l1_rates": [os.environ[k] for k in ("L1_INPUT_CNY", "L1_OUTPUT_CNY")]}
    print("Replay limits", metrics["daily_cny"], metrics["l2_limit"], flush=True)
    for day, document in archives.items():
        # Expose only today's and earlier snapshots, never the checkout's library or delivery.
        shutil.copyfile(ARCHIVE / f"{day}.json", archive / f"{day}.json")
        lib = Library(work / "library", day)
        before = {pid: key(r) for pid, r in lib.rows.items()}
        previous = {key(r) for r in lib.rows.values() if r.get("reason")}
        start = time.monotonic()
        started = datetime.now(timezone.utc).isoformat()
        print("Starting", day, started, flush=True)
        daily(lib, private, replay_archive=archive)
        lib.publish()
        days[day] = stats(lib, document, before, previous)
        days[day].update(started_at=started, finished_at=datetime.now(timezone.utc).isoformat(),
                         elapsed_seconds=round(time.monotonic() - start, 2))
        links = [f'<p><a href="./?date={d}">{d}</a></p>' for d in days]
        (work / "history.html").write_text('<meta charset="utf-8"><h1>Ohana Research · 隔离回放</h1>' + ''.join(links))
        site = root / day
        prepare(work, site, require_history=False)
        write_json(site / "metrics.json", metrics)
        public = root / "public"
        if public.exists():
            public.rename(root / f"previous-{day}")
        site.rename(public)
        print("Completed", day, len(lib.rows), "readable", lib.run["readable"], flush=True)
        if not lib.run["new"] or any(b.get("restricted") for b in lib.run.get("acquisition", [])):
            raise RuntimeError("No screenings or arXiv access restricted. Stop before next day.")


if __name__ == "__main__":
    try:
        replay(Path(os.environ["RUNNER_TEMP"]) / "ohana-replay")
    except Exception as exc:
        raise SystemExit(f"Replay stopped ({type(exc).__name__}). Check last completed day.") from None
