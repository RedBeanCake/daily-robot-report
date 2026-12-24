from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from research_insights.build import weekly
from research_insights.history import capture, choose, difference, main, periods, records
from research_insights.memory import Paper, digest, encoded

A, B = '2612.10001', '2612.10002'
MONDAY = '2026-12-21'
WEEK = ('calendar', MONDAY)
TOPIC = ('topics', 'world')


class HistoryTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.site = Path(folder.name) / 'site'
        self.archive = self.site.parent / 'archive'
        self.folder = self.site / 'insights'
        self.folder.mkdir(parents=True)
        (self.site / 'library/reports').mkdir(parents=True)
        self.publish()

    def publish(self, version=1, idea='原判断', body=b'v1 report', newer_week=False):
        papers = {}
        for pid, day, v in [(A, '2026-12-23', version), (B, '2026-12-15', 1)]:
            report = ''
            if pid == A:
                report = f'{pid}v{v}-{sha256(body).hexdigest()[:16]}.md'
                (self.site / 'library/reports' / report).write_bytes(body)
            detail = dict(source='作者摘要', locator='Abstract', report=report, quote='Source.',
                          method=idea if pid == A else 'baseline', hidden='PRIVATE')
            shard = {pid: detail}
            name = sha256(pid.encode()).hexdigest()[:2] + '-' + digest(shard)[:16] + '.json'
            (self.folder / name).write_bytes(encoded(shard))
            papers[pid] = dict(id=pid, version=v, title='paper ' + pid, date=day,
                               level='L2' if report else '摘要', shard=name)
        pair = dict(a=A, b=B, title='对照', change=idea, difference=idea, caution='限制', followup='问题')
        week = dict(start=MONDAY, end='2026-12-23', coverage='2 个公告日',
                    items=[dict(pair, analysis=dict(pair, key='bound'))] if version == 1 else [])
        if newer_week:
            week = dict(start='2027-01-18', end='2027-01-20', items=[], coverage='新周')
        route = dict(name='动作', mechanism='预测', limit='范围', ids=[A, B] if version == 1 else [B])
        reading = [dict(id=A, why=idea), dict(id=B, why='对照')] if version == 1 else []
        topic = dict(id='world', title='世界', description='专题', question='问题',
                     routes=[route], reading=reading)
        rolling = dict(week, start='2027-01-14' if newer_week else '2026-12-17')
        self.index = dict(schema=1, asOf=week['end'], papers=papers, calendar=[week],
                          weeks=[rolling], topics=[topic], hidden='PRIVATE',
                          comparisons=[pair] if version == 1 else [], analyses=[])
        self.save()

    def save(self):
        (self.folder / 'index.json').write_bytes(encoded(self.index))

    def cli(self, *args):
        output = StringIO()
        with patch('sys.argv', ['history', '--archive', str(self.archive), *args]), redirect_stdout(output):
            main()
        return output.getvalue()

    def test_utc_calendar_boundaries_gaps_and_year_roll(self):
        self.assertEqual(list(periods([])), [])
        self.assertEqual(list(periods(['2027-01-04', '2026-12-23'])),
                         [('2027-01-04', '2027-01-04'), ('2026-12-28', '2027-01-03'),
                          (MONDAY, '2026-12-27')])
        self.assertEqual(list(periods(['2027-01-03'])), [('2026-12-28', '2027-01-03')])
        self.assertEqual(len(list(periods(['2026-11-01', MONDAY]))), 4)

    def test_calendar_candidates_are_cut_off_at_each_period_before_selection(self):
        days = ['2026-12-15', '2026-12-16', MONDAY, '2026-12-23']
        papers = {pid: Paper(pid, 1, pid, date=day, eligible=True)
                  for pid, day in ((A, days[-1]), (B, days[0]))}
        observed = []

        def retrieve(pool):
            observed.append(set(pool))
            return {}

        fixed = weekly(days, papers, [], papers, retrieve, fixed=True)
        self.assertEqual(observed, [{A, B}, {B}])
        self.assertEqual([w['start'] for w in fixed], [MONDAY, '2026-12-14'])
        rolling = weekly(days, papers, [], papers, retrieve)
        self.assertEqual(rolling[0]['start'], '2026-12-17')
        self.assertEqual(fixed[0]['end'], rolling[0]['end'])

    def test_idempotent_read_only_replay_and_later_judgment(self):
        first = capture(self.site, self.archive)
        path, = self.archive.glob('*.json')
        original = path.read_bytes()
        self.assertFalse(path.stat().st_mode & 0o222)
        self.assertNotIn(b'PRIVATE', original)
        self.assertNotIn(b'v1 report', original)
        self.assertEqual(capture(self.site, self.archive), first)
        self.publish(idea='新解释', body=b'revised report')
        second = capture(self.site, self.archive)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(second['previous'], first['sha256'])
        self.assertEqual(choose(self.archive, 'first', WEEK), first)
        self.assertEqual(choose(self.archive, 'latest', WEEK), second)
        self.assertEqual(choose(self.archive, '1'), first)
        with self.assertRaises(ValueError):
            difference(second, first)
        self.assertIn('原判断', self.cli('show', 'first', '--topic', 'world'))
        paths = {d['path'] for d in difference(first, second, WEEK)['changes']}
        self.assertIn(('papers', A, 'report'), paths)
        self.assertIn(('calendar', MONDAY, 'items', A+'/'+B, 'analysis', 'change'), paths)
        steps = difference(first, second, TOPIC)['changes']
        self.assertIn(dict(path=('topics', 'world', 'reading', A, 'why'),
                           before='原判断', after='新解释'), steps)

    def test_version_change_removes_judgment_without_overwriting_evidence(self):
        first = capture(self.site, self.archive)
        self.publish(version=2, idea='新证据')
        later = capture(self.site, self.archive)
        diff = difference(first, later, WEEK)
        self.assertIn(dict(path=('papers', A, 'version'), before=1, after=2), diff['changes'])
        self.assertIn(dict(path=('topics', 'world', 'routes', '动作', 'ids'), before=[A, B], after=[B]),
                      difference(first, later, TOPIC)['changes'])
        self.assertEqual(first['snapshot']['calendar'][MONDAY]['items'][0]['change'], '原判断')
        self.assertFalse(later['snapshot']['calendar'][MONDAY]['items'])

    def test_expired_week_preserves_old_report_and_tracks_new_evidence(self):
        self.cli('capture', str(self.site))
        self.publish(version=2, newer_week=True)
        self.cli('capture', str(self.site))
        (self.folder / 'index.json').unlink()  # Offline replay must not reopen the live site.
        self.assertIn('#2', self.cli('list'))
        self.assertIn('原判断', self.cli('show', '--week', MONDAY))
        self.assertIn('新周', self.cli('show', 'latest'))
        changes = json.loads(self.cli('diff', 'first', '--week', MONDAY, '--json'))
        self.assertEqual(changes['absentWeeks'], [MONDAY])
        self.assertIn(dict(path=['papers', A, 'version'], before=1, after=2), changes['changes'])
        self.assertIn('已不在当前周报', self.cli('diff', '1', '2', '--week', MONDAY))
        self.assertNotIn('新周', self.cli('show', '1', '--topic', 'world', '--json'))

    def test_rolling_and_calendar_have_distinct_keys_and_independent_evidence(self):
        first = capture(self.site, self.archive)
        day = '2026-12-23'
        self.index['weeks'][0]['items'] = []
        self.save()
        second = capture(self.site, self.archive)
        self.assertFalse(difference(first, second, WEEK)['changes'])
        self.assertIn('原判断', self.cli('show', 'first', '--rolling', day))
        self.assertNotIn('原判断', self.cli('show', 'latest', '--rolling', day))
        self.assertIn('rolling', self.cli('diff', 'first', '--rolling', day))
        self.publish(newer_week=True)
        last = capture(self.site, self.archive)
        self.assertEqual(difference(first, last)['absentRolling'], [day])
        self.assertIn(day, first['snapshot']['rolling'])

    def test_reject_unsafe_paths_missing_calendar_stale_report_and_corrupt_shard(self):
        alias = self.site.parent / 'alias'
        alias.symlink_to(self.site, target_is_directory=True)
        for archive in (self.site / 'history', self.site.parent, alias / 'history', Path(__file__).resolve().parents[1] / 'history'):
            with self.assertRaises(ValueError):
                capture(self.site, archive)
        self.index.pop('calendar')
        self.save()
        with self.assertRaises(ValueError):
            capture(self.site, self.archive)
        self.publish()
        path = self.folder / self.index['papers'][A]['shard']
        path.write_text('{}')
        with self.assertRaises(ValueError):
            capture(self.site, self.archive)
        self.publish()
        next((self.site / 'library/reports').iterdir()).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            capture(self.site, self.archive)
        self.assertFalse(self.archive.exists())

    def test_reject_rolling_week_late_and_replaced_papers(self):
        for key, value in [('date', '2026-12-24'), ('version', 2)]:
            self.publish()
            self.index['papers'][B][key] = value
            self.save()
            with self.assertRaises(ValueError):
                capture(self.site, self.archive)
        self.publish()
        self.index['calendar'][0]['start'] = '2026-12-17'
        self.save()
        with self.assertRaises(ValueError):
            capture(self.site, self.archive)

    def test_gap_tampering_or_concurrent_write_cannot_silently_replace_history(self):
        capture(self.site, self.archive)
        self.publish(idea='第二条')
        with patch('pathlib.Path.hardlink_to', side_effect=FileExistsError), self.assertRaises(FileExistsError):
            capture(self.site, self.archive)
        self.assertEqual(len(list(records(self.archive))), 1)
        capture(self.site, self.archive)
        first, _ = sorted(self.archive.glob('*.json'))
        saved = first.read_bytes()
        first.unlink()
        with self.assertRaises(ValueError):
            list(records(self.archive))
        first.write_bytes(saved.replace(b'Source.', b'Altered.'))
        with self.assertRaises(ValueError):
            capture(self.site, self.archive)
