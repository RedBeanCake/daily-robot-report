"""Offline HTML priority, Poppler extraction and V6.1 handoff."""
import json
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from paper_fulltext_fetch import FetchConfig, acquire, cache_paths, read_local_body
from paper_pdf_parser import PDFError, parse_pdf
from paper_l2_analysis import prepare_l2
from paper_library import hashes
from test_paper_fulltext_fetch import Clock, Response, Session, POLICY, PAPER, html
import test_paper_library as library
import test_single_v61 as v61

PDF = b"%PDF-1.4\n%%EOF"
TEXT = "PrivateMarker. The robot updates a model using images and actions. " * 30
STAMP = "arXiv:2612.10001v2 [cs.RO] 23 Dec 2026"


def sample_pdf():
    # Actual single-page PDF without external dependencies or embedded metadata.
    lines = [STAMP] + ["The robot updates its model using new images and actions."] * 25
    lines += ["References", "DoNotSend"]
    stream = "BT /F1 10 Tf 50 750 Td 16 TL " + " ".join(f"({s}) Tj T*" for s in lines) + " ET"
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
               "/Resources << /Font << /F1 5 0 R >> >> >>",
               f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    data = "%PDF-1.4\n"
    offsets = ["0000000000 65535 f "]
    for i, obj in enumerate(objects, 1):
        offsets.append(f"{len(data):010d} 00000 n ")
        data += f"{i} 0 obj\n{obj}\nendobj\n"
    offset = len(data)
    data += "xref\n0 6\n" + "\n".join(offsets)
    return (data + f"\ntrailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{offset}\n%%EOF").encode()


class FallbackTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.target = dict(PAPER, expected_abstract="Pinned summary")

    def run_fetch(self, *responses, **limits):
        clock = Clock()
        session = Session(clock, [Response(POLICY, mime="text/plain"), *responses])
        result = acquire([self.target], mode="l2-fallback", cache_dir=self.root, config=FetchConfig(**limits),
                         session_factory=lambda: session, clock=clock, sleep=clock.sleep,
                         gate_path=self.root / "gate")
        self.calls = session.calls
        return result["results"][0]

    def test_html_first_and_no_bypass(self):
        for response in [Response(code=429), Response(code=403), Response(code=503),
                         Response(html(3)), Response(html())]:
            result = self.run_fetch(response, max_retries=0)
            self.assertIsNone(result["pdf"])
            self.assertEqual(len(self.calls), 2)

    def test_shared_budget(self):
        result = self.run_fetch(Response(code=404), max_requests=2)
        self.assertEqual(result["pdf"]["status"], "budget_skipped")
        self.assertEqual(len(self.calls), 2)

    @skipUnless(which("pdftotext") and which("prlimit"), "requires Poppler and util-linux")
    def test_real_poppler_private_cache_hash_and_stamp(self):
        result = self.run_fetch(Response(code=410), Response(sample_pdf(), mime="application/pdf"))
        pdf = result["pdf"]
        self.assertEqual(pdf["version_status"], "confirmed")
        self.assertTrue(self.calls[-1][0].endswith("/pdf/2612.10001v2"))
        self.assertGreaterEqual(self.calls[-1][1] - self.calls[-2][1], 15)
        raw = read_local_body(self.root, self.target, pdf, "pdf")
        doc = parse_pdf(raw, self.target, pdf)
        self.assertIn("robot", str(doc["blocks"]))
        self.assertNotIn("DoNotSend", str(doc))
        self.assertEqual(self.run_fetch(Response(code=404))["pdf"]["reused"], "cache")
        self.assertEqual(len(self.calls), 2)
        cache_paths(self.root, "2612.10001v2", "pdf")[0].write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            read_local_body(self.root, self.target, pdf, "pdf")

    def test_reject_conflict_unverified_and_unreadable(self):
        for page, status in [(STAMP.replace("v2", "v1"), "version_mismatch"),
                             (STAMP.replace("10001", "10009"), "version_mismatch"),
                             ("A citation arXiv:2612.10001v2", "version_unverified")]:
            with patch("paper_pdf_parser.extract", return_value=page):
                r = self.run_fetch(Response(code=404), Response(PDF, mime="application/pdf"))
                self.assertEqual(r["status"], status)
                self.assertFalse(r["pdf"]["accepted_for_analysis"])
        with patch("paper_pdf_parser.extract", side_effect=PDFError("pdf_extraction_failed")):
            r = self.run_fetch(Response(code=404), Response(PDF, mime="application/pdf"))
            self.assertEqual(r["pdf"]["reason"], "pdf_extraction_failed")
        with patch("paper_pdf_parser.extract", return_value="image only"):
            with self.assertRaises(PDFError):
                parse_pdf(PDF, self.target, {})

    def test_analysis_rejects_wrong_pdf_version_or_unverified_source(self):
        target = dict(self.target, content_hashes=hashes(dict(PAPER, abstract="Pinned summary")))
        with patch("paper_pdf_parser.extract", return_value=TEXT):
            doc = parse_pdf(PDF, target, {"final_url": "https://arxiv.org/pdf/2612.10001v2",
                                          "verification_basis": "explicit_version_declaration"})
        for change in ({"source_url": "https://arxiv.org/pdf/2612.10001v3"},
                       {"source_url": "https://arxiv.org/html/2612.10001v2"},
                       {"verification_basis": "insufficient_identity_evidence"}):
            with self.assertRaises(ValueError):
                prepare_l2(dict(doc, **change), target)

    def test_failed_pdf_keeps_queue_without_spending_or_blocking_next_paper(self):
        case = library.LibraryTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.populate(2)
        case.lib.single = True
        model = v61.Protocol61Tests()
        model.setUp()
        case.client.callback = lambda **kw: library.stream(json.dumps(model.data))
        ordered = case.lib.select(2)
        second = library.key(ordered[1])
        case.execute(responses=[Response(code=404), Response(b"bad", mime="application/pdf"),
                                Response(library.BODY, headers={"Link": f"<{library.BASE}/abs/{second}>; rel=canonical"})])
        self.assertEqual(case.lib.run["pending"], 1)
        self.assertEqual(case.lib.run["readable"], 1)
        self.assertEqual(ordered[0]["status"], "fetch_pending")
        self.assertEqual(len(case.client.requests), 1)

    def test_extraction_failure_is_local_and_discards_partial_output(self):
        with patch("paper_pdf_parser.subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(PDFError, "pdf_tool_unavailable"):
                parse_pdf(PDF, self.target, {})
        for heading in ["References", "VI. REFERENCES", "Appendix A", "Supplementary Material"]:
            with self.subTest(heading=heading), patch("paper_pdf_parser.extract",
                    return_value=TEXT + "\n" + heading + "\nPrivateEnd"):
                doc = parse_pdf(PDF, self.target, {"final_url": "https://arxiv.org/pdf/2612.10001v2",
                                                  "verification_basis": "explicit_version_declaration"})
                self.assertNotIn("PrivateEnd", str(doc["blocks"]))

    def test_v61_mock_handoff_privacy_and_reuse(self):
        case = library.LibraryTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.populate()
        case.lib.single = True
        model = v61.Protocol61Tests()
        model.setUp()
        case.client.callback = lambda **kw: library.stream(json.dumps(model.data))
        paragraphs = "\n\n".join([TEXT] * 15)
        with patch("paper_pdf_parser.extract", side_effect=[
                STAMP.replace("v2", "v1"), paragraphs + "\nAppendix A\nHidden\nReferences\nSecret"]):
            case.execute(responses=[Response(code=404), Response(PDF, mime="application/pdf")])
        self.assertEqual(len(case.client.requests), 1)
        message = case.client.requests[0]["messages"][1]["content"]
        self.assertIn("PrivateMarker", message)
        self.assertNotIn("Hidden", message)
        self.assertNotIn("Secret", message)
        row = next(iter(case.lib.rows.values()))
        self.assertTrue(row["report"])
        self.assertEqual(row["parser_version"], "pdf-text-v1")
        for path in case.root.rglob("*.json"):
            self.assertNotIn("PrivateMarker", path.read_text())
        case.lib = library.Library(case.root, library.DAY)
        case.lib.single = True
        self.assertFalse(case.execute())
        self.assertEqual(len(case.client.requests), 1)
