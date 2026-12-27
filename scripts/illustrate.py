"""Rank original plates against the visible L2. No model and no network."""

from subprocess import SubprocessError
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
import re

from scripts import plate_layout as layout
from scripts.plates import REPORT

RULE = 6
HEAD = {**layout.HEADINGS, "Task": "task", "研究问题": "task"}
KINDS = {
    "ablation": r"separate and joint|effect of (?:unlabeled |training )?data|without |w/o |ablat|contributions? of|component (study|analysis)|消融|移除|去掉|去除",
    "real": r"real franka|real[- ]?(world|robot|system|hardware)|sim.to.real|physical robot|on hardware|真机|实机|现实|真实",
    "transfer": r"generaliz|zero.shot|unseen|cross.embod|out.of.distribution|泛化|未见|跨本体",
    "speed": r"inference cost|latency|wall.clock|inference time|throughput|efficien|speedup|耗时|延迟|加速|推理时间|吞吐",
    "qualitative": r"qualitative|sample (generations|predictions)|example rollouts|time proceeds|failure cases|rollout examples|trajectory visuali[sz]ation|generated sequences|prediction examples|可视化|定性",
    "task": r"at a glance|illustrated tasks|task (example|setup|suite|scene)|tasks on|episode \(top|example scenes|stowing task|场景|任务示例",
    "dataset": r"dataset|data collection|benchmark suite|数据集|采集",
    "analysis": r"effect of|sensitivity|correlation|analysis of|scaling (law|curve)|影响|相关性",
}
METHOD = r"method[.:]|architecture|framework|pipeline|workflow|system diagram|data flow|training procedure|problem and remedy|proposed (?:approach|method)|training and inference"
FLOW = r"input|output|encod|decod|stream|branch|module|token|backbone|condition|expert|predict|compress|supervis|frozen|latent|attention|embedding|learned|project|inference|denois|process|policy|generator|network"
RESULT = r"results?|quantitative|comparison|compar(?:ing|ed)|success|baseline|evaluat|accuracy|performance|benchmark|rollouts?|score|experiments?|control|planning|%|libero|robotwin"
SETUP = r"related approaches|comparison of test.time adaptation strategies|tool(s)? available|hyper.?param|statistics|training (data|config|settings)|implementation detail|dataset (composition|comparison)|benchmark setup|related work|specifications|notation|conceptual comparison|comparison of .*datasets"
THIRD = r"©|copyright|reproduced|adapted from|courtesy|permission|reprint|taken from|image credits?|all rights reserved|source\s*:|borrowed from|after \[\d+"


def clean(s):
    s = re.sub(r"\b([A-Z]) ([A-Z]{2,})\b", r"\1\2", s)
    return re.sub(r" *- *", "-", s).lower()


def kind(s):
    return next((k for k, pattern in KINDS.items() if re.search(pattern, clean(s))), "")


def parts(md, edition):
    sections, anchors, role = {}, {}, None
    for line in map(str.strip, md.splitlines()):
        if line.startswith("<details"):
            break
        if line.startswith("#### ") or re.fullmatch(r"\*\*[^*]+\*\*", line):
            role = HEAD.get(line.removeprefix("#### ").strip("*"))
        elif role and line:
            sections.setdefault(role, []).append(line)
    for line in md.splitlines():
        m = re.match(r"^- (.+?) (\d+) · (.+)", line)
        if not m or m[1] not in HEAD:
            continue
        role, n = HEAD[m[1]], int(m[2])
        if not 1 <= n <= len(sections.get(role, [])):
            continue
        for fragment in re.findall(
            r"https://arxiv\.org/html/" + re.escape(edition) + r"#([\w.:-]+)", m[3]
        ):
            if ref := re.search(r"(?:^|\.)([FT])(\d+)(?:\.|$)", fragment):
                code = ("fig" if ref[1] == "F" else "tab") + ref[2]
                anchors.setdefault((role, code), {})[n] = fragment
    return sections, anchors


