"""Mine reading hypotheses in the public papers left outside all curated routes."""
from collections import Counter, defaultdict
import re

from .facets import STOP, normalize

# Keep title punctuation as a boundary. Preserve the original spelling for display.
_RUN = re.compile(r'[A-Za-z0-9]+(?:[\s‑–-]+[A-Za-z0-9]+)*')
_WORD = re.compile(r'[A-Za-z0-9]+')
_BOUNDARY = set('''in on an and or to by of as at via beyond towards toward for with from
under about over our your its their the this that through based using versus a is are can'''.split())
_GENERIC = STOP | _BOUNDARY | set('''models systems multimodal generalist unified efficient
scalable scaling all you need any end free zero shot single self multi'''.split())
_AUTHOR = re.compile(r'\b(?:we|our|introduces?|proposes?|presents?|develops?|investigates?)\b', re.I)
_BACKGROUND = re.compile(r'\b(?:prior|existing|previous|recent|current|baselines?|unlike|without|'
                         r'avoids?|no|not|instead of|rather than|compared (?:to|with))\b|https?://', re.I)
_SENTENCE = re.compile(r'(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bFig\.)(?<!\bet al\.)(?<=[.!?])\s+')


def _phrases(title):
    for match in _RUN.finditer(title):
        words = list(_WORD.finditer(match.group()))
        lower = [w.group().lower() for w in words]
        for start in range(len(words)):
            for end in range(start + 3, min(start + 5, len(words)) + 1):
                tokens = lower[start:end]
                if (tokens[0] not in _BOUNDARY and tokens[-1] not in _BOUNDARY
                        and any(len(t) >= 3 and t.isalpha() and t not in _GENERIC for t in tokens)):
                    label = match.group()[words[start].start():words[end - 1].end()]
                    if len(label) <= 64:
                        yield ' '.join(tokens), label


def _evidence(pool, titles):
    # Only revisit abstracts for repeated title phrases. Index on one anchor word
    # so growth in the number of phrases doesn't require all pairs of papers.
    index = defaultdict(set)
    for phrase, names in titles.items():
        if len(names) >= 2:
            index[max(phrase.split(), key=len)].add(phrase)
    hits = defaultdict(dict)
    if not index:
        return hits
    for pid, p in pool.items():
        for sentence in _SENTENCE.split(p.abstract):
            if not (40 <= len(sentence) <= 440 and sentence.endswith(('.', '?', '!'))
                    and _AUTHOR.search(sentence) and not _BACKGROUND.search(sentence)):
                continue
            line = ' ' + ' | '.join(normalize(run) for run in _RUN.findall(sentence)) + ' '
            for key in set(line.split()).intersection(index):
                for phrase in index[key]:
                    if f' {phrase} ' in line:
                        hits[phrase].setdefault(pid, sentence)
    return hits


# These prompts describe what to check, never how to classify a paper.
_CHECKS = (
    (r'benchmarks?|evaluat\w+|assess\w*', '哪些能力被单独测量，哪些只反映在任务总分里？'),
    (r'weights?|parameters?', '哪些参数可以改写，怎样检查修改后原有能力还在？'),
    (r'feedback|loop|interaction', '谁提供反馈，反馈在训练还是执行时改变下一步？'),
    (r'simulat\w*|deployment|transfer', '训练和部署时哪些条件发生变化，怎样隔离各自的影响？'),
    (r'dataset\w*|demonstrations?', '采集方式和标注粒度会限制哪些泛化测试？'),
    (r'motion|trajector\w*', '哪些运动约束在生成时给定，哪些要在执行后验证？'),
    (r'reinforcement', '奖励从何而来，按交互次数还是实际耗时比较训练代价？'),
)


def _question(examples):
    for pattern, question in _CHECKS:
        for example in examples:
            found = re.search(r'\b(?:' + pattern + r')\b', example['quote'], re.I)
            if found:
                return f'从原句中的「{found.group()}」追问，{question}'
    return '逐篇核对这个短语指任务、方法还是评测条件，哪些结论能在同一设置下验证？'


def discover(papers, facts):
    """Return up to six unclassified phrase hypotheses with three public quotes each."""
    pool = {k: p for k, p in sorted(papers.items()) if p.abstract and k in facts and not facts[k]['routes']}
    titles = defaultdict(dict)
    for pid, p in pool.items():
        for phrase, name in _phrases(p.title):
            titles[phrase][pid] = name

    ranked = []
    for phrase, hits in _evidence(pool, titles).items():
        anchors = hits.keys() & titles[phrase].keys()
        if len(anchors) < 2 or len(hits) < 3:
            continue
        # Known settings help rank domain relevance but never supply a name or
        # gate a previously unseen field. Prefer longer, more specific phrases.
        contexts = Counter(s for k in hits for s in facts[k].get('settings', ()))
        focus = max(contexts.values(), default=0) / len(hits)
        priority = (focus, len(phrase.split()), len(anchors), len(hits))
        ranked.append((priority, phrase, hits, anchors))

    result, shown = [], set()
    for _, phrase, hits, anchors in sorted(ranked, reverse=True):
        if any(f' {phrase} ' in ' ' + item['id'].replace('-', ' ') + ' ' for item in result):
            continue
        order = sorted(hits, key=lambda k: (k not in anchors, not facts[k].get('settings'), k))
        examples, seen = [], set()
        for pid in order:
            quote = hits[pid]
            if pid in shown or normalize(quote) in seen:
                continue
            examples.append(dict(id=pid, quote=quote))
            seen.add(normalize(quote))
            if len(examples) == 3:
                break
        if len(examples) < 3 or examples[1]['id'] not in anchors:
            continue
        label = Counter(titles[phrase][k] for k in sorted(anchors)).most_common(1)[0][0]
        reason = (f'未归入现有路线的论文中，有 {len(hits)} 篇摘要通过短语筛选，其中 {len(anchors)} 篇标题也含该短语。'
                  + _question(examples))
        result.append(dict(id=phrase.replace(' ', '-'), title=label, reason=reason,
                           support=len(hits), examples=examples))
        shown.update(item['id'] for item in examples)
        if len(result) == 6:
            break
    return sorted(result, key=lambda item: -item['support'])
