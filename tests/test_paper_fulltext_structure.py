from unittest import TestCase

from paper_fulltext_structure import inspect_html, inspect_pdf


PID = "2612.11000"
TITLE = "State-Conditioned Robot Learning"
HTML_META = f'<meta name="citation_arxiv_id" content="{PID}v2">'.encode()
PDF_HEADER = b"%PDF-1.7\n"
PDF_FOOTER = b"startxref\n45\n%%EOF\n"
URL = f"https://arxiv.org/html/{PID}v2"
CANONICAL = {"Link": f'<https://arxiv.org/html/{PID}>; rel="canonical"'}
RESPONSE = {"http_status": 200, "content_type": "text/html", "requested_url": URL, "final_url": URL,
            "redirects_verified": True}


def html(body, *, meta=HTML_META, abstract=b'<div class="ltx_abstract"><p>A brief summary.</p></div>',
         title=TITLE):
    return b"".join((
        b"<!doctype html><html><head>", meta, b"</head><body><article class='ltx_document'>",
        b'<h1 class="ltx_title_document">', title.encode(), b"</h1>", abstract,
        body, b"</article></body></html>",
    ))


class FulltextHTMLStructureTests(TestCase):
    def test_paper_without_figures_tables_or_appendix_can_pass(self):
        body = html(b"<section><h2>Analysis</h2><p>Paper body.</p></section>")
        result = inspect_html(body, PID, 2, TITLE)
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["structure_status"], "structural_pass")
        self.assertEqual((result["version_status"], result["quality_grade"]), ("confirmed", "Q3"))
        self.assertEqual(result["structure"]["body_characters"], len("Paper body."))
        self.assertEqual(result["structure"]["table_nodes"], 0)
        self.assertEqual(result["structure"]["figure_nodes"], 0)
        self.assertFalse(result["structure"]["has_appendix"])
        self.assertFalse(result["needs_pdf"])

    def test_sections_math_tables_figures_and_bibliography_use_dom(self):
        document = html(b"""<section><h2>Method</h2><p>Paper body.</p>
          <section class="ltx_subsection"><h3>Physics</h3><p>Nested body.</p>
            <table class="ltx_equation"><tr><td>
              <span class="ltx_Math"><math alttext="x">
                <semantics><mi>x</mi><annotation encoding="application/x-tex">x</annotation></semantics>
              </math></span>
            </td></tr></table>
            <span class="math" data-latex="y">y</span>
          </section>
          <table><tr><th>A</th><td>B</td></tr></table>
          <figure class="ltx_figure"><img src="https://outside.example/example" alt="Image">
            <figcaption>Figure 1. Robot</figcaption></figure>
        </section>
        <section class="ltx_appendix"><h2>Additional results</h2><p>Appendix prose.</p></section>
        <section class="ltx_bibliography"><h2>Bibliography</h2><p>Ignored bibliography text.</p></section>""")
        result = inspect_html(document, PID, 2, TITLE)
        counts = result["structure"]
        self.assertEqual(result["status"], "available")
        self.assertEqual((counts["section_nodes"], counts["subsection_nodes"]), (3, 1))
        self.assertEqual((counts["formula_nodes"], counts["mathml_nodes"], counts["latex_formula_nodes"]), (2, 1, 2))
        self.assertEqual((counts["table_nodes"], counts["table_cells"]), (1, 2))
        self.assertEqual((counts["figure_nodes"], counts["image_references"], counts["caption_nodes"]), (1, 1, 1))
        self.assertTrue(counts["has_appendix"])
        self.assertTrue(counts["has_references"])
        self.assertEqual(counts["body_characters"], sum(map(len, ("Paper body.", "Nested body.", "Appendix prose."))))
        self.assertNotIn("outside.example", str(result))
        self.assertNotIn("Appendix prose", str(result))

    def test_200_abstract_landing_page_has_no_paper_body(self):
        landing = b"<html><h1>Page</h1><blockquote class='abstract'><p>This is only a summary.</p></blockquote></html>"
        result = inspect_html(landing, PID, 2, TITLE)
        self.assertEqual(result["status"], "invalid_content")
        self.assertFalse(result["has_paper_body"])
        self.assertIn("no_paper_container", result["diagnostics"])
        self.assertEqual(result["quality_grade"], "Q0")
        self.assertEqual(result["fallback_scope"], "full_document")
        self.assertTrue(result["needs_pdf_l2"])

    def test_partial_body_survives_math_errors_and_missing_figure(self):
        document = html(b"""<section><p>Research prose.</p>
          <math><merror><mtext>Not converted</mtext></merror></math>
          <p class="ltx_ERROR">???</p>
          <figure class="ltx_figure"><img src=""><figcaption>Figure 1</figcaption></figure>
          <table><caption>Missing cells</caption></table>
        </section>""", abstract=b'<div class="ltx_abstract"><h6>Abstract</h6></div>')
        result = inspect_html(document, PID, 2, TITLE)
        self.assertEqual(result["status"], "partial")
        self.assertTrue(result["has_paper_body"])
        self.assertEqual(result["structure_status"], "structural_warning")
        self.assertEqual(result["structure"]["conversion_error_nodes"], 2)
        self.assertEqual(result["structure"]["formula_nodes_without_mathml_or_latex"], 1)
        self.assertEqual(result["structure"]["figures_without_visual_markup"], 1)
        self.assertEqual(result["structure"]["tables_without_cells"], 1)
        self.assertEqual((result["quality_grade"], result["fallback_scope"]), ("Q1", "targeted"))
        self.assertTrue(result["needs_pdf_l2"])
        self.assertTrue({"conversion_error", "placeholder", "figure_visual_markup_missing", "missing_abstract",
                         "table_cell_markup_missing"}
                        <= set(result["diagnostics"]))

    def test_mismatched_title_and_truncated_markup_warn_without_claiming_version_change(self):
        document = html(b"<section><p>Research prose.</p></section>", title="Different Title")
        document = document.removesuffix(b"</article></body></html>")
        result = inspect_html(document, PID, 2, TITLE)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["version_status"], "confirmed")
        self.assertIn("title_mismatch", result["diagnostics"])
        self.assertIn("possible_truncated_document", result["diagnostics"])

    def test_header_and_related_urls_do_not_verify_version(self):
        canonical = f'<link rel="canonical" href="https://arxiv.org/html/{PID}">'.encode()
        related = f'<meta name="citation_pdf_url" content="https://arxiv.org/pdf/{PID}v2">'.encode()
        result = inspect_html(html(b"<p>Research prose.</p>", meta=canonical + related), PID, 2, TITLE,
                              headers={"Content-Location": f"https://arxiv.org/html/{PID}v2"})
        self.assertEqual(result["status"], "version_unverified")
        self.assertEqual(result["structure_status"], "structural_pass")
        self.assertTrue(result["has_paper_body"])
        self.assertFalse(result["needs_pdf"])
        self.assertEqual(result["fallback_scope"], "review_required")
        self.assertIsNone(result["returned_version"])

    def test_versioned_endpoint_requires_safe_response_and_document_identity(self):
        body = html(b"<p>Research prose.</p>", meta=b"")
        trusted = inspect_html(body, PID, 2, TITLE, headers=CANONICAL, response=RESPONSE)
        self.assertEqual(trusted["version_status"], "trusted_versioned_endpoint")
        self.assertTrue(trusted["accepted_for_analysis"])
        self.assertIsNone(trusted["returned_version"])
        self.assertEqual({item["agreement"] for item in trusted["version_evidence"]},
                         {"matches_version", "version_unspecified"})
        for response in ({**RESPONSE, "final_url": URL[:-2]}, {**RESPONSE, "requested_url": URL[:-2]},
                         {**RESPONSE, "redirects_verified": False}, {**RESPONSE, "content_type": "text/plain"}):
            with self.subTest(response=response):
                report = inspect_html(body, PID, 2, TITLE, headers=CANONICAL, response=response)
                self.assertEqual(report["version_status"], "unverified")
        no_canonical = inspect_html(body, PID, 2, TITLE, response=RESPONSE)
        self.assertEqual(no_canonical["version_status"], "unverified")
        header_only = inspect_html(body, PID, 2, TITLE, headers={"X-Arxiv-ID": f"{PID}v2"})
        self.assertEqual(header_only["version_status"], "unverified")
        self.assertIsNone(header_only["returned_version"])

    def test_conflicting_canonical_response_metadata_and_final_path_veto(self):
        body = html(b"<p>Research prose.</p>")
        cases = (
            ({"Link": '<https://arxiv.org/html/2612.11001>; rel="canonical"'}, RESPONSE, "other_id"),
            ({"Content-Location": URL[:-1] + "3"}, RESPONSE, "other_version"),
            (CANONICAL, {**RESPONSE, "final_url": URL[:-1] + "3"}, "other_version"),
        )
        for headers, response, agreement in cases:
            with self.subTest(headers=headers, response=response):
                report = inspect_html(body, PID, 2, TITLE, headers=headers, response=response)
                self.assertEqual(report["status"], "version_mismatch")
                self.assertFalse(report["accepted_for_analysis"])
                self.assertEqual(report["quality_grade"], "Q3")
                self.assertEqual(report["fallback_scope"], "full_document")
                self.assertIn(agreement, {item["agreement"] for item in report["version_evidence"]})

    def test_math_title_citation_and_abstract_fallback_preserve_match_basis(self):
        title = "R$^2$SI – Robot Learning"
        heading = "R<math><msup><mrow></mrow><mn>2</mn></msup></math>SI — Robot Learning"
        document = html(b"<p>Research prose.</p>", meta=b"", title=heading)
        matched = inspect_html(document, PID, 2, title, headers=CANONICAL, response=RESPONSE)
        self.assertEqual(matched["title_match_status"], "normalized_match")
        self.assertEqual(matched["title_match_basis"], [{"source": "document_heading", "status": "normalized_match"}])
        self.assertEqual(matched["version_status"], "trusted_versioned_endpoint")
        self.assertEqual(matched["quality_grade"], "Q2")
        wrong = inspect_html(document, PID, 2, "R3SI – Robot Learning", headers=CANONICAL, response=RESPONSE)
        self.assertEqual(wrong["title_match_status"], "mismatch")
        self.assertEqual(wrong["version_status"], "trusted_versioned_endpoint")
        self.assertEqual(wrong["analysis_status"], "usable_with_warnings")
        citation = f'<meta name="citation_title" content="{TITLE}">'.encode()
        abstract_moved = b'<section role="doc-abstract"><header><h2>Abstract</h2></header><p>A brief summary.</p></section>'
        no_heading = html(b"<p>Research prose.</p>", title="", meta=citation, abstract=abstract_moved)
        matched = inspect_html(no_heading, PID, 2, TITLE, headers=CANONICAL, response=RESPONSE,
                               expected_abstract="A brief summary.")
        self.assertEqual(matched["title_match_basis"], [{"source": "citation_title", "status": "exact_match"}])
        self.assertEqual(matched["abstract_source"], "document")
        self.assertEqual(matched["abstract_status"], "normalized_match")
        abstract_only = inspect_html(html(b"<p>Research prose.</p>", title="", meta=b"", abstract=abstract_moved),
                                     PID, 2, TITLE, headers=CANONICAL, response=RESPONSE,
                                     expected_abstract="A brief summary.")
        self.assertEqual(abstract_only["title_match_status"], "unavailable")
        self.assertEqual(abstract_only["version_status"], "trusted_versioned_endpoint")
        conflict = inspect_html(no_heading, PID, 2, TITLE, headers=CANONICAL, response=RESPONSE,
                                expected_abstract="A materially different study.")
        self.assertEqual(conflict["abstract_status"], "mismatch")
        self.assertTrue(conflict["accepted_for_analysis"])
        self.assertTrue(conflict["usable_for_l2"] and conflict["usable_for_l3"])
        self.assertFalse(conflict["needs_pdf"])
        unavailable = inspect_html(html(b"<p>Research prose.</p>", title="", meta=b"", abstract=b""), PID, 2, TITLE,
                                   headers=CANONICAL, response=RESPONSE, expected_abstract="Archive-only summary.")
        self.assertEqual(unavailable["abstract_status"], "not_recognized")
        self.assertEqual(unavailable["abstract_source"], "pinned_archive")
        self.assertEqual(unavailable["analysis_status"], "usable_with_warnings")
        self.assertNotIn("Archive-only summary", str(unavailable))

    def test_minor_figures_and_svg_do_not_necessitate_l2_pdf(self):
        for caption, l3_needed in (("Example", False), ("Model architecture", True)):
            body = html(f"""<p>Scientific body.</p><figure><figure class="subfigure"><svg></svg></figure>
                <figcaption>Nested visuals exist</figcaption></figure>
                <figure><img src=""><figcaption>{caption}</figcaption></figure>""".encode())
            report = inspect_html(body, PID, 2, TITLE)
            self.assertEqual(report["quality_grade"], "Q2")
            self.assertTrue(report["usable_for_l2"])
            self.assertFalse(report["needs_pdf_l2"])
            self.assertEqual(report["needs_pdf_l3"], l3_needed)
            self.assertEqual(report["fallback_scope"], "targeted" if l3_needed else "none")
            self.assertEqual(report["structure"]["figures_without_visual_markup"], 1)
            self.assertEqual(report["structure"]["image_accessibility"], "not_checked")

    def test_unknown_conversion_error_stays_under_review_and_positions_are_bounded(self):
        body = html(b"""<p>Research prose.</p><section id="S2"><table><tr>
                    <td class="ltx_ERROR">Private conversion content</td></tr></table></section>
                    <div class="ltx_ERROR">Unknown location</div>""")
        report = inspect_html(body, PID, 2, TITLE)
        error, unknown = report["structure"]["conversion_error_locations"]
        self.assertEqual((error["category"], error["severity"], error["section_id"]), ("table", "critical", "S2"))
        self.assertEqual(report["structure"]["table_conversion_error_nodes"], 1)
        self.assertEqual(unknown["severity"], "severity_unknown")
        self.assertIsNone(unknown["may_impair_understanding"])
        self.assertEqual(report["quality_grade"], "Q1")
        self.assertEqual(report["fallback_scope"], "review_required")
        self.assertEqual(report["analysis_status"], "usable_with_warnings")
        self.assertTrue(report["usable_for_l2"] and report["usable_for_l3"])
        self.assertNotIn("Private conversion content", str(report))

    def test_metadata_for_different_id_or_version_is_mismatch(self):
        document = html(b"<p>Research prose.</p>")
        result = inspect_html(document, PID, 1, TITLE)
        self.assertEqual((result["status"], result["returned_version"]), ("version_mismatch", 2))
        wrong_id = inspect_html(document, "2612.11200", 2, TITLE)
        self.assertEqual(wrong_id["status"], "version_mismatch")
        conflict = f'<meta name="arxiv-id" content="{PID}v1">'.encode()
        ambiguous = inspect_html(html(b"<p>Research prose.</p>", meta=HTML_META + conflict), PID, 2, TITLE)
        self.assertEqual(ambiguous["status"], "version_mismatch")
        self.assertIsNone(ambiguous["returned_version"])

    def test_references_and_lookalike_hosts_are_not_identity_proof(self):
        meta = f'<meta name="citation_arxiv_id" content="https://arxiv.org.example/abs/{PID}v2">'.encode()
        doc = html(f'<p>Study <a href="https://arxiv.org/abs/{PID}v2">cited here</a>.</p>'.encode(), meta=meta)
        result = inspect_html(doc, PID, 2, TITLE)
        self.assertEqual(result["status"], "version_unverified")
        self.assertEqual(result["version_evidence"], [])

    def test_license_must_be_explicit_and_known(self):
        license_link = b'<link rel="license" href="https://creativecommons.org/licenses/by/4.0/?ignored=1">'
        result = inspect_html(html(b"<p>Research prose.</p>", meta=HTML_META + license_link), PID, 2, TITLE)
        self.assertEqual(result["license"], "https://creativecommons.org/licenses/by/4.0/")
        self.assertEqual(result["license_source"], "document_link:license")
        unknown = inspect_html(html(b"<p>Research prose.</p>"), PID, 2, TITLE)
        self.assertIsNone(unknown["license"])


