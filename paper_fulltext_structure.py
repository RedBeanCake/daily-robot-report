"""Check downloaded arXiv documents without interpreting or retaining their prose."""

from collections import Counter
from collections.abc import Mapping
from hashlib import sha256
from itertools import islice
import json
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
ACCEPTED_VERSIONS = frozenset({"confirmed", "trusted_versioned_endpoint"})
DIAGNOSTICS_VERSION = 2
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
    ".ltx_title_document, .ltx_title_section, .ltx_title_subsection, figure, figcaption, .ltx_figure, table"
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
            claims.append((f"header:{key}", headers[key], False))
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
                "id": observed_id, "version": observed_version, "declared_identity": declared,
                "agreement": ("other_id" if observed_id != paper_id else "version_unspecified" if observed_version is None
                              else "matches_version" if observed_version == version else "other_version")}
        if item not in evidence:
            evidence.append(item)
        if declared:
            strong.add(identity)
    distinct_versions = {number for found_id, number in strong if found_id == paper_id and number is not None}
    returned_version = next(iter(distinct_versions)) if len(distinct_versions) == 1 else None
    # A canonical relationship or response location can disprove identity without
    # being sufficient to establish an internal document version.
    reliable = [item for item in evidence if item["declared_identity"] or item["source"] in {
        "header:link[canonical]", "header:content-location", "header:x-arxiv-id", "response:final_url",
        "meta:citation_pdf_url", "meta:citation_public_url", "meta:citation_fulltext_html_url",
    }]
    if any(item["id"] != paper_id or item["version"] not in {None, version} for item in reliable):
        status = "mismatch"
    elif (paper_id, version) in strong:
        status = "confirmed"
    else:
        status = "unverified"
    license_info = [(source, url) for source, value in licenses if (url := valid_license(value))]
    license_source, license_url = license_info[0] if len({url for _, url in license_info}) == 1 else (None, None)
    return {"version_status": status, "returned_version": returned_version, "version_evidence": evidence,
            "verification_basis": {
                "confirmed": "explicit_version_declaration", "mismatch": "conflicting_identity_evidence",
                "unverified": "insufficient_identity_evidence",
            }[status],
            "license": license_url, "license_source": license_source}


def clean_text(value):
    return " ".join(unicodedata.normalize("NFKC", value).split())


def normalized_title(value):
    text = unicodedata.normalize("NFKC", value).casefold().rstrip(".")
    text = text.translate(str.maketrans({"’": "'", "‘": "'", "–": "-", "—": "-", "−": "-", "\u00ad": None}))
    text = re.sub(r"(?<!\\)\$([\^_]\{[\w.+-]+\}|[\^_]\d+)\$", r"\1", text)
    text = re.sub(r"\\([&%#_$])", r"\1", text)
    text = re.sub(r"\\\(|\\\)|\\\[|\\\]", "", text)
    text = re.sub(r"[\^_]\{([\w.+-]+)\}|[\^_](\d+)", lambda m: m[1] or m[2], text)
    text = re.sub(r"\s*([-:/])\s*", r"\1", text)
    return " ".join(text.split()).rstrip(".")


def visible_text(node, *, exclude_headings=False):
    parts = []
    for leaf in node.strings:
        if any(parent.name in {"annotation", "annotation-xml", "script", "style"}
               or (exclude_headings and parent.name in {"h1", "h2", "h3", "h4", "h5", "h6"})
               for parent in leaf.parents if parent is not node):
            continue
        parts.append(str(leaf))
    return " ".join("".join(parts).split())


TITLE_SELECTOR = ".ltx_title_document, .arxiv-title, #paper-title, [role='doc-title'], h1.ltx_title, h1"
ABSTRACT_SELECTOR = (".ltx_abstract, .abstract, [role='doc-abstract'], #abstract, "
                     "[id$='.abstract'], section[aria-label='Abstract'], .abstract-content")
PAPER_SELECTOR = ".ltx_document, article, #paper, #article, [role='doc-article'], #ltx_document"


def paper_container(soup):
    return soup.select_one(".ltx_document") or soup.select_one(PAPER_SELECTOR)


