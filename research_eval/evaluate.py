"""Evaluate fixed query triplets and known edges in the full graph, excluding editorial notes."""
import argparse
from collections import Counter, defaultdict
import math
from pathlib import Path

from research_insights.cache import opened, revision
from research_insights.facets import features
from research_insights.memory import load, read, digest
from research_insights.relations import compare, candidates, select


def evaluate(site, root, database, split):
    papers, _ = load(site, root)
    pairs = [p for p in read(root, 'research_eval/pairs.json') if p['split'] == split]
    for pair in pairs:
        for k in ['a', 'b']:
            if papers[pair[k]].key not in pair['evidence']:
                raise ValueError(f"Reference version changed: {pair[k]}")
    queries = {p['a'] for p in pairs}
    facts = {}
    with opened(database) as cache:
        rev = revision('facets', 'memory')
        for k, p in sorted(papers.items()):
            # Keep this diagnostic cache separate from public content.
            facts[k] = cache.fetch('features', digest([rev, p.fingerprint()]), lambda: features(p))
    proposed = set(candidates(facts))
    edges = {}
    for a, b in sorted(proposed):
        edge = compare(facts[a], facts[b])
        if edge:
            edges[a, b] = edge
    graph = select(edges)
    df = Counter(term for f in facts.values() for term in f['terms'])
    vectors = {}
    for k, f in facts.items():
        weights = {t: (1+math.log(n))*math.log(1+len(papers)/df[t]) for t, n in f['terms'].items()}
        norm = math.sqrt(sum(w*w for w in weights.values())) or 1
        vectors[k] = {t: w/norm for t, w in weights.items()}

    def tag(a, b):
        x, y = set(papers[a].tags), set(papers[b].tags)
        return len(x & y)/max(1, len(x | y))

    def tfidf(a, b):
        return sum(vectors[b].get(t, 0)*w for t, w in vectors[a].items())

    def link(a, b):
        return edges.get(tuple(sorted([a, b])), {}).get('score', 0)

    print(split, 'full corpus', len(papers), 'candidates', len(proposed), 'accepted', len(edges))
    for name, score in [('tags', tag), ('tfidf', tfidf), ('mechanism', link)]:
        ranks = {}
        for a in sorted(queries):
            if name == 'mechanism':
                ranks[a] = [r['id'] for r in graph.get(a, [])]
            else:
                scored = sorted(((score(a, b), b) for b in papers if a != b), key=lambda x: (-x[0], x[1]))
                ranks[a] = [k for s, k in scored[:4] if s > 0]
        groups, hits = defaultdict(dict), Counter()
        for pair in pairs:
            a, b, g = pair['a'], pair['b'], pair['grade']
            groups[a][g] = score(a, b)
            hits[g] += b in ranks[a]
        print(name, 'visible @4 (2,1,0)', [hits[g] for g in (2, 1, 0)])
        for i, j in [(2, 0), (2, 1), (1, 0)]:
            wins = sum(x[i] > x[j] for x in groups.values())
            ties = sum(x[i] == x[j] for x in groups.values())
            print(i, 'vs', j, 'win/tie/loss', wins, ties, len(queries)-wins-ties)
    for pair in pairs:
        a, b = pair['a'], pair['b']
        key = tuple(sorted((a, b)))
        print(a, b, pair['grade'], pair['kind'], round(tag(a, b), 2), round(tfidf(a, b), 2),
              key in proposed, link(a, b), b in ranks[a])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('site', type=Path)
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--split', choices=['dev', 'test'], required=True)
    args = parser.parse_args()
    evaluate(args.site.resolve(), Path.cwd(), args.cache, args.split)
