"""Verify identity, evidence, file reachability, linkage, and temporal scope for a prepared site."""
from hashlib import sha256
from pathlib import Path
import sys

from research_insights.memory import read, load


def check(site):
    index = read(site, 'insights/index.json')
    assert read(site, 'library/index.json')['insights']
    rows = index['papers']
    papers, days = load(site, Path.cwd())
    assert set(papers) == set(rows)
    assert not list(site.rglob('*.sqlite*'))
    details = {}
    for name in sorted({x['shard'] for x in rows.values()}):
        group = read(site, 'insights/' + name)
        checksum = sha256((site / 'insights' / name).read_bytes()).hexdigest()
        assert name.endswith('-'+checksum[:16]+'.json')
        assert not details.keys() & group.keys()
        assert all(rows[k]['shard'] == name for k in group)
        details.update(group)
    assert details.keys() == rows.keys()
    count = 0
    for k, p in papers.items():
        r, d = rows[k], details[k]
        assert r['reader'] == p.reader and r['version'] == p.version and r['id'] == k
        assert d['report'] == p.report
        if p.report:
            p.report_body(site)
        assert d['quote'] in p.abstract
        assert all(q and q in p.abstract for q in d['support'].values())
        assert set(r['routes']) <= d['support'].keys()
        assert len({x['id'] for x in d['relations']}) == len(d['relations']) <= 4
        for x in d['relations']:
            peer = details[x['id']]
            assert x['cue'] in d['support'] and x['cue'] in peer['support']
            assert x['id'] != k and dict(x, id=k) in peer['relations']
            count += 1
        if d['html']:
            assert d['html'].startswith('https://arxiv.org/html/' + p.key + '#')
    for pair in index['comparisons']:
        assert pair['a'] != pair['b'] and all(details[pair[k]]['html'] for k in ('a', 'b'))
    for t in index['topics']:
        for step in t['reading']:
            assert t['id'] in rows[step['id']]['topics'] and details[step['id']]['html']
        for route in t['routes']:
            assert set(route['ids']) == {k for k, p in rows.items() if route['name'] in p['routes']}
    for w in index['weeks']:
        assert w['end'] <= days[-1]
        seen = set()
        for item in w['items']:
            a, b = papers[item['a']], papers[item['b']]
            assert w['start'] <= a.date <= w['end'] and b.date <= a.date and a.eligible and b.eligible
            assert not seen.intersection([a.id, b.id])
            seen.update([a.id, b.id])
            for paper, quote in zip([a, b], item.get('evidence', [])):
                assert quote in paper.abstract
    print(f"{len(rows)} papers, {count//2} reciprocal links, {len(index['comparisons'])} close readings, "
          f"{len(index['topics'])} topics, {len(index['weeks'])} weeks verified.")


if __name__ == '__main__':
    check(Path(sys.argv[1]).resolve())