def abstract_identity(document, expected):
    node = document.select_one(ABSTRACT_SELECTOR)
    content = visible_text(node, exclude_headings=True) if node else ""
    content = re.sub(r"^abstract\s*[:.]\s*", "", content, flags=re.I)
    if not content or content.casefold() == "abstract":
        status = "missing" if node else "not_recognized"
        return status, "pinned_archive" if expected else None, False
    if not expected:
        return "recognized", "document", False
    same = normalized_title(content) == normalized_title(expected)
    return ("normalized_match" if same else "mismatch"), "document", same


def title_identity(document, citation_title, title):
    heading = document.select_one(TITLE_SELECTOR)
    claims = [("document_heading", visible_text(heading) if heading else ""), ("citation_title", citation_title)]
    basis = []
    for source, observed in claims:
        if observed and title:
            status = ("exact_match" if observed == title else
                      "normalized_match" if normalized_title(observed) == normalized_title(title) else "mismatch")
            basis.append({"source": source, "status": status})
    states = {item["status"] for item in basis}
    status = next((value for value in ("mismatch", "exact_match", "normalized_match") if value in states), "unavailable")
    return status, basis


def official_html_identity(url):
    if not isinstance(url, str):
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if (parsed.scheme == "https" and parsed.netloc == "arxiv.org" and parsed.path.startswith("/html/")
            and not parsed.query and not parsed.fragment and ID.fullmatch(parsed.path.removeprefix("/html/"))):
        return normalize_id(parsed.path.removeprefix("/html/"))
    return None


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


def category_for(node):
    body = False
    for element in (node, *node.parents):
        classes = set(element.get("class", ()))
        if element.name in {"math", "merror"} or classes & {"ltx_Math", "ltx_equation", "ltx_equationgroup"}:
            return "formula"
        if element.name in {"table", "tr", "td", "th"} or classes & {"ltx_table"}:
            return "table"
        if element.name in {"figure", "figcaption", "img", "svg"} or classes & {"ltx_figure", "ltx_caption"}:
            return "figure"
        if classes & {"ltx_bibliography", "ltx_biblist", "ltx_bibitem"}:
            return "references"
        if classes & {"ltx_appendix"}:
            return "appendix"
        if classes & {"ltx_abstract", "abstract", "abstract-content"} or element.get("role") == "doc-abstract":
            return "abstract"
        if element.name == "p" or classes & {"ltx_para", "ltx_p"}:
            body = True
        if classes & {"ltx_section", "ltx_subsection"} or element.name == "section":
            body = True
    return "body" if body else "unknown"


def error_diagnostics(nodes):
    for node in nodes:
        category = category_for(node)
        severity = ("critical" if category in {"body", "formula", "table", "appendix"} else
                    "local" if category in {"abstract", "figure", "references"} else "severity_unknown")
        section = node.find_parent("section") or node.find_parent(class_="ltx_section")
        section_id = section.get("id") if section else None
        yield {"type": "merror" if node.name == "merror" else "conversion_error", "tag": node.name,
               "category": category, "section_id": section_id if re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", section_id or "") else None,
               "location": "section" if section else "document", "severity": severity,
               "may_impair_understanding": True if severity == "critical" else None if severity == "severity_unknown" else False,
               "basis": "structural_ancestor" if category != "unknown" else "no_recognized_structural_ancestor"}


def body_paragraphs(document):
    abstract = document.select_one(ABSTRACT_SELECTOR)
    ignored = {id(node) for node in document.select(EXCLUDED_TEXT)}
    if abstract:
        ignored.add(id(abstract))
    return [node for node in document.select("p, .ltx_para, .ltx_p")
            if not node.select_one("p, .ltx_para, .ltx_p") and not ignored_ancestor(node, ignored)]