class FulltextPDFStructureTests(TestCase):
    def test_signature_and_eof_are_required(self):
        for document in (b"<html>Error</html>", PDF_HEADER + b"interrupted"):
            with self.subTest(document=document):
                self.assertEqual(inspect_pdf(document, PID, 2)["status"], "invalid_content")

    def test_valid_pdf_with_no_declared_identity_remains_unverified(self):
        body = PDF_HEADER + f"(In references: arXiv:{PID}v2)".encode() + b"\n" + PDF_FOOTER
        result = inspect_pdf(body, PID, 2, headers={
            "Link": f"<https://arxiv.org/pdf/{PID}v2>; rel='canonical'", "X-Arxiv-ID": f"{PID}v2",
        })
        self.assertEqual(result["status"], "version_unverified")
        self.assertTrue(result["has_pdf_signature"])
        self.assertTrue(result["has_pdf_eof"])

    def test_pdf_metadata_records_version_and_license(self):
        body = (PDF_HEADER + f"<arxiv:identifier>{PID}v2</arxiv:identifier>\n".encode()
                + b'<cc:license rdf:resource="https://arxiv.org/licenses/nonexclusive-distrib/1.0/"/>\n'
                + PDF_FOOTER)
        result = inspect_pdf(body, PID, 2)
        self.assertEqual((result["status"], result["returned_version"]), ("available", 2))
        self.assertEqual(result["license_source"], "pdf:xmp_cc_license")
        self.assertEqual(inspect_pdf(body, PID, 3)["status"], "version_mismatch")
