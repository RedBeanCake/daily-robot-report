"""Independent, bounded reader enrichment. The only writable site path is illustrations/."""

import argparse
from tempfile import TemporaryDirectory
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import time
from tempfile import gettempdir

from paper_fulltext_fetch import (
    DownloadBatch,
    FetchConfig,
    FetchError,
    accepted_document,
    cache_paths,
    private_cache,
    read_local_body,
    use_private_cache,
)
from scripts.illustrate import RULE, parts
from scripts.plate_refs import validate_map
from scripts.plates import CC, HASH, LIMIT, REPORT, read
from hashlib import sha256

MIB = 1024**2
MAX_TREE = 192 * MIB
MAX_SITE = 850 * MIB
FINAL = {
    "local",
    "large",
    "restricted",
    "done",
    "rights",
    "empty",
    "missing",
    "mismatch",
    "review",
    "budget",
}
RETRY = {"download", "failed"}
FOCUS = re.compile(r"\b(VLA|WAM)\b|world model|memory|embodi|action.condition", re.I)


def encode(x):
    return json.dumps(
        x, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode()


def size(root):
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())


def reports(site):
    seen = {}
    for f in sorted((site / "library/days").glob("*.json")):
        for row in json.loads(read(f, 12 * MIB)):
            r = row.get("report")
            m = REPORT.fullmatch(r or "")
            if m and m[1] == f"{row['id']}v{row['version']}":
                seen[r] = dict(row, day=f.stem)
    return seen


def eligible(record, today, upgrade):
    if not record:
        return True
    if (
        upgrade
        and record["rule"] < RULE
        and record["status"] not in {"rights", "missing", "mismatch"}
    ):
        return True
    return (
        record["status"] in RETRY and record["tries"] < 3 and record["after"] <= today
    )


def schedule(rows, ledger, today, limit, upgrade=False):
    """Keep a history slot even under continuous arrivals."""
    work = [r for r in rows if eligible(ledger.get(r), today, upgrade)]

    def score(r):
        row = rows[r]
        return (
            bool(FOCUS.search(row["title"])),
            (row.get("fulltext_rt") or row).get("r") or 0,
            r,
        )

    newest = sorted(work, key=lambda r: (rows[r]["day"], score(r)), reverse=True)
    oldest = sorted(work, key=lambda r: (rows[r]["day"], r))
    ranked = sorted(work, key=score, reverse=True)
    newest, oldest, ranked = map(iter, (newest, oldest, ranked))
    chosen = set()
    for i in range(min(limit, len(work))):
        group = (
            newest,
            newest,
            newest,
            newest,
            oldest,
            newest,
            newest,
            newest,
            newest,
            ranked,
        )[i % 10]
        r = next(x for x in group if x not in chosen)
        chosen.add(r)
        yield r


