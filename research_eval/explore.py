"""Rejected offline L2 lexical baseline. Never imported by the public builder."""
from collections import Counter, defaultdict
from math import log, sqrt
from heapq import nlargest
import re

from research_insights.cache import opened
from research_insights.facets import STOP
from research_insights.memory import digest

WORD = re.compile(r'[A-Za-z][A-Za-z0-9]{2,}')
HAN = re.compile(r'[\u4e00-\u9fff]{3,}')


def vocabulary(paper, groups):
    raw = ' '.join([paper.title]*3 + [paper.abstract])
    english = Counter(w for w in WORD.findall(raw.lower()) if w not in STOP)
    text = ' '.join(e['text'] for k in ('question','method','technique')
                    for e in groups.get(k, []) if e['blocks'] and e['role'] == '报告转述')
    detail = Counter(w for w in WORD.findall(text.lower()) if w not in STOP)
    for s in HAN.findall(text):
        detail.update(s[i:i+3] for i in range(len(s)-2))
    return [dict(english), dict(detail)]


def weights(groups, i):
    df = Counter(t for entry in groups.values() for t in entry[i])
    result = {}
    for k,entry in groups.items():
        w = {t:(1+log(n))*log(len(groups)/df[t]) for t,n in entry[i].items()
             if 2 <= df[t] <= min(70, len(groups)/4)}
        norm = sqrt(sum(x*x for x in w.values())) or 1
        result[k] = {t:v/norm for t,v in w.items()}
    return result


def explore(papers, details, cache):
    """Score within L2 only. Require shared vocabulary in metadata and cited method/problem text."""
    rev = "offline-probe-v2"
    rows = {}
    for k,p in sorted(papers.items()):
        groups = details[k].get('sections')
        if not p.report or not groups:
            continue
        key = digest([rev,p.key,p.title,p.abstract,p.report,groups])
        rows[k] = cache.fetch('vocab', key, lambda: vocabulary(p,groups))
    title = weights(rows,0)
    method = weights(rows,1)
    postings = defaultdict(list)
    for k, words in title.items():
        for w in words:
            postings[w].append(k)
    ranked = {}
    for k,ds in title.items():
        scores = defaultdict(float)
        for w,x in ds.items():
            for b in postings[w]:
                if k != b:
                    scores[b] += x*title[b][w]
        candidates = []
        for b in nlargest(20, scores, key=scores.get):
            common = ds.keys() & title[b].keys()
            overlap = sorted(method[k].keys() & method[b].keys())
            if len(common) < 3 or len(overlap) < 2:
                continue
            extra = sum(method[k][w]*method[b][w] for w in overlap)
            score = scores[b] + extra
            cues = sorted(common,key=lambda t:(-ds[t]*title[b][t],t))
            candidates.append((score,b,cues[:4]))
        if candidates:
            ranked[k] = [dict(id=b,terms=terms) for _,b,terms in sorted(candidates,reverse=True)[:4]]
    return ranked
