"""Serial external discovery and body-only brief queue. No L1, L2 or delivery writes."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time

import paper_discovery as discovery
import paper_external as ext
from paper_fulltext_fetch import FetchConfig, acquire
from scripts.prepare_ohana import prepare

ROOT = Path("data/external")
FILES = ("discovery.json", "briefs.json", "ledger.json")


class Account:
    """Single writer. Unknown costs retain the reservation, even after a failure."""
    def __init__(self, path, day, limit, deadline):
        self.path, self.limit, self.deadline = path, Decimal(limit), deadline
        if not self.limit.is_finite() or self.limit < 0:
            raise ValueError("Invalid external daily budget")
        self.state = ext.read_json(path, {})
        self.today = self.state.setdefault(day, {})
        self.stop = None

    def spent(self):
        return sum((Decimal(x["charge"]) for x in self.today.values() if "charge" in x), Decimal(0))

    def reserve(self, pid, fee):
        if self.stop or pid in self.today:
            return False
        if time.monotonic() >= self.deadline or self.spent() + fee > self.limit:
            self.stop = "time_or_cost"
            return False
        self.today[pid] = dict(status="reserved", charge=str(fee))
        ext.write_json(self.path, self.state)
        return True

    def settle(self, pid, fee, usage):
        self.today[pid]["usage"] = usage
        if fee is not None:
            self.today[pid]["charge"] = str(fee)
        ext.write_json(self.path, self.state)


def pending(rows, cache, account):
    last = {pid: day for day in sorted(account.state) for pid in account.state[day]}
    jobs = [r for r in rows if r["action"] == "brief_candidate"
            and r["id"] not in account.today and not ext.cached(cache, r["external"]["metadata"])]
    # Try untouched work first, then oldest failed attempts. Never use a cross-source score.
    return sorted(jobs, key=lambda r: (last.get(r["id"], ""), r["external"]["first_discovered_at"], r["id"]))


def checkpoint():
    files = [str(ROOT / name) for name in FILES if (ROOT / name).exists()]
    subprocess.run(["git", "add", "--", *files], check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode:
        subprocess.run(["git", "commit", "-qm", "Refresh external paper metadata and briefs", "--", *files], check=True)
    subprocess.run(["git", "push", "origin", "HEAD:main"], check=True)


def process(rows, private, account, persist, *, fetch=acquire, complete=None):
    path = ROOT / "briefs.json"
    cache = ext.read_json(path, {})
    pilot = ext.read_json(ROOT / "pilot.json", {})
    imports = pilot.get("items") if pilot.get("prompt") == sha256(ext.PROMPT.encode()).hexdigest() else {}
    jobs = pending(rows, cache, account)
    counts = Counter()
    while jobs and not account.stop and account.spent() < account.limit:
        remaining = account.deadline - time.monotonic()
        if remaining < 30:
            break
        batch, jobs = jobs[:10], jobs[10:]

        def download(*args, **kwargs):
            result = fetch(*args, **kwargs, config=FetchConfig(max_runtime_seconds=min(1500, remaining)))
            budget = result["budget"]
            if budget.get("stop_reason") or budget.get("exhausted"):
                account.stop = "acquisition_stop"
            return result

        results = ext.generate(batch, {r["id"] for r in batch}, private, cache,
                               lambda data: ext.write_json(path, data), account=account,
                               imports=imports, fetch=download, complete=complete)
        for pid, status in results.items():
            if status not in ("not_attempted", "budget_skipped"):
                account.today.setdefault(pid, {})["status"] = status
            if status == "provider_stop":
                account.stop = status
        counts.update(results.values())
        ext.write_json(account.path, account.state)
        persist()
        print("External batch", dict(counts), "CNY charged/reserved", account.spent(), flush=True)
    return dict(outcomes=dict(counts), charged_or_reserved=str(account.spent()),
                stop=account.stop, pending=sum(1 for r in rows if r["action"] == "brief_candidate"
                and not ext.cached(cache, r["external"]["metadata"])))


def main():
    if os.getenv("GITHUB_REF") != "refs/heads/main" or os.getenv("OHANA_EXTERNAL") != "true":
        raise RuntimeError("Run only in the enabled main workflow")
    day = datetime.now(timezone.utc).date().isoformat()
    account = Account(ROOT / "ledger.json", day, os.environ["EXTERNAL_CNY"], time.monotonic()+7200)
    with TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as tmp:
        site = Path(tmp) / "site"
        prepare(Path.cwd(), site)
        summary = discovery.run(site, Path("data/arxiv"), ROOT, alpha_key=os.getenv("ALPHAXIV_API_KEY"))
        rows = ext.inputs(site, ROOT / "discovery.json")
        checkpoint()
        sources = summary["sources"]
        print("Observations", sources["hot"]["status"], sources["radar"],
              [(x["date"], x["complete"]) for x in sources["hf"]["query_dates"]])
        print("Sources", summary["snapshot_counts"], "Actions", summary["actions"],
              "metadata error", summary["metadata_error"], flush=True)
        result = process(rows, Path(tmp) / "private", account, checkpoint)
        print(result)
        if result["pending"]:
            print("::warning::External briefs pending. Check the batch statuses and daily reservations.")
        if sources["hot"]["status"] not in ("success", "partial") or sources["radar"] != "success":
            print("::warning::One or more external providers unavailable.")


if __name__ == "__main__":
    main()
