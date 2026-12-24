"""Bounded inverted-index retrieval and corpus-independent pair decisions."""
from collections import defaultdict
from math import log, sqrt
from heapq import nlargest

LIMIT = 16
BRIDGES = {'视觉令牌压缩', '视动空间编码', '动作起点分布', '模拟失败保真'}
SPECIFIC = BRIDGES | {'逆动力学', '姿态恢复'}
GENERIC = {'长时任务', '人类示范迁移', '少步生成', '仿真迁移', '跨本体迁移', '几何条件'}
BROAD = {'第一视角', '具身策略'}


def candidates(features):
    """Rebuild light postings for changed document frequencies, cache heavy comparisons."""
    by_term = defaultdict(list)
    by_role = defaultdict(list)
    for pid, x in sorted(features.items()):
        for term in x['terms']:
            by_term[term].append(pid)
        for role in x['routes'] + x['aspects']:
            if role not in GENERIC:
                by_role[role].append(pid)
    n = len(features)
    for pid, x in sorted(features.items()):
        if not x['quote'] or not (x['routes'] or set(x['aspects']) - GENERIC):
            continue
        votes = defaultdict(float)
        for role in x['routes'] + x['aspects']:
            peers = by_role[role]
            if len(peers) <= 400:
                for other in peers:
                    votes[other] += 50 if role in BRIDGES else 20 if role in x['routes'] else 10
        # Rare-term fallback for oversize role postings. Cap work per incoming document.
        terms = [(log(1 + n / len(by_term[t])) * min(3, tf), t) for t, tf in x['terms'].items()
                 if 1 < len(by_term[t]) <= min(100, max(10, n // 10))]
        for weight, term in nlargest(18, terms):
            for other in by_term[term]:
                votes[other] += weight
        votes.pop(pid, None)
        for other in sorted(votes, key=lambda k: (-votes[k], k))[:LIMIT]:
            yield tuple(sorted((pid, other)))


def shared(x, y, field):
    return sorted(set(x[field]).intersection(y[field]))


def similarity(x, y):
    # No collection statistics in the durable score. Changes to C cannot invalidate A–B.
    tx, ty = x['terms'], y['terms']
    overlap = sorted(tx.keys() & ty.keys())
    return sum(sqrt(tx[w]*ty[w]) for w in overlap) / sqrt(max(1, sum(tx.values()) * sum(ty.values())))


QUESTIONS = {
    '策略的历史状态': '对照历史写入时机，以及动作分支读取的是画面还是任务状态。',
    '操作中的状态保持': '分别检查线索被遮挡或任务阶段重复时，策略如何更新状态。',
    '导航轨迹与空间线索': '比较地图、视觉记录与实际执行路径如何参与下一次选路。',
    '潜空间动力学': '检查模型预测完整状态还是变化量，动作在训练时是否有足够变化。',
    '闭环规划与搜索': '比较候选动作从哪里来，模型如何判分，何时能靠执行反馈纠错。',
    '视频与动作联合生成': '核对未来视频与控制指令各自的去噪顺序，以及新观测何时接入。',
    '动作的视觉编码': '追踪像素到关节或末端位姿的解码步骤，单独核算表征损失。',
    '动作去噪提速': '对照采样初态、额外训练和执行前缀，检查一次前向包含多少候选。',
    '未来特征与动作预测': '区分预测特征直接参与动作计算，还是只提供训练损失。',
    '视觉令牌筛选': '对照在哪一层、依据哪一步的动作需求保留视觉证据。',
    '策略评测与失效诊断': '检查模拟器错误集中在假成功还是假失败，并对齐判定单位。',
    '自适应执行长度': '比较何时截断动作段，以及重新观测与推理的代价。',
    '失败监测': '对照报警信号来自哪里、最早何时可得，以及误报的代价。',
    '视动空间编码': '可测试视野外部位在两种空间编码中如何恢复。',
    '模拟失败保真': '检查同帧改变动作指令后，视频中的失败是否仍能被观察到。',
    '视觉令牌压缩': '检查打分器位于视觉骨干之前还是之后，小物体是否会被过早丢弃。',
    '动作起点分布': '对照初态由历史动作外推还是由训练得到，以及推理时是否重采样。',
    '接触力信号': '先区分接触力用于示范采集、执行反馈还是离线评价。',
    '触觉融合': '核对触觉是策略输入还是训练时的监督，传感器分辨率能否对齐。',
    '异步控制': '对照动作缓冲的更新方式和观测到执行的实际延迟。',
    '姿态恢复': '先对齐物体、手或身体的位姿定义，再看相机运动是否已知及遮挡比例。',
}


def compare(x, y):
    """Score mechanisms in context. A benchmark, tag or title alone never passes."""
    if not x['quote'] or not y['quote']:
        return None
    routes = shared(x, y, 'routes')
    common = set(shared(x, y, 'aspects'))
    mechanisms = sorted(common - GENERIC)
    tasks = sorted(set(shared(x, y, 'settings')) - BROAD)
    if not routes and not mechanisms:
        return None
    lexical = similarity(x, y)
    transfer = not tasks and not routes
    if transfer and not common.intersection(BRIDGES):
        return None
    if not routes and not common.intersection(SPECIFIC) and lexical < (0.21 if len(mechanisms) < 2 else 0.16):
        return None
    if not routes and not common.intersection(BRIDGES) and lexical < 0.12:
        return None
    if not routes and set(mechanisms) == {'潜空间预测'}:
        return None
    if not routes and common.intersection(BRIDGES):
        mechanisms.sort(key=lambda k: k not in BRIDGES)
        transfer = transfer or bool(common.intersection({'动作起点分布', '模拟失败保真'}))
    matched = shared(x, y, 'benchmarks')
    caution = ('摘要都提到' + '、'.join(matched[:2]) + '，需核对版本、任务划分与指标。' if matched
               else '未核实相同的训练数据和评测协议，不能据此排序。')
    if routes:
        kind = '同一路线候选'
        reason = '从“' + '、'.join(routes[:2]) + '”切入。'
    elif transfer:
        kind = '迁移假设'
        reason = '研究场景未对齐，可检查“' + '、'.join(mechanisms[:2]) + '”能否跨场景复用。'
    else:
        kind = '相近问题候选'
        reason = '两篇都涉及' + '、'.join(tasks[:2]) + '，可对读' + '、'.join(mechanisms[:2]) + '。'
    cue = routes[0] if routes else mechanisms[0]
    reason += QUESTIONS.get(cue, '先对齐两篇的输入条件与测试目标。')
    # Independent, non-directional evidence: a missing mention does not imply absence.
    score = lexical + .19*min(2, len(routes)) + .09*min(3, len(mechanisms)) + .06*bool(tasks)
    return dict(cue=cue, kind=kind, reason=reason, caution=caution, score=round(score, 6))


def select(edges, limit=4):
    """Symmetric degree cap. Abstain when neither endpoint can support the link."""
    links = defaultdict(list)
    ranked = sorted(edges.items(), key=lambda x: (-x[1]['score'], x[0]))
    # Keep room for at most one speculative bridge without displacing the best matches.
    for phase in ('main', 'bridge', 'fill'):
        for (a, b), item in ranked:
            if (phase == 'bridge') != (item['kind'] == '迁移假设'):
                continue
            if phase == 'bridge' and any(any(r['kind'] == '迁移假设' for r in links[p]) for p in (a, b)):
                continue
            cap = max(1, limit-1) if phase == 'main' else limit
            if max(len(links[a]), len(links[b])) >= cap or any(r['id'] == b for r in links[a]):
                continue
            for left, right in [(a, b), (b, a)]:
                links[left].append(dict(id=right, **{k: item[k] for k in ('kind', 'reason', 'caution', 'cue')}))
    return links
