"""Verify identity, evidence, file reachability, linkage, and temporal scope for a prepared site."""
from hashlib import sha256
from pathlib import Path
import sys

from research_insights.memory import read, load
from research_insights.sections import sections
from research_insights.synthesis import verify_side
from research_insights.history import periods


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
            groups, anchors = sections(p.report_body(site), p.key, p.experiments)
            assert groups == d['sections'] and anchors == d['anchors']
            assert all('experiment' not in e or e['experiment'] for e in groups.get('evaluation', []))
        elif p.brief_sections:
            assert (d['question'], d['method']) == tuple(p.brief_sections.values())
        assert d.get('issues', {}) == p.issues
        if p.issues:
            assert not p.report and not p.brief_sections
            assert all(issue['source'] == ('brief' if p.brief else 'abstract') for issue in p.issues.values())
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
    curated = {frozenset((r['a'], r['b'])) for r in index['comparisons']}
    for pair in index['analyses']:
        a, b = pair['a'], pair['b']
        assert a != b and frozenset((a,b)) not in curated
        assert papers[a].eligible and papers[b].eligible and papers[a].date >= papers[b].date
        assert set(rows[a]['routes']).intersection(rows[b]['routes'])
        assert len(pair['evidence']) == 2
        for k, side in zip((a,b), pair['evidence']):
            verify_side(side, papers[k], details[k], pair['axis'])
    examples = set()
    for group in index['discovery']:
        assert len(group['examples']) == 3
        for sample in group['examples']:
            k = sample['id']
            assert k not in examples and not rows[k]['routes']
            assert sample['quote'] and sample['quote'] in papers[k].abstract
            examples.add(k)
    assert [(w['start'], w['end']) for w in index['calendar']] == list(periods(days))
    for w in index['weeks'] + index['calendar']:
        assert w['end'] <= days[-1]
        seen = set()
        for item in w['items']:
            a, b = papers[item['a']], papers[item['b']]
            assert w['start'] <= a.date <= w['end'] and b.date <= a.date and a.eligible and b.eligible
            assert not seen.intersection([a.id, b.id])
            seen.update([a.id, b.id])
            if 'analysis' in item:
                pair = item['analysis']
                assert pair in index['analyses']
                assert all(item[k] == pair[k] for k in ('a', 'b', 'title', 'caution', 'followup'))
                assert item['change'] == pair['difference']
            for paper, quote in zip([a, b], item.get('evidence', [])):
                assert quote in paper.abstract
    print(f"{len(rows)} papers, {count//2} reciprocal links, {len(index['comparisons'])} close readings, "
          f"{len(index['analyses'])} automatic, {len(index['topics'])} topics, "
          f"{len(examples)} discovery quotes, {len(index['weeks'])} rolling and "
          f"{len(index['calendar'])} calendar weeks verified.")


if __name__ == '__main__':
    check(Path(sys.argv[1]).resolve())
