import json
import unittest

from scripts import reading_c, reading_d


class NaturalReadingTest(unittest.TestCase):
    def test_only_system_message_changes(self):
        for pid in reading_c.papers:
            title, book, _ = reading_c.notes(pid)
            original = reading_c.messages(title, book)
            edited = reading_d.messages(title, book)
            self.assertEqual(original[1:], edited[1:])
            self.assertEqual(edited[0], dict(role='system', content=reading_d.PROMPT))
            self.assertNotEqual(original[0], edited[0])

    def test_synthetic_example_and_provenance(self):
        example = reading_d.PROMPT.split('```json\n')[1].split('```')[0]
        obj = json.loads(example)
        self.assertEqual(list(obj), ['problem', 'idea', 'methods', 'training', 'results', 'inspiration'])
        ids = set(obj['results'])
        for key in obj.keys() - {'results'}:
            for row in obj[key]:
                ids.update(row['refs'])
        book = {i: dict(text='假设数据 81%', block_ids=[f'b{n:06}']) for n, i in enumerate(sorted(ids))}
        report, checks = reading_c.checked(example, book)
        self.assertFalse(checks['warnings'])
        self.assertTrue(all(report.values()))
        for row, ref in zip(report['results'], obj['results'], strict=True):
            self.assertEqual(row['blocks'], book[ref]['block_ids'])
            self.assertEqual(row['text'], book[ref]['text'])

    def test_unconfirmed_numbers_and_invalid_refs(self):
        obj = dict(methods=[dict(text='正确率 99%', refs=['M01'])], results=['R99'])
        book = {'M01': dict(text='原始说明', block_ids=['b000001'])}
        report, checks = reading_c.checked(json.dumps(obj), book)
        self.assertEqual(report['methods'][0]['text'], '原始说明')
        self.assertFalse(report['results'])
        self.assertEqual(len(checks['warnings']), 2)
