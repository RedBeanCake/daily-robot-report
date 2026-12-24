"""Measure a real build and the effect of adding one currently indexed paper."""
import argparse
from gzip import compress
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from research_insights.build import project, analyze
from research_insights.cache import opened
from research_insights.memory import load, read


def measure(root, site):
    papers, _ = load(site, root)
    with TemporaryDirectory() as name:
        temp = Path(name)
        db = temp / 'memory.sqlite'
        for mode in ('cold', 'warm'):
            start = perf_counter()
            with opened(db) as cache:
                stats = project(site, root, temp / mode, cache)
            print(mode, round(perf_counter()-start, 3), stats, flush=True)
        files = list((temp / 'cold').glob('*.json'))
        assert all(f.read_bytes() == (temp / 'warm' / f.name).read_bytes() for f in files)
        index = (temp / 'cold/index.json').read_bytes()
        print('bytes: db, public JSON, index, gzipped index', db.stat().st_size,
              sum(f.stat().st_size for f in files), len(index), len(compress(index)))
        ps = papers.copy()
        incoming = ps.pop('2612.36781')
        for mode in ('prior', 'added', 'unchanged'):
            start = perf_counter()
            with opened(temp / 'replay.sqlite') as cache:
                facts, _, retrieve = analyze(ps, site, cache)
                links = retrieve(facts)
            elapsed = perf_counter()-start
            print(mode, round(elapsed, 3), dict(cache.stats), flush=True)
            if mode == 'added':
                print(incoming.key, facts[incoming.id]['routes'], [r['id'] for r in links[incoming.id]])
            ps[incoming.id] = incoming
        print('static levels', {p['level'] for p in read(temp, 'cold/index.json')['papers'].values()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('site', type=Path)
    measure(Path.cwd(), parser.parse_args().site.resolve())
