"""Build optional version-bound plate manifests. Source PDFs never enter the site."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from subprocess import SubprocessError
from tempfile import gettempdir
import time

from scripts.plate_layout import CC, captions, crop, raster, select, verify


REPORT = re.compile(r"(\d{4}\.\d{4,5}v[1-9]\d*)-([a-f0-9]{16})\.md")
HASH = re.compile("[a-f0-9]{64}")
LIMIT = 40 * 1024**2


def read(path, limit):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("missing or oversize asset")
    return path.read_bytes()


def png(blob, box, scale):
    if not blob.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR") or not blob.endswith(b"IEND\xaeB\x60\x82"):
        raise ValueError("invalid raster")
    width, height = (int.from_bytes(blob[n:n+4], "big") for n in (16, 20))
    if (width, height) != ((box[2]-box[0])*scale, (box[3]-box[1])*scale) or len(blob) > 5*1024**2:
        raise ValueError("invalid dimensions")
    return sha256(blob).hexdigest()


def make(raw, row, md, private=False):
    credit = verify(raw, row["id"], row["version"])
    edition = row["report"].split("-")[0]
    plates, images = [], {}
    for c, role, n in select(captions(raw), md, edition):
        item = dict(page=c.page, code=c.code, role=role, n=n)
        plates.append(item)
        if not (credit or private):
            item["status"] = "rights"
            continue
        try:
            box = crop(c, raster(raw, c.page))
            if not box:
                item["status"] = "bounds"
                continue
            pair = {}
            for scale in (2, 4):
                blob = raster(raw, c.page, box, scale)
                pair[png(blob, box, scale)] = blob
            images.update(pair)
            item.update(box=box, images=list(pair), status="image", caption=c.box.text[:1200])
        except (ValueError, OSError, SubprocessError):
            item["status"] = "render"
    return dict(schema=1, report=row['report'], pdf=sha256(raw).hexdigest(), plates=plates,
                private=private, **credit), images


def reuse(folder, report):
    """The previous Pages branch is data only. Accept no paths, scripts or private previews."""
    if folder.is_symlink() or not REPORT.fullmatch(report):
        raise ValueError("invalid source")
    data = json.loads(read(folder / (report+'.json'), 64*1024))
    if (data["schema"] != 1 or data["report"] != report or data["private"] is not False
            or not HASH.fullmatch(data["pdf"]) or not isinstance(data["plates"], list)
            or len(data["plates"]) > 4 or set(data)-{"schema","report","private","pdf","license","authors","plates"}):
        raise ValueError("invalid manifest")
    if "license" in data or "authors" in data:
        if (data.get("license") not in CC or not isinstance(data.get("authors"), list) or not data["authors"]
                or not all(isinstance(a, str) and 1 <= len(a) <= 200 for a in data["authors"])):
            raise ValueError("missing license or authors")
    images = {}
    for v in data["plates"]:
        fields = {"page", "code", "role", "n", "status"}
        if (not re.fullmatch(r"(?:fig|tab)(?:\d{1,2}|[IVX]{1,5})", v["code"]) or
                v["role"] not in {"idea", "method", "result"} or
                not all(type(v[k]) is int and 1 <= v[k] <= 24 for k in ("page","n"))):
            raise ValueError("invalid placement")
        if v["status"] == "image":
            fields.update(("caption", "box", "images"))
            if ("license" not in data or not isinstance(v["caption"],str) or len(v["caption"]) > 1200
                    or len(v["box"]) != 4 or not all(type(i) is int and 0 <= i <= 1100 for i in v["box"])
                    or len(v["images"]) != 2):
                raise ValueError("invalid image")
            for scale, key in zip((2,4), v["images"]):
                if not HASH.fullmatch(key):
                    raise ValueError("invalid key")
                blob = read(folder / (key+".png"), 5*1024**2)
                if png(blob, v["box"], scale) != key:
                    raise ValueError("invalid image digest")
                images[key] = blob
        elif v["status"] not in {"rights", "render", "bounds"}:
            raise ValueError("invalid reference")
        if set(v) != fields:
            raise ValueError("unexpected plate fields")
    return data, images


def store(folder, data, images):
    folder.mkdir(exist_ok=True)
    for key, blob in images.items():
        (folder / (key+".png")).write_bytes(blob)
    (folder / (data["report"]+".json")).write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n")


def download(site, row, batch, cache):
    from paper_fulltext_fetch import use_private_cache, accepted_document, read_local_body
    archive = row.get("archive") or row["date"]
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", archive):
        return
    papers = json.loads((site/"data/arxiv"/(archive+".json")).read_bytes())["papers"]
    abstract = next((x["abstract"] for x in papers if (x["id"],x["version"]) == (row["id"],row["version"])), None)
    if not abstract:
        return
    doc = use_private_cache(batch, cache, row["id"], row["version"], row["title"], "pdf",
                            expected_abstract=abstract, require_local_body=True, verify_stamp=True)
    if accepted_document(doc):
        return read_local_body(cache, dict(row, expected_abstract=abstract), doc, "pdf")


def build(site, *, sources=(), pdf_dir=None, private=False, batch=None, cache=None, limit=0):
    dest = site/"library/plates"
    if private and (not pdf_dir or site.resolve().is_relative_to(Path(__file__).resolve().parents[1])):
        raise ValueError("Private preview requires local PDFs and a separate directory outside the checkout")
    previous, attempts, created, failures = set(), 0, 0, 0
    for path in sorted((site/"library/days").glob("*.json"), reverse=True):
        rows = json.loads(path.read_bytes())
        changed = False
        # Work newest to oldest. Preserve the display order in the day shard.
        def priority(row):
            scores = row.get("fulltext_rt") or row
            return (not scores.get("excluded"), scores.get("r") or 0, scores.get("t") or 0)

        for row in sorted(rows, key=priority, reverse=True):
            report = row.get("report")
            match = REPORT.fullmatch(report) if report else None
            if not match or match[1] != f"{row.get('id')}v{row.get('version')}":
                continue
            if report not in previous:
                local = pdf_dir / (match[1]+".pdf") if pdf_dir else None
                try:
                    if not (local and local.is_file()):
                        for folder in sources:
                            if not (folder / (report+".json")).is_file():
                                continue
                            try:
                                data, images = reuse(folder, report)
                                store(dest, data, images)
                                previous.add(report)
                                break
                            except (OSError, ValueError, KeyError, TypeError):
                                failures += 1
                    if report not in previous:
                        if local and local.is_file():
                            raw = read(local, LIMIT)
                        elif batch and attempts < limit and not (batch.exhausted or batch.stop_reason):
                            attempts += 1
                            raw = download(site, row, batch, cache)
                        else:
                            continue
                        if not raw or len(raw) > LIMIT:
                            failures += 1
                            continue
                        body = read(site/"library/reports"/report, 1024**2)
                        if sha256(body).hexdigest()[:16] != match[2]:
                            raise ValueError("report hash")
                        data, images = make(raw, row, body.decode(), private)
                        store(dest, data, images)
                        previous.add(report)
                        created += 1
                except Exception as exc:
                    print(f"::warning::Plate skipped {match[1]} ({type(exc).__name__})")
                    failures += 1
                    continue
            if report in previous and not row.get("plates"):
                row["plates"] = True
                changed = True
        if changed:
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(rows, ensure_ascii=False))
            temp.replace(path)
    print(f"Plates: available={len(previous)} new={created} attempted={attempts} skipped={failures}")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("site", type=Path)
    cli.add_argument("--previous", type=Path)
    cli.add_argument("--pdf-dir", type=Path)
    cli.add_argument("--private-preview", action="store_true")
    cli.add_argument("--fetch", type=int, choices=range(9), default=0)
    args = cli.parse_args()
    if args.site.resolve() == Path.cwd() or not (args.site/"library/index.json").is_file():
        cli.error("Supply a prepared site directory")
    sources = [args.site/"library/plates"]
    if args.previous:
        sources.append(args.previous)
    batch = cache = None
    if args.fetch:
        import requests
        from paper_fulltext_fetch import private_cache, FetchConfig, DownloadBatch
        cache = private_cache(Path(os.environ["RUNNER_TEMP"])/"library-private")
        config = FetchConfig(max_retries=0, max_runtime_seconds=240, max_requests=12,
                             pdf_max_bytes=LIMIT, max_total_bytes=160*1024**2)
        gate = Path(gettempdir())/f'daily-robot-report-arxiv-fulltext-{os.getuid()}.lock'
        batch = DownloadBatch(config, time.monotonic, time.sleep, requests.Session, gate)
    try:
        build(args.site, sources=sources, pdf_dir=args.pdf_dir, private=args.private_preview,
              batch=batch, cache=cache, limit=args.fetch)
    finally:
        if batch:
            batch.close()


if __name__ == "__main__":
    main()
