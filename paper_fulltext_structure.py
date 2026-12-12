"""Check downloaded arXiv documents without interpreting or retaining their prose."""

from collections import Counter
from collections.abc import Mapping
from itertools import islice
import re
import unicodedata
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup

from arxiv_collector import ID, normalize_id


HTML_IDENTIFIERS = {
    "arxiv-id", "arxiv_id", "arxiv:identifier", "arxiv:paper_id",
    "citation_arxiv_id", "dc.identifier", "dcterms.identifier",
}
OFFICIAL_HOSTS = {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}
IDENTITY_PATH = re.compile(r"/(?:abs|html|pdf)/(.+?)(?:\.pdf)?/?$")
PREFIX = re.compile(r"^(?:arxiv:\s*|oai:arxiv\.org:|10\.48550/arxiv\.)", re.I)
PDF_IDENTITY = re.compile(
    rb"<(?:arxiv:(?:id|identifier)|dc:identifier)(?:\s[^>]{0,200})?>([^<]{1,200})</[^>]{1,100}>"
    rb"|/arxiv[_-]?id\s*\(([^()\r\n]{1,200})\)",
    re.I,
)
PDF_LICENSE = re.compile(rb'<cc:license\b[^>]{0,200}\brdf:resource\s*=\s*["\']([^"\']{1,200})["\']', re.I)
LINK_HEADER = re.compile(r'<([^<>]{1,300})>\s*;\s*rel\s*=\s*["\']?([\w-]+)', re.I)
FORMULAS = (
    "math, [role='math'], .ltx_Math, .ltx_equation, .ltx_equationgroup, img.math, img.ltx_Math,"
    " .math, [data-latex], [data-tex], script[type^='math/tex']"
)
EXCLUDED_TEXT = (
    "nav, header, footer, script, style, template, .ltx_authors, .ltx_dates, .ltx_bibliography, "
    ".ltx_biblist, [role='doc-bibliography'], .ltx_abstract, .abstract, [role='doc-abstract'], "
    ".ltx_title_document, .ltx_title_section, .ltx_title_subsection, figure, figcaption, table"
)
PLACEHOLDER = re.compile(r"^\[?(?:\?{2,}|(?:missing|unconverted)\s+(?:equation|formula|math|image))\]?$", re.I)
TRUNCATION = re.compile(rb"<article\b", re.I)
CLOSING_ARTICLE = re.compile(rb"</article\s*>", re.I)


def document_identity(value: str) -> tuple[str, int | None] | None:
    """Use complete identifiers and recognized document URLs only."""
    if not isinstance(value, str) or len(value) > 300:
        return None
    value = PREFIX.sub("", value.strip())
    if value.startswith(("https://", "http://")):
        try:
            url = urlsplit(value)
        except ValueError:
            return None
        if url.netloc.lower() in OFFICIAL_HOSTS:
            path = IDENTITY_PATH.fullmatch(url.path)
            value = path[1] if path else ""
        elif url.netloc.lower() == "doi.org" and url.path.lower().startswith("/10.48550/arxiv."):
            value = PREFIX.sub("", url.path[1:])
        else:
            return None
    return normalize_id(value) if ID.fullmatch(value) else None


def valid_license(value):
    if not isinstance(value, str) or len(value) > 200:
        return None
    try:
        url = urlsplit(value.strip())
    except ValueError:
        return None
    if url.scheme not in {"https", "http"}:
        return None
    host = url.netloc.lower()
    if host in {"creativecommons.org", "www.creativecommons.org"} and re.fullmatch(
        r"/(?:licenses/[a-z-]+/[0-9.]+|publicdomain/(?:zero|mark)/[0-9.]+)(?:/.*)?", url.path
    ):
        return urlunsplit((url.scheme, host, url.path, "", ""))
    if host in OFFICIAL_HOSTS and url.path.rstrip("/") == "/licenses/nonexclusive-distrib/1.0":
        return "https://arxiv.org/licenses/nonexclusive-distrib/1.0/"
    return None


