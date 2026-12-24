from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from research_insights.build import analyze, annotations, publish, topics_for, weekly
from research_insights.cache import opened
from research_insights.facets import features
from research_insights.memory import Paper, encoded, excerpts, load, read
from research_insights.relations import compare, select

ROOT = Path(__file__).resolve().parents[1]
ABSTRACT = ('We propose a world action model for robot manipulation. '
            'The model jointly predicts future video and actions. We test on LIBERO.')
A = Paper('2612.10001', 1, 'Joint video action prediction', ABSTRACT, date='2026-12-12', eligible=True)
B = replace(A, id='2612.10002', title='Predicting future actions', date='2026-12-19')
C = replace(A, id='2612.10003', date='2026-12-23')


class InsightTests(TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.parent = Path(d.name)
        self.site = self.parent / 'site'
        self.root = self.parent / 'input'
        self.db = self.parent / 'cache.sqlite'

    def put(self, base, path, data):
        file = base / path
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_bytes(encoded(data))

    def fixture(self, a=A, **updates):
        day = a.date
        row = dict(id=a.id, version=a.version, title=a.title, date=day, tags=['VLA'])
        self.put(self.site, 'library/index.json', dict(days=[dict(date=day)]))
        self.put(self.site, f'library/days/{day}.json', [row, row])
        self.put(self.site, f'library/records/{day}.json', [{**row, 'l1': {'contribution': 42}}])
        archive = dict(row, submitted_at='2026-12-11T01:00:00Z', updated_at='2026-12-11T01:00:00Z',
                       announcement_type='new', abstract=a.abstract, announcement_date=day,
                       collected_at=day+'T09:00:00Z', extra='PRIVATE')
        self.put(self.root, f'data/arxiv/{day}.json', dict(papers=[{**archive, **updates}]))
        return load(self.site, self.root)[0][a.id]

    def test_uniqueness_public_projection_and_source_dates(self):
        self.fixture()
        self.put(self.site, 'library/index.json', dict(days=[dict(date=A.date)], external_days=[B.date]))
        e = dict(id=A.id, discovered=B.date+'T04:00:00Z', libraryDay=A.date,
                 event=dict(source='hf', day='2026-12-17', at=B.date+'T05:00:00Z'),
                 brief='Later review', hidden='PRIVATE')
        f = dict(e, id=B.id, externalOnly=True, version=1, title=B.title, textDay=B.date)
        self.put(self.site, f'library/external/{B.date}.json', [e, e, f])
        self.put(self.site, f'library/external/text-{B.date}.json', {B.key: ABSTRACT})
        papers, _ = load(self.site, self.root)
        self.assertEqual(len(papers), 2)
        self.assertEqual(papers[A.id].date, A.date)
        self.assertEqual(papers[A.id].dates['HF 归属日'], '2026-12-17')
        self.assertTrue(papers[A.id].dates['HF 观测'].startswith(B.date))
        self.assertIn('source=fresh', papers[B.id].reader)
        self.assertFalse(papers[B.id].eligible)
        self.assertEqual(papers[A.id].level, '速览')
        self.assertNotIn('PRIVATE', str(papers))

    def test_title_only_missing_invalid_l1_and_abstract(self):
        paper = self.fixture(title='changed identity')
        self.assertEqual(paper.level, '题录')
        self.assertFalse(paper.eligible)
        self.assertFalse(features(paper)['routes'])
        self.assertIsNone(compare(features(A), features(paper)))

    def test_late_replacement_version_backfill_and_absent_time(self):
        self.assertTrue(self.fixture().eligible)
        for change in [dict(collected_at=B.date+'T01:00:00Z'), dict(updated_at=C.date+'T00:00:00Z'),
                       dict(submitted_at='invalid'), dict(announcement_type='replace')]:
            self.assertFalse(self.fixture(**change).eligible)
        self.assertFalse(self.fixture(replace(A, version=2)).eligible)
        self.put(self.root, f'library/records/{A.date}.json', [dict(id=A.id, version=1, backfill_only=True)])
        self.assertFalse(self.fixture().eligible)

    def test_mismatched_abstract_hash(self):
        self.put(self.root, f'library/records/{A.date}.json',
                 [dict(id=A.id, version=1, content_hashes=dict(abstract_sha256='changed'))])
        self.assertFalse(self.fixture().abstract)

    def test_legacy_and_v61_paragraphs_ignore_draft(self):
        old = '**Task**\n- goal\n**Core Idea**\n- idea\n<summary>Stage 1 完整分析</summary>\n**Task**\nwrong'
        self.assertEqual(excerpts(old), dict(question='goal', method='idea'))
        new = '#### 研究问题\n问\n#### 训练设置\n数据\n#### 实验结果\n结论\n<summary>研究局限</summary>\n待查'
        self.assertEqual(excerpts(new), dict(question='问', training='数据', evaluation='结论', limitations='待查'))
        self.assertFalse(excerpts('invalid response'))

    def report(self, paper, body):
        name = paper.key + '-' + sha256(body).hexdigest()[:16] + '.md'
        folder = self.site / 'library/reports'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(body)
        return replace(paper, report=name)

    def run_batch(self, *papers):
        with opened(self.db) as cache:
            facts, details, retrieve = analyze({p.id: p for p in papers}, self.site, cache)
            links = retrieve(facts)
            return cache.stats, facts, details, links

    def test_cache_reuse_idempotency_local_invalidation(self):
        start = self.run_batch(A, B)
        warm = self.run_batch(A, B)
        self.assertEqual(start[1:], warm[1:])
        self.assertEqual(warm[0], {'paper_hits': 2, 'pair_hits': 1})
        stats, facts, _, links = self.run_batch(A, B, C)
        self.assertEqual(stats['paper_misses'], 1)
        self.assertEqual(stats['pair_misses'], 2)
        self.assertIn(C.id, {r['id'] for r in links[A.id]})
        self.assertIn(C.id, topics_for(facts, {p.id: p for p in (A, B, C)}, {}, {})[0]['routes'][0]['ids'])
        for changed in [replace(C, version=2), replace(C, abstract=ABSTRACT+' Extra.'),
                        replace(C, screening=('model', 'new')), replace(C, protocol='updated'),
                        self.report(C, b'#### Core Idea\nold'), self.report(C, b'#### Core Idea\nnew')]:
            stats = self.run_batch(A, B, changed)[0]
            self.assertEqual(stats['paper_misses'], 1)
            self.assertEqual(stats['pair_hits'], 1)
        self.assertEqual(self.run_batch(A, replace(B, dates={'HF 观测': 'new'}))[0]['paper_hits'], 2)

    def test_interruption_and_corrupt_row(self):
        with self.assertRaises(RuntimeError), opened(self.db) as cache:
            cache.fetch('paper', 'k', lambda: 1)
            raise RuntimeError('interrupted')
        with opened(self.db) as cache:
            self.assertEqual(cache.fetch('paper', 'k', lambda: 2), 1)
            cache.db.execute("UPDATE results SET body=x'ff'")
            self.assertEqual(cache.fetch('paper', 'k', lambda: 2), 2)

    def test_reject_corrupt_or_traversing_report(self):
        paper = self.report(A, b'valid')
        (self.site / 'library/reports' / paper.report).write_text('bad')
        for bad in (paper, replace(A, report='../private'), replace(paper, version=2)):
            with self.assertRaises(ValueError):
                self.run_batch(bad)

    def test_editorial_note_version_report_quote_and_html_bindings(self):
        book = read(ROOT, 'research_insights/reading.json')
        key, entry = next(iter(book['papers'].items()))
        raw = Paper(key[:-2], 1, 'Title', entry['quote'], report=entry['report'])
        self.assertIn(raw.id, annotations(book, {raw.id: raw})[0])
        for changed in [replace(raw, version=2), replace(raw, report=''), replace(raw, abstract='changed')]:
            self.assertFalse(annotations(book, {changed.id: changed})[0])
        entry['html'] = 'https://example.org/'
        self.assertFalse(annotations(book, {raw.id: raw})[0])

    def test_no_title_tag_benchmark_or_backbone_only_match(self):
        for cue in ('Transformer LIBERO', 'World Model', 'Base model Qwen with memory', 'Agent'):
            a, b = [features(replace(A, abstract=cue+' '+text)) for text in
                    ('in robotic manipulation.', 'in a language agent.')]
            self.assertIsNone(compare(a, b))

    def test_negation_comparator_and_same_name(self):
        for phrase in ('We predict without teacher distillation.', 'We use no teacher distillation.',
                       'This memory-free policy retains no history.', 'We use teacher forcing.'):
            x = features(replace(A, title='Memory WAM', abstract='World action models enable robot control. '+phrase))
            self.assertFalse(x['routes'])
        x = features(replace(B, abstract='World action models jointly predict video and actions. We test task failures.'))
        self.assertNotIn('视频与动作联合生成', x['routes'])

    def test_planning_over_language_is_not_embodied_control(self):
        p = replace(A, title='A latent world model for planning over language',
                    abstract='Visual planning uses JEPA world models. We model derivation steps as actions.')
        self.assertEqual(features(p)['routes'], [])

    def test_action_conditioning_requires_forecast_evidence(self):
        for text in ('Training-only action-conditioned future alignment. We test in simulation.',
                     'We tested multiple interaction conditions in a video world model.',
                     'This narrative review discusses action-conditioned world models.'):
            x = features(replace(A, abstract='A JEPA for robot manipulation. ' + text))
            self.assertNotIn('模拟与反事实检验', x['routes'])
        quote = 'We train an action-conditioned world model to forecast depth.'
        x = features(replace(A, abstract='A policy for robot manipulation. ' + quote))
        self.assertEqual(x['support']['模拟与反事实检验'], quote)

    def test_avoided_sensors_are_not_shared_inputs(self):
        p = replace(A, abstract='Vision-based pose estimation approaches are vulnerable to occlusion. '
                    'We use proprioception without external tactile sensing and without force feedback.')
        self.assertFalse({'姿态恢复', '触觉融合', '接触力信号'}.intersection(features(p)['aspects']))

    def test_directionless_degree_cap_and_unequal_protocol(self):
        link = compare(features(A), features(B))
        self.assertIn('LIBERO', link['caution'])
        edges = select({('a', k): link for k in 'bcdefg'})
        self.assertEqual(len(edges['a']), 4)
        for r in edges['a']:
            self.assertEqual(edges[r['id']][0]['id'], 'a')
            self.assertNotIn('继承', r['reason'])

    def test_time_filter_applies_before_candidates(self):
        papers = {p.id: p for p in (A, B, C)}
        facts = {k: features(p) for k, p in papers.items()}
        observed = []
        weeks = weekly([A.date, '2026-12-13', B.date, C.date], papers, [], facts,
                       lambda pool: observed.append(set(pool)) or {})
        self.assertEqual(observed, [set(papers), {A.id}])
        self.assertFalse(weeks[1]['items'])
        self.assertEqual(weekly([], {}, [], {}, None), [])
        self.assertFalse(weekly([A.date], {A.id: A}, [], facts, None)[0]['items'])

    def test_known_backfill_not_used_as_weekly_comparison(self):
        pair = dict(a=C.id, b=A.id, title='contrast', difference='change', caution='limits', followup='question')
        for a, expected in ((A, 1), (replace(A, eligible=False), 0)):
            papers = {p.id: p for p in (a, B, C)}
            weeks = weekly([a.date, B.date, C.date], papers, [pair], papers, lambda pool: {})
            self.assertEqual(len(weeks[0]['items']), expected)

    def test_staging_and_cache_isolation(self):
        self.fixture()
        with self.assertRaises(ValueError):
            publish(self.site, ROOT, self.site / 'cache.db')
        with patch('research_insights.build.project', side_effect=ValueError), self.assertRaises(ValueError):
            publish(self.site, ROOT)
        self.assertNotIn('insights', read(self.site, 'library/index.json'))
        self.assertFalse((self.site / 'insights').exists())

    def test_empty_projection_no_private_input(self):
        self.put(self.site, 'library/index.json', {'days': []})
        self.put(self.site, 'library/records/unlisted.json', {'data': 'PRIVATE'})
        stats = publish(self.site, ROOT, self.db)
        self.assertEqual(stats['papers'], 0)
        self.assertTrue(read(self.site, 'library/index.json')['insights'])
        self.assertNotIn('PRIVATE', str(read(self.site, 'insights/index.json')))