def html_structure(document):
    paragraphs = body_paragraphs(document)
    normalized_body = [clean_text(visible_text(node)) for node in paragraphs]
    body_text_hash = sha256(json.dumps(normalized_body, ensure_ascii=False).encode()).hexdigest() if any(normalized_body) else None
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
    figures = document.select("figure, .ltx_figure, .ltx_subfigure, .subfigure")
    captions = document.select("figcaption, .ltx_caption")
    figure_errors = important_missing = 0
    for figure in figures:
        if image_references(figure) or figure.select_one("svg, canvas, table"):
            continue
        caption = figure.select_one(":scope > figcaption, :scope > .ltx_caption")
        caption_text = visible_text(caption) if caption else ""
        # Nested visual containers must be checked independently, without inheriting their caption.
        if "ltx_figure" in figure.get("class", []) or caption_text:
            figure_errors += 1
            important_missing += bool(re.search(r"\b(?:architecture|pipeline|ablation|benchmark|experimental results?)\b",
                                                caption_text, re.I))
    conversion = document.select(".ltx_ERROR, .ltx_error, [data-conversion-error='true'], merror")
    table_ids = {id(table) for table in tables}
    placeholders = sum(bool(PLACEHOLDER.fullmatch(clean_text(node.get_text(" ", strip=True))))
                       for node in paragraphs)
    abstract_status, _, _ = abstract_identity(document, None)
    return {
        "has_abstract": abstract_status == "recognized",
        "body_characters": body_characters, "body_text_sha256": body_text_hash,
        "section_nodes": len(sections) - subsection_count,
        "subsection_nodes": subsection_count, "heading_nodes": len(headings),
        "table_nodes": len(tables), "table_cells": sum(cells_by_table[id(table)] for table in tables),
        "tables_without_cells": sum(not cells_by_table[id(table)] for table in tables),
        "table_conversion_error_nodes": sum(id(node) in table_ids or ignored_ancestor(node, table_ids) for node in conversion),
        "figure_nodes": len(figures), "image_references": len(image_references(document)),
        "caption_nodes": len(captions), "has_appendix": appendix, "has_references": bibliography,
        "figures_without_visual_markup": figure_errors, "conversion_error_nodes": len(conversion),
        "important_figures_without_visual_markup": important_missing,
        "subfigure_nodes": len(document.select(".ltx_subfigure, .subfigure")),
        "image_accessibility": "not_checked",
        "placeholder_nodes": placeholders,
        "conversion_error_locations": list(islice(error_diagnostics(conversion), 80)),
        **formula_counts(document),
    }


def fallback(scope, reasons, *, l2=False, l3=False):
    return {"fallback_scope": scope, "fallback_reasons": reasons,
            "needs_pdf_l2": l2, "needs_pdf_l3": l3, "needs_pdf": l2 or l3}


def html_fallback(grade, version_status, diagnostics, structure):
    if grade == "Q0" or version_status == "mismatch":
        return fallback("full_document", ["version_mismatch"] if version_status == "mismatch" else ["no_usable_body"],
                        l2=True, l3=True)
    if version_status not in ACCEPTED_VERSIONS or {"title_mismatch", "abstract_mismatch", "severity_unknown"}.intersection(diagnostics):
        return fallback("review_required", [
            name for name in ("version_unverified", "title_mismatch", "abstract_mismatch", "severity_unknown")
            if name == "version_" + version_status or name in diagnostics
        ])
    if grade == "Q1":
        return fallback("targeted", diagnostics, l2=True, l3=True)
    if structure["important_figures_without_visual_markup"]:
        return fallback("targeted", ["important_figure_markup_missing"], l3=True)
    return fallback("none", [])