def header_metadata(headers):
    """Representation diagnostics. A location header can simply echo the request."""
    headers = {key.lower(): value for key, value in (headers or {}).items()}
    claims = []
    licenses = []
    for key in ("x-arxiv-id", "content-location"):
        if key in headers:
            claims.append((f"header:{key}", headers[key], key == "x-arxiv-id"))
    for value, relation in LINK_HEADER.findall(headers.get("link", "")):
        if relation.lower() == "license":
            licenses.append(("header:link[license]", value))
        if relation.lower() == "canonical":
            claims.append(("header:link[canonical]", value, False))
    return claims, licenses


def document_provenance(paper_id, version, claims, licenses):
    evidence = []
    strong = set()
    for source, value, declared in claims:
        identity = document_identity(value)
        if identity is None:
            continue
        observed_id, observed_version = identity
        item = {"source": source, "value": observed_id + (f"v{observed_version}" if observed_version else ""),
                "id": observed_id, "version": observed_version, "declared_identity": declared}
        if item not in evidence:
            evidence.append(item)
        if declared:
            strong.add(identity)
    distinct_versions = {number for _, number in strong if number is not None}
    returned_version = next(iter(distinct_versions)) if len(distinct_versions) == 1 else None
    if any(found_id != paper_id or (number is not None and number != version) for found_id, number in strong):
        status = "mismatch"
    elif (paper_id, version) in strong:
        status = "confirmed"
    else:
        status = "unverified"
    license_info = [(source, url) for source, value in licenses if (url := valid_license(value))]
    license_source, license_url = license_info[0] if len({url for _, url in license_info}) == 1 else (None, None)
    return {"version_status": status, "returned_version": returned_version, "version_evidence": evidence,
            "license": license_url, "license_source": license_source}


def clean_text(value):
    return " ".join(unicodedata.normalize("NFKC", value).split())


def normalized_title(value):
    text = clean_text(value).casefold().rstrip(".")
    return text.replace("’", "'").replace("–", "-").replace("—", "-")


def html_metadata(soup, headers):
    claims, licenses = header_metadata(headers)
    title = None
    for meta in (soup.head or soup).find_all("meta", limit=128):
        key = (meta.get("name") or meta.get("property") or "").lower()
        value = meta.get("content", "")
        if key in HTML_IDENTIFIERS:
            claims.append((f"meta:{key}", value, True))
        elif key in {"citation_pdf_url", "citation_public_url", "citation_fulltext_html_url"}:
            claims.append((f"meta:{key}", value, False))
        elif key in {"dc.rights", "dcterms.license", "citation_license"}:
            licenses.append((f"meta:{key}", value))
        elif key == "citation_title" and value and title is None:
            title = value
    for link in (soup.head or soup).find_all("link", limit=128):
        relations = {name.lower() for name in link.get("rel", [])}
        if "canonical" in relations:
            claims.append(("document_link:canonical", link.get("href", ""), True))
        if "license" in relations:
            licenses.append(("document_link:license", link.get("href", "")))
    return claims, licenses, title


def ignored_ancestor(node, ignored):
    return any(id(parent) in ignored for parent in node.parents)


def formula_counts(document):
    nodes = document.select(FORMULAS)
    # Prefer the MathML element over surrounding equation containers or TeX annotations.
    math_nodes = {id(node) for node in nodes if node.name == "math"}
    leaves = []
    wrappers = set()
    for node in reversed(nodes):
        if id(node) in wrappers or ignored_ancestor(node, math_nodes):
            continue
        leaves.append(node)
        wrappers.update(id(parent) for parent in node.parents)
    mathml = latex = missing = 0
    for node in leaves:
        has_mathml = (
            node.name == "math" and not node.find("merror")
            and any((text := clean_text(token.get_text())) and not PLACEHOLDER.fullmatch(text)
                    for token in node.find_all(("mi", "mn", "mo", "mtext", "ms")))
        )
        alternatives = [node.get(key, "") for key in ("data-latex", "data-tex")]
        if node.name == "math":
            alternatives.append(node.get("alttext", ""))
        if node.name == "script":
            alternatives.append(node.get_text())
        alternatives.extend(annotation.get_text() for annotation in node.find_all("annotation")
                            if annotation.get("encoding", "").lower() in {"application/x-tex", "text/latex", "application/x-latex"})
        has_latex = any((text := clean_text(value)) and not PLACEHOLDER.fullmatch(text) for value in alternatives)
        mathml += bool(has_mathml)
        latex += has_latex
        missing += not (has_mathml or has_latex)
    return {"formula_nodes": len(leaves), "mathml_nodes": mathml, "latex_formula_nodes": latex,
            "formula_nodes_without_mathml_or_latex": missing}


