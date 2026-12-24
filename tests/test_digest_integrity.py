from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import external_daily as daily
from scripts.digest import assemble, checked_edit, complete, excerpts, relevant
import paper_external as ext


class Integrity(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.external = self.root / 'library/external'
        self.external.mkdir(parents=True)
        self.pid = '2612.12345'
        self.m = ext.metadata(dict(id=self.pid, version=1, title='Real title',
                                   abstract='Tracking is hard. We propose a tracker. Experiments show gains.'))
        self.item = dict(id=self.pid, version=1, title=self.m['title'], event=dict(source='hf'),
                         discovered='2026-12-19T11:00:00Z')
        self.path = self.external / '2026-12-22.json'
        self.edit = dict(source='abstract', sha256=self.m['abstract_sha256'],
                         research_question='观测稀疏时如何跟踪？', core_idea='作者提出一种跟踪方法。')

    def run_issue(self, items, overlays=None):
        self.path.write_text(json.dumps(items))
        problems = assemble(self.root, self.root, {'papers': {self.pid: {'metadata': self.m}}}, overlays or {})
        return problems, json.loads(self.path.read_bytes())

    def test_versioned_issue_and_abstract(self):
        edits = {self.pid+'v1': dict(self.edit, secret='unused')}
        _, rows = self.run_issue([self.item]*2, {'2026-12-23': edits})
        self.assertEqual(rows[0]['issue_brief']['core_idea'], self.edit['core_idea'])
        self.assertNotIn('unused', str(rows))
        self.assertEqual(rows[0], rows[1])
        _, rows = self.run_issue([self.item], {'2026-12-22': edits})
        self.assertEqual(rows[0]['issue_brief']['core_idea'], 'We propose a tracker.')
        self.assertFalse(checked_edit(dict(self.edit, sha256='bad'), self.m['abstract'], 'abstract'))
        self.assertFalse(checked_edit(self.edit, self.m['abstract'], 'brief'))
        self.assertFalse(complete(dict(self.edit, core_idea=' ')))

    def test_reuse_and_missing(self):
        _, rows = self.run_issue([dict(self.item, brief_sections=self.edit)])
        self.assertNotIn('issue_brief', rows[0])
        self.assertTrue(self.run_issue([dict(self.item, version=2, checkVersion=True)])[0])
        self.assertTrue(self.run_issue([dict(self.item, title='Wrong title')])[0])
        self.assertFalse(relevant(dict(self.item, event=dict(source='hot')), '2026-12-22'))
        self.assertFalse(relevant(dict(self.item, event=None), '2026-12-22'))
        self.assertFalse(excerpts('', self.m['title'], 'abstract'))

    def test_chinese_boundary(self):
        _, rows = self.run_issue([dict(self.item, brief='任务依赖历史。遮挡会破坏观测。为此，作者保存少量关键帧。实验表明成功率上升。')])
        pair = rows[0]['issue_brief']
        self.assertEqual(pair['research_question'], '任务依赖历史。遮挡会破坏观测。')
        self.assertEqual(pair['core_idea'], '为此，作者保存少量关键帧。')

    def test_even_lost_cache_and_interrupted_reservation_do_not_rebill(self):
        account = daily.Account(self.root/'ledger.json', '2026-12-23', '1', 0)
        item = dict(self.item, action='brief_candidate', external=dict(metadata=self.m, first_discovered_at=''))
        with patch.object(daily, 'ROOT', self.root):
            for status in ['generated', 'reserved','imported']:
                for prompt in [ext.PROMPT,ext.LEGACY_PROMPT]:
                    account.state['2026-12-20'] = {self.pid:dict(status=status, binding=ext.binding(self.m,prompt))}
                    self.assertFalse(daily.pending([item], {}, account))
            account.state.pop('2026-12-20')
            (self.root/'digest-2026-12-23.json').write_text(json.dumps({self.pid+'v1': self.edit}))
            self.assertFalse(daily.pending([item], {}, account))
            item['external']['metadata'] = dict(self.m,version=2)
            self.assertEqual(daily.pending([item], {}, account), [item])
