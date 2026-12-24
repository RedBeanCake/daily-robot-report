"""Score the frozen #61 graph on new questions. No tuning or curated inputs."""
import argparse
from collections import Counter
from hashlib import sha256
from math import log, sqrt
from pathlib import Path
import re
import sys

from .explore import explore
from research_insights.cache import opened
from research_insights.facets import features
from research_insights.memory import load, read
from research_insights.relations import candidates, compare, select

FROZEN = {
    'research_eval/explore.py': 'eb67f08078bbb4dc769a70902b67bb1fed1da3cc6c57f83619eeddd5acf7fa04',
    'research_eval/supplement_excluded.txt': '83503318350476b821685b11643096eb274e313601b8b7458e755e363179af63',
    'research_eval/round2_excluded.txt': '1d036988a17c29b017c37b0ec4cbb36e12e33f0b84f631bc760a5afd31bcd331',
    'research_eval/supplement.json': '877b9fa2c01d6d21516ad3e14098fbb423db1cf94fb0d6bd81088d2f4b4d5b17',
    'research_insights/facets.py': 'c884b7f2d528452b88483685f739ba9df98b88ea4f0714611f07abf2793a64bd',
    'research_insights/relations.py': 'd0ae17ff35c46d278421dde9ec783333b5820e4998353db96876aed799dc2524',
    'research_eval/round2.json': 'b0d42d266bf001be3bb8751c337e5af7694f9b9f57f8ca2118b7b42bf6719464',
    'research_eval/round2_topics.json': '6522bb2387bbfbda22ce2db417f7be0de00f7bc5db71165af8e537ae5effecdf',
}


def tfidf(facts):
    df = Counter(term for f in facts.values() for term in f['terms'])
    vectors = {}
    for k, f in facts.items():
        w = {t: (1+log(n))*log(1+len(facts)/df[t]) for t, n in f['terms'].items()}
        norm = sqrt(sum(v*v for v in w.values())) or 1
        vectors[k] = {t: v/norm for t, v in w.items()}
    return vectors


def assess(site, supplement):
    root = Path.cwd()
    for path, expected in FROZEN.items():
        if sha256(Path(path).read_bytes()).hexdigest() != expected:
            raise ValueError(f'Changed blind baseline or labels: {path}')
    ps, _ = load(site, root)
    facts = {k: features(p) for k, p in ps.items()}
    proposed = set(candidates(facts))
    edges = {pair: value for pair in proposed if (value := compare(*(facts[k] for k in pair)))}
    graph = select(edges)
    rows = read(site, 'insights/index.json')['papers']
    details = {}
    for name in sorted({r['shard'] for r in rows.values()}):
        details.update(read(site, 'insights/' + name))
    with opened() as cache:
        probe = explore(ps, details, cache)
    for k in ps:
        neighbors = details[k]['relations']
        assert neighbors == graph.get(k, []) and rows[k]['routes'] == facts[k]['routes']
    vectors = tfidf(facts)
    dataset = 'supplement' if supplement else 'round2'
    topics = [] if supplement else read(root, 'research_eval/round2_topics.json')
    pairs = read(root, f'research_eval/{dataset}.json')
    excluded = set(Path(f'research_eval/{dataset}_excluded.txt').read_text().splitlines())
    keys = {x[k] for x in pairs for k in ('a', 'b')}
    n = 6 if supplement else 10
    if topics:
        assert keys == {x['id'] for x in topics}
    assert len({key.split('v')[0] for key in keys}) == n*4
    assert not excluded.intersection({key.split('v')[0] for key in keys})
    assert len(pairs) == n*3 and len(set(item['a'] for item in pairs)) == n
    stale = {key for key in keys if ps[key.split('v')[0]].key != key}
    if stale:
        # A stale peer would unbalance the three grades. Hold out its whole question.
        if not supplement or stale != {'2612.29589v1'}:
            raise ValueError(f'Reassess versions before scoring {stale}')
        omit = {x['a'] for x in pairs if {x['a'], x['b']} & stale}
        print('Skipped incompatible question', *sorted(omit), file=sys.stderr)
        pairs = [x for x in pairs if x['a'] not in omit]
    results, ranked = [], {}
    for pair in pairs:
        a, b = (pair[f].split('v')[0] for f in ('a', 'b'))
        for k in (a, b):
            sample = re.findall(r'“(.+?)”',pair['evidence'][ps[k].key])
            assert sample and sample[-1] in ps[k].abstract, (k,sample)
        if a not in ranked:
            scores = [(sum(w*vectors[k].get(t,0) for t,w in vectors[a].items()), k)
                      for k in ps if k != a]
            ranked[a] = [k for s,k in sorted(scores,key=lambda p:(-p[0],p[1]))[:4] if s>0]
        key = tuple(sorted((a,b)))
        results.append((a,b,pair['grade'],pair['kind'],b in ranked[a],key in proposed,key in edges,
                        any(r['id']==b for r in graph.get(a,[])),
                        any(r['id']==b for r in probe.get(a,[]))))
    print('anchor\tpeer\tgrade\tkind\ttfidf4\tproposed\taccepted\tvisible4\tl2probe4')
    for row in results:
        print(*row, sep='\t')
    for kind in (2,1,0,'cross_domain'):
        group = [r for r in results if kind in r[2:4]]
        print(kind,len(group),*[sum(row[i] for row in group) for i in range(4,9)])
    if not topics:
        return
    print('topic: tp fp fn')
    for name in ('world','wam','memory','vla'):
        tp, fp, fn = [], [], []
        for item in topics:
            k = item['id'].split('v')[0]
            predicted = name in rows[k]['topics']
            gold = name in item['expected']
            if predicted or gold:
                (tp if predicted and gold else fp if predicted else fn).append(k)
        print(name,len(tp),len(fp),len(fn),'extra',*fp,'missing',*fn)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('site', type=Path)
    cli.add_argument('--supplement', action='store_true')
    args = cli.parse_args()
    assess(args.site.resolve(), args.supplement)
