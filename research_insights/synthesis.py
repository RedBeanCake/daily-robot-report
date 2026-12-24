"""Build evidence-bound contrasts from L2, independently of the four-neighbor graph.

A selector can only choose a complete pair of cited passages, never write public claims.
"""
from collections import defaultdict
from copy import deepcopy
from itertools import product
from pathlib import Path
import re

from .cache import revision
from .memory import digest

PROMPT = Path(__file__).with_name('comparison-prompt.md').read_text(encoding='utf-8')
ENGINE = 'local-extractive-v1'

# Each cue must occur in a *method* entry with original evidence. These are
# comparison dimensions, not per-paper assignments or a new retrieval graph.
AXES = {
    'memory': (
        '过去的信息通过什么接口影响下一步动作？',
        '固定可见帧数和写入预算，分别遮挡物体和重复操作步骤，检查错误来自证据丢失还是进度更新。',
        {
            '原生 KV 写入': r'写.{0,12}(?:native )?KV|写入.{0,10}键值',
            '多模态记忆槽': r'多模态 slots?|memory slots?|记忆槽',
            '门控或循环更新': r'GRU|门控.{0,15}(更新|修正)|recurrent state',
            '稀疏关键帧': r'选择.{0,8}关键帧|关键帧.{0,10}筛选|keyframe selection',
            '体素记忆': r'体素.{0,8}(记忆|网格|更新)|voxel grid',
            '锚帧与动态表征': r'锚帧.{0,24}(动态|区间)',
            '历史特征检索': r'检索.{0,15}(历史|记忆|特征)|从.{0,8}记忆.{0,8}检索',
        }),
    'horizon': (
        '下一次观测或重规划由什么触发？',
        '在相同控制频率下随机改变目标位置，记录首次纠正的延迟和已执行的错误动作数。',
        {
            '动作段长度选择': r'(?:执行|选择|预测|自适应).{0,16}(?:前缀长度|执行长度|动作段长度|execution horizon)',
            '异步执行': r'异步(?:执行|推理|并行|采样)|asynchronous (?:execution|inference)',
            '基于偏差的重规划': r'(?:残差|偏差|误差|停滞).{0,24}(?:阈值|重规划|重新规划)',
            '执行时刻预测': r'预测.{0,12}执行时刻|forecast.{0,15}horizon',
        }),
    'planning': (
        '规划器如何把未来预测变成候选动作？',
        '统一起点、目标和前向预算，比较规划误差与真实执行误差，额外报告停滞后的恢复率。',
        {
            '交叉熵搜索': r'\bCEM\b|交叉熵方法',
            '扩散路径采样': r'diffusion planner|扩散规划|扩散.{0,14}(轨迹|路径)',
            '价值引导': r'价值函数|value function|价值网络',
            '分段轨迹优化': r'multiple shooting|多重射击|多段射击',
            '梯度优化': r'梯度下降|梯度优化|反向传播.{0,12}动作',
        }),
    'sampling': (
        '减少动作去噪步骤时，训练和采样分别改了什么？',
        '固定初始噪声、动作段长度和执行前缀，拆开比较训练开销、首次响应和稳定期闭环成功率。',
        {
            '动作回归损失': r'动作损失.{0,20}L1|L1.{0,12}(动作|回归)|直接回归.{0,12}动作',
            '单步积分': r'一次 Euler|单步 Euler|一步 Euler|one.step Euler',
            '固定噪声': r'固定动作噪声|固定.{0,10}高斯噪声',
            '跨周期并行去噪': r'并行.{0,16}(?:去噪|噪声层|噪声阶段)|去噪流水线',
            '蒸馏目标': r'一致性蒸馏|蒸馏损失|distillation loss',
            '起始分布调整': r'初始噪声.{0,12}(?:偏移|平移|混合)|噪声起点',
        }),
    'touch': (
        '接触信息来自实际测量还是几何推演？',
        '在相同物体和相机条件下，分别扰动接触位置与材料刚度，检查传感延迟和几何误差。',
        {
            '合成触觉': r'伪触觉|合成触觉|渲染.{0,12}触觉',
            '实时触觉观测': r'实时指尖图像|实时触觉|触觉传感器采集|触觉图像输入',
            '力矩反馈': r'腕部力|力矩传感器|六维力|wrench feedback',
        }),
    'future': (
        '模型用什么信号表示未来？',
        '固定训练轨迹和下游控制器，逐项去掉监督信号，检查部署时是否仍需生成未来表征。',
        {
            '深度监督': r'深度监督|深度预测|预测.{0,10}深度图|depth prediction',
            '三维点图': r'三维点图|3D 点图|point ?maps?',
            '视觉特征目标': r'对齐.{0,12}DINO|DINO.{0,10}(?:目标|监督|特征)',
            '未来潜表示': r'预测.{0,12}(?:视频 latent|未来 latent|视频潜变量)|视频 latent.{0,14}去噪',
            '状态残差': r'预测.{0,12}(?:残差|状态差分|变化量)',
        }),
    'tokens': (
        '哪些视觉证据会在动作生成之前被保留？',
        '匹配保留率和端到端延迟，检查小物体遮挡与动作段末端的任务表现。',
        {
            '按进度筛选': r'子任务进度|当前子任务|progress score',
            '跨步汇总': r'每个动作步|逐步重要性|跨动作步|未来动作步',
            '多样性选择': r'多样性|diversity',
            '编码先验': r'编码先验|编码长度|编码率',
        }),
}
NEGATIVE = re.compile(r'已有工作|现有方法|作为基线|对比方法|消融中|不再使用|无需使用|不使用|不依赖|并未采用|未采用|去掉|替代了|without ', re.I)
RULES = {name: [(label, re.compile(pattern, re.I)) for label, pattern in rules.items()]
         for name, (_, _, rules) in AXES.items()}


