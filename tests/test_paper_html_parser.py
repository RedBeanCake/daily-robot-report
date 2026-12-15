from hashlib import sha256
from unittest import TestCase

from paper_document import document_bytes, to_markdown
from paper_html_parser import parse_html

PID = "2612.10944"
URL = f"https://arxiv.org/html/{PID}v1"
PRIVATE_MARKER = "Synthetic method details are private."
BODY = rb"""<!doctype html><article class="ltx_document">
<header><h1 id="title">Synthetic paper</h1><div class="ltx_authors">Skip author list</div></header>
<nav>Skip navbar</nav>
<section id="S1"><h2 id="S1.title">Method</h2>
<div class="ltx_para"><p id="S1.p1">Synthetic method details are private. See <a href="#bib1">[1]</a>.
<span class="ltx_Math"><math alttext="wrong-alt"><semantics><mi>rendered duplicate</mi>
  <annotation encoding="application/x-tex">x^2</annotation></semantics></math></span>.</p></div>
<table class="ltx_equation" id="E1"><tr><td class="ltx_eqn_eqno"><span class="ltx_tag_equation">(1)</span></td>
  <td><math alttext="y = 2"><mi>y</mi></math></td></tr></table>
<ol start="3"><li>Setup<ul><li>Nested item</li></ul></li><li>Evaluation</li></ol>
<section class="ltx_subsection"><h3>Ablation</h3><p>Runs at three seeds.</p></section>
<p>After ablation.</p>
</section>
<section><h2>Results</h2>
<figure class="ltx_table"><figcaption>Table 1. Success</figcaption><table id="T1">
  <tr><th>Method</th><th>Success</th></tr><tr><td>Baseline</td><td>12</td></tr></table></figure>
<table id="T2"><caption>Table 2. Structure</caption>
  <tr><th rowspan="2">Method</th><th colspan="2">Tasks</th></tr>
  <tr><th>A</th><th>B</th></tr><tr><td>Ours</td><td>1.2</td><td>3.4</td></tr></table>
<figure id="F1"><figcaption>Figure 1. Main view</figcaption><img src="read-never/a.png">
  <figure id="F1a" class="ltx_subfigure"><figcaption><span class="ltx_tag">a</span> Robot</figcaption>
    <svg><image href="read-never/b.svg"></image><script>Never run this</script></svg>
  </figure></figure>
</section>
<section class="ltx_appendix"><h2>Appendix</h2><p>Extra setup.</p>
  <p>Watch <math id="E2" display="block"><mi>q</mi></math> after display.</p>
  <p>The missing formula <math id="E3"><merror>Broken</merror></math> stays marked.</p>
</section>
<section id="references"><h2>References</h2><ol><li id="bib1">Synthetic citation.</li></ol></section>
<script>Skip arbitrary script</script><style>Skip stylesheet</style></article>"""


def parsed(body=BODY, **overrides):
    args = {"arxiv_id": PID, "arxiv_version": 1, "title": "Synthetic paper",
            "source_url": URL, "source_sha256": sha256(body).hexdigest(),
            "verification_basis": "official_versioned_url_with_independent_identity"}
    return parse_html(body, **{**args, **overrides})


