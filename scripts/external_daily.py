"""Serial external discovery and body-only brief queue. No L1, L2 or delivery writes."""
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
from functools import cache
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time

import paper_discovery as discovery
import paper_external as ext
from paper_fulltext_fetch import FetchConfig, acquire
from scripts.prepare_ohana import prepare
from scripts.digest import complete

ROOT = Path("data/external")
FILES = ("discovery.json", "briefs.json", "ledger.json")


class Account:
    """Single writer. Unknown costs retain the reservation, even after a failure."""
    def __init__(self, path, day, limit, deadline):
        self.path, self.limit, self.deadline = path, Decimal(limit), deadline
        if not self.limit.is_finite() or self.limit < 0:
            raise ValueError("Invalid external daily budget")
        self.state = ext.read_json(path, {})
        self.day = date.fromisoformat(day)
        self.today = self.state.setdefault(day, {})
        self.stop = None
        self.backup = None
        self.touched = set()

    def save(self):
        ext.write_json(self.path, self.state)
        if self.backup:
            # Only rows constructed in this invocation, never copy historical files.
            records = {pid: self.today[pid] for pid in sorted(self.touched)}
            ext.write_json(self.backup / "ledger.json", {self.day.isoformat(): records})

    def spent(self):
        return sum((Decimal(x["charge"]) for x in self.today.values() if "charge" in x), Decimal(0))

    def reserve(self, pid, fee, *, binding=None):
        if self.stop or pid in self.today:
            return False
        if time.monotonic() >= self.deadline:
            self.stop = "time"
            return False
        if self.spent() + fee > self.limit:
            self.stop = "cost"
            return False
        self.today[pid] = dict(status="reserved", charge=str(fee), binding=binding)
        self.touched.add(pid)
        self.save()
        return True

    def settle(self, pid, fee, usage):
        self.today[pid]["usage"] = usage
        if fee is not None:
            self.today[pid]["charge"] = str(fee)
        self.save()


@cache
def limits_hash():
    path = Path(ext.__file__).with_name("configs") / "dashscope-l2-final-selection-cn-beijing.json"
    return sha256(path.read_bytes()).hexdigest()


def retry_key(metadata, prompt=ext.PROMPT):
    # Reconsider a context rejection if either the input or the model limits change.
    return ext.digest([ext.binding(metadata, prompt), limits_hash()])


def needs_brief(row, cache):
    # Main-library-only rows have no external action. Never infer one from L1 status.
    return (row.get("action") == "brief_candidate"
            and not ext.cached(cache, row["external"]["metadata"]))


def pending(rows, cache, account):
    last = {pid: day for day in sorted(account.state) for pid in account.state[day]}
    completed = {entry.get("binding") for log in account.state.values() for entry in log.values()
                 if entry.get("status") in ("generated", "imported", "reserved")}
    # A verified editorial abstract already covers that version in the digest.
    # Keep this out of the model cache and the full-text evidence tier.
    summaries = set()
    for path in ROOT.glob("digest-????-??-??.json"):
        for key, entry in ext.read_json(path, {}).items():
            if complete(entry) and entry.get("source") == "abstract":
                summaries.add((key, entry.get("sha256")))
    jobs = []
    for row in rows:
        pid = row["id"]
        if pid in account.today or not needs_brief(row, cache):
            continue
        m = row["external"]["metadata"]
        if ext.binding(m) in completed or ext.binding(m, ext.LEGACY_PROMPT) in completed:
            continue  # Missing/corrupt completed cache requires recovery, not a second bill.
        if (f"{pid}v{m['version']}", m['abstract_sha256']) in summaries:
            continue
        day = last.get(pid)
        if day:
            old = account.state[day][pid]
            if old.get("retry_key") in (retry_key(m), retry_key(m, ext.LEGACY_PROMPT)):
                status = old["status"]
                if status in {"context_limit", "size_limit"}:
                    continue
                if status in {"not_available", "version_mismatch", "version_unverified",
                              "invalid_content", "empty_body", "invalid_output"}:
                    if (account.day - date.fromisoformat(day)).days < 7:
                        continue
        jobs.append(row)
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
    recovery = {}
    download_stop = False
    while jobs and not download_stop and not account.stop and account.spent() < account.limit:
        remaining = account.deadline - time.monotonic()
        if remaining < 30:
            break
        batch, jobs = jobs[:10], jobs[10:]

        def download(*args, **kwargs):
            nonlocal download_stop
            result = fetch(*args, **kwargs, config=FetchConfig(max_runtime_seconds=min(1500, remaining)))
            budget = result["budget"]
            if budget.get("stop_reason") or budget.get("exhausted"):
                download_stop = True
            return result

        def save_briefs(data):
            ext.write_json(path, data)
            if account.backup:
                for row in batch:
                    m = row["external"]["metadata"]
                    fields = ext.cached(data, m)
                    if fields:
                        recovery[ext.binding(m)] = dict(fields, checksum=ext.digest(fields))
                ext.write_json(account.backup / "briefs.json", recovery)

        results = ext.generate(batch, {r["id"] for r in batch}, private, cache,
                               save_briefs, account=account,
                               imports=imports, fetch=download, complete=complete)
        for row in batch:
            pid = row["id"]
            status = results[pid]
            if status not in ("not_attempted", "budget_skipped"):
                m = row["external"]["metadata"]
                account.touched.add(pid)
                account.today.setdefault(pid, {}).update(status=status, retry_key=retry_key(m),
                                                         binding=ext.binding(m))
            if status == "provider_stop":
                account.stop = status
        counts.update(results.values())
        account.save()
        persist()
        print("External batch", dict(counts), "CNY charged/reserved", account.spent(), flush=True)
    return dict(outcomes=dict(counts), charged_or_reserved=str(account.spent()),
                stop=account.stop, download_stopped=download_stop,
                pending=sum(needs_brief(row, cache) for row in rows))


def main():
    if os.getenv("GITHUB_REF") != "refs/heads/main" or os.getenv("OHANA_EXTERNAL") != "true":
        raise RuntimeError("Run only in the enabled main workflow")
    day = datetime.now(timezone.utc).date().isoformat()
    account = Account(ROOT / "ledger.json", day, os.environ["EXTERNAL_CNY"], time.monotonic()+7200)
    account.backup = Path(os.environ["RUNNER_TEMP"]) / "external-recovery"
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
