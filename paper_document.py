"""Portable PaperDocument schema and its deterministic Markdown projection."""

import json
import re

from arxiv_collector import normalize_id

SCHEMA_VERSION = "paper-document-v1"
PARSER_VERSION = "html-parser-v1"
PDF_PARSER_VERSION = "pdf-text-v1"
BLOCK_TYPES = frozenset({"heading", "paragraph", "equation", "table", "figure_caption", "list", "reference"})


def validate_document(document):
    """Validate the required source and ordered block fields before publication to private storage."""
    paper_id = document.get("arxiv_id")
    fingerprint = document.get("source_sha256")
    if (document.get("schema_version") != SCHEMA_VERSION or document.get("parser_version") not in (PARSER_VERSION, PDF_PARSER_VERSION)
            or not isinstance(paper_id, str) or normalize_id(paper_id) != (paper_id, None)
            or type(document.get("arxiv_version")) is not int or document["arxiv_version"] < 1
            or not isinstance(fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", fingerprint)
            or not all(isinstance(document.get(key), str) and document[key]
                       for key in ("title", "source_url", "verification_basis"))
            or not isinstance(document.get("warnings"), list)
            or not isinstance(document.get("blocks"), list)):
        raise ValueError("Invalid PaperDocument source or schema")
    for index, block in enumerate(document["blocks"], 1):
        if (block.get("block_id") != f"b{index:06d}" or block.get("type") not in BLOCK_TYPES
                or not isinstance(block.get("content"), str)
                or not isinstance(block.get("section_path"), list)
                or any(not isinstance(title, str) for title in block["section_path"])
                or ("source_anchor" in block and not isinstance(block["source_anchor"], str))):
            raise ValueError("Invalid PaperDocument block")
        if block["type"] == "heading" and (type(block.get("level")) is not int or not 1 <= block["level"] <= 6):
            raise ValueError("Invalid PaperDocument heading level")
        if block["type"] == "table" and (not isinstance(block.get("rows"), list) or type(block.get("simple")) is not bool):
            raise ValueError("Invalid PaperDocument table")
        if block["type"] == "figure_caption" and (not isinstance(block.get("image_references"), list)
                or any(not isinstance(url, str) for url in block["image_references"])):
            raise ValueError("Invalid PaperDocument figure references")
    if not any(block["content"].strip() and block["type"] not in {"heading", "reference"}
               for block in document["blocks"]):
        raise ValueError("PaperDocument has no extracted body")
    return document


def document_bytes(document):
    validate_document(document)
    return (json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def safe_text(text):
    text = re.sub(r"&(?=(?:#[0-9]+|#x[0-9a-f]+|[a-z][a-z0-9]+);)", "&amp;", text, flags=re.I)
    return text.replace("<", "&lt;").replace(">", "&gt;")


def complex_table_rows(rows):
    # Preserve the original rows and spans without filling or repeating merged cells.
    lines = []
    for index, row in enumerate(rows, 1):
        cells = []
        for cell in row:
            content = safe_text(cell["content"])
            for nested in cell.get("nested_tables", ()):
                content += " {Nested table: " + "; ".join(complex_table_rows(nested)) + "}"
            cells.append(f"{'header ' if cell['header'] else ''}cell {cell['column']}"
                         f" [rowspan={cell['rowspan']}, colspan={cell['colspan']}] {content}")
        lines.append(f"Row {index}: " + " | ".join(cells))
    return lines


def markdown_table(block):
    rows = block["rows"]
    if not rows or not block["simple"]:
        return "\n\n".join([safe_text(block["content"]), *complex_table_rows(rows)]).strip()
    values = [[safe_text(cell["content"]).replace("|", r"\|") for cell in row] for row in rows]
    header = values.pop(0) if all(cell["header"] for cell in rows[0]) else [""] * len(rows[0])
    lines = [header, ["---"] * len(header), *values]
    rendered = "\n".join("| " + " | ".join(row) + " |" for row in lines)
    return "\n\n".join(filter(None, (safe_text(block["content"]), rendered)))


BACK_HEADING = re.compile(
    r"^\s*(?:(?:[0-9]+|[IVX]+|[A-Z])[.:]?\s+)?"
    r"(?:appendix|appendices|supplementary (?:material[s]?|information)|supplemental material[s]?"
    r"|references|bibliography)\b|^\s*(?:附录|参考文献|补充材料)", re.I)


def back_matter(item):
    return (item.get("type") == "reference" or item.get("back_matter")
            or any(BACK_HEADING.match(title) for title in item.get("section_path", [])))


def body_ids(document):
    return [b["block_id"] for b in document["blocks"] if not back_matter(b)]


def to_markdown(document, *, include_references=False, include_appendix=False):
    """Project untrusted extracted text to Markdown without loading linked resources."""
    validate_document(document)
    blocks = []
    for block in document["blocks"]:
        kind = block["type"]
        if kind == "reference" and not include_references:
            continue
        if kind != "reference" and not include_appendix and back_matter(block):
            continue
        text = safe_text(block["content"])
        if kind == "heading":
            text = "#" * block["level"] + " " + text
        elif kind == "table":
            text = markdown_table(block)
        elif kind == "equation" and block.get("number"):
            text += f"\n\nEquation {safe_text(block['number'])}"
        elif kind == "figure_caption" and block["image_references"]:
            text += "\n\n" + " · ".join(safe_text(link) for link in block["image_references"])
        blocks.append(f"<!-- block:{block['block_id']} -->\n{text}")
    return "\n\n".join(blocks) + "\n"
