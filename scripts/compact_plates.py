"""Stage single-resolution CC candidates in a new folder for visual and rights review."""

from argparse import ArgumentParser
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from PIL import Image
from scripts.plate_queue import reports, encode
from scripts.plates import LIMIT, read, png
from scripts.source_map import extract, layout, complete


def stage(raw, row, body):
    data = extract(raw, row, body)
    credit = layout.verify(raw, row["id"], row["version"])
    if not credit:
        return None, {}
    captions = {c.code: complete(c) for c in layout.captions(raw, split_columns=True)}
    plates, images = [], {}
    for v in data["plates"]:
        if v.get("rights") != credit["license"]:
            continue
        blob = layout.raster(raw, v["page"], v["box"], 4)
        png(blob, v["box"], 4)
        with Image.open(BytesIO(blob)) as im:
            out = BytesIO()
            im.resize(
                (im.width * 3 // 4, im.height * 3 // 4), Image.Resampling.LANCZOS
            ).save(out, "WEBP", quality=92)
        crop = out.getvalue()
        if len(crop) > 1024**2:
            continue
        key = sha256(crop).hexdigest()
        images[key] = crop
        item = {
            k: v[k]
            for k in ("code", "page", "box", "role", "kind", "n", "fragment", "section")
        }
        item.update(status="image", images=[key], caption=captions[v["code"]].box.text)
        plates.append(item)
    return (
        dict(
            schema=2,
            rule=data["rule"],
            pdf=data["pdf"],
            report=row["report"],
            html="unavailable",
            plates=plates,
            **credit
        ),
        images,
    )


def main():
    parser = ArgumentParser(description=__doc__)
    for k in ("site", "pdfs", "output"):
        parser.add_argument(k, type=Path)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=False)
    for r, row in reports(args.site).items():
        f = args.pdfs / (r.split("-")[0] + ".pdf")
        if not f.exists():
            continue
        record, images = stage(
            read(f, LIMIT), row, read(args.site / "library/reports" / r, 1024**2)
        )
        if not images:
            continue
        (args.output / (r + ".json")).write_bytes(encode(record))
        for key, blob in images.items():
            (args.output / (key + ".webp")).write_bytes(blob)


if __name__ == "__main__":
    main()