def validate(folder):
    """Reject extra files, private material, dangling references and mixed editions before publication."""
    if folder.is_symlink():
        raise ValueError("links forbidden")
    index = json.loads(read(folder / "index.json", 8 * MIB))
    expected = {"index.json"}
    for r, state in index.items():
        if (
            not REPORT.fullmatch(r)
            or set(state)
            - {
                "rule",
                "digest",
                "prior",
                "cooldown",
                "location",
                "after",
                "status",
                "tries",
            }
            or state["status"] not in FINAL | RETRY
            or not 1 <= state["tries"] <= 3
            or type(state["rule"]) != int
        ):
            raise ValueError("ledger")
        if "cooldown" in state and (
            type(state["cooldown"]) != int or state["cooldown"] < 0
        ):
            raise ValueError("invalid cooldown")
        if "after" in state:
            date.fromisoformat(state["after"])
        for h in state.get("prior", []):
            if not HASH.fullmatch(h):
                raise ValueError("prior revision")
            name = h + ".json"
            data = read(folder / name, 10240)
            if sha256(data).hexdigest() != h:
                raise ValueError("prior revision hash")
            validate_map(json.loads(data), r)
            expected.add(name)
        m = None
        if "location" in state:
            key = state["location"]
            if not HASH.fullmatch(key):
                raise ValueError("map digest")
            name = key + ".json"
            raw = read(folder / name, 10240)
            if sha256(raw).hexdigest() != key:
                raise ValueError("bad location hash")
            m = validate_map(json.loads(raw), r)
            expected.add(name)
        if state["status"] == "local" and m is None:
            raise ValueError("missing map")
        if "digest" not in state:
            if m is not None:
                continue
            if state["status"] in ("done", "rights", "review", "empty"):
                raise ValueError("missing manifest")
            continue
        digest = state["digest"]
        if not HASH.fullmatch(digest):
            raise ValueError("digest")
        name = digest + ".json"
        blob = read(folder / name, 64 * 1024)
        x = json.loads(blob)
        if (
            sha256(blob).hexdigest() != digest
            or x["schema"] != 2
            or (m is not None and m["pdf"] != x["pdf"])
            or x["report"] != r
            or not HASH.fullmatch(x["pdf"])
            or set(x)
            - {
                "schema",
                "report",
                "pdf",
                "license",
                "authors",
                "html",
                "rule",
                "plates",
            }
            or len(x["plates"]) > 5
        ):
            raise ValueError("unexpected manifest")
        expected.add(name)
        for item in x["plates"]:
            if (
                set(item)
                - {
                    "page",
                    "code",
                    "role",
                    "n",
                    "fragment",
                    "section",
                    "kind",
                    "status",
                    "images",
                    "box",
                    "caption",
                }
                or not re.fullmatch(r"(fig|tab)([0-9]{1,2}|[IVX]{1,5})", item["code"])
                or not 1 <= item["page"] <= 24
                or not 1 <= item["n"] <= 48
                or not re.fullmatch(r"[\w.:-]{0,100}", item.get("fragment", ""))
            ):
                raise ValueError("bad plate")
            if item["status"] != "image":
                if {"images", "box", "caption"} & item.keys() or item["status"] not in {
                    "bounds",
                    "render",
                    "rights",
                    "review",
                    "budget",
                }:
                    raise ValueError("link only")
                continue
            if (
                x.get("license") not in CC
                or not x.get("authors")
                or not item.get("caption")
                or len(item["images"]) not in (1, 2)
                or len(item["box"]) != 4
            ):
                raise ValueError("credit")
            for h in item["images"]:
                if not HASH.fullmatch(h):
                    raise ValueError("image path")
                name = h + ".webp"
                img = read(folder / name, 3 * MIB)
                if (
                    sha256(img).hexdigest() != h
                    or img[:4] != b"RIFF"
                    or img[8:12] != b"WEBP"
                    or int.from_bytes(img[4:8], "little") + 8 != len(img)
                ):
                    raise ValueError("invalid asset")
                expected.add(name)
    if expected != {p.name for p in folder.iterdir()} or size(folder) > MAX_TREE:
        raise ValueError("untracked or oversize resources")
    return index


def atomic(path, data):
    temp = path.parent / ("." + path.name + ".tmp")
    temp.write_bytes(data)
    temp.replace(path)


def journal(folder):
    return folder.parent / ".plates-pending"


def put(folder, name, data):
    """Write-ahead list of new immutable objects. Single writer per snapshot."""
    path = folder / name
    if path.exists():
        if read(path, len(data)) != data:
            raise ValueError("asset collision")
        return
    log = journal(folder)
    if log.is_file():
        items = json.loads(read(log, MIB))
        items.append(name)
        atomic(log, encode(items))
    temp = folder.parent / ".plate-blob"
    temp.write_bytes(data)
    temp.replace(path)


def recover(folder):
    log = journal(folder)
    if not log.exists():
        return
    # A completed index swap can precede log clearing. Never undo a committed pointer.
    entries = json.loads(read(log, MIB))
    if entries:
        index = json.loads(read(folder / "index.json", 8 * MIB))
        referenced = set()
        for state in index.values():
            referenced.update(state.get("prior", []))
            if "location" in state:
                referenced.add(state["location"])
            if "digest" in state:
                h = state["digest"]
                if not HASH.fullmatch(h):
                    raise ValueError("digest")
                referenced.add(h)
                for item in json.loads(read(folder / (h + ".json"), 65536))["plates"]:
                    referenced.update(item.get("images", []))
        extras = set()
        for name in entries:
            if not re.fullmatch(r"[a-f0-9]{64}\.(json|webp)", name):
                raise ValueError("journal")
            if name[:64] in referenced or not (folder / name).exists():
                continue
            if sha256(read(folder / name, 3 * MIB)).hexdigest() != name[:64]:
                raise ValueError("bad pending asset")
            extras.add(name)
        if extras:
            # Validate the entire previous snapshot before removing only our own uncommitted files.
            with TemporaryDirectory(dir=folder.parent) as d:
                for f in folder.iterdir():
                    if f.name not in extras:
                        if f.is_symlink() or not f.is_file():
                            raise ValueError("unexpected entry")
                        os.link(f, Path(d) / f.name)
                validate(Path(d))
            for name in extras:
                (folder / name).unlink()
    validate(folder)
    log.unlink()