def image_references(document):
    return [image for image in document.select(
        "img, picture source, svg image, object[data]"
    ) if any(image.get(attr, "").strip() for attr in ("src", "srcset", "href", "xlink:href", "data"))]


def html_structure(document):
    abstract = document.select_one(".ltx_abstract, .abstract, [role='doc-abstract'], #abstract")
    ignored = {id(node) for node in document.select(EXCLUDED_TEXT)}
    if abstract:
        ignored.add(id(abstract))
    paragraphs = [node for node in document.select("p, .ltx_para, .ltx_p")
                  if not node.select_one("p, .ltx_para, .ltx_p") and not ignored_ancestor(node, ignored)]
    body_characters = sum(len(clean_text(node.get_text(" ", strip=True))) for node in paragraphs)
    sections = document.select("section, .ltx_section, .ltx_subsection, .ltx_subsubsection")
    subsection_classes = {"ltx_subsection", "ltx_subsubsection"}
    subsection_count = sum(bool(subsection_classes.intersection(node.get("class", []))
                               or node.find_parent("section")) for node in sections)
    headings = [node.get_text(" ", strip=True) for node in document.find_all(("h2", "h3", "h4", "h5"))]
    appendix = bool(document.select_one(".ltx_appendix, [role='doc-appendix']")
                    or any(re.match(r"appendix\b", title, re.I) for title in headings))
    bibliography = bool(document.select_one(".ltx_bibliography, .ltx_biblist, [role='doc-bibliography']")
                        or any(re.fullmatch(r"references|bibliography", title, re.I) for title in headings))
    equations = {id(node) for node in document.select(".ltx_equation, .ltx_equationgroup")}
    tables = [table for table in document.find_all("table")
              if id(table) not in equations and not ignored_ancestor(table, equations)]
    cells_by_table = Counter(id(cell.find_parent("table")) for cell in document.find_all(("td", "th")))
    figures = document.select("figure, .ltx_figure")
    captions = document.select("figcaption, .ltx_caption")
    figure_errors = sum(not (image_references(figure) or figure.select_one("svg, canvas, table"))
                        for figure in figures
                        if "ltx_figure" in figure.get("class", []) or (
                            (caption := figure.select_one("figcaption, .ltx_caption"))
                            and re.match(r"fig(?:ure)?\.?\s", caption.get_text(" ", strip=True), re.I)))
    conversion = document.select(".ltx_ERROR, .ltx_error, [data-conversion-error='true'], merror")
    placeholders = sum(bool(PLACEHOLDER.fullmatch(clean_text(node.get_text(" ", strip=True))))
                       for node in paragraphs)
    abstract_labels = {id(node) for node in abstract.select("h1, h2, h3, h4, h5, h6, .ltx_title")} if abstract else set()
    abstract_text = clean_text(" ".join(value for value in abstract.strings
                                       if not ignored_ancestor(value, abstract_labels))) if abstract else ""
    return {
        "has_abstract": bool(abstract_text and abstract_text.casefold().rstrip(":") != "abstract"),
        "body_characters": body_characters, "section_nodes": len(sections) - subsection_count,
        "subsection_nodes": subsection_count, "heading_nodes": len(headings),
        "table_nodes": len(tables), "table_cells": sum(cells_by_table[id(table)] for table in tables),
        "tables_without_cells": sum(not cells_by_table[id(table)] for table in tables),
        "figure_nodes": len(figures), "image_references": len(image_references(document)),
        "caption_nodes": len(captions), "has_appendix": appendix, "has_references": bibliography,
        "figures_without_visual_markup": figure_errors, "conversion_error_nodes": len(conversion),
        "placeholder_nodes": placeholders,
        **formula_counts(document),
    }