def html_index(html):
    """Only pass a body accepted by paper_fulltext_fetch. Never copy image URLs or HTML."""
    if not html:
        return {}
    from bs4 import BeautifulSoup

    out = {}
    for f in BeautifulSoup(html, "html.parser").select("figure[id]"):
        m = re.fullmatch(r"(?:[\w-]+\.)*([FT])(\d+)", f["id"])
        cap = f.find("figcaption")
        if not m or not cap:
            continue
        code = ("fig" if m[1] == "F" else "tab") + m[2]
        out[code] = (
            f["id"],
            cap.get_text(" ", strip=True),
            len(f.select("img,table,svg,object")),
        )
    return out


def numeric(code):
    roman = (
        "I",
        "II",
        "III",
        "IV",
        "V",
        "VI",
        "VII",
        "VIII",
        "IX",
        "X",
        "XI",
        "XII",
        "XIII",
        "XIV",
        "XV",
    )
    return code[:3] + str(roman.index(code[3:]) + 1) if code[3:] in roman else code


def rank(candidates, md, edition, title="", html=None):
    sections, refs = parts(md, edition)
    meta = html_index(html)
    method = " ".join(sections.get("idea", []) + sections.get("method", []))
    survey = bool(
        re.search(
            r"survey|dataset|benchmark(?:ing)?\b|analysis of|what matters", title, re.I
        )
    )
    pool = []
    for c in candidates:
        c = complete(c)
        table = c.code.startswith("tab")
        anchor, extra, _ = meta.get(numeric(c.code), ("", "", 0))
        if extra and layout.overlaps(extra, c.box.text) < 2:
            anchor, extra = "", ""
        text = clean(c.box.text + " " + extra)
        lead = text[:120]
        subject = re.split(r"\. +|: ", re.sub(r"^[a-z.]+ +[.ivx0-9: |]+", "", text))[0][
            :110
        ]
        category = kind(lead) or kind(text[:260])
        # A caption's local neighborhood can distinguish a citation in prose from a diagram.
        mention = re.compile(
            r"\b(?:table|fig(?:ure)?\.?)\s*" + c.code[3:] + r"\b", re.I
        )
        context = " ".join(
            b.text for b in c.blocks if b != c.box and mention.search(b.text)
        )
        mentions = bool(context)
        match = lambda role: refs.get((role, numeric(c.code)), {})
        if table:
            # Isolate the subject before joining small caps. "TABLE I VGGT" must
            # not become "TABLE IV..." or swallow a short first word.
            stripped = layout.LABEL.sub("", c.box.text, count=1)
            if re.match(r"^TABLE [IVX]+ ", c.box.text):
                subject = re.split(r"\. +|: ", clean(stripped))[0][:125]
            if re.search(
                r"acceptance rule|task completion criteria|experiment configuration|configuration of|history cost to train",
                subject,
            ):
                continue
            category = kind(subject)
            if "versus closed-loop" in subject:
                category = "main"
            if re.search(
                r"design analysis|controlled diagnostics|conditional refinement|factorial|component ablation|one-step predictions",
                subject,
            ):
                category = "ablation"
            if re.search(
                r"protocols? in |embodiment spectrum|setup details|parameter counts",
                lead,
            ):
                continue
            if re.search(SETUP, subject) and not (survey and category == "dataset"):
                continue
            if category == "speed" and re.search(
                "success|planning performance", subject
            ):
                category = "main"
            if category not in (
                "ablation",
                "real",
                "transfer",
                "speed",
                "analysis",
            ) and not (survey and category == "dataset"):
                category = "main"
            score = (
                4 * bool(re.search(RESULT, lead))
                + 2 * bool(re.search(RESULT, text))
                + 3 * bool(match("result"))
                + mentions
                + 2 * ("main " in lead)
                + 3 * (category != "main")
                + min(3, layout.overlaps(text, " ".join(sections.get("result", []))))
                - 0.24 * c.page
                - 4
                * (
                    c.page > 12
                    and not match("result")
                    and "main " not in lead
                    and "core " not in lead
                )
                + 2
                * bool(
                    re.search(
                        "success|performance|full.library|main |core |quantitative",
                        subject,
                    )
                )
            )
            if re.search(
                r"^(?:main |overall )?(?:results|planning success|full.task success|quantitative)",
                subject,
            ):
                score += 4
            if re.search(r"\bgains?\b|improvement", subject) and re.search(
                r"compar|baseline|without", text
            ):
                score += 5
            if category == "ablation" and re.search(
                "ablat|factorial|design analysis|conditional refinement", subject
            ):
                score += 6
            if re.search(
                r"versus closed-loop rollouts|closed-loop tracking|psnr|ssim|consistency metrics|physical turns|learning (?:individual|across)|parse|pose error",
                subject,
            ):
                score += 6
            if category == "main" and len(subject) < 9 and not match("result"):
                continue
            if (
                score < 1.5
                or (
                    c.page > 14
                    and not (
                        category == "ablation"
                        and re.search(RESULT, lead)
                        and c.page <= 17
                    )
                    and not match("result")
                    and "main " not in lead
                )
                or (
                    category in ("real", "speed", "transfer")
                    and not re.search(
                        RESULT + "|latency|efficiency|time|grasping", lead
                    )
                    and not match("result")
                )
            ):
                continue
            role = "result"
        else:
            flow = len(set(re.findall(FLOW, text)))
            overview = bool(re.search("overview|at a glance|design space", lead))
            structural = bool(re.search(METHOD, lead))
            if (
                re.search(
                    r"parses .{1,55}routes|principle of|\blearns? .{1,65}(?:physics|dynamics|function|state|predict)",
                    text[:210],
                )
                and c.page <= 6
            ):
                structural = True
            if survey and re.search(
                r"dataset (?:consists|contains)|dataset overview|generation pipeline",
                lead,
            ):
                structural = True
                category = "dataset"
            if re.search(r"architectures? of .{0,25}baselines", lead):
                continue
            score = (
                10 * structural
                + 5
                * bool(
                    re.search(
                        r"method[.:]|framework of|pipeline of|architecture of", subject
                    )
                )
                - 4
                * bool(
                    re.search(r"qualitative|visualization|experimental setup", subject)
                )
                + 7 * overview
                + min(8, flow) * 1.35
                + min(4, layout.overlaps(text, method))
                + 3 * bool(match("method") or match("idea"))
                + mentions
                + 2 * bool(re.search(METHOD, context, re.I))
                + (c.right - c.left) / c.width
                - 0.18 * c.page
                + 4 * (survey and category == "dataset")
            )
            if category == "qualitative" and not structural and not overview:
                score -= 12
            if re.search(KINDS["task"], text) and not structural:
                category = "task"
            if re.search(r"input|predict|encoder|backbone", lead) and flow >= 4:
                score += 4
            # An appendix often magnifies one submodule rather than the full method.
            if c.page > 12 and not match("idea"):
                score -= 14
            if c.page >= 9:
                score -= 6
            if category in (
                "qualitative",
                "ablation",
                "analysis",
                "real",
                "speed",
                "transfer",
            ) or re.search(r"performance|success rate|results on|comparison on", lead):
                score -= 4 if not overview and not structural else 1
            if category == "task":
                score -= 12
            if (
                score >= 4
                and category != "task"
                and (
                    overview
                    or structural
                    or (
                        category != "qualitative"
                        and (flow >= 3 or match("method") or survey)
                    )
                )
            ):
                category = (
                    "dataset" if survey and category == "dataset" else "architecture"
                )
                role = "idea"
            elif category == "task" or (category == "dataset" and c.page <= 3):
                role = "task"
            elif category in ("qualitative", "real", "ablation", "analysis") and (
                match("result") or category in ("real", "qualitative")
            ):
                role = "result"
            elif match("method") or (
                flow >= 2 and c.page <= 6 and not category and "comparison" not in lead
            ):
                category, role = "detail", "method"
            else:
                continue
        if not sections.get(role):
            continue
        lines = sections[role]

        def alignment(n):
            line = lines[n - 1]
            tags = {k for k, r in KINDS.items() if re.search(r, clean(line))}
            return (
                14 * (n in match(role))
                + min(5, layout.overlaps(line, text))
                + 7 * (category in tags)
                - 3
                * (category == "main" and bool(tags & {"ablation", "real", "speed"}))
            )

        n = max(range(1, len(lines) + 1), key=alignment)
        fallback = alignment(n) <= 0 or (
            category in ("ablation", "real", "transfer", "speed", "qualitative")
            and not match(role)
            and not any(re.search(KINDS[category], clean(x)) for x in lines)
        )
        # Don't present a mere shared model name, experiment type or an explicit
        # reference to another table (including supplements) as an exact match.
        if role == "result" and n not in match(role):
            cited = re.findall(
                r"(?:table|表)\s*([AS]?\d+|[IVX]+)\b", lines[n - 1], re.I
            )
            if cited and numeric(c.code) not in {
                numeric("tab" + s.upper()) for s in cited
            }:
                fallback = True
            if layout.overlaps(lines[n - 1], text) < 2:
                fallback = True
        if fallback:
            n = len(lines)
        fragment = anchor or match(role).get(n, "")
        pool.append(
            (
                score,
                c,
                dict(
                    code=c.code,
                    page=c.page,
                    role=role,
                    n=n,
                    kind=category,
                    fragment=fragment,
                    section=fallback,
                ),
            )
        )
    pool.sort(key=lambda a: -a[0])
    chosen = []

    def take(items):
        if items:
            chosen.append(items[0])

    figures = [x for x in pool if x[1].code.startswith("fig")]
    take(
        [x for x in figures if x[2]["role"] == "idea"]
        or [x for x in figures if x[2]["role"] == "method"]
    )
    tabs = [x for x in pool if x[1].code.startswith("tab")]
    primary = [x for x in tabs if x[2]["kind"] == "main"]
    take(primary or tabs)
    if (
        len(primary) > 1
        and len(tabs) < 5
        and not (
            any(x[2]["kind"] == "ablation" for x in tabs)
            and any(x[2]["kind"] == "real" for x in tabs)
        )
        and primary[0][2]["n"] != primary[1][2]["n"]
        and primary[1][0] > 5
    ):
        chosen.append(primary[1])
    # Secondary outcomes must add a different role.
    for x in sorted(
        tabs,
        key=lambda x: (
            x[1].page > 14,
            x[2]["kind"] != "ablation",
            x[2]["kind"] != "real",
            -x[0],
        ),
    ):
        if sum(t[1].code.startswith("tab") for t in chosen) >= 3:
            break
        if x[2]["kind"] not in [t[2]["kind"] for t in chosen]:
            chosen.append(x)
    extra = [
        x
        for x in figures
        if x[2]["role"] != "idea"
        and x not in chosen
        and x[1].page < 15
        and x[2]["kind"] not in {t[2]["kind"] for t in chosen}
    ]
    take(
        sorted(
            extra,
            key=lambda x: (
                not (
                    x[2]["kind"] == "qualitative"
                    and re.search(
                        r"world|video|generat|predict|trajectory|motion", title, re.I
                    )
                ),
                x[2]["role"] != "task",
                x[2]["role"] != "method",
                -x[0],
            ),
        )
    )
    return [(c, v) for _, c, v in chosen]


