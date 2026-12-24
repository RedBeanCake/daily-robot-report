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

    def test_filtered_conflict_keeps_the_verified_edition(self):
        day = '2026-12-19'
        days = self.root / 'library/days'
        days.mkdir()
        archive = self.root / 'data/arxiv'
        archive.mkdir(parents=True)
        (days/(day+'.json')).write_text(json.dumps([dict(id=self.pid, title=self.m['title'], version=1)]))
        (archive/(day+'.json')).write_text(json.dumps(dict(papers=[self.m])))
        row = dict(self.item, libraryDay=day, brief_sections=self.edit,
                   event=dict(source='hf', version=2))
        problems, items = self.run_issue([row])
        self.assertFalse(problems)
        self.assertEqual(items[0]['library_excerpt']['edition'], self.pid+'v1')
        self.assertEqual(items[0]['brief_sections'], self.edit)
        (archive/(day+'.json')).write_text(json.dumps(dict(papers=[dict(self.m, version=2)])))
        self.assertTrue(self.run_issue([row])[0])

    def test_edition_edits_are_traceable(self):
        source = Path(__file__).resolve().parents[1] / 'data/external'
        registry = json.loads((source / 'discovery.json').read_bytes())['papers']
        cache = json.loads((source / 'briefs.json').read_bytes())
        edits = json.loads((source / 'digest-2026-12-23.json').read_bytes())
        self.assertEqual(sum(v['source'] == 'brief' for v in edits.values()), 177)
        self.assertEqual(sum(v['source'] == 'abstract' for v in edits.values()), 9)
        for key, edit in edits.items():
            pid, version = key.split('v')
            m = registry[pid]['metadata']
            if int(version) != m['version']:
                continue  # The live index can advance since the pinned snapshot.
            saved = ext.cached(cache, m) or {}
            text = saved.get('brief') if edit['source'] == 'brief' else m['abstract']
            if text and sha256(text.encode()).hexdigest() == edit['sha256']:
                self.assertTrue(checked_edit(edit, text, edit['source']))
                if edit['source'] == 'brief':
                    self.assertIn(edit['core_idea'], text)
            self.assertTrue(complete(edit))