def traces(sections):
    """Choose one supporting sentence per mechanism, retaining its report ordinal."""
    signals = defaultdict(dict)
    for entry in sections.get('technique', []):
        if not entry['blocks'] or entry['role'] != '报告转述':
            continue
        sentences = re.split(r'(?<=[。！？])', entry['text'])
        for i, sentence in enumerate(sentences):
            sentence = sentence.strip()
            if not 12 <= len(sentence) <= 260 or NEGATIVE.search(sentence):
                continue
            for axis, patterns in RULES.items():
                for label, pattern in patterns:
                    if pattern.search(sentence):
                        quote = sentence
                        # Short topic sentences often introduce the actual mechanism in the next sentence.
                        if len(sentence) < 55 and i+1 < len(sentences):
                            longer = (sentences[i] + sentences[i+1]).strip()
                            if len(longer) <= 260 and not NEGATIVE.search(longer):
                                quote = longer
                        signals[axis].setdefault(label, dict(label=label, quote=quote, number=entry['number']))
    return dict(signals)


def observations(sections):
    """Never compare a bare number, an inferred benchmark, or an ungrounded placeholder."""
    return [r for r in sections.get('evaluation', []) if r['blocks'] and r['role'] == '报告转述'
            and all(r.get('experiment', {}).get(k) for k in ('基准', '指标', '比较条件'))]


def normalized(value):
    return ' '.join(value.lower().split())


def make_side(paper, signal, observation):
    return dict(paper=paper.key, report=paper.report, method=signal, test=observation['number'],
                result=observation['text'], partial=paper.partial,
                protocol={k: observation['experiment'][k] for k in ('基准', '指标', '比较条件')})


def options(a, b, axis, signals, tests, papers):
    def rank(pair):
        x, y = (v['experiment'] for v in pair)
        return (normalized(x['基准']) == normalized(y['基准']),
                normalized(x['指标']) == normalized(y['指标']))
    pair = max(product(tests[a], tests[b]), key=rank)
    left, right = signals[a][axis], signals[b][axis]
    choices = []
    # SQLite JSON keys are lexically sorted. Passage order must also survive cache hits.
    def ordered(rows):
        return sorted(rows.values(), key=lambda item: (item['number'], item['label']))
    for x, y in product(ordered(left), ordered(right)):
        if x['label'] in right or y['label'] in left or x['quote'] == y['quote']:
            continue
        value = dict(axis=axis, a=make_side(papers[a], x, pair[0]), b=make_side(papers[b], y, pair[1]))
        choices.append(dict(value, id=digest(value)[:16]))
    return choices[:4]


def request(choices, engine):
    payload = dict(prompt=PROMPT, engine=engine, question=AXES[choices[0]['axis']][0], options=choices)
    return dict(payload, request=digest(payload))


def select_option(payload):
    """Local fallback. Inputs are already ordered by axis specificity and passage order."""
    return dict(request=payload['request'], selected=payload['options'][0]['id'])


def validate(payload, response):
    if (type(response) is not dict or set(response) != {'request', 'selected'}
            or response['request'] != payload['request']):
        raise ValueError('Unbound comparison response')
    if response['selected'] is None:
        return None
    for choice in payload['options']:
        if choice['id'] == response['selected']:
            return choice
    raise ValueError('Unknown evidence selection')