def store(folder, ledger, data, blobs):
    raw = encode(data)
    digest = sha256(raw).hexdigest()
    for h, b in blobs.items():
        if sha256(b).hexdigest() != h:
            raise ValueError("image digest")
        put(folder, h + ".webp", b)
    put(folder, digest + ".json", raw)
    states = {v["status"] for v in data["plates"]}
    status = (
        "empty"
        if not states
        else (
            "rights"
            if states == {"rights"}
            else "review" if states - {"image"} else "done"
        )
    )
    ledger[data["report"]] = dict(rule=RULE, digest=digest, status=status, tries=1)


def seed(folder, ledger, rows, room=128 * MIB):
    # Checked-in reviewed assets only. No dependency on the deployed Preview tree.
    src = Path(__file__).resolve().parents[1] / "preview"
    for report, x in json.loads((src / "illustrations.json").read_bytes()).items():
        if report in rows and not ledger.get(report, {}).get("digest"):
            old = ledger.get(report, {})
            if old.get("location"):
                m = json.loads(read(folder / (old["location"] + ".json"), 10240))
                if m["pdf"] != x["pdf"]:
                    continue
            cost = sum(
                (src / "plates" / (h + ".webp")).stat().st_size
                for item in x["plates"]
                for h in item.get("images", [])
                if not (folder / (h + ".webp")).exists()
            )
            if cost > room:
                continue
            room -= cost
            store(
                folder,
                ledger,
                x,
                {
                    h: read(src / "plates" / (h + ".webp"), 3 * MIB)
                    for v in x["plates"]
                    for h in v.get("images", [])
                },
            )

            if old.get("location"):
                ledger[report].update(old)
    for report, m in json.loads((src / "locations.json").read_bytes()).items():
        if report in rows and not ledger.get(report, {}).get("location"):
            store_location(folder, ledger, m)


def store_location(folder, ledger, m):
    report = m["report"]
    raw = encode(validate_map(m, report))
    key = sha256(raw).hexdigest()
    prev = ledger.get(report, {})
    state = dict(rule=m["rule"], tries=1, location=key)
    prior = set(prev.get("prior", []))
    if prev.get("location"):
        prior.add(prev["location"])
    prior.discard(key)
    if prior:
        state["prior"] = sorted(prior)
    if prev.get("digest"):
        art = json.loads(read(folder / (prev["digest"] + ".json"), 64 * 1024))
        if art["pdf"] != m["pdf"]:
            raise ValueError("report mismatch")
        state["digest"] = prev["digest"]
    state["status"] = (
        "local"
        if any(v.get("rect") for v in m["plates"])
        else "review" if m["plates"] else "empty"
    )
    put(folder, key + ".json", raw)
    ledger[report] = state


def make(raw, row, body, html, lic):
    from scripts.source_map import extract

    m = extract(raw, row, body, html)
    for v in m["plates"]:
        v.pop("box", None)
        v.pop("label", None)
        if (
            lic
            and v.get("rights")
            and lic.rstrip("/").split("creativecommons.org/")[-1] != v["rights"]
        ):
            v["rights"] = "unconfirmed"
    return validate_map(m, row["report"])


