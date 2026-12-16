"""Extract ordered, lightweight PaperDocument blocks from verified arXiv HTML."""

from hashlib import sha256
import re

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from paper_document import PARSER_VERSION, SCHEMA_VERSION, validate_document
from paper_fulltext_structure import clean_text, image_references, official_html_identity, paper_container

IGNORED_TAGS = {"aside", "button", "footer", "form", "iframe", "input", "nav", "noscript", "style", "template"}
IGNORED_CLASSES = {"ltx_page_navbar", "ltx_page_footer", "ltx_page_header", "ltx_authors", "ltx_dates",
                   "ltx_role_affiliation", "ltx_tag_equation"}
PARAGRAPHS = {"ltx_para", "ltx_p"}
MATH_CLASSES = {"ltx_Math", "math"}
EQUATIONS = {"ltx_equation", "ltx_equationgroup"}
FIGURES = {"ltx_figure", "ltx_subfigure", "subfigure"}
REFERENCES = {"ltx_bibliography", "ltx_biblist", "ltx_bibitem"}
BLOCK_TAGS = {"article", "blockquote", "div", "dl", "figure", "figcaption", "header", "ol", "p", "pre",
              "section", "table", "ul", "li", "dt", "dd"}
TEX_ANNOTATIONS = {"application/x-tex", "application/x-latex", "text/latex"}
ERROR_CLASSES = {"ltx_ERROR", "ltx_error"}


def classes(node):
    return set(node.get("class", ()))


def anchor(node):
    return node.get("id") or (node.get("name") if node.name == "a" else None)


def tex_script(node):
    return node.name == "script" and node.get("type", "").lower().startswith("math/tex")


def skip(node):
    return (node.name in IGNORED_TAGS or bool(classes(node) & IGNORED_CLASSES)
            or (node.name == "script" and not tex_script(node)) or node.has_attr("hidden"))


def is_math(node):
    return (node.name == "math" or node.get("role") == "math" or bool(classes(node) & MATH_CLASSES)
            or node.has_attr("data-latex") or node.has_attr("data-tex") or tex_script(node))


def is_display(node):
    return (bool(classes(node) & EQUATIONS)
            or (is_math(node) and (node.get("display") == "block" or "mode=display" in node.get("type", ""))))


def is_heading(node):
    return bool(re.fullmatch(r"h[1-6]", node.name or ""))


def is_figure(node):
    return node.name == "figure" or bool(classes(node) & FIGURES)


def is_reference(node):
    return (bool(classes(node) & REFERENCES) or node.get("role") in {"doc-bibliography", "doc-biblioentry"}
            or (node.name == "section" and node.get("id", "").casefold() in {"references", "bibliography"}))


def code_span(value):
    ticks = "`" * (1 + max((len(run) for run in re.findall(r"`+", value)), default=0))
    return f"{ticks} {value} {ticks}"


def math_expression(node):
    math = node if node.name == "math" else node.find("math")
    annotations = math.find_all("annotation") if math else node.find_all("annotation")
    candidates = [tag.get_text() for tag in annotations if tag.get("encoding", "").lower() in TEX_ANNOTATIONS]
    for candidate in (math, node):
        if candidate is None:
            continue
        candidates.extend(candidate.get(key, "") for key in ("alttext", "data-latex", "data-tex"))
        if tex_script(candidate):
            candidates.append(candidate.get_text())
    if nested := node.find(tex_script):
        candidates.append(nested.get_text())
    for value in candidates:
        if value.strip() and value.strip() not in {"?", "??", "???"}:
            tex = value.strip()
            if ((tex.startswith(r"\(") and tex.endswith(r"\)"))
                or (tex.startswith(r"\[") and tex.endswith(r"\]"))):
                tex = tex[2:-2].strip()
            elif tex.startswith("$") and tex.endswith("$"):
                tex = tex.strip("$").strip()
            if tex:
                return "latex", tex
    if math and not math.find("merror") and math.find(("mi", "mn", "mo", "mtext", "ms")):
        return "mathml", str(math)
    return None, ""


