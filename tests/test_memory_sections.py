from dataclasses import replace
from unittest import TestCase

from research_insights.memory import Paper, extract, excerpts, reuse_briefs
from research_insights.sections import sections


class MemoryTests(TestCase):
    def test_multiple_sections_and_evidence(self):
        body = """#### 技术方法
第一段

第二段
#### 训练设置
只训练策略
#### 实验结果
- 结果甲
- 结果乙
<summary>研究局限</summary>
- 作者说明 · 训练范围
- 分析 · 不可外推
<summary>原文证据（编号仅供定位）</summary>
- 技术方法 1 · [b000001](https://arxiv.org/html/2612.12345v1#S2)
- 技术方法 2 · [b000002](https://arxiv.org/html/2612.12345v2#S2)
- 实验结果 1 · b000003
- 实验结果 2 · b000004
- 研究局限 1 · b000005
- 研究局限 2 · b000006"""
        data = [dict(text='结果甲', blocks=['b000003'], fields={'基准': 'sim'}),
                dict(text='结果乙', blocks=['b000008'], fields={'基准': 'other'})]
        groups, anchors = sections(body, '2612.12345v1', data)
        self.assertEqual(anchors, {'b000001': 'S2'})
        self.assertEqual(excerpts(body)['technique'], '第一段\n\n第二段')
        self.assertEqual(groups['evaluation'][0]['experiment']['基准'], 'sim')
        self.assertNotIn('experiment', groups['evaluation'][1])
        self.assertEqual([r['role'] for r in groups['limitations']], ['作者说明', '报告分析'])
        self.assertEqual(groups['training'][0]['role'], '未核实')

    def test_narrative_result_does_not_create_an_empty_experiment(self):
        body = '''#### 实验结果
- 分组结果只见原文叙述。
<summary>原文证据（编号仅供定位）</summary>
- 实验结果 1 · b000008'''
        fields = [dict(text='分组结果只见原文叙述。', blocks=['b000008'], fields={})]
        groups, _ = sections(body, results=fields)
        row = groups['evaluation'][0]
        self.assertEqual(row['text'], fields[0]['text'])
        self.assertNotIn('experiment', row)

    def test_editorial_numbers_and_scoped_limitations(self):
        md = """**Methods**
- more than one
**Benchmark**
- held out
**Results**
- first
<summary>其余结果</summary>
- second
<summary>编辑条目与原文证据</summary>
- Results 2 → results:07 → b000004
<summary>方法与实验原文抽查（按 Stage 1 编号）</summary>
- Results 2 · b000052
<summary>Stage 1 完整分析</summary>
**Methods**
- earlier
**Limitations**
- **作者说明** 范围
**Inspiration**
- ignored
- **Limitations 1** 〔b000008〕"""
        groups, _ = sections(md)
        self.assertEqual(groups['testing'][0]['text'], 'held out')
        self.assertEqual(groups['evaluation'][1]['blocks'], ['b000004'])
        self.assertEqual(len(groups['technique']), 1)
        self.assertEqual(groups['limitations'][0]['stage'], 'Stage 1')
        self.assertEqual(groups['limitations'][0]['blocks'], ['b000008'])
        self.assertNotIn('inspiration', groups)

    def test_v2_issue_and_version(self):
        p = Paper('2612.12345', 1, 'title', 'abstract', brief='研究问题\n核心思路')
        v2 = dict(research_question='研究问题', core_idea='核心思路', secret='unused')
        row = dict(snapshot='2026-12-21', discovered='2026-12-21T12:00:00Z', discoveryOnly=True,
                   issue_brief=dict(v2, source='brief'), brief=p.brief)
        reuse_briefs(p, [dict(row, checkVersion=True), dict(row, version=2)])
        self.assertFalse(p.issues)
        reuse_briefs(p, [row])
        self.assertIn('2026-12-22', p.issues)
        self.assertEqual(extract(p, None)['summary'], p.brief)
        original = p.fingerprint()
        reuse_briefs(p, [dict(row, brief_sections=v2)])
        self.assertFalse(p.issues)
        self.assertNotIn('secret', p.brief_sections)
        self.assertEqual(extract(p, None)['method'], '核心思路')
        self.assertNotEqual(original, p.fingerprint())
        p = replace(p, brief='', brief_sections={}, issues={})
        reuse_briefs(p, [dict(row, issue_brief=dict(v2, source='abstract'))])
        self.assertEqual(p.level, '摘要')
        self.assertEqual(p.issues['2026-12-22']['source'], 'abstract')
        self.assertFalse(extract(p, None)['method'])