def complete(c):
    """Join small-caps IEEE caption continuations without absorbing the first data row."""
    b = c.box
    if b.text.startswith("TABLE"):
        for x in c.blocks:
            if (
                0 <= x.y - b.bottom <= 6
                and x.x >= c.left
                and x.right <= c.right
                and x.text.isupper()
                and len(x.text) > 6
                and x.lines <= 2
                and not layout.LABEL.match(x.text)
                and not b.text.rstrip().endswith(".")
            ):
                b = replace(b, bottom=x.bottom, text=b.text + " " + x.text)
    if b.text.startswith("Table") and b.width >= 145:
        for x in c.blocks:
            if (
                0 <= x.y - b.bottom <= 3
                and abs(x.x - b.x) <= 3
                and x.right <= c.right + 2
                and x.width >= 0.7 * b.width
                and x.text[:1].islower()
                and len(x.text) > 20
                and not b.text.endswith((".", "!", "?"))
                and x.bottom - b.y < 110
            ):
                b = replace(b, bottom=x.bottom, text=b.text + " " + x.text)
    # Allow wide plates to extend beyond the nominal text measure.
    if c.right - c.left > c.width * 0.6:
        return replace(c, box=b, left=46 if c.page == 1 else 36, right=c.width - 36)
    return replace(c, box=b)


