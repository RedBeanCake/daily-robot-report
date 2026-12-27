"""Locate method and result evidence in versioned PDFs. Offline, no OCR or model."""
from dataclasses import dataclass
from collections import Counter
from math import floor, ceil
import re
from subprocess import run, DEVNULL
from tempfile import TemporaryFile
import xml.etree.ElementTree as ET

from paper_fulltext_structure import inspect_pdf
from paper_pdf_parser import extract, STAMP


def poppler(raw, *cmd):
    limit = 24 * 1024**2
    with TemporaryFile() as output:
        run(["prlimit", "--as=1073741824", "--cpu=25", f"--fsize={limit}", "--", *cmd],
            input=raw, stdout=output, stderr=DEVNULL, check=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
        if output.tell() >= limit:
            raise ValueError("output limit")
        output.seek(0)
        return output.read()


def xml(data):
    if b"<!ENTITY" in data:
        raise ValueError("unexpected XML")
    return ET.fromstring(re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", data))


CC = {"licenses/by/4.0": "CC BY 4.0", "licenses/by-sa/4.0": "CC BY-SA 4.0",
      "publicdomain/zero/1.0": "CC0 1.0"}


def license_key(value):
    match = re.fullmatch(r"https?://creativecommons\.org/([a-z-]+/[a-z-]+/[0-9.]+)/?", (value or "").strip())
    return match[1] if match and match[1] in CC else None


def verify(raw, pid, version):
    first = extract(raw, first_page=True)
    stamps = STAMP.findall(first)
    if inspect_pdf(raw, pid, version, stamps=stamps)["status"] != "available":
        raise ValueError("unverified edition")
    data = poppler(raw, "pdfinfo", "-meta", "-")
    if not data.strip():
        return {}
    meta = xml(data)
    dc = "{http://purl.org/dc/elements/1.1/}"
    ids = {x.get(dc+"identifier") for x in meta.iter() if x.get(dc+"identifier")}
    ids.update(x.text for x in meta.iter(dc+"identifier"))
    if any(not re.fullmatch(r"https?://arxiv\.org/abs/"+re.escape(pid)+f"v{version}/?", (i or "").strip()) for i in ids):
        raise ValueError("conflicting identifier")
    rights = [v for n in meta.iter(dc+"rights") for v in n.itertext() if v.strip()]
    rights += [n.get(dc+"rights") for n in meta.iter() if n.get(dc+"rights")]
    for n in meta.iter():
        if n.tag.endswith("}license") or n.tag.endswith("}WebStatement"):
            rights.append(n.get("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}resource") or n.text)
    rights += re.findall(r"https?://(?:creativecommons\.org|arxiv\.org/licenses)/[^\s)]+",first)
    keys = {license_key(v) for v in rights}
    authors = [x.text.strip() for x in meta.findall(f".//{dc}creator//{{*}}li") if x.text and x.text.strip()]
    conflict = re.search(r"all\s+rights\s+reserved|CC[- ]BY[- ](?:NC|ND)|non.?commercial|no derivatives", first, re.I)
    if ids and authors and len(keys)==1 and None not in keys and not conflict:
        key = next(iter(keys))
        if not (re.search(r"CC[- ]BY[- ]SA",first,re.I) and key!="licenses/by-sa/4.0"):
            return dict(license=key,authors=authors)
    return {}


@dataclass
class Block:
    x: int
    y: int
    right: int
    bottom: int
    text: str
    lines: int = 1

    @property
    def width(self):
        return self.right - self.x


@dataclass
class Caption:
    page: int
    code: str
    box: Block
    left: int
    right: int
    width: int
    height: int
    blocks: list


LABEL = re.compile(r"^(Fig(?:ure)?\.?|Table)\s*(\d{1,2}|[IVX]{1,5})(?:\s*[.:|–—]\s*|\s+(?=(?-i:[A-Z]))|\s*$)", re.I)
CONTINUED = re.compile(r"continu(?:ed|ation)|cont[.’']d|next page|previous page", re.I)


def block(node):
    text = " ".join(w.text or "" for w in node.findall(".//{*}word")).strip()
    return Block(*(round(float(node.get(k))) for k in ("xMin", "yMin", "xMax", "yMax")),
                 text, len(node.findall(".//{*}line")))


def columns(b, width):
    """Avoid using the caption's exact width as a proxy for image width."""
    middle = width / 2
    if b.right < middle + 3 and b.x < width * .3:
        return max(36, min(b.x-7, 56)), floor(middle)-2
    if b.x > middle - 3 and b.right > width * .7:
        return ceil(middle)+2, width-max(36, min(width-b.right-7, 56))
    margin = max(36, min(b.x-8, width-b.right-8, 54))
    return margin, width-margin


def embedded_tables(nodes, page, width, height, blocks):
    """A wraptable on the right sometimes shares a Poppler block/line with left prose."""
    for node in nodes:
        b = block(node)
        if b.width >= width*.52 and " TABLE " in b.text:
            # A large block may span a left paragraph and several IEEE tables
            # on the right. A centered number alone is insufficient evidence.
            words=node.findall('.//{*}word')
            for i,word in enumerate(words[:-1]):
                if word.text!='TABLE' or not re.fullmatch('[IVX]{1,5}',words[i+1].text or ''):
                    continue
                y=round(float(word.get('yMin')))
                if not width*.60<float(word.get('xMin'))<width*.77:
                    continue
                line=[z for z in words if float(z.get('xMin'))>width*.50
                      and y+5<float(z.get('yMin'))<y+14]
                subtitle=' '.join(z.text or '' for z in line)
                if not subtitle.isupper() or len(subtitle)<12 or not subtitle.endswith('.'):
                    continue
                code=words[i+1].text
                label=Block(round(min(float(z.get('xMin')) for z in line)),y,
                            round(max(float(z.get('xMax')) for z in line)),
                            round(max(float(z.get('yMax')) for z in line)),
                            'TABLE '+code+' '+subtitle,2)
                yield Caption(page,'tab'+code,label,ceil(width/2)+2,width-36,width,height,blocks)
        if b.width < width*.52 or not re.search(r'\sTable \d{1,2}[:.] ', b.text):
            continue
        words = [Block(*(round(float(w.get(k))) for k in ('xMin','yMin','xMax','yMax')),w.text or '')
                 for w in node.findall('.//{*}word')]
        for idx,w in enumerate(words[:-1]):
            num = re.fullmatch(r'(\d{1,2})[:.]', words[idx+1].text)
            if w.text!='Table' or not num or not width*.39<w.x<width*.60:
                continue
            left = [a.right for a in words if abs(a.y-w.y)<7 and a.x<w.x]
            if not left or max(left)>w.x-6:
                continue
            values, bottom, lines = [], w.bottom, 0
            for line in node.findall('.//{*}line'):
                cells = [z for z in line.findall('.//{*}word') if float(z.get('xMin'))>=w.x-1]
                if not cells:
                    continue
                y = round(float(cells[0].get('yMin')))
                if y<w.y-2:
                    continue
                if y>bottom+4 or y>w.y+85 or abs(float(cells[0].get('xMin'))-w.x)>4:
                    break
                values.extend(z.text or '' for z in cells)
                bottom = max(bottom,round(max(float(z.get('yMax')) for z in cells)))
                lines += 1
            text=' '.join(values)
            if not text.startswith('Table ') or len(text)<22:
                continue
            label=Block(w.x,w.y,b.right,bottom,text,lines)
            yield Caption(page,'tab'+num[1],label,w.x-4,b.right+5,width,height,blocks)


def captions(raw, *, split_columns=False):
    root = xml(poppler(raw, "pdftotext", "-enc", "UTF-8", "-bbox-layout", "-l", "24", "-", "-"))
    found = []
    for i, page in enumerate(root.findall(".//{*}page"), 1):
        width, height = (round(float(page.get(k))) for k in ("width", "height"))
        if not (400 <= width <= 850 and 500 <= height <= 1100):
            continue
        blocks = sorted(map(block, page.findall(".//{*}block")), key=lambda b: (b.y, b.x))
        if split_columns:
            found.extend(embedded_tables(page.findall(".//{*}block"), i, width, height, blocks))
        for b in blocks:
            m = LABEL.match(b.text)
            if not m or b.bottom-b.y > 155 or b.x < 35:
                continue
            code = ("fig" if m[1][0].lower() == 'f' else "tab") + m[2].upper()
            left, right = columns(b, width)
            # IEEE may put the final centered caption line in its own block.
            if code.startswith("tab") and b.text.startswith("TABLE"):
                for line in blocks:
                    if (0 <= line.y-b.bottom <= 3 and line.x >= left and line.right <= right
                            and line.lines == 1 and line.text.isupper() and len(line.text) >= 18):
                        b = Block(b.x, b.y, b.right, line.bottom, b.text+" "+line.text, b.lines+1)
            found.append(Caption(i, code, b, left, right, width, height, blocks))
    counts = Counter(c.code for c in found)
    return [c for c in found if counts[c.code] == 1 and not CONTINUED.search(c.box.text)]


HEADINGS = {'核心思路': 'idea', '技术方法': 'method', '实验结果': 'result',
            'Core Idea': 'idea', 'Methods': 'method', 'Results': 'result'}


def report_parts(md, edition):
    parts, refs, heading = {}, {}, None
    visible = True
    for line in map(str.strip, md.splitlines()):
        if line.startswith("<details>"):
            visible, heading = False, None
        if visible and (line.startswith("#### ") or re.fullmatch(r"\*\*[^*]+\*\*", line)):
            title = line.removeprefix("#### ").strip("*")
            heading = HEADINGS.get(title)
            if heading:
                parts.setdefault(heading, [])
        elif m := re.match(r"^- (技术方法|核心思路|实验结果) (\d+) · (.+)", line):
            for fragment in re.findall(r"https://arxiv\.org/html/"+re.escape(edition)+r"#([^) ]+)", m[3]):
                if link := re.search(r"(?:^|\.)([FT])(\d+)(?:\.|$)", fragment):
                    key = ("fig" if link[1] == "F" else "tab") + link[2]
                    refs.setdefault((HEADINGS[m[1]], key), int(m[2]))
        elif line and heading:
            parts[heading].append(line)
    return parts, refs


def overlaps(a, b):
    def terms(text):
        return set(re.findall(r"[a-zA-Z][a-zA-Z0-9-]{3,}", text.lower())) - {
            "from", "ours", "with", "that", "this", "using", "model", "success", "rate", "table", "figure"}
    return len(terms(a) & terms(b))


OVERVIEW = re.compile(r"overview|architecture|pipeline|framework|schematic|illustration of (?:our|the proposed)|design space|workflow", re.I)
RESULT = re.compile(r"results?|compar(?:ison|ing)|performance|success|accuracy|baseline|evaluat|benchmark|zero.shot", re.I)
SETUP = re.compile(r"hyperparam|statistics|settings|details|training data|specifications|dataset composition|configurat|notation|parameters", re.I)
EXPERIMENT = re.compile(r"real.world|real.robot|ablation|intervention|real world experiment", re.I)


def select(candidates, md, edition):
    """Choose the overview, an explicitly cited method figure and primary experimental evidence."""
    sections, refs = report_parts(md, edition)
    figures = [c for c in candidates if c.code.startswith('fig') and (c.page <= 10 or ('idea', c.code) in refs or ('method', c.code) in refs)]
    tables = [c for c in candidates if c.code.startswith('tab')]
    selected = []

    def add(c, role, n):
        if sections.get(role) and 1 <= n <= len(sections[role]):
            selected.append((c, role, n))

    def overview(c):
        text = c.box.text[:190]
        return (6*bool(OVERVIEW.search(text))+5*bool(OVERVIEW.search(text[:65])) + 5*(('idea', c.code) in refs) +
                min(3, overlaps(text, " ".join(sections.get('idea', [])))) + 3*(c.code == "fig1") -
                4*bool(EXPERIMENT.search(text)) - c.page*.35)
    if figures and sections.get('idea'):
        best = max(figures, key=overview)
        if overview(best) > 1 or (best.code == "fig1" and best.page <= 3):
            add(best, 'idea', len(sections['idea']))
    for c in figures:
        if ('method', c.code) in refs and not any(x[0] == c for x in selected):
            add(c, 'method', refs['method', c.code])
            break
    results = sections.get("result", [])
    if not results:
        return selected

    def match(c):
        ref = refs.get(('result', c.code))
        scores = [overlaps(c.box.text, line) for line in results]
        return (ref or scores.index(max(scores))+1, max(scores), bool(ref))

    def rank(c):
        n, score, ref = match(c)
        text = c.box.text[:220]
        return (10*ref + 4*bool(RESULT.search(text)) + min(4, score) + (c.code == "tab1")
                - 6*bool(SETUP.search(text)) - 2*bool(re.search(r"ablation|intervention", text, re.I)) - .15*n - .18*c.page)
    if tables:
        best = max(tables, key=rank)
        if rank(best) > 1:
            n, score, ref = match(best)
            add(best, "result", n if score or ref else len(results))
    # Local evidence without an HTML anchor needs a shared term or an explicit
    # experiment type, e.g. a real robot or an ablation, in the corresponding item.
    occupied = {n for _, role, n in selected if role == 'result'}
    for c in figures:
        if len(selected) >= 4 or any(row[0] == c for row in selected):
            continue
        n, score, ref = match(c)
        if not ref:
            kind = EXPERIMENT.search(c.box.text[:90])
            if not kind:
                continue
            pattern = r"真机|实机|真实.{0,16}(?:世界|机器人)|real.robot" if kind[0].lower().startswith("real") else r"消融|干预|ablat"
            n = next((i for i, s in enumerate(results, 1) if re.search(pattern, s, re.I)), 0)
            if not n and kind[0].lower().startswith("ablat"):
                if any(x.page == c.page and role == "result" and x.code.startswith("fig") for x, role, _ in selected):
                    n = len(results)
        if n and n not in occupied:
            add(c, "result", n)
            occupied.add(n)
    return selected


def raster(raw, page, box=None, zoom=2):
    args = ["pdftoppm", "-r", str(72*zoom), "-singlefile", "-f", str(page), "-l", str(page)]
    if box:
        x, y, right, bottom = box
        args += ["-png", "-x", str(x*zoom), "-y", str(y*zoom),
                 "-W", str((right-x)*zoom), "-H", str((bottom-y)*zoom)]
    else:
        args.append("-gray")
    return poppler(raw, *args, "-")


def bounds(c):
    """Stop at same-column prose, another caption or running furniture."""
    start, end = 24, c.height-28
    for b in c.blocks:
        if b == c.box or b.right <= c.left or b.x >= c.right:
            continue
        if (LABEL.match(b.text) or
                (b.lines >= 2 and len(b.text) >= 112 and b.width > 160 and
                 len(re.findall("[a-z]{3,}", b.text)) > 12 and not (c.code.startswith("tab") and len(re.findall(r"\d+", b.text)) >= 10)) or
                (b.y < 74 and b.bottom < 82 and abs(b.x+b.right-c.width)<28 and len(b.text) >= 27 and c.page != 1 and
                 b.y < c.box.y-75 and b.x > c.width*.2 and b.right < c.width*.8) or
                (c.page == 1 and (re.search(r"https?://|project page|@|^\d*\s*abstract\b", b.text, re.I)
                                  or b.y < 145 and b.width > 120))):
            if b.bottom < c.box.y:
                start = max(start, b.bottom)
            if b.y > c.box.bottom:
                end = min(end, b.y)
    return start, end


def crop(c, pgm):
    """Use the connected ink bands on either side of a caption, delimited by prose.
    For tables require both outer rules. Coordinates below are PDF points.
    """
    magic, size, depth, pixels = pgm.split(b"\n", 3)
    w, h = map(int, size.split())
    if (magic != b'P5' or depth != b'255' or len(pixels) != w*h or abs(w-2*c.width)>2
            or abs(h-2*c.height)>2 or c.box.width < 110):
        return None
    mask = pixels.translate(bytes(int(i < 235) for i in range(256)))
    lines = [mask[y*w+2*c.left:y*w+2*c.right] for y in range(h)]
    ink = [max(lines[i].count(1), lines[i+1].count(1)) for i in range(0, h-1, 2)]
    rules = [i for i in range(len(ink)) if ink[i] > (c.right-c.left)*.86
             and any(b"\1"*int((c.right-c.left)*.8) in row for row in lines[2*i:2*i+2])]
    # A filled photo can look like dozens of horizontal rules. Retain
    # isolated thin strokes only, then stop before the next dense panel.
    dense = next((i for i in rules if i > c.box.bottom and i+3 in rules and i+2 in rules and i+1 in rules), h)
    strokes = set(rules)
    rules = [i for i in rules if i+2 not in strokes and i-2 not in strokes and
             not (i-1 in strokes and i+1 in strokes)]
    start, end = bounds(c)
    b = c.box

    def scan(up):
        seq = range(b.y-3, start+1, -1) if up else range(b.bottom+2, end-1)
        active, gap = [], 0
        for i in seq:
            if not 0 <= i < len(ink):
                break
            if ink[i] <= 1:
                gap += 1
                if gap >= (15 if active else 24):
                    break
            else:
                active.append(i)
                gap = 0
        return active

    top, bottom = b.y, b.bottom
    if c.code.startswith("tab"):
        options = []
        for up in (True, False):
            active = scan(up)
            hints = sorted(i for i in set(active).intersection(rules) if up or i < dense)
            if len(hints) < 2 or hints[-1]-hints[0] < 28:
                continue
            near = b.y-hints[-1] if up else hints[0]-b.bottom
            if near > 22:
                continue
            options.append((min(b.y, hints[0]), max(b.bottom, hints[-1])))
        if len(options) != 1:
            return None
        top, bottom = options[0]
    else:
        active = scan(True)
        if not active or max(active)-min(active) < 47:
            return None
        top = min(active)
        # A neighboring table (caption above) can be the previous ink band.
        bars = [i for i in rules if top <= i < b.y-50]
        if len(bars) >= 2 and any(LABEL.match(x.text) and x.text.lower().startswith("table")
                                  and abs(x.bottom-start) <= 2 for x in c.blocks):
            last = next((v for v in bars[1:] if v-bars[0] > 22 and not any(ink[v+2:v+10])), None)
            if last is not None:
                top = next((k for k in range(last+10, b.y) if ink[k]), top)
    if bottom-top > .69*c.height or top <= 26 or bottom >= c.height-28:
        return None
    # Tighten horizontally after finding the full vertical extent, leaving
    # breathing room without expanding into the adjoining column.
    content = [line for line in lines[2*top:2*bottom] if b'\1' in line]
    if not content:
        return None
    left = c.left+min(row.find(b"\1") for row in content)//2
    right = c.left+max(row.rfind(b"\1") for row in content)//2
    if right-left < 105:
        return None
    # Do not let padding introduce a sliver of the next panel.
    pad = next((j-1 for j in range(3, 7) if bottom+j < len(ink) and ink[bottom+j]), 6)
    return [max(c.left, left-6), max(start+1, top-5), min(c.right, right+7), min(end-1, bottom+pad)]
