"""Offline synthetic boundary checks and pinned real-paper regression cases."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import plates
from scripts.plate_layout import Block, Caption, columns, crop, report_parts, select, verify


def candidate(code="fig1", text="Overview of the architecture", y=250):
    b = Block(60, y, 540, y+20, text)
    return Caption(3, code, b, 50, 550, 600, 800, [b])


def pgm(*bands):
    # Full-width rules and filled rectangles specified in PDF points.
    data = bytearray(b"\xff" * (1200*1600))
    for a,b in bands:
        for y in range(a*2, b*2):
            data[1200*y+120:1200*y+1080] = bytes(960)
    # Sparse cells between the rules, without a large blank band.
    for start,end in [(150,242), (282,370)]:
        if (start,start+1) in bands and (end,end+1) in bands:
            for i in range(2*start+8,2*end,14):
                data[i*1200+350:i*1200+365] = bytes(15)
    return b"P5\n1200 1600\n255\n" + data


class Layout(TestCase):
    def test_table_direction_and_neighboring_photo(self):
        table = candidate("tab1")
        above = pgm((150,151),(242,243),(250,270))
        below = pgm((250,270),(282,283),(370,371),(377,451))
        self.assertEqual(crop(table, above)[1:4:2], [145,276])
        self.assertEqual(crop(table, below)[1:4:2], [245,376])
        self.assertIsNone(crop(table, pgm((250,270),(281,282))))
        self.assertIsNone(crop(table, pgm((150,151),(242,243),(250,270),(282,283),(370,371))))

    def test_column_and_header(self):
        left = columns(Block(62,120,297,150,'left'),600)
        right = columns(Block(305,120,555,150,'right'),600)
        self.assertLess(left[1], right[0])
        self.assertEqual(columns(Block(62,120,548,150,'wide'),600),(44,556))
        self.assertIsNone(crop(candidate(), pgm((250,270))))
        self.assertIsNone(crop(candidate(), pgm((140,242)).replace(b"1200",b"1000",1)))

    def test_do_not_count_hidden_draft_and_prioritize_versioned_reference(self):
        md = """#### 核心思路
正文
#### 实验结果
- 仿真
- 实机
<details>
- 实验结果 2 · [b4](https://arxiv.org/html/2612.12345v1#S6.T4.2)
#### 核心思路
隐藏稿
</details>"""
        candidates = [candidate("fig1","Photo"), candidate("fig2"), candidate("tab1","Benchmark results"),
                      candidate("tab4","Real-robot trials")]
        self.assertEqual([(c.code,role,n) for c,role,n in select(candidates,md,'2612.12345v1')],
                         [('fig2','idea',1),('tab4','result',2)])
        self.assertEqual(report_parts(md,'2612.12345v2')[1],{})
        self.assertEqual(report_parts("**Core Idea**\n- 概述\n**Methods**\n- 方法\n**Results**\n- 结果",
                                      "2612.12345v1")[0]["result"],["- 结果"])

    def test_conflicting_stamp_or_metadata_fails_closed(self):
        raw = b'%PDF-1.6\n%%EOF'
        with patch("scripts.plate_layout.extract",return_value='arXiv:2612.12345v2 [cs.RO]'):
            with self.assertRaises(ValueError):
                verify(raw,'2612.12345',1)
        with patch("scripts.plate_layout.extract",return_value='arXiv:2612.12345v1 [cs.RO]'), \
             patch("scripts.plate_layout.poppler",return_value=b'<m xmlns:dc="http://purl.org/dc/elements/1.1/" dc:identifier="https://arxiv.org/abs/2612.12345v2"/>'):
            with self.assertRaises(ValueError):
                verify(raw,'2612.12345',1)


class PublicPlates(TestCase):
    root = Path(__file__).resolve().parents[1] / 'library/plates'

    def test_real_manifests(self):
        cases = {'29375': [('fig1',1), ('fig6',12), ('tab4',21)],
                 '24836': [('fig2',4), ('tab1',8), ('fig3',9), ('fig4',9)],
                 '23894': [('fig1',3), ('tabI',5)]}
        for paper, expected in cases.items():
            path = next(self.root.glob("2612."+paper+"v1-*.json"))
            data, images = plates.reuse(self.root, path.stem)
            self.assertEqual([(x["code"], x["page"]) for x in data["plates"]], expected)
            self.assertEqual(len(images),4 if paper=="23894" else 0)
        for path in self.root.glob("*.md.json"):
            data, images = plates.reuse(self.root, path.stem)
            self.assertFalse(data["private"])
            self.assertTrue((self.root.parent/"reports"/path.stem).exists())
            if images:
                self.assertIn(data["license"],plates.CC)
                self.assertTrue(data["authors"])

    def test_no_untrusted_reuse(self):
        path = next(self.root.glob("2612.23894v1-*.json"))
        data, images = plates.reuse(self.root,path.stem)
        with TemporaryDirectory() as tmp:
            dest = Path(tmp)
            for change in [dict(private=True),dict(report='other.md'),dict(license='no'),
                           dict(authors=[]), dict(unpublished='sample')]:
                plates.store(dest,data,images)
                (dest/path.name).write_text(json.dumps({**data,**change}))
                with self.assertRaises(ValueError):
                    plates.reuse(dest,path.stem)
            plates.store(dest,data,images)
            (dest/(next(iter(images))+'.png')).write_bytes(b'bad')
            with self.assertRaises(ValueError):
                plates.reuse(dest,path.stem)
            self.assertEqual(len(list(dest.glob('*.json'))),1)

    def test_private_previews_fail_outside_opt_in(self):
        with self.assertRaises(ValueError):
            plates.build(Path.cwd(), private=True,pdf_dir=Path.cwd())