def inspect_html(body: bytes, paper_id: str, version: int, title: str,
                 *, headers: Mapping[str, str] | None = None, response=None, expected_abstract=None) -> dict:
    soup = BeautifulSoup(body, "html.parser")
    claims, licenses, citation_title = html_metadata(soup, headers)
    response = response or {}
    if identity := official_html_identity(response.get("final_url")):
        pid, number = identity
        claims.append(("response:final_url", pid + (f"v{number}" if number else ""), False))
    provenance = document_provenance(paper_id, version, claims, licenses)
    document = paper_container(soup)
    structure = html_structure(document or soup)
    title_status, title_basis = title_identity(document or soup, citation_title, title)
    abstract_status, abstract_source, abstract_matches = abstract_identity(document or soup, expected_abstract)
    title_matches = title_status in {"exact_match", "normalized_match"}
    has_body = bool(document and structure["body_characters"] and (
        "ltx_document" in document.get("class", []) or structure["has_abstract"] or title_matches))
    auxiliary_conflict = title_status == "mismatch" or abstract_status == "mismatch"
    if (provenance["version_status"] == "unverified"
            and official_html_identity(response.get("requested_url")) == official_html_identity(response.get("final_url"))
            == (paper_id, version) and response.get("redirects_verified") is True
            and response.get("http_status") == 200 and response.get("content_type") in {"text/html", "application/xhtml+xml"}
            and has_body and not auxiliary_conflict and (title_matches or abstract_matches)
            and any(item["id"] == paper_id and item["source"] != "response:final_url"
                    and (item["source"] in {"header:link[canonical]", "header:x-arxiv-id"} or item["declared_identity"])
                    for item in provenance["version_evidence"])):
        provenance.update(version_status="trusted_versioned_endpoint",
                          verification_basis="official_versioned_url_matching_identity_and_auxiliary_evidence")
    truncated = bool(soup.select_one("[data-truncated='true'], meta[name='arxiv-truncated'][content='true']")
                     or (document and document.name == "article" and TRUNCATION.search(body)
                         and not CLOSING_ARTICLE.search(body)))
    checks = (
        ("no_paper_container", not document), ("no_body_text", not structure["body_characters"]),
        ("unrecognized_paper_body", document and not has_body), ("missing_abstract", not structure["has_abstract"]),
        ("title_unavailable", title_status == "unavailable"), ("title_mismatch", title_status == "mismatch"),
        ("title_normalized_match", title_status == "normalized_match"), ("abstract_mismatch", abstract_status == "mismatch"),
        ("conversion_error", structure["conversion_error_nodes"]), ("placeholder", structure["placeholder_nodes"]),
        ("formula_representation_missing", structure["formula_nodes_without_mathml_or_latex"]),
        ("figure_visual_markup_missing", structure["figures_without_visual_markup"]),
        ("table_cell_markup_missing", structure["tables_without_cells"]),
        ("possible_truncated_document", truncated),
    )
    diagnostics = [diagnostic for diagnostic, condition in checks if condition]
    severities = {item["severity"] for item in structure["conversion_error_locations"]}
    if "severity_unknown" in severities or structure["conversion_error_nodes"] > len(structure["conversion_error_locations"]):
        diagnostics.append("severity_unknown")
    critical = {"placeholder", "formula_representation_missing", "table_cell_markup_missing", "possible_truncated_document"}
    grade = ("Q0" if not has_body else "Q1" if critical.intersection(diagnostics)
             or severities.intersection({"critical", "severity_unknown"}) else "Q2" if diagnostics else "Q3")
    repair = html_fallback(grade, provenance["version_status"], diagnostics, structure)
    accepted = has_body and provenance["version_status"] in ACCEPTED_VERSIONS and not auxiliary_conflict
    if provenance["version_status"] == "mismatch":
        status = "version_mismatch"
    elif not has_body:
        status = "invalid_content"
    elif provenance["version_status"] not in ACCEPTED_VERSIONS:
        status = "version_" + provenance["version_status"]
    else:
        status = "partial" if diagnostics else "available"
    return {"status": status, **provenance, **repair, "has_paper_body": has_body,
            "diagnostics_version": DIAGNOSTICS_VERSION, "quality_grade": grade, "accepted_for_analysis": accepted,
            "usable_for_l2": accepted and not repair["needs_pdf_l2"] and repair["fallback_scope"] != "review_required",
            "usable_for_l3": accepted and not repair["needs_pdf_l3"] and repair["fallback_scope"] != "review_required",
            "structure_status": "structural_warning" if diagnostics else "structural_pass",
            "structure": {**structure, "title_matches_archive": None if title_status == "unavailable" else title_matches,
                          "possibly_truncated": truncated},
            "title_match_status": title_status, "title_match_basis": title_basis,
            "abstract_status": abstract_status, "abstract_source": abstract_source,
            "diagnostics": diagnostics}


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
    return {"status": status, **provenance, "diagnostics_version": DIAGNOSTICS_VERSION,
            "accepted_for_analysis": status == "available", "has_pdf_signature": header_ok, "has_pdf_eof": eof_ok,
            "diagnostics": [name for name, valid in (("invalid_pdf_header", header_ok), ("missing_pdf_eof", eof_ok))
                            if not valid]}