def verify_side(side, paper, detail, axis):
    """Bind a result to the current version, report, method sentence and test protocol."""
    if not paper.report or side['paper'] != paper.key or side['report'] != paper.report:
        raise ValueError('Stale report')
    groups = detail['sections']
    signal = side['method']
    expected = traces(groups).get(axis, {}).get(signal['label'])
    if expected != signal:
        raise ValueError('Missing method evidence')
    if not any(row['number'] == side['test'] and make_side(paper, signal, row) == side
               for row in observations(groups)):
        raise ValueError('Missing experiment evidence')


def render(choice, papers, details, engine, key):
    axis = choice['axis']
    title, followup, _ = AXES[axis]
    left, right = choice['a'], choice['b']
    a, b = [v['paper'].split('v')[0] for v in (left, right)]
    if a == b:
        raise ValueError('Self comparison')
    for pid, side in [(a, left), (b, right)]:
        verify_side(side, papers[pid], details[pid], axis)
    x, y = left['protocol'], right['protocol']
    same = normalized(x['基准']) == normalized(y['基准'])
    prefix = '两侧记录均列出 ' + x['基准'] if same else '所取实验分别为 ' + x['基准'] + ' 与 ' + y['基准']
    if normalized(x['指标']) != normalized(y['指标']):
        prefix += '，指标分别标为 ' + x['指标'] + ' 与 ' + y['指标']
    if same and normalized(x['比较条件']) != normalized(y['比较条件']):
        prefix += '。两侧记录的比较条件表述不同，请逐项核对'
    caution = prefix + '。所选实验用于定位评测范围，尚未核实相同的训练预算、任务划分或针对该机制的消融，不能直接排名。'
    difference = 'A 的方法段涉及' + left['method']['label'] + '，B 涉及' + right['method']['label'] + '。'
    return dict(key=key, a=a, b=b, axis=axis, title=title, difference=difference, caution=caution,
                followup=followup, engine=engine, evidence=[left, right])


def generate(papers, facts, details, pairs, cache, *, selector=select_option, engine=ENGINE, limit=3):
    """Bounded daily selection. Avoid duplicate editorial pairs and ignore review labels."""
    if selector is not select_option and engine == ENGINE:
        raise ValueError('Provide a distinct, versioned selector name')
    rev = revision('synthesis', 'sections')
    prior = defaultdict(list)
    selected, signals, tests = [], {}, {}
    excluded = {frozenset((p['a'],p['b'])) for p in pairs}
    days, indexed = defaultdict(list), {}
    for k, paper in sorted(papers.items()):
        if not paper.eligible or not paper.report or not details[k].get('sections'):
            continue
        groups = details[k]['sections']
        index_key = digest([rev, paper.key, paper.report, groups])
        # Re-use even negative decisions on unchanged papers.
        signals[k], tests[k] = cache.fetch('signals', index_key, lambda: [traces(groups), observations(groups)])
        if signals[k] and tests[k]:
            days[paper.date].append(k)
            indexed[k] = index_key
    for day, ids in sorted(days.items()):
        pool = []
        for a in ids:
            for axis in signals[a]:
                for b in reversed(prior[axis][-64:]):
                    if frozenset((a, b)) in excluded:
                        continue
                    common = set(facts[a]['routes']) & set(facts[b]['routes'])
                    if not common:
                        continue
                    choices = options(a, b, axis, signals, tests, papers)
                    if not choices:
                        continue
                    x, y = (choices[0][k]['protocol'] for k in ('a','b'))
                    score = (normalized(x['基准']) == normalized(y['基准']), len(common),
                             normalized(x['指标']) == normalized(y['指标']), papers[b].date)
                    pool.append((score, a, b, axis, choices))
                prior[axis].append(a)
        used, axes = set(), set()
        attempts = 0
        for _, a, b, axis, choices in sorted(pool, key=lambda x: x[:4], reverse=True):
            if a in used or b in used or axis in axes:
                continue
            if attempts >= limit * 2:
                break
            attempts += 1
            payload = request(choices, engine)
            key = digest([payload['request'], indexed[a], indexed[b]])
            def choose():
                result = selector(deepcopy(payload))
                validate(payload, result)
                return result
            try:
                choice = validate(payload, cache.fetch('analysis', key, choose))
            except ValueError:
                cache.stats['rejected'] += 1
                continue
            if choice:
                item = render(choice, papers, details, engine, key)
                item['common'] = '两篇均被归入' + '、'.join(sorted(set(facts[a]['routes']) & set(facts[b]['routes']))) + '。以下对照只覆盖选取的方法段。'
                selected.append(item)
                axes.add(axis)
                used.update([a,b])
            if len(axes) >= limit:
                break
    return selected
