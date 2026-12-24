"""Synthetic edge cases for the selector protocol. Real-corpus replay is separate."""
from copy import deepcopy
from dataclasses import replace
from unittest import TestCase

from research_insights.cache import opened
from research_insights.memory import Paper
from research_insights.synthesis import generate, select_option, validate, verify_side
from research_eval.automation import unique


class ComparisonTests(TestCase):
    def setUp(self):
        self.a, self.b = '2612.11111', '2612.22222'
        self.ps = {k: Paper(k, 1, 'study', date=day, report=k+'v1-example.md', eligible=True)
                   for k,day in [(self.a,'2026-12-16'), (self.b,'2026-12-10')]}
        self.facts = {k:dict(routes=['history']) for k in self.ps}
        self.details = {}
        for k, sentence in zip(self.ps, ['使用门控更新记忆，接收 GRU 的历史状态。', '多个关键帧保存在固定预算的多模态 slots。']):
            base = dict(number=1, blocks=['b000001'], role='报告转述')
            self.details[k] = dict(sections={
                'technique': [dict(base, text=sentence)],
                'evaluation': [dict(base, text='实验记录', experiment={'基准':'RMBench','指标':'通过率','比较条件':'100 次'})],
            })

    def run_with(self, cache, **kwargs):
        return generate(self.ps, self.facts, self.details, [], cache, **kwargs)

    def test_happy_path_and_cache(self):
        with opened() as c:
            self.assertEqual(self.run_with(c), self.run_with(c))
            self.assertEqual(c.stats['analysis_hits'], 1)
            self.ps[self.b] = replace(self.ps[self.b], report='other.md')
            self.run_with(c)
            self.assertEqual(c.stats['analysis_misses'], 2)
            self.run_with(c, engine='local-v2')
            self.assertEqual(c.stats['analysis_misses'], 3)
            self.assertFalse(generate(self.ps, self.facts, self.details, [dict(a=self.b,b=self.a)],c))

    def test_reject_invalid_output_and_retry(self):
        with opened() as c:
            for i, output in enumerate([{}, 'bad', None, {'request':'stale','selected':None}]):
                self.assertFalse(self.run_with(c, selector=lambda _:output, engine=str(i)))
            def unknown(data):
                return dict(request=data['request'], selected='unknown')
            self.assertFalse(self.run_with(c,selector=unknown, engine='try'))
            self.assertTrue(self.run_with(c,selector=select_option, engine='try'))
            self.assertEqual(c.stats['rejected'],5)
            self.assertRaises(ValueError, unique, [('a',1),('a',2)])

    def test_respondent_cannot_modify_evidence_or_add_claims(self):
        def tamper(data):
            data['options'][0]['a']['method']['quote'] = 'bad'
            return select_option(data)
        def extra(data):
            return dict(select_option(data), claim='bad')
        with opened() as c:
            result = self.run_with(c,selector=tamper, engine='x')
            self.assertNotIn("bad", str(result))
            self.assertFalse(self.run_with(c,selector=extra, engine='y'))
            self.assertFalse(self.run_with(c,selector=lambda d:dict(request=d['request'], selected=None),engine='z'))

    def test_experiment_and_method_validation(self):
        with opened() as c:
            original = self.run_with(c)[0]['evidence'][0]
        for key in ('method','protocol','paper','test','report','result','partial'):
            side = deepcopy(original)
            if key == 'method':
                side[key]['quote'] += 'not in paper'
            elif key == 'protocol':
                side[key]['基准'] = 'other'
            else:
                side[key] = 'other'
            with self.assertRaises(ValueError):
                verify_side(side, self.ps[self.a], self.details[self.a], 'memory')

    def test_abstain_without_method_or_comparable_evidence(self):
        for field in ['technique','evaluation']:
            groups = self.details[self.a]['sections']
            self.assertTrue(groups[field])
            prior = groups[field][0]['blocks']
            groups[field][0]['blocks'] = []
            with opened() as c:
                self.assertFalse(self.run_with(c))
            groups[field][0]['blocks'] = prior
        self.ps[self.a] = replace(self.ps[self.a], eligible=False)
        with opened() as c:
            self.assertFalse(self.run_with(c))
