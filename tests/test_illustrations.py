"""Offline reader, scheduling and public-asset invariants."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import illustrate as art, plate_queue as q
from scripts.plate_layout import Block, Caption, license_key, verify


def cap(code, text):
    return Caption(3, code, Block(54, 300, 550, 340, text), 46, 560, 612, 792, [])


class Choices(TestCase):
    def test_roles_without_number_bias(self):
        cs = [
            cap("fig1", "Figure 1. Overview of the illustrated tasks."),
            cap(
                "fig3",
                "Figure 3. Architecture of our pipeline. Input tokens feed the two encoders and a latent decoder.",
            ),
            cap("tabI", "TABLE I TRAINING CONFIGURATION"),
            cap("tabII", "TABLE II MAIN RESULTS ON SIMULATION BENCHMARK"),
            cap("tabIII", "TABLE III ABLATION OF THE NEW MODULE"),
            cap("tabIV", "TABLE IV REAL-ROBOT SUCCESS RATE"),
        ]
        md = """**Task**
- task
**Core Idea**
- combine features
**Results**
- benchmark
- 真机
- 消融
<details>
- Results 1 · [b1](https://arxiv.org/html/2612.12345v1#S1.T2.1)
- Results 3 · [b2](https://arxiv.org/html/2612.12345v2#S1.T4.1)
"""
        x = {c.code: v for c, v in art.rank(cs, md, "2612.12345v1")}
        self.assertEqual(x["fig3"]["role"], "idea")
        self.assertEqual(x["fig1"]["role"], "task")
        self.assertNotIn("tabI", x)
        self.assertEqual(x["tabII"]["fragment"], "S1.T2.1")
        self.assertEqual(x["tabIV"]["fragment"], "")
        self.assertEqual(x["tabIII"]["kind"], "ablation")

    def test_html_and_report_revision(self):
        body = '<figure id="S2.F3"><object></object><figcaption>Figure 3. Visual encoder pipeline</figcaption></figure>'
        self.assertEqual(art.html_index(body)["fig3"][::2], ("S2.F3", 1))
        md = "#### 核心思路\n内容\n#### 实验结果\n- Table S2 supplementary performance\n<details>\n#### 实验结果\n- more"
        choices = art.rank(
            [cap("tab2", "Table 2: Main results, performance benchmark")], md, "v1"
        )
        self.assertTrue(choices[0][1]["section"])
        self.assertEqual(choices[0][1]["n"], 1)

    def test_licence_variants_and_conflicts(self):
        url = "https://creativecommons.org/licenses/by/4.0"
        self.assertEqual(license_key(url), license_key(url + "/"))
        for bad in (
            url + "-nc",
            url + "?text",
            url.replace(".org", ".org.invalid"),
            url.replace("/by/", "/by-nd/"),
        ):
            self.assertIsNone(license_key(bad))
        xmp = f'<m xmlns:dc="http://purl.org/dc/elements/1.1/" dc:identifier="http://arxiv.org/abs/2612.12345v1/"><dc:rights>{url}</dc:rights><dc:creator><li>A</li></dc:creator></m>'
        stamp = "arXiv:2612.12345v1 [cs.RO]"

        def check(meta, txt):
            with patch(
                "scripts.plate_layout.poppler", return_value=meta.encode()
            ), patch("scripts.plate_layout.extract", return_value=txt):
                return verify(b"%PDF-1.6\n%%EOF", "2612.12345", 1)

        self.assertEqual(check(xmp, stamp)["license"], "licenses/by/4.0")
        self.assertFalse(check(xmp, stamp + "\nAll Rights Reserved"))
        self.assertFalse(
            check(xmp.replace("</m>", "<dc:rights>unknown</dc:rights></m>"), stamp)
        )
        self.assertRaises(ValueError, check, xmp.replace("v1", "v2"), stamp)

    def test_verbatim_report(self):
        self.assertRaises(
            ValueError,
            q.make,
            b"",
            dict(report="bad", id="x", version=1),
            b"bad",
            None,
            None,
        )


class Queue(TestCase):
    def test_backlog_can_progress_with_continuous_arrivals(self):
        history = {str(i): dict(day="2026-01-01", title="old") for i in range(20)}
        rows = dict(history)
        ledger = {}
        for i in range(20):
            rows.update(
                {
                    str(i)
                    + "-"
                    + str(j): dict(title="VLA", day="2026-04-%02d" % (i + 1))
                    for j in range(90)
                }
            )
            work = list(q.schedule(rows, ledger, "2026-05-01", 5))
            self.assertTrue(
                any(rows[k]["day"].endswith("04-%02d" % (i + 1)) for k in work)
            )
            ledger.update({k: dict(rule=art.RULE, status="done") for k in work})
        self.assertLessEqual(history.keys(), ledger.keys())

    def test_retry_and_rules(self):
        old = dict(rule=art.RULE - 1, status="download", tries=1, after="2026-01-02")
        self.assertFalse(q.eligible(old, "2026-01-01", False))
        self.assertTrue(q.eligible(old, "2026-01-02", False))
        self.assertFalse(q.eligible(dict(old, tries=3), "2026-01-03", False))
        self.assertFalse(q.eligible(dict(old, status="rights"), "2026-01-03", True))
        self.assertTrue(q.eligible(dict(old, status="review"), "2026-01-03", True))

    def test_resume_failures_and_version_binding(self):
        with TemporaryDirectory() as tmp:
            site = Path(tmp)
            for d in ("days", "reports"):
                (site / "library" / d).mkdir(parents=True)

            def write(version, body):
                report = (
                    "2612.12345v%d-" % version + sha256(body).hexdigest()[:16] + ".md"
                )
                row = dict(
                    id="2612.12345", version=version, report=report, title="title"
                )
                (site / "library/reports" / report).write_bytes(body)
                (site / "library/days/2026-02-14.json").write_bytes(q.encode([row]))
                return report

            def run(day):
                q.update(site, 5, install=False, today=day)
                return q.validate(site / "illustrations")

            with patch.object(
                q, "acquire", return_value=(None, "download", None)
            ) as fetch:
                report = write(1, b"first")
                run("2026-02-16")
                run("2026-02-16")
                self.assertEqual(fetch.call_count, 1)
                fetch.return_value = (b"pdf", None, None)
                with patch.object(
                    q,
                    "make",
                    return_value=dict(
                        schema=3,
                        rule=art.RULE,
                        size=3,
                        pdf="a" * 64,
                        report=report,
                        plates=[],
                    ),
                ):
                    run("2026-02-17")
                    run("2026-02-18")
                    self.assertEqual(fetch.call_count, 2)
                    revised = write(1, b"revised")
                    self.assertEqual(run("2026-02-19")[revised]["status"], "empty")
                    self.assertEqual(fetch.call_count, 2)
                write(2, b"new")
                fetch.return_value = (None, "mismatch", None)
                run("2026-02-20")
                run("2026-02-21")
                self.assertEqual(fetch.call_count, 3)
            (site / "illustrations/stray.pdf").write_bytes(b"not allowed")
            self.assertRaises(ValueError, q.validate, site / "illustrations")

    def test_reviewed_seed(self):
        root = Path("preview")
        rows = json.loads((root / "illustrations.json").read_bytes())
        with TemporaryDirectory() as tmp:
            dest = Path(tmp)
            index = {}
            q.seed(dest, index, rows)
            (dest / "index.json").write_bytes(q.encode(index))
            self.assertEqual(q.validate(dest), index)
            next(dest.glob("*.webp")).write_bytes(b"broken")
            self.assertRaises(ValueError, q.validate, dest)


class Publication(TestCase):
    def test_daily_races_and_stale_art(self):
        from scripts import publish_pages as pages
        import os, contextlib
        from subprocess import run

        with TemporaryDirectory() as root, contextlib.chdir(root), patch.dict(
            os.environ, {"GH_TOKEN": ""}
        ):

            def git(*args):
                run(
                    [
                        "git",
                        "-c",
                        "user.name=test",
                        "-c",
                        "user.email=t@example.com",
                        *args,
                    ],
                    check=True,
                    capture_output=True,
                )

            git("init", "--bare", "-b", "gh-pages", "remote")
            git("init", "-b", "gh-pages", "writer")
            with contextlib.chdir("writer"):
                Path("preview").mkdir()
                Path("preview/index.html").write_text("preview")
                Path("index.html").write_text("old")
                git("add", ".")
                git("commit", "-m", "original")
                git("remote", "add", "origin", Path("../remote").resolve().as_uri())
                git("push", "origin", "gh-pages")
                dest = Path("../art")
                dest.mkdir()
                (dest / "index.json").write_text("{}")
                daily = Path("../daily")
                (daily / "library").mkdir(parents=True)
                (daily / "library/index.json").write_text("{}")
                (daily / "index.html").write_text("new")
                previous = pages.latest()
                pages.publish("production", daily)
                head = pages.publish("illustrations", dest, base=previous)
                self.assertEqual(pages.git("show", head + ":index.html"), b"new")
                self.assertEqual(
                    pages.git("show", head + ":preview/index.html"), b"preview"
                )
                self.assertRaises(
                    RuntimeError, pages.publish, "illustrations", dest, base=previous
                )
                (daily / "index.html").write_text("third")
                final = pages.publish("production", daily)
                self.assertEqual(
                    pages.git("show", final + ":illustrations/index.json"), b"{}"
                )
                self.assertEqual(
                    pages.git("show", final + ":preview/index.html"), b"preview"
                )


class Layout(TestCase):
    def test_wraptable_folded_into_left_prose(self):
        import xml.etree.ElementTree as ET
        from scripts.plate_layout import embedded_tables, block

        xml = ET.fromstring(
            '<block xMin="80" xMax="510" yMin="50" yMax="200"><line/></block>'
        )
        for x, txt in [
            (80, "Some"),
            (250, "example."),
            (294, "Table"),
            (320, "3:"),
            (332, "Component"),
            (418, "ablation"),
        ]:
            ET.SubElement(
                xml[0], "word", xMin=str(x), xMax=str(x + 24), yMin="70", yMax="79"
            ).text = txt
        result = list(embedded_tables([xml], 4, 612, 792, [block(xml)]))
        self.assertEqual(
            [(x.code, x.box.text, x.left) for x in result],
            [("tab3", "Table 3: Component ablation", 290)],
        )

    def test_borderless_grid_and_ambiguous_prose(self):
        caption = Block(55, 100, 550, 115, "Table 2. Results")
        grid = [
            Block(x, 126, x + 55, 176, "3.5 4.0 7.6 9.9", 4) for x in (80, 210, 360)
        ]
        c = Caption(2, "tab2", caption, 46, 566, 612, 792, [caption, *grid])
        pixels = bytearray(b"\xff" * (1224 * 1584))
        for y in (104, 130, 143, 156, 170):
            for x in (80, 210, 360):
                at = y * 2448 + 2 * x
                pixels[at : at + 32] = b"\0" * 32
        pgm = b"P5\n1224 1584\n255\n" + pixels
        self.assertIsNotNone(art.locate(c, pgm))
        c.blocks.pop()
        self.assertIsNone(art.locate(c, pgm))
