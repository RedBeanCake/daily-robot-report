from unittest import TestCase
from dataclasses import replace
import json

from test_paper_l2_analysis import synthetic_document, target
from test_paper_l2_content import ARCHIVE_ABSTRACT, EXAMPLE
from paper_l2_analysis import prepare_l2
from paper_l2_v61 import inspect, VALIDATOR, SCHEMA, V3


class Protocol61Tests(TestCase):
    def setUp(self):
        t = target("2612.11656")
        self.request = prepare_l2(
            synthetic_document(t), t, protocol=V3, archive_abstract=ARCHIVE_ABSTRACT
        )
        self.data = json.loads(EXAMPLE.read_bytes())
        a = self.data["analysis"]
        self.data["limitations"] = a["limitations"]
        self.data["analysis"] = dict(
            problem=a["challenge"],
            idea=[a["core_idea"]],
            methods=a["methods"],
            training=a["training_set"],
            results=a["results"],
            inspiration=a["inspiration"],
        )
        self.data.pop("missing_information")

    def parse(self):
        return inspect(json.dumps(self.data), self.request)

    def test_valid(self):
        VALIDATOR.check_schema(SCHEMA)
        x = self.parse()
        self.assertEqual(x["content_status"], "complete")
        self.assertEqual(x["response"], dict(self.data, paper=self.request.paper, schema_version="ohana-v61"))

    def test_unknown_and_explicit_gap(self):
        self.data["analysis"]["training"] = []
        self.assertEqual(self.parse()["content_status"], "partial")
        self.data["missing_information"] = {
            "training": {"status": "not_applicable", "reason": "非训练类研究"}
        }
        self.assertEqual(self.parse()["content_status"], "complete")

    def test_duplicate_and_nonfinite(self):
        for answer in ['{"a":1,"a":2}', '{"a":NaN}']:
            self.assertEqual(
                inspect(answer, self.request)["content_status"], "unusable"
            )

    def test_invalid_ids(self):
        self.data["analysis"]["idea"][0]["block_ids"] = ["b987654"]
        x = self.parse()
        self.assertFalse(x["references_valid"])
        self.assertFalse(x["response"]["analysis"]["idea"])

    def test_partial(self):
        del self.data["analysis"]["idea"]
        self.data["reassessment"]["inspiration"]["score"] = False
        x = self.parse()
        self.assertGreaterEqual(len(x["diagnostics"]), 2)
        self.assertFalse(x["reassessment_valid"])
        self.assertEqual(x["content_status"], "partial")
        self.assertEqual(
            x["response"]["analysis"]["results"], self.data["analysis"]["results"]
        )

    def test_binding(self):
        with self.assertRaises(ValueError):
            inspect("{}", replace(self.request, source_sha256="0" * 64))

    def test_limitation_conflict(self):
        self.data["missing_information"] = {
            "limitations": {"status": "not_reported", "reason": "没有独立章节"}
        }
        x = self.parse()
        self.assertEqual(x["content_status"], "repaired")
        self.assertEqual(x["response"]["limitations"], self.data["limitations"])
        self.assertNotIn("limitations", x["response"]["missing_information"])

    def test_end_to_end(self):
        import test_paper_library as old
        import paper_library as library

        case = old.LibraryTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.populate()
        case.lib.single = True
        case.client.callback = lambda **kw: old.stream(json.dumps(self.data))
        case.execute()
        row = next(iter(case.lib.rows.values()))
        self.assertEqual(row.get("stage1"), "complete", row)
        self.assertNotIn("stage2", row)
        self.assertEqual(row["fulltext_rt"]["r"], 5)
        path = case.root / "reports" / row["report"]
        text = path.read_text()
        self.assertEqual(text.count("#### "), 6)
        self.assertNotIn("Stage 1", text)
        path.write_text("damaged")
        case.lib = library.Library(case.root, old.DAY)
        case.lib.single = True
        case.execute()
        self.assertEqual(path.read_text(), text)
        case.lib.single = False
        case.execute()
        self.assertEqual(len(case.client.requests), 1)
        self.assertEqual(case.client.requests[0]["max_completion_tokens"], 32768)

    def test_edition_binding(self):
        import paper_library as library
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from scripts.prepare_ohana import historical_rating

        with TemporaryDirectory() as root:
            lib = library.Library(root, "2026-12-14")
            lib.single = True
            item = next(
                x
                for x in json.loads(
                    Path("library/editions/2026-12-09.json").read_bytes()
                )
                if x["summary"].get("report")
            )
            row = dict(
                item["summary"],
                content_hashes={"abstract_sha256": item["abstract_sha256"]},
            )
            lib.editions[row["id"]] = item
            body = Path("library/reports", row["report"]).read_text()
            Path(root, "reports", row["report"]).write_text(body)
            self.assertTrue(lib.edition_available(row))
            self.assertFalse(lib.edition_available(dict(row, version=99)))
            self.assertFalse(
                lib.edition_available(
                    dict(row, content_hashes={"abstract_sha256": "bad"})
                )
            )
            self.assertIsNotNone(historical_rating(body))
            self.assertIsNone(historical_rating(body + body))

    def test_previous_wording_retains_paid_report_and_new_paper_uses_current_prompt(self):
        import test_paper_library as old
        import paper_library as library
        from unittest.mock import patch

        case = old.LibraryTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.populate()
        case.lib.single = True
        case.client.callback = lambda **kw: old.stream(json.dumps(self.data))
        with patch.dict(library.SINGLE, {"prompt_sha256":
                "1920b2d9c8b4764cb25d5493925d154c4ee1b690bbb6cf2b462643c451571903"}):
            case.execute()
        row = case.lib.rows[case.paper["id"]]
        previous_key = row["first_key"]
        report = case.root / "reports" / row["report"]
        previous_text = report.read_bytes()
        self.assertNotEqual(library.SINGLE["prompt_sha256"],
                            "1920b2d9c8b4764cb25d5493925d154c4ee1b690bbb6cf2b462643c451571903")
        self.assertEqual(case.lib.select(100), [])
        self.assertEqual(row["first_key"], previous_key)
        self.assertEqual(report.read_bytes(), previous_text)
        self.assertEqual(len(case.client.requests), 1)
        # A new version remains eligible; old prompt compatibility never masks changes in identity.
        case.lib.ingest({"papers": [dict(case.paper, version=2)]},
                        {"ids": [], "first_date": old.DAY})
        new = case.lib.rows[case.paper["id"]]
        new.update(reason="max_score", waiting_since=old.DAY, rank=[0, 0, 0, 0, 0],
                   l1={"category": "A", "topic": "世界模型"})
        selected = case.lib.select(100)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["version"], 2)
        self.assertEqual(selected[0]["first_key"],
                         library.digest([library.key(new), new["content_hashes"], library.SINGLE]))
