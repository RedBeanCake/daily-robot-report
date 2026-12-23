"""Bounded inverted-index retrieval and corpus-independent pair decisions."""
from collections import defaultdict
from math import log, sqrt

LIMIT = 16
BRIDGES = {'视觉令牌压缩', '视动空间编码', '逆动力学', '接触力控制', '姿态恢复'}
GENERIC = {'长时任务', '人类示范迁移', '少步生成', '仿真迁移', '跨本体迁移', '几何条件'}
BROAD = {'第一视角', '具身策略'}


def candidates(features):
    """Rebuild light postings for changed document frequencies, cache heavy comparisons."""
    by_term = defaultdict(list)
    by_role = defaultdict(list)
    for pid, x in features.items():
        for term in x['terms']:
            by_term[term].append(pid)
        for role in x['routes'] + x['aspects']:
            by_role[role].append(pid)
    n = len(features)
    for pid, x in sorted(features.items()):
        if not x['quote']:
            continue
        votes = defaultdict(float)
        # Cap hot postings rather than enumerating all pairs for a pervasive term.
        for t, tf in x['terms'].items():
            peers = by_term[t]
            if 1 < len(peers) <= min(400, max(10, n // 8)):
                idf = log(1 + n / len(peers))
                for other in peers:
                    votes[other] += idf * min(3, tf, features[other]['terms'][t])
        for role in x['routes'] + x['aspects']:
            peers = by_role[role]
            if len(peers) <= 400:
                for other in peers:
                    votes[other] += 20 if role in x['routes'] else 10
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
    if not routes and not common.intersection(BRIDGES) and lexical < 0.16:
        return None
    if not routes and len(mechanisms) < 2 and lexical < 0.21 and not common.intersection(BRIDGES):
        return None
    if not mechanisms and lexical < 0.20:
        return None
    if not routes and common == {'潜空间预测'}:
        return None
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
    if not transfer and mechanisms and routes:
        reason += '共同线索为' + '、'.join(mechanisms[:2]) + '。'
    # Independent, non-directional evidence: a missing mention does not imply absence.
    score = lexical + .19*min(2, len(routes)) + .09*min(3, len(mechanisms)) + .06*bool(tasks)
    return dict(kind=kind, reason=reason, caution=caution, score=round(score, 6))


def select(edges, limit=4):
    """Symmetric degree cap. Abstain when neither endpoint can support the link."""
    links = defaultdict(list)
    for (a, b), item in sorted(edges.items(), key=lambda x: (-x[1]['score'], x[0])):
        if max(len(links[a]), len(links[b])) >= limit:
            continue
        for left, right in [(a, b), (b, a)]:
            links[left].append(dict(id=right, **{k: item[k] for k in ('kind', 'reason', 'caution')}))
    return links