def inspect_html(body: bytes, paper_id: str, version: int, title: str,
                 *, headers: Mapping[str, str] | None = None) -> dict:
    soup = BeautifulSoup(body, "html.parser")
    claims, licenses, citation_title = html_metadata(soup, headers)
    provenance = document_provenance(paper_id, version, claims, licenses)
    document = soup.select_one(".ltx_document, article, #paper, #article, [role='doc-article']")
    structure = html_structure(document or soup)
    heading = document.select_one(".ltx_title_document, h1") if document else None
    document_title = heading.get_text(" ", strip=True) if heading else citation_title
    title_matches = normalized_title(document_title) == normalized_title(title) if document_title and title else None
    has_body = bool(document and structure["body_characters"] and (
        "ltx_document" in document.get("class", []) or structure["has_abstract"] or title_matches is True))
    truncated = bool(soup.select_one("[data-truncated='true'], meta[name='arxiv-truncated'][content='true']")
                     or (document and document.name == "article" and TRUNCATION.search(body)
                         and not CLOSING_ARTICLE.search(body)))
    checks = (
        ("no_paper_container", not document), ("no_body_text", not structure["body_characters"]),
        ("unrecognized_paper_body", document and not has_body), ("missing_abstract", not structure["has_abstract"]),
        ("title_unavailable", title_matches is None), ("title_mismatch", title_matches is False),
        ("conversion_error", structure["conversion_error_nodes"]), ("placeholder", structure["placeholder_nodes"]),
        ("formula_representation_missing", structure["formula_nodes_without_mathml_or_latex"]),
        ("figure_visual_markup_missing", structure["figures_without_visual_markup"]),
        ("table_cell_markup_missing", structure["tables_without_cells"]),
        ("possible_truncated_document", truncated),
    )
    diagnostics = [diagnostic for diagnostic, condition in checks if condition]
    if not has_body:
        status = "invalid_content"
    elif provenance["version_status"] != "confirmed":
        status = "version_" + provenance["version_status"]
    else:
        status = "partial" if diagnostics else "available"
    return {"status": status, **provenance, "has_paper_body": has_body,
            "structure_status": "structural_warning" if diagnostics else "structural_pass",
            "structure": {**structure, "title_matches_archive": title_matches, "possibly_truncated": truncated},
            "diagnostics": diagnostics, "needs_pdf": status != "available"}


def inspect_pdf(body: bytes, paper_id: str, version: int, *, headers: Mapping[str, str] | None = None) -> dict:
    claims, licenses = header_metadata(headers)
    # Basic format checks and explicitly named, readable metadata only. Compressed metadata is not decoded.
    header_ok = bool(re.match(rb"%PDF-(?:1\.[0-7]|2\.0)(?:\r|\n|[ \t])", body))
    eof_ok = body.rstrip().endswith(b"%%EOF")
    if header_ok and eof_ok:
        for match in islice(PDF_IDENTITY.finditer(body), 64):
            claims.append(("pdf:declared_identifier", (match[1] or match[2]).decode("ascii", errors="replace"), True))
        for match in islice(PDF_LICENSE.finditer(body), 64):
            licenses.append(("pdf:xmp_cc_license", match[1].decode("ascii", errors="replace")))
    provenance = document_provenance(paper_id, version, claims, licenses)
    status = "invalid_content" if not (header_ok and eof_ok) else (
        "available" if provenance["version_status"] == "confirmed" else "version_" + provenance["version_status"]
    )
    return {"status": status, **provenance, "has_pdf_signature": header_ok, "has_pdf_eof": eof_ok,
            "diagnostics": [name for name, valid in (("invalid_pdf_header", header_ok), ("missing_pdf_eof", eof_ok))
                            if not valid]}
