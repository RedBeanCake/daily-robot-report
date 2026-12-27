"""Offline locator sidecars. No rendering, distribution grant, network or model calls."""

import argparse
import re
from hashlib import sha256
from pathlib import Path
from subprocess import SubprocessError

from scripts.illustrate import RULE, THIRD, complete, layout, locate, rank
from scripts.plate_queue import reports, encode
from scripts.plates import REPORT, read, LIMIT


def pages(raw):
    text = layout.poppler(raw, "pdfinfo", "-box", "-f", "1", "-l", "24", "-").decode(
        errors="replace"
    )
    meta = {}
    for number, key, value in re.findall(
        r"^Page\s+(\d+) (rot|MediaBox|CropBox): *([0-9 .-]+)$", text, re.M
    ):
        meta.setdefault(int(number), {})[key] = list(map(float, value.split()))
    return meta


def coordinates(page, width, height, box):
    """Poppler uses an upright MediaBox with top-left origin. Bind to PDF.js page.view."""
    if not box or page.get("rot") != [0]:
        return None
    media, crop = page.get("MediaBox", []), page.get("CropBox", [])
    if len(media) != 4 or len(crop) != 4:
        return None
    l, b, r, t = media
    if abs(r - l - width) > 0.6 or abs(t - b - height) > 0.6:
        return None
    x, y, u, v = box
    if not (
        l <= crop[0] <= l + x < l + u <= crop[2] <= r
        and b <= crop[1] <= t - v < t - y <= crop[3] <= t
    ):
        return None
    return dict(
        view=crop, rotation=0, rect=[round(i, 2) for i in (l + x, t - v, l + u, t - y)]
    )


def extract(raw, row, body, html=None):
    report = row["report"]
    m = REPORT.fullmatch(report)
    if (
        not m
        or m[1] != f"{row['id']}v{row['version']}"
        or sha256(body).hexdigest()[:16] != m[2]
        or len(raw) > LIMIT
    ):
        raise ValueError("report mismatch")
    credit = layout.verify(raw, row["id"], row["version"])
    meta = pages(raw)
    choices = rank(
        layout.captions(raw, split_columns=True),
        body.decode(),
        m[1],
        row["title"],
        html,
    )
    plates = []
    for candidate, item in choices:
        c = complete(candidate)
        item = dict(item, status="bounds")
        plates.append(item)
        try:
            box = locate(candidate, layout.raster(raw, c.page))
        except (ValueError, OSError, SubprocessError):
            item["status"] = "render"
            continue
        if not box:
            continue
        coords = coordinates(meta.get(c.page, {}), c.width, c.height, box)
        if not coords:
            item["status"] = "geometry"
            continue
        mark = credit.get("license") if credit else None
        if any(
            re.search(THIRD, z.text, re.I)
            for z in [c.box]
            + [
                z
                for z in c.blocks
                if z.bottom > box[1]
                and z.y < box[3]
                and z.x < box[2]
                and z.right > box[0]
            ]
        ):
            mark = None
        item.update(
            **coords,
            status="local",
            rights=mark or "unconfirmed",
            box=box,
            label=[c.box.x, c.box.y, c.box.right, c.box.bottom],
        )
    return dict(
        schema=3,
        rule=RULE,
        report=report,
        pdf=sha256(raw).hexdigest(),
        size=len(raw),
        plates=plates,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("site", "pdfs", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    for report, row in sorted(reports(args.site).items()):
        source = args.pdfs / (report.split("-")[0] + ".pdf")
        target = args.output / (report + ".json")
        if not source.exists() or target.exists():
            continue
        try:
            data = extract(
                read(source, LIMIT),
                row,
                read(args.site / "library/reports" / report, 1024**2),
            )
        except (ValueError, SubprocessError, OSError) as exc:
            print(report, type(exc).__name__, flush=True)
            continue
        with target.open("xb") as f:
            f.write(encode(data))
        print(report, len(data["plates"]), flush=True)


if __name__ == "__main__":
    main()
