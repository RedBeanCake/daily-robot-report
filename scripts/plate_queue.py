"""Independent, bounded reader enrichment. The only writable site path is illustrations/."""

import argparse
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
    accepted_document,
    cache_paths,
    load_cache,
    private_cache,
    read_local_body,
    use_private_cache,
)
from scripts.illustrate import RULE, make, parts
from scripts.plates import CC, HASH, LIMIT, REPORT, read
from hashlib import sha256

MIB = 1024**2
MAX_TREE = 480 * MIB
MAX_SITE = 830 * MIB
FINAL = {"done", "rights", "empty", "missing", "mismatch", "review", "budget"}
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
    """Each group of five starts with the oldest, then priority history and three recent."""
    work = [
        r
        for r in rows
        if eligible(ledger.get(r), today, upgrade)
        and (upgrade or not rows[r].get("plates") or r in ledger)
    ]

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
    chosen = set()
    for i in range(min(limit, len(work))):
        group = (oldest, ranked, newest, newest, newest)[i % 5]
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
            or set(state) - {"rule", "digest", "after", "status", "tries"}
            or state["status"] not in FINAL | RETRY
            or not 1 <= state["tries"] <= 3
            or type(state["rule"]) != int
        ):
            raise ValueError("ledger")
        if "after" in state:
            date.fromisoformat(state["after"])
        if "digest" not in state:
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
                or len(item["images"]) != 2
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


def store(folder, ledger, data, blobs):
    raw = encode(data)
    digest = sha256(raw).hexdigest()
    for h, b in blobs.items():
        if sha256(b).hexdigest() != h:
            raise ValueError("image digest")
        (folder / (h + ".webp")).write_bytes(b)
    (folder / (digest + ".json")).write_bytes(raw)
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


def seed(folder, ledger, rows):
    # Checked-in reviewed assets only. No dependency on the deployed Preview tree.
    src = Path(__file__).resolve().parents[1] / "preview"
    for report, x in json.loads((src / "illustrations.json").read_bytes()).items():
        if report in rows and report not in ledger:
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


def acquire(site, row, cache, batch, pdf_dir):
    k = row["report"].split("-")[0]
    if pdf_dir:
        f = pdf_dir / (k + ".pdf")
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
    meta = load_cache(
        *cache_paths(cache, k, "html"),
        k,
        row["version"],
        sha256(row["title"].encode()).hexdigest(),
        sha256(abstract.encode()).hexdigest(),
    )
    html = read_local_body(cache, target, meta, "html") if meta else None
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
    )
    if accepted_document(doc):
        return (
            read_local_body(cache, target, doc, "pdf"),
            html,
            (meta or {}).get("license"),
        )
    status = {
        "version_mismatch": "mismatch",
        "version_unverified": "mismatch",
        "not_available": "missing",
        "size_limit": "budget",
        "budget_skipped": None,
    }.get(doc["status"], "download")
    return None, status, None


def rebind(folder, ledger, report, body):
    # Text-only revision of a previously processed edition. Keep the verified pixels,
    # but never copy an ordinal paragraph anchor into changed prose.
    edition = report.split("-")[0]
    previous = next(
        (
            v
            for k, v in ledger.items()
            if k.startswith(edition + "-") and v.get("digest")
        ),
        None,
    )
    if not previous:
        return False
    data = json.loads(read(folder / (previous["digest"] + ".json"), 64 * 1024))
    sections, _ = parts(body.decode(), edition)
    data["report"] = report
    data["plates"] = [
        dict(v, n=len(sections[v["role"]]), section=True)
        for v in data["plates"]
        if sections.get(v["role"])
    ]
    store(folder, ledger, data, {})
    return True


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
):
    folder = site / "illustrations"
    rows = reports(site)
    today = today or date.today().isoformat()
    before = size(site)
    if before >= MAX_SITE:
        raise ValueError("site budget")
    ledger = validate(folder) if folder.exists() else {}
    folder.mkdir(exist_ok=True)
    original = size(folder)
    if install and before + 12 * MIB < MAX_SITE and original + 12 * MIB < MAX_TREE:
        seed(folder, ledger, rows)
    used = size(folder)
    room = (
        min(MAX_TREE - used, MAX_SITE - before - (used - original), 24 * MIB) - 2 * MIB
    )
    old_files = {p.name for p in folder.iterdir()}
    count = 0
    if pdf_dir:
        rows = {
            k: v
            for k, v in rows.items()
            if (pdf_dir / (k.split("-")[0] + ".pdf")).is_file()
        }
    for r in schedule(rows, ledger, today, limit, upgrade):
        if room <= 0 or (
            batch
            and (
                batch.stop_reason
                or batch.exhausted
                or time.monotonic() >= batch.deadline
            )
        ):
            break
        previous = ledger.get(r, {})
        row = rows[r]
        try:
            body = read(site / "library/reports" / r, MIB)
            if sha256(body).hexdigest()[:16] != REPORT.fullmatch(r)[2]:
                raise ValueError("report mismatch")
            if not previous and rebind(folder, ledger, r, body):
                count += 1
                continue
            raw, extra, lic = acquire(site, row, cache, batch, pdf_dir)
            if raw is None:
                status = extra
                if not status:
                    continue
            elif len(raw) > LIMIT:
                status = "budget"
            else:
                data, assets = make(raw, row, body, extra, lic)
                cost = sum(map(len, assets.values())) + len(encode(data))
                if cost > room:
                    break
                store(folder, ledger, data, assets)
                room -= cost
                count += 1
                continue
        except Exception as exc:
            status = (
                "mismatch"
                if str(exc)
                in {"unverified edition", "conflicting identifier", "report mismatch"}
                else "failed"
            )
            print("skipped", r, type(exc).__name__)
        # Keep a known good edition visible even when an explicit upgrade fails.
        if previous.get("digest"):
            ledger[r] = dict(previous, rule=RULE)
        else:
            tries = min(3, previous.get("tries", 0) + 1)
            after = date.fromisoformat(today) + timedelta(days=2 ** (tries - 1))
            ledger[r] = dict(
                status=status, tries=tries, after=after.isoformat(), rule=RULE
            )
    (folder / "index.json").write_bytes(encode(ledger))
    keep = {"index.json"}
    for entry in ledger.values():
        if "digest" in entry:
            name = entry["digest"] + ".json"
            keep.add(name)
            for v in json.loads((folder / name).read_bytes())["plates"]:
                keep.update(h + ".webp" for h in v.get("images", []))
    for name in old_files - keep:
        (folder / name).unlink()
    validate(folder)
    print(
        "plates",
        count,
        "ledger",
        len(ledger),
        "bytes",
        size(folder),
        "batch",
        batch.stats() if batch else "offline",
    )


def main():
    import requests

    cli = argparse.ArgumentParser()
    cli.add_argument("site", type=Path, help="disposable clean Pages export")
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--pdf-dir", type=Path)
    source.add_argument("--fetch", action="store_true")
    cli.add_argument("--limit", type=int, choices=range(1, 31), default=10)
    cli.add_argument("--upgrade", action="store_true")
    args = cli.parse_args()
    batch = cache = None
    if args.fetch:
        cache = private_cache(Path(os.environ["RUNNER_TEMP"]) / "library-private")
        config = FetchConfig(
            max_requests=36,
            max_retries=0,
            pdf_max_bytes=LIMIT,
            max_runtime_seconds=1050,
            max_total_bytes=420 * MIB,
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
            cache=cache,
            pdf_dir=args.pdf_dir,
            upgrade=args.upgrade,
        )
    finally:
        if batch:
            batch.close()


if __name__ == "__main__":
    main()
