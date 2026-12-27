from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch
from scripts import source_map as sm
from scripts.plate_layout import Block, Caption


class TestSourceMap(TestCase):
    def test_crop_offset_and_pdf_space(self):
        page = dict(MediaBox=[-10, -5, 590, 795], CropBox=[10, 20, 580, 790], rot=[0])
        result = sm.coordinates(page, 600, 800, [40, 70, 510, 190])
        self.assertEqual(result["rect"], [30, 605, 500, 725])
        self.assertEqual(result["view"], page["CropBox"])
        for rotation in ([90], [180], [270], []):
            self.assertIsNone(
                sm.coordinates(dict(page, rot=rotation), 600, 800, [40, 70, 510, 190])
            )
        for invalid in (None, [15, 70, 500, 190], [50, 50, 591, 490], [70, 70, 65, 65]):
            self.assertIsNone(sm.coordinates(page, 600, 800, invalid))

    def test_report_version_binding_before_pdf(self):
        with self.assertRaisesRegex(ValueError, "report mismatch"):
            sm.extract(
                b"",
                dict(
                    report="2612.12345v1-0000000000000000.md",
                    id="2612.12345",
                    version=2,
                ),
                b"bad",
            )

    def test_private_content_never_in_map(self):
        md = "#### 核心思路\n数据流".encode()
        report = "2612.12345v1-" + sha256(md).hexdigest()[:16] + ".md"
        row = dict(report=report, id="2612.12345", version=1, title="Example")
        label = Block(
            40, 170, 510, 185, "Figure 2: Model architecture. Courtesy of Example"
        )
        candidate = Caption(1, "fig2", label, 35, 555, 600, 800, [label])
        page = dict(MediaBox=[0, 0, 600, 800], CropBox=[0, 0, 600, 800], rot=[0])
        with patch.object(sm.layout, "verify", return_value={}), patch.object(
            sm.layout, "captions", return_value=[candidate]
        ), patch.object(sm, "pages", return_value={1: page}), patch.object(
            sm.layout, "raster", return_value=b""
        ), patch.object(
            sm, "locate", return_value=[40, 70, 510, 190]
        ):
            record = sm.extract(b"input", row, md)
        self.assertEqual(record["plates"][0]["rights"], "unconfirmed")
        self.assertIn("rect", record["plates"][0])
        self.assertNotIn("Example", str(record))
        self.assertNotIn("images", str(record))
        self.assertNotIn("caption", str(record))