class HTMLParser:
    def __init__(self, diagnostics):
        self.blocks = []
        self.headings = []
        self.warnings = [{"code": item} for item in dict.fromkeys(diagnostics)]

    @staticmethod
    def in_back_matter(node):
        return any(classes(el) & {"ltx_appendix", "ltx_supplementary"}
                   or el.get("role") == "doc-appendix"
                   or re.fullmatch(r"(?:app(?:endix|endices)|supplementary)(?:[-_.:].*)?", el.get("id", ""), re.I)
                   for el in (node, *node.parents) if isinstance(el, Tag))

    def warn(self, code, node):
        warning = {"code": code, "section_path": [title for _, title in self.headings]}
        if self.in_back_matter(node):
            warning["back_matter"] = True
        if origin := next((found for tag in (node, *node.parents) if (found := anchor(tag))), None):
            warning["source_anchor"] = origin
        self.warnings.append(warning)

    def emit(self, kind, node, content, **fields):
        if not content and kind in {"paragraph", "heading", "reference", "list"}:
            return None
        block = {"block_id": f"b{len(self.blocks) + 1:06d}", "type": kind,
                 "section_path": [title for _, title in self.headings], "content": content, **fields}
        if self.in_back_matter(node):
            block["back_matter"] = True
        if origin := anchor(node):
            block["source_anchor"] = origin
        self.blocks.append(block)
        return block["block_id"]

    def formula(self, node, *, display):
        representation, value = math_expression(node)
        if representation == "latex":
            formatted = f"$$\n{value}\n$$" if display else f"${value}$"
        elif representation == "mathml":
            formatted = code_span(value)
        else:
            self.warn("formula_not_extracted", node)
            return "[Formula unavailable]", {"format": "missing"}
        return formatted, {"format": representation}

    def inline(self, node, equations):
        if isinstance(node, Comment):
            return ""
        if isinstance(node, NavigableString):
            return str(node)
        if skip(node) or node.name in {"annotation", "annotation-xml", "svg", "table"}:
            return ""
        if is_math(node):
            text, details = self.formula(node, display=False)
            if origin := anchor(node):
                details["source_anchor"] = origin
            equations.append(details)
            return text
        if node.name == "br":
            return " "
        text = "".join(self.inline(child, equations) for child in node.children)
        return f" {text} " if node.name in BLOCK_TAGS else text

    def paragraph(self, node, children, kind):
        equations = []
        value = " ".join("".join(self.inline(child, equations) for child in children).split())
        if equations:
            self.emit(kind, node, value, inline_equations=equations)
        else:
            self.emit(kind, node, value)

    def equation(self, node):
        if "ltx_equationgroup" in classes(node):
            equations = [candidate for candidate in node.select(".ltx_equation")
                         if candidate.find_parent(class_="ltx_equation") is None]
            if equations:
                for candidate in equations:
                    self.equation(candidate)
                return
        equations = [candidate for candidate in node.find_all(is_math)
                     if (parent := candidate.find_parent(is_math)) is None or parent is node]
        # A single equation may contain multiple aligned MathML expressions or one LaTeX fallback.
        if is_math(node) or not equations:
            equations = [node]
        number = node.select_one(".ltx_tag_equation, .ltx_eqn_eqno")
        expressions = [self.formula(candidate, display=True) for candidate in equations]
        fields = {"formats": [details["format"] for _, details in expressions]}
        if number and (label := clean_text(number.get_text(" ", strip=True))):
            fields["number"] = label
        self.emit("equation", node, "\n\n".join(text for text, _ in expressions), **fields)

    def list_block(self, node):
        equations = []
        lines = []

        def visit(group, level):
            raw_start = group.get("start", "1")
            start = int(raw_start) if re.fullmatch(r"-?[0-9]{1,9}", raw_start) else 1
            for index, item in enumerate(group.find_all("li", recursive=False), start):
                marker = f"{index}." if group.name == "ol" else "-"
                pieces = []
                prefix = f"{'  ' * level}{marker} "
                for child in item.children:
                    if isinstance(child, Tag) and child.name in {"ol", "ul"}:
                        lines.append(prefix + " ".join("".join(pieces).split()))
                        pieces.clear()
                        prefix = "  " * (level + 1)
                        visit(child, level + 1)
                    else:
                        pieces.append(self.inline(child, equations))
                content = " ".join("".join(pieces).split())
                if content or prefix.strip():
                    lines.append(prefix + content)

        visit(node, 0)
        self.emit("list", node, "\n".join(lines), **({"inline_equations": equations} if equations else {}))

    def table_rows(self, node, equations):
        rows = []
        occupied = {}
        for row_number, row in enumerate(t for t in node.find_all("tr") if t.find_parent("table") is node):
            cells = []
            column = 1
            for cell in row.find_all(("th", "td"), recursive=False):
                while occupied.get(column, 0) > row_number:
                    column += 1
                values = {}
                for field in ("rowspan", "colspan"):
                    value = cell.get(field, "1")
                    values[field] = int(value) if re.fullmatch(r"[0-9]{1,4}", value) else 1
                nested = [table for table in cell.find_all("table") if table.find_parent("table") is node]
                pieces = [self.inline(child, equations) for child in cell.children]
                record = {"content": " ".join("".join(pieces).split()), "header": cell.name == "th",
                          "column": column, **values}
                if nested:
                    record["nested_tables"] = [self.table_rows(table, equations) for table in nested]
                cells.append(record)
                # HTML rowspan=0 extends to the end of its row group.
                end = row_number + values["rowspan"]
                if values["rowspan"] == 0:
                    group = row.parent
                    end = row_number + 1 + sum(sibling.name == "tr" for sibling in row.next_siblings
                                               if isinstance(sibling, Tag) and sibling.parent is group)
                width = max(1, min(1000, values["colspan"]))
                for index in range(column, column + width):
                    occupied[index] = end
                column += width
            rows.append(cells)
        return rows

    def table(self, node, caption=None, container=None):
        caption = caption if caption is not None else node.find("caption", recursive=False)
        equations = []
        rows = self.table_rows(node, equations)
        simple = bool(rows and rows[0] and len({len(row) for row in rows}) == 1
                      and all(cell["rowspan"] == cell["colspan"] == 1 for row in rows for cell in row)
                      and not any(cell["header"] for row in rows[1:] for cell in row)
                      and len({cell["header"] for cell in rows[0]}) == 1)
        if not rows or not any(rows):
            self.warn("table_cells_not_extracted", node)
        if node.find("table"):
            simple = False
            self.warn("nested_table_layout_needs_review", node)
        label = " ".join(self.inline(caption, equations).split()) if caption else ""
        self.emit("table", node if anchor(node) or container is None else container, label, rows=rows, simple=simple,
                  **({"inline_equations": equations} if equations else {}))

    def figure(self, node, parent_block=None):
        found = next((caption for caption in node.select("figcaption, .ltx_caption")
                      if caption.find_parent(is_figure) is node), None)
        equations = []
        text = " ".join(self.inline(found, equations).split()) if found else ""
        refs = []
        for item in image_references(node):
            closest = item.find_parent(is_figure)
            if closest is not node:
                continue
            for attr in ("src", "srcset", "href", "xlink:href", "data"):
                if (value := item.get(attr)) and not value.lstrip().lower().startswith(("javascript:", "data:")):
                    refs.append(value)
        fields = {"image_references": list(dict.fromkeys(refs)),
                  "has_inline_svg": any(svg.find_parent(is_figure) is node for svg in node.find_all("svg"))}
        if found and (tag := found.select_one(".ltx_tag_figure, .ltx_tag_subfigure, .ltx_tag")):
            fields["number"] = clean_text(tag.get_text(" ", strip=True))
        elif label := re.match(r"(?:Figure|Fig\.)\s+([0-9]+[A-Za-z]?)\b", text, re.I):
            fields["number"] = label[1]
        if parent_block:
            fields["parent_figure_block_id"] = parent_block
        if equations:
            fields["inline_equations"] = equations
        block_id = self.emit("figure_caption", node if anchor(node) or not found else found, text, **fields)
        if not text:
            self.warn("figure_caption_not_extracted", node)
        for figure in node.find_all(is_figure):
            if figure.find_parent(is_figure) is node:
                self.figure(figure, parent_block=block_id)

    def children(self, node, references):
        pending = []
        kind = "reference" if references else "paragraph"
        for child in node.children:
            if isinstance(child, Tag) and (child.name in BLOCK_TAGS or classes(child) & PARAGRAPHS
                                           or is_heading(child) or is_display(child)
                                           or is_figure(child) or is_reference(child)):
                self.paragraph(node, pending, kind)
                pending = []
                self.visit(child, references)
            else:
                pending.append(child)
        if pending:
            self.paragraph(node, pending, kind)

    def visit(self, node, references=False):
        if skip(node):
            return
        if classes(node) & ERROR_CLASSES or node.get("data-conversion-error") == "true":
            self.warn("html_conversion_error", node)
        if is_reference(node) and not references:
            headings = self.headings.copy()
            self.children(node, True)
            self.headings = headings
        elif references:
            self.children(node, True)
        elif is_heading(node):
            equations = []
            text = " ".join(self.inline(node, equations).split())
            if text:
                level = int(node.name[-1])
                self.headings = [(rank, title) for rank, title in self.headings if rank < level]
                self.headings.append((level, text))
                self.emit("heading", node, text, level=level,
                          **({"inline_equations": equations} if equations else {}))
        elif is_display(node):
            self.equation(node)
        elif node.name in {"ul", "ol"}:
            self.list_block(node)
        elif node.name == "table":
            self.table(node)
        elif "ltx_table" in classes(node) and (table := node.find("table")):
            self.table(table, node.select_one("figcaption, .ltx_caption"), container=node)
        elif is_figure(node):
            self.figure(node)
        elif node.name == "pre":
            self.emit("paragraph", node, code_span(node.get_text().strip()))
        elif node.name == "section" or classes(node) & {"ltx_section", "ltx_subsection", "ltx_appendix"}:
            headings = self.headings.copy()
            self.children(node, references)
            self.headings = headings
        else:
            self.children(node, references)


def parse_html(body, *, arxiv_id, arxiv_version, title, source_url, source_sha256, verification_basis, diagnostics=()):
    """Parse the exact verified bytes supplied by the caller."""
    if sha256(body).hexdigest() != source_sha256 or official_html_identity(source_url) != (arxiv_id, arxiv_version):
        raise ValueError("PaperDocument source identity or SHA-256 does not match")
    soup = BeautifulSoup(body, "html.parser")
    if (container := paper_container(soup)) is None:
        raise ValueError("No paper body container to parse")
    parser = HTMLParser(diagnostics)
    parser.visit(container)
    return validate_document({"schema_version": SCHEMA_VERSION, "parser_version": PARSER_VERSION,
                              "arxiv_id": arxiv_id, "arxiv_version": arxiv_version, "title": title,
                              "source_url": source_url, "source_sha256": source_sha256,
                              "verification_basis": verification_basis, "warnings": parser.warnings,
                              "blocks": parser.blocks})
