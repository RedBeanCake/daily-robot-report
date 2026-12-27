"""Version-pinned public references. This boundary never accepts prose or raw documents."""

from hashlib import sha256
import json
import re
from scripts.plates import CC, HASH, REPORT, read


def validate_map(m, report):
    if (
        not REPORT.fullmatch(report)
        or set(m) != {"schema", "report", "size", "pdf", "rule", "plates"}
        or m["report"] != report
        or m["schema"] != 3
        or not HASH.fullmatch(m["pdf"])
        or type(m["rule"]) != int
        or not 1 <= m["rule"] <= 9999
        or type(m["size"]) != int
        or not 0 < m["size"] <= 40 * 1024**2
        or not isinstance(m["plates"], list)
        or len(m["plates"]) > 5
    ):
        raise ValueError("bad edition")
    seen = set()
    for v in m["plates"]:
        if (
            v.keys()
            - {
                "view",
                "rect",
                "rotation",
                "rights",
                "status",
                "page",
                "code",
                "fragment",
                "kind",
                "section",
                "role",
                "n",
            }
            or not re.fullmatch(r"(fig|tab)([IVX]{1,5}|[0-9]{1,2})", v["code"])
            or v["code"] in seen
            or type(v["page"]) != int
            or not 1 <= v["page"] <= 24
            or type(v["n"]) != int
            or not 1 <= v["n"] <= 48
            or v["role"] not in ("task", "idea", "method", "result")
            or type(v["section"]) != bool
            or v["status"] not in ("bounds", "geometry", "local", "render", "review")
            or v.get("rights", "unconfirmed") not in {*CC, "unconfirmed"}
            or not re.fullmatch(r"[a-z]{1,32}", v["kind"])
            or not re.fullmatch(r"[a-zA-Z0-9_.:-]{0,100}", v["fragment"])
        ):
            raise ValueError("invalid plate")
        seen.add(v["code"])
        if v["status"] == "local":
            l, b, r, t = v["view"]
            x, y, u, w = v["rect"]
            if v["rotation"] != 0 or not (
                -3000 <= l <= x < u <= r <= 3000 and -3000 <= b <= y < w <= t <= 3000
            ):
                raise ValueError("invalid geometry")
        elif {"view", "rect", "rotation"} & v.keys():
            raise ValueError("unchecked rectangle")
    if len(json.dumps(m, allow_nan=False, separators=(",", ":"))) > 10240:
        raise ValueError("oversized map")
    return m


def resolve(folder, report, code, revision):
    """Stable key (exact report including edition, figN/tabN, map SHA-256).
    On a stale revision fall back to that edition, never silently bind to new pixels.
    """
    match = REPORT.fullmatch(report)
    if not match or not HASH.fullmatch(revision):
        raise ValueError("reference")
    pdf = "https://arxiv.org/pdf/" + match[1]
    path = folder / (revision + ".json")
    if not path.exists():
        return {"url": pdf}
    raw = read(path, 10240)
    if sha256(raw).hexdigest() != revision:
        raise ValueError("revision")
    m = validate_map(json.loads(raw), report)
    plate = next((p for p in m["plates"] if p["code"] == code), None)
    if not plate:
        return {"url": pdf}
    result = dict(
        url=pdf + "#page=" + str(plate["page"]),
        pdf=m["pdf"],
        size=m["size"],
        plate=plate,
        report=report,
        revision=revision,
    )

    # The same locator works without a redistribution licence. Attach approved
    # publication data only when this exact edition, code and page still match.
    index = folder / "index.json"
    if index.is_file():
        key = json.loads(read(index, 8 * 1024**2)).get(report, {}).get("digest")
        if key and HASH.fullmatch(key):
            asset = read(folder / (key + ".json"), 65536)
            if sha256(asset).hexdigest() != key:
                raise ValueError("asset manifest hash")
            doc = json.loads(asset)
            if (
                doc["report"] == report
                and doc["pdf"] == m["pdf"]
                and doc.get("license") in CC
                and doc.get("authors")
            ):
                for v in doc["plates"]:
                    if (
                        v["code"] == code
                        and v["page"] == plate["page"]
                        and v["status"] == "image"
                        and v.get("caption")
                        and len(v["images"]) in (1, 2)
                        and all(HASH.fullmatch(h) for h in v["images"])
                    ):
                        result.update(
                            images=v["images"],
                            caption=v["caption"],
                            authors=doc["authors"],
                            license=doc["license"],
                        )
                        break
    return result