def acquire(site, row, cache, batch, pdf_dir):
    k = row["report"].split("-")[0]
    if pdf_dir:
        f = pdf_dir / (k + ".pdf")
        if f.exists() and f.stat().st_size > LIMIT:
            return None, "large", None
        return (read(f, LIMIT), None, None) if f.exists() else (None, None, None)
    archive = row.get("archive") or row["date"]
    date.fromisoformat(archive)
    source = json.loads(read(site / "data/arxiv" / (archive + ".json"), 24 * MIB))
    abstract = next(
        x["abstract"]
        for x in source["papers"]
        if (x["id"], x["version"]) == (row["id"], row["version"])
    )
    target = dict(row, expected_abstract=abstract)

    def verified(kind):
        body, record = cache_paths(cache, k, kind)
        try:
            if not record.is_file() or not body.is_file():
                return None, None
            document = json.loads(read(record, MIB))
            # One read and hash. Includes identity, parser version, URL and admission checks.
            if not isinstance(document, dict) or document.get(
                "returned_version"
            ) not in (None, row["version"]):
                return None, None
            return (
                read_local_body(
                    cache, target, dict(document, local_file_available=True), kind
                ),
                document,
            )
        except (FetchError, ValueError, TypeError, KeyError, OSError):
            return None, None

    def result(raw):
        html, meta = verified("html")
        return raw, html, (meta or {}).get("license")

    body, _ = cache_paths(cache, k, "pdf")
    if body.is_file() and body.stat().st_size > LIMIT:
        return None, "large", None
    if batch is None:
        raw, _ = verified("pdf")
        return result(raw) if raw else (None, None, None)
    if getattr(batch, "offline_until", 0) > time.time():
        return None, None, None
    doc = use_private_cache(
        batch,
        cache,
        row["id"],
        row["version"],
        row["title"],
        "pdf",
        expected_abstract=abstract,
        require_local_body=True,
        verify_stamp=True,
        cache_checked=True,
    )
    if accepted_document(doc) and doc.get("returned_version") in (None, row["version"]):
        return result(read_local_body(cache, target, doc, "pdf"))
    if doc.get("retry_after_seconds") or doc["status"] == "rate_limited":
        batch.offline_until = (
            int(time.time() + max(3600, doc.get("retry_after_seconds") or 0)) + 1
        )
    status = {
        "version_mismatch": "mismatch",
        "version_unverified": "mismatch",
        "not_available": "missing",
        "size_limit": "large",
        "access_denied": "restricted",
        "budget_skipped": None,
    }.get(doc["status"], "download")
    return None, status, None


def rebind(folder, ledger, report, body):
    edition = report.split("-")[0]
    for key, state in ledger.items():
        if key.startswith(edition + "-") and state.get("location"):
            m = json.loads(read(folder / (state["location"] + ".json"), 10240))
            sections, _ = parts(body.decode(), edition)
            if not all(sections.get(v["role"]) for v in m["plates"]):
                return False
            for v in m["plates"]:
                v.update(n=len(sections[v["role"]]), section=True)
            m["report"] = report
            store_location(folder, ledger, m)
            return True
    return False