class PaperHTMLParserTests(TestCase):
    def test_unnamed_appendix_and_supplements_excluded_without_cutting_later_body(self):
        for attr, title in [('role="doc-appendix"', "Details"), ('class="ltx_appendix"', "Proofs"),
                            ('', 'Supplementary Material'), ('', 'References')]:
            body = f'<article class="ltx_document"><section {attr}><h2>{title}</h2><p>Omit</p></section><section><h2>Discussion</h2><p>Keep</p></section></article>'.encode()
            md = to_markdown(parsed(body))
            self.assertNotIn("Omit", md)
            self.assertIn("Keep", md)

    def test_order_hierarchy_appendix_and_reference_omission(self):
        document = parsed()
        blocks = document["blocks"]
        md = to_markdown(document)
        methods = next(block for block in blocks if block.get("source_anchor") == "S1.p1")
        self.assertEqual(methods["section_path"], ["Synthetic paper", "Method"])
        after = next(block for block in blocks if block["content"] == "After ablation.")
        self.assertEqual(after["section_path"], ["Synthetic paper", "Method"])
        self.assertEqual(md.count(PRIVATE_MARKER), 1)
        self.assertIn("[1]", md)
        self.assertNotIn("## Appendix", md)
        self.assertNotIn("Extra setup.", md)
        self.assertIn("## Appendix", to_markdown(document, include_appendix=True))
        self.assertLess(md.index("Ablation"), md.index("## Results"))
        self.assertIn("3. Setup\n  - Nested item\n4. Evaluation", md)
        self.assertNotIn("Synthetic citation.", md)
        self.assertIn("Synthetic citation.", to_markdown(document, include_references=True))
        for unwanted in ("Skip navbar", "Skip author list", "Skip arbitrary script", "Skip stylesheet"):
            self.assertNotIn(unwanted, str(document))

    def test_formula_prefers_latex_and_preserves_display_number_and_missing_anchor(self):
        document = parsed()
        md = to_markdown(document, include_appendix=True)
        self.assertEqual(md.count("$x^2$"), 1)
        self.assertNotIn("rendered duplicate", md)
        self.assertNotIn("wrong-alt", md)
        self.assertIn("$$\ny = 2\n$$", md)
        equations = [block for block in document["blocks"] if block["type"] == "equation"]
        self.assertEqual([(block["source_anchor"], block["formats"]) for block in equations],
                         [("E1", ["latex"]), ("E2", ["mathml"])])
        self.assertEqual(equations[0]["number"], "(1)")
        self.assertIn("&lt;mi&gt;q&lt;/mi&gt;", md)
        self.assertIn("[Formula unavailable]", md)
        self.assertIn({"code": "formula_not_extracted", "back_matter": True, "source_anchor": "E3",
                       "section_path": ["Synthetic paper", "Appendix"]}, document["warnings"])

    def test_simple_and_complex_tables_preserve_values_and_spans(self):
        document = parsed()
        md = to_markdown(document)
        simple, complex_table = [block for block in document["blocks"] if block["type"] == "table"]
        self.assertTrue(simple["simple"])
        self.assertEqual(simple["content"], "Table 1. Success")
        self.assertIn("| Method | Success |\n| --- | --- |\n| Baseline | 12 |", md)
        self.assertFalse(complex_table["simple"])
        self.assertEqual(complex_table["rows"][0][0]["rowspan"], 2)
        self.assertEqual(complex_table["rows"][0][1]["colspan"], 2)
        self.assertEqual([child["column"] for child in complex_table["rows"][1]], [2, 3])
        self.assertEqual([child["content"] for child in complex_table["rows"][2]], ["Ours", "1.2", "3.4"])
        self.assertIn("Row 2: header cell 2 [rowspan=1, colspan=1] A", md)

    def test_figure_captions_retained_with_subfigure_relation_and_inert_references(self):
        main, nested = [block for block in parsed()["blocks"] if block["type"] == "figure_caption"]
        self.assertEqual((main["number"], main["source_anchor"], main["image_references"]),
                         ("1", "F1", ["read-never/a.png"]))
        self.assertEqual((nested["source_anchor"], nested["parent_figure_block_id"]), ("F1a", main["block_id"]))
        self.assertTrue(nested["has_inline_svg"])
        self.assertEqual(nested["image_references"], ["read-never/b.svg"])
        self.assertNotIn("Never run this", str(nested))

    def test_stable_ids_and_bytes_and_pinned_source_validation(self):
        one, two = parsed(), parsed()
        self.assertEqual(document_bytes(one), document_bytes(two))
        self.assertEqual(to_markdown(one), to_markdown(two))
        for block in one["blocks"]:
            if block["type"] != "reference":
                self.assertIn(f"<!-- block:{block['block_id']} -->", to_markdown(one, include_appendix=True))
        with self.assertRaisesRegex(ValueError, "identity or SHA-256"):
            parsed(source_sha256="0" * 64)
        with self.assertRaisesRegex(ValueError, "identity or SHA-256"):
            parsed(source_url=URL[:-1] + "2")
        with self.assertRaisesRegex(ValueError, "no extracted body"):
            parsed(b'<article class="ltx_document"><h1>No body</h1></article>')

    def test_extracted_text_has_no_fixed_character_truncation(self):
        text = b"Long method paragraph " * 20_000
        body = b'<article class="ltx_document"><p>' + text + b"final marker</p></article>"
        self.assertEqual(parsed(body)["blocks"][0]["content"].encode(), text + b"final marker")
