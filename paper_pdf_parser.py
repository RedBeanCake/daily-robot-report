"""Local, text-only fallback for versioned arXiv PDFs. No OCR or image interpretation."""
from hashlib import sha256
import re
import subprocess
from tempfile import TemporaryFile

from paper_document import BACK_HEADING, PDF_PARSER_VERSION, SCHEMA_VERSION, validate_document

# Require the arXiv stamp format, not an incidental citation on the first page.
STAMP = re.compile(r"(?im)^\s*arxiv:\s*(\d{4}\.\d{4,5}v\d+)\s*\[[a-z.\-]+\]")
END = re.compile(r"^(?:(?:\d+|[IVX]+|[A-Z])[.:]?\s+)?(?:references|bibliography|"
                 r"literature cited|works cited|参考文献)\s*[:.]?$", re.I)


class PDFError(ValueError):
    pass


def extract(raw, *, first_page=False):
    # Keep untrusted PDF processing out of the Python process. Bound CPU, address
    # space, wall time and text output. Never feed a truncated extraction to L2.
    limit = 16 * 1024**2
    cmd = ["prlimit", "--as=1073741824", "--cpu=25", f"--fsize={limit}", "--",
           "pdftotext", "-enc", "UTF-8"]
    if first_page:
        cmd.extend(["-l", "1"])
    with TemporaryFile() as output:
        try:
            subprocess.run([*cmd, "-", "-"], input=raw, stdout=output, stderr=subprocess.DEVNULL,
                           timeout=30, check=True, env={"PATH": "/usr/bin:/bin"})
        except FileNotFoundError as exc:
            raise PDFError("pdf_tool_unavailable") from exc
        except (subprocess.SubprocessError, OSError) as exc:
            raise PDFError("pdf_extraction_failed") from exc
        if output.tell() >= limit:
            raise PDFError("pdf_text_limit")
        output.seek(0)
        return output.read().decode("utf-8", errors="replace")


def parse_pdf(raw, target, document):
    text = extract(raw)
    blocks = []
    # Keep Poppler's reading order and paragraph boundaries. Stop at the first
    # back-matter heading, even if the appendix precedes the bibliography.
    lines = []
    for line in text.replace("\f", "\n\n").splitlines():
        clean = " ".join(line.split())
        if END.fullmatch(clean) or (BACK_HEADING.match(clean) and not re.search(
                r"\b(references|bibliography)\b", clean, re.I)):
            break
        lines.append(clean)
    body = "\n".join(lines).strip()
    if (len(re.findall(r"[a-zA-Z]{3,}", body)) < 150 or "\x00" in body
            or body.count("\ufffd") > len(body) * 0.01):
        raise PDFError("pdf_insufficient_text")
    for paragraph in re.split(r"\n{2,}", body):
        if paragraph.strip():
            blocks.append(dict(block_id=f"b{len(blocks)+1:06d}", type="paragraph",
                               section_path=[], content=" ".join(paragraph.split())))
    return validate_document(dict(
        schema_version=SCHEMA_VERSION, parser_version=PDF_PARSER_VERSION, arxiv_id=target["id"],
        arxiv_version=target["version"], title=target["title"], source_url=document["final_url"],
        source_sha256=sha256(raw).hexdigest(), verification_basis=document["verification_basis"],
        warnings=["PDF text extraction only. Column order, formulas and table alignment may be unreliable. "
                  "No images inspected. Do not infer ambiguous experimental comparisons."], blocks=blocks))