def capacity(site):
    """Reserve root growth first. Do not evict anything when free space shrinks."""
    folder = site / "illustrations"
    total = size(site)
    static = sum(f.stat().st_size for f in folder.glob("*.webp"))
    cap = min(128 * MIB, max(0, (MAX_SITE - total + static) // 5))
    return dict(total=total, static=static, cap=cap, available=max(0, cap - static))


def retention(site, today, pins=()):
    """Dry run only. Candidate bytes exclude shared, pinned and unlocated plates."""
    folder = site / "illustrations"
    ledger = validate(folder)
    rows = reports(site)
    cutoff = (date.fromisoformat(today) - timedelta(days=44)).isoformat()
    retain = set()
    candidates = set()
    for r, state in ledger.items():
        if not state.get("digest"):
            continue
        data = json.loads(read(folder / (state["digest"] + ".json"), 65536))
        located = set()
        if state.get("location"):
            m = json.loads(read(folder / (state["location"] + ".json"), 10240))
            located = {(v["code"], v["page"]) for v in m["plates"] if v.get("rect")}
        for item in data["plates"]:
            refs = set(item.get("images", []))
            if (
                r in pins
                or rows.get(r, {}).get("day", "9999") >= cutoff
                or (item["code"], item["page"]) not in located
            ):
                retain.update(refs)
            else:
                candidates.update(refs)
    # A separate module may have pinned a particular blob, not the whole edition.
    candidates -= retain | set(pins)
    for f in site.rglob("*"):
        if (
            candidates
            and f.is_file()
            and folder not in f.parents
            and f.suffix in (".html", ".js", ".md", ".json", ".css")
        ):
            candidates.difference_update(
                re.findall("[a-f0-9]{64}", f.read_text(errors="ignore"))
            )
    return dict(
        **capacity(site),
        candidate_hashes=sorted(candidates),
        candidate_bytes=sum(
            (folder / (h + ".webp")).stat().st_size for h in candidates
        ),
    )


def check_body(site, r):
    body = read(site / "library/reports" / r, MIB)
    if sha256(body).hexdigest()[:16] != REPORT.fullmatch(r)[2]:
        raise ValueError("report mismatch")
    return body


def handoff(site, cache, dest, previous):
    """After notification, while the runner still holds L2 fallback bytes. No network."""
    dest.mkdir(exist_ok=True)
    known = json.loads(read(previous, 8 * MIB)) if previous.is_file() else {}
    for r, row in reversed(reports(site).items()):
        if (
            known.get(r, {}).get("location")
            or not cache_paths(cache, r.split("-")[0], "pdf")[0].is_file()
        ):
            continue
        try:
            raw, html, lic = acquire(site, row, cache, None, None)
            if raw:
                m = make(raw, row, check_body(site, r), html, lic)
                (dest / (r + ".json")).write_bytes(encode(m))
        except Exception as e:
            print("optional handoff skipped", r, type(e).__name__)


def update(
    site,
    limit,
    *,
    batch=None,
    cache=None,
    pdf_dir=None,
    upgrade=False,
    today=None,
    install=True,
    staged=None,
    only=None,
    network_limit=56,
    history_only=False,
):
    folder = site / "illustrations"
    rows = reports(site)
    today = today or date.today().isoformat()
    recover(folder)
    cap = capacity(site)
    if cap["total"] >= MAX_SITE - 4 * MIB:
        raise ValueError("site budget")
    ledger = validate(folder) if folder.exists() else {}
    folder.mkdir(exist_ok=True)
    initial = size(folder)
    if not (folder / "index.json").exists():
        atomic(folder / "index.json", b"{}")
    log = journal(folder)
    atomic(log, b"[]")
    gate = site / ".arxiv-until"
    until = max((e.get("cooldown", 0) for e in ledger.values()), default=0)
    if gate.exists():
        until = max(until, int(read(gate, 64)))
    if batch:
        batch.offline_until = max(until, getattr(batch, "offline_until", 0))

    def save():
        if ledger and until > time.time():
            ledger[min(ledger)]["cooldown"] = until
        atomic(folder / "index.json", encode(ledger))
        atomic(log, b"[]")

    if install:
        seed(folder, ledger, rows, cap["available"])
    save()
    stats = dict(
        handoff=0,
        rebound=0,
        cached=0,
        cache_candidates=0,
        network=0,
        documents=0,
        located=0,
        failures=0,
        history_network=0,
    )
    if staged:
        for f in sorted(staged.glob("*.md.json")):
            r = f.stem
            if r not in rows or ledger.get(r, {}).get("location"):
                continue
            try:
                check_body(site, r)
                m = validate_map(json.loads(read(f, 10240)), r)
                if m["rule"] != RULE:
                    continue
                store_location(folder, ledger, m)
            except (ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
                stats["failures"] += 1
                print("bad handoff", r, type(exc).__name__)
                continue
            save()
            stats["handoff"] += 1
    if only:
        if only not in rows:
            raise ValueError("unknown report")
        rows = {only: rows[only]}
    if history_only and rows:
        latest = max(v["day"] for v in rows.values())
        rows = {r: v for r, v in rows.items() if v["day"] < latest}

    def local(r):
        key = r.split("-")[0]
        return (
            (pdf_dir / (key + ".pdf")).is_file()
            if pdf_dir
            else bool(cache and cache_paths(cache, key, "pdf")[0].is_file())
        )

    work = list(schedule(rows, ledger, today, len(rows), upgrade))
    if only and only in rows and (upgrade or not ledger.get(only, {}).get("location")):
        work = [only]
    work.sort(key=lambda r: not local(r))
    if pdf_dir:
        work = [r for r in work if local(r)]
    # Never drain an old archive in one run. Explicit history runs remain bounded.
    oldest_recent = (
        (
            date.fromisoformat(max(v["day"] for v in rows.values())) - timedelta(days=6)
        ).isoformat()
        if rows
        else today
    )
    for r in work[:limit]:
        if batch and time.monotonic() >= batch.deadline:
            break
        previous = ledger.get(r, {})
        try:
            body = check_body(site, r)
            if not previous and rebind(folder, ledger, r, body):
                stats["rebound"] += 1
                save()
                continue
            candidate = local(r)
            stats["cache_candidates"] += int(candidate)
            raw, extra, lic = (
                acquire(site, rows[r], cache, None, pdf_dir)
                if candidate or not batch
                else (None, None, None)
            )
            if raw:
                stats["cached"] += int(not pdf_dir)
            elif batch and extra is None:
                history = rows[r]["day"] < oldest_recent and not (history_only or only)
                if (
                    batch.stop_reason
                    or batch.exhausted
                    or batch.offline_until > time.time()
                    or stats["network"] >= network_limit
                    or (history and stats["history_network"] >= 8)
                ):
                    continue
                stats["network"] += 1
                stats["history_network"] += int(history)
                try:
                    raw, extra, lic = acquire(site, rows[r], cache, batch, None)
                finally:
                    if batch.offline_until > until:
                        until = int(batch.offline_until)
                        atomic(gate, str(until).encode())
                        if not ledger:
                            ledger[r] = dict(
                                status="download", tries=1, rule=RULE, after=today
                            )
                        save()
            if raw is None:
                status = extra
                if not status:
                    continue
            else:
                stats["documents"] += 1
                m = make(raw, rows[r], body, extra, lic)
                stats["cached"] += int(bool(pdf_dir))
                if previous.get("location"):
                    old = json.loads(
                        read(folder / (previous["location"] + ".json"), 10240)
                    )
                    if m["pdf"] != old["pdf"] or not any(
                        v.get("rect") for v in m["plates"]
                    ):
                        raise ValueError("keep prior location")
                store_location(folder, ledger, m)
                stats["located"] += int(any(v.get("rect") for v in m["plates"]))
                save()
                continue
        except OSError as exc:
            if journal(folder).read_bytes() != b"[]":
                raise
            status = "failed"
        except Exception as exc:
            if journal(folder).read_bytes() != b"[]":
                raise
            status = (
                "mismatch"
                if str(exc)
                in {"unverified edition", "conflicting identifier", "report mismatch"}
                else "failed"
            )
            print("skipped", r, type(exc).__name__)
        stats["failures"] += 1
        if previous.get("digest") or previous.get("location"):
            continue
        tries = min(3, previous.get("tries", 0) + 1)
        after = date.fromisoformat(today) + timedelta(days=2 ** (tries - 1))
        ledger[r] = dict(status=status, tries=tries, after=after.isoformat(), rule=RULE)
        if batch and batch.offline_until > time.time():
            ledger[r]["cooldown"] = batch.offline_until
        save()
    validate(folder)
    log.unlink()
    counters = batch.stats() if batch else {}
    stats.update(
        http_requests=counters.get("http_requests", 0),
        downloaded_bytes=counters.get("downloaded_bytes", 0),
    )
    if cap["total"] + size(folder) - initial > MAX_SITE:
        raise ValueError("site budget")
    print(
        "illustrations",
        stats,
        "ledger",
        len(ledger),
        "bytes",
        size(folder),
        "batch",
        batch.stats() if batch else "offline",
    )
    return stats


def main():
    import requests

    cli = argparse.ArgumentParser()
    cli.add_argument("site", type=Path, help="disposable clean Pages export")
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--pdf-dir", type=Path)
    source.add_argument("--fetch", action="store_true")
    source.add_argument("--handoff", type=Path)
    source.add_argument("--plan", action="store_true")
    cli.add_argument("--limit", type=int, default=10)
    cli.add_argument("--network-limit", type=int, choices=range(57), default=0)
    cli.add_argument("--upgrade", action="store_true")
    cli.add_argument("--only")
    cli.add_argument("--history", action="store_true")
    cli.add_argument("--pin", action="append", default=[])
    args = cli.parse_args()
    if not 1 <= args.limit <= 160:
        cli.error("limit 1..160")
    if args.plan:
        print(json.dumps(retention(args.site, date.today().isoformat(), args.pin)))
        return
    batch = cache = staged = None
    if args.fetch or args.handoff:
        temp = Path(os.environ["RUNNER_TEMP"])
        cache = private_cache(temp / "library-private")
        if args.handoff:
            return handoff(
                args.site,
                cache,
                args.handoff,
                Path(".previous-plates/illustrations/index.json"),
            )
        staged = temp / "plate-handoff"
        config = FetchConfig(
            max_requests=60,
            max_retries=0,
            pdf_max_bytes=LIMIT,
            max_runtime_seconds=1350,
            max_total_bytes=768 * MIB,
        )
        gate = (
            Path(gettempdir()) / f"daily-robot-report-arxiv-fulltext-{os.getuid()}.lock"
        )
        batch = DownloadBatch(
            config, time.monotonic, time.sleep, requests.Session, gate
        )
    try:
        update(
            args.site,
            args.limit,
            batch=batch,
            network_limit=args.network_limit,
            cache=cache,
            pdf_dir=args.pdf_dir,
            upgrade=args.upgrade,
            staged=staged,
            only=args.only,
            history_only=args.history,
        )
    finally:
        if batch:
            batch.close()


if __name__ == "__main__":
    main()