def locate(c, pgm):
    c = complete(c)
    magic, size, depth, pixels = pgm.split(b"\n", 3)
    w, h = map(int, size.split())
    if (
        magic != b"P5"
        or depth != b"255"
        or len(pixels) != w * h
        or abs(2 * c.width - w) > 2
        or abs(2 * c.height - h) > 2
    ):
        return None
    mask = pixels.translate(bytes(int(i < 244) for i in range(256)))
    lines = [mask[i * w + c.left * 2 : i * w + c.right * 2] for i in range(h)]
    ink = [max(a.count(1), b.count(1)) for a, b in zip(lines[::2], lines[1::2])]
    start, end = layout.bounds(c)
    if c.code.startswith("tab") and 0 < end - c.box.bottom < 18:
        # A wide multi-line group header can be mistaken for a paragraph.
        temporary = [
            x
            for x in c.blocks
            if x.y != end or layout.LABEL.match(x.text) or x.lines > 3
        ]
        _, end = layout.bounds(replace(c, blocks=temporary))
    b = c.box
    # A multi-line group label can look like prose. Only extend if an adjacent
    # numeric column spans its rows. Stop again at the next genuine boundary.
    if c.code.startswith("tab") and b.bottom < end < b.bottom + 110:
        groups = [
            x
            for x in c.blocks
            if x.y == end
            and x.x >= c.left
            and x.right <= c.right
            and re.match(r"^[A-Z]\. ", x.text)
            and not layout.LABEL.match(x.text)
        ]
        if groups and any(
            x.x >= groups[0].right
            and x.right <= c.right
            and end < x.y < groups[0].bottom
            and len(re.findall(r"\d+\.\d+", x.text)) >= 2
            for x in c.blocks
        ):
            _, end = layout.bounds(
                replace(c, blocks=[x for x in c.blocks if x not in groups])
            )

    def frame(top, bottom):
        if top < 26 or bottom > len(ink) - 22 or bottom - top > 0.69 * c.height:
            return None
        bands = [s for s in lines[2 * top : 2 * bottom + 2] if b"\1" in s]
        if not bands:
            return None
        x = min(s.index(1) for s in bands) // 2
        right = max(s.rindex(1) for s in bands) // 2
        if right - x < 100 or x < 1 or right >= c.right - c.left - 1:
            return None
        pad = next((i - 1 for i in range(2, 7) if ink[bottom + i]), 6)
        return [
            c.left + max(0, x - 6),
            max(start + 1, top - 5),
            min(c.right, c.left + right + 7),
            min(end - 1, bottom + pad),
        ]

    if c.code.startswith("fig"):
        above = layout.crop(c, pgm)
        # Captions above the art: only a dense contiguous panel before the next prose block.
        active = [i for i in range(b.bottom + 2, min(end, len(ink))) if ink[i] > 1]
        if above:
            if above[0] == c.left or above[2] == c.right:
                return frame(above[1] + 5, above[3] - 2)
            return above
        if (
            active
            and active[0] - b.bottom <= 20
            and active[-1] - active[0] > 55
            and max(y - x for x, y in zip(active, active[1:])) < 14
            and sum(ink[y] > 0.65 * (c.right - c.left) for y in active) > 30
        ):
            return frame(b.y, active[-1])
        return None

    # Track thin horizontal runs, not the overall darkness of a row. An adjoining
    # chart axis typically starts later or has a different span from the table.
    dark = pixels.translate(bytes(int(i < 155) for i in range(256)))
    bars = {}
    run = re.compile(b"\x01{%d,}" % int(0.90 * (c.right - c.left)))
    for i in range(2 * start, min(2 * end, h)):
        if m := run.search(dark[i * w + c.left * 2 : i * w + c.right * 2]):
            bars[i // 2] = m.span()
    bars = {i: x for i, x in bars.items() if i - 2 not in bars and i + 2 not in bars}
    candidates = []
    for up in (True, False):
        near = b.y if up else b.bottom
        distance = lambda i: near - i if up else i - near
        rules = sorted(
            (
                i
                for i in bars
                if distance(i) > 1
                and bars[i][0] > 0
                and bars[i][1] < 2 * (c.right - c.left)
            ),
            key=distance,
        )
        if not rules or distance(rules[0]) > 23:
            continue
        edge = rules[0]
        same = [
            i
            for i in rules
            if max(abs(x - y) for x, y in zip(bars[edge], bars[i])) <= 10
        ]
        for far in same[1:]:
            if abs(far - edge) < 25:
                continue
            lo, hi = sorted([edge, far])
            if any(not any(ink[i : i + 16]) for i in range(lo, hi - 15)):
                break
            after = ink[far - 7 : far - 1] if up else ink[far + 2 : far + 8]
            if far == same[-1] or (
                not any(after) and (up or not b.bottom < far < b.bottom + 65)
            ):
                x1, x2 = bars[edge]
                if (
                    x2 - x1 < 1.45 * (c.right - c.left)
                    and abs(x1 + x2 - 2 * (c.right - c.left)) > 50
                ):
                    continue
                candidates.append((min(b.y, lo), max(b.bottom, hi)))
                break
    if not candidates and not bars:
        # Borderless tables must have several aligned numeric columns and visible separation.
        for up in (True, False):
            grid = [
                x
                for x in c.blocks
                if c.left <= x.x
                and x.right <= c.right
                and (
                    start < x.y and x.bottom < b.y
                    if up
                    else b.bottom < x.y and x.bottom < end
                )
            ]
            numeric_cols = [
                x
                for x in grid
                if x.lines >= 3 and len(re.findall(r"\d+\.?\d*", x.text)) >= 3
            ]
            if (
                len(numeric_cols) >= 2
                and len(grid) >= 3
                and max(x.y for x in numeric_cols) - min(x.y for x in numeric_cols) < 6
                and not any(len(x.text) > 120 for x in grid)
            ):
                lo, hi = min(x.y for x in grid), max(x.bottom for x in grid)
                if 2 <= (b.y - hi if up else lo - b.bottom) <= 24 and hi - lo > 28:
                    candidates.append((min(lo, b.y), max(hi, b.bottom)))
    if len(candidates) == 2:
        gaps = [
            min(
                abs(i - b.y) if i < b.y else abs(i - b.bottom)
                for i in bars
                if lo <= i <= hi
            )
            for lo, hi in candidates
        ]
        if abs(gaps[0] - gaps[1]) >= 6:
            candidates = [candidates[gaps.index(min(gaps))]]
    if len(candidates) != 1:
        return None
    top, bottom = candidates[0]
    # Do not treat the line below a multi-level header as the end of a table
    # if a block of aligned measurements begins directly after it. The same
    # guard catches cuts through rows where Poppler split prose from columns.
    if (
        bottom > b.bottom
        and sum(
            bottom < x.y <= bottom + 9
            and c.left <= x.x < x.right <= c.right
            and x.lines >= 3
            and len(re.findall(r"\d+", x.text)) >= 3
            for x in c.blocks
        )
        >= 2
    ):
        return None
    if (
        b.bottom < bottom
        and bottom - b.bottom < 65
        and not any(
            x.x >= c.left
            and x.right <= c.right
            and x.y > b.bottom
            and x.y < bottom
            and re.search(r"\d|✓|×", x.text)
            for x in c.blocks
        )
    ):
        return None
    for x in c.blocks:
        if x.x < c.left or x.right > c.right or x == b:
            continue
        if top + 4 < x.y < bottom - 1 and x.bottom > bottom + 3:
            return None
        if 0 < x.y - bottom <= 5 and re.match(r"^(?:\*|†|Note|[a-z] )", x.text):
            bottom = x.bottom
        if (
            0 < x.y - bottom <= 7
            and x.y < end
            and re.search(r"\d", x.text)
            and not layout.LABEL.match(x.text)
        ):
            return None
    return frame(top, bottom)


def render(raw, page, box):
    from PIL import Image
    from scripts.plates import png

    high = layout.raster(raw, page, box, 4)
    png(high, box, 4)
    with Image.open(BytesIO(high)) as image:
        buf = BytesIO()
        image.save(buf, "WEBP", lossless=True, method=4)
        large = buf.getvalue()
        buf = BytesIO()
        image.resize(
            (image.width // 2, image.height // 2), Image.Resampling.LANCZOS
        ).save(buf, "WEBP", quality=91)
        small = buf.getvalue()
    if len(small) + len(large) > 3 * 1024**2:
        raise ValueError("image budget")
    return {sha256(blob).hexdigest(): blob for blob in (small, large)}


def make(raw, row, body, html=None, html_license=None):
    """Only verified, exact-version HTML from the existing cache is accepted by the caller."""
    report = row["report"]
    m = REPORT.fullmatch(report)
    if (
        not m
        or m[1] != f"{row['id']}v{row['version']}"
        or sha256(body).hexdigest()[:16] != m[2]
    ):
        raise ValueError("report mismatch")
    credit = layout.verify(raw, row["id"], row["version"])
    if html_license and layout.license_key(html_license) != credit.get("license"):
        credit = {}
    choices = rank(
        layout.captions(raw, split_columns=True),
        body.decode(),
        m[1],
        row["title"],
        html,
    )
    assets, plates = {}, []
    for candidate, v in choices:
        c = complete(candidate)
        plates.append(v)
        v["status"] = "rights"
        if (
            not credit
            or re.search(THIRD, c.box.text, re.I)
            or layout.CONTINUED.search(c.box.text)
        ):
            continue
        try:
            box = locate(candidate, layout.raster(raw, c.page))
            if not box:
                v["status"] = "bounds"
                continue
            if any(
                re.search(THIRD, x.text, re.I)
                for x in c.blocks
                if x.bottom > box[1]
                and x.y < box[3]
                and x.x < box[2]
                and x.right > box[0]
            ):
                continue
            blobs = render(raw, c.page, box)
            assets.update(blobs)
            v.update(status="image", box=box, images=list(blobs), caption=c.box.text)
        except (ValueError, OSError, SubprocessError):
            v["status"] = "render"
    return (
        dict(
            schema=2,
            rule=RULE,
            report=report,
            pdf=sha256(raw).hexdigest(),
            html="verified" if html else "unavailable",
            plates=plates,
            **credit,
        ),
        assets,
    )
