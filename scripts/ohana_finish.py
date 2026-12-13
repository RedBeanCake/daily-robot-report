"""One-off continuation of the public projection from run 49092732977. No new L1 or signals."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import time

from arxiv_collector import write_json
from paper_fulltext_fetch import private_cache
from paper_library import Library, hashes, key, summary_row
from scripts import library_daily as production
from scripts.ohana_three_days import INPUTS, inputs

BASE = "993fe891c65ad1c5850c3489f159e4b39103bca4"


def pending(site, archives):
    index, waiting = {}, {day: [] for day in archives}
    metadata = {day: {key(row): row for row in doc["papers"]} for day, doc in archives.items()}
    for day in archives:
        rows = json.loads((site / f"library/days/{day}.json").read_bytes())
        for row in rows:
            identifier = key(row)
            if row["date"] != day or row["id"] in index:
                raise ValueError("Unexpected date or duplicate paper")
            paper = metadata[row["archive"]][identifier]
            if paper["title"] != row["title"]:
                raise ValueError("Title mismatch")
            index[row["id"]] = row
            if row.get("report") or not row.get("reason"):
                continue
            if row["category"] not in ("A", "B") or row["reason"] not in ("max_score", "double_four", "strong_signal"):
                raise ValueError("Unexpected admission")
            # Restore just the fields needed to order and analyze the already admitted queue.
            # The public projection cannot reconstruct the original full L1 response.
            scores = [row["r"], row["t"]]
            if row["category"] == "B":
                scores.reverse()
            waiting[row["archive"]].append({
                **row, "content_hashes": hashes(paper), "waiting_since": row["archive"],
                "l1": {"category": row["category"], "topic": row.get("topic"), "title_zh": row.get("title_zh"),
                       "relevance": row["r"], "inspiration": row["t"]},
                "rank": [*scores, row["heat"], int(row["code"]), len(index), row["id"]],
            })
    return index, waiting


def finish(root, previous):
    archives = inputs()
    metrics = json.loads((previous / "metrics.json").read_bytes())
    if (metrics["source"] != BASE or metrics["archives"] != INPUTS or set(metrics["days"]) != set(INPUTS)
            or "continuation" in metrics or os.getenv("LIBRARY_PERSIST") == "true"):
        raise ValueError("Unexpected replay")
    index, waiting = pending(previous, archives)
    cost = min(Decimal(os.getenv("DAILY_CNY") or "30"), Decimal(metrics["daily_cny"]), Decimal("15"))
    rates = [Decimal(os.environ[k]) for k in ("L1_INPUT_CNY", "L1_OUTPUT_CNY")]
    if not all(n.is_finite() and n > 0 for n in (cost, *rates)):
        raise ValueError("Invalid rates")
    region, _, profiles = production.load_profiles(json.loads(production.FINAL_PROFILE.read_bytes()),
                                                    models=(production.MODEL,))
    secret = os.environ["DASHSCOPE_API_KEY"]
    root.mkdir(mode=0o700, exist_ok=False)
    private = private_cache(root / "private")
    archive = root / "data/arxiv"
    for day, document in archives.items():
        write_json(archive / f"{day}.json", document)
    public = root / "public"
    shutil.copytree(previous, public)
    extra = metrics["continuation"] = {"source": os.getenv("GITHUB_SHA"), "daily_cny": str(cost), "days": {}}
    with production.model_client(region, secret) as client:
        if production.verify_model_catalog(client, [production.MODEL])["missing_models"]:
            raise RuntimeError("Production model unavailable")
        for day in INPUTS:
            start = time.monotonic()
            started = datetime.now(timezone.utc).isoformat()
            lib = Library(root / "library", day)
            original = metrics["days"][day]["ledger"]
            lib.batch = lib.run = json.loads(json.dumps(original))
            for target in waiting[day]:
                lib.rows[target["id"]] = target
            # Include the first run's reservations and selections in the daily meter. All unfinished
            # targets fit the count; the existing cost, HTTP, time, and retry protections still apply.
            slots = set(lib.run["selected"]) | {key(r) for r in lib.rows.values() if not r.get("second_key")}
            l1 = Decimal(original["l1"]["cost_charged_or_reserved_cny"])
            if slots and l1 < cost:
                production.run_l2(lib, client, profiles[production.MODEL], secret, archive,
                                  private, len(slots), cost - l1)
                production.supplement_titles(lib, client, cost, rates, archive.parent)
            lib.publish()
            for row in lib.rows.values():
                if row.get("report"):
                    name = row["report"]
                    shutil.copyfile(lib.root / "reports" / name, public / "library/reports" / name)
                index[row["id"]] = summary_row(row)
            for date in INPUTS:
                write_json(public / f"library/days/{date}.json", [r for r in index.values() if r["date"] == date])
            extra["days"][day] = {
                "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat(),
                "elapsed_seconds": round(time.monotonic() - start, 2),
                "added_to_queue": len(waiting[day]), "ledger_including_first_run": lib.run,
                "statuses": {key(r): r["status"] for r in lib.rows.values()},
            }
            write_json(public / "metrics.json", metrics)
            print("Updated", day, len(lib.rows), "remaining", lib.run["pending"], flush=True)
            if any(b.get("restricted") for b in lib.run.get("acquisition", [])):
                raise RuntimeError("Access restricted")


if __name__ == "__main__":
    try:
        temp = Path(os.environ["RUNNER_TEMP"])
        finish(temp / "ohana-replay", temp / "previous-ohana")
    except Exception as exc:
        raise SystemExit(f"Continuation stopped ({type(exc).__name__}). Check last checkpoint.") from None
