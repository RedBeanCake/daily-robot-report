"""Probe the offline planner, replay one paper and optionally exchange public JSONL.

No provider integrations. Untrusted answer files select supplied IDs only.
"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from research_insights.build import analyze, annotations
from research_insights.cache import opened
from research_insights.memory import encoded, load, read
from research_insights.synthesis import generate, select_option


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Duplicate fields')
    return obj


def trial(site, request_file=None, answer_file=None):
    root = Path.cwd()
    papers, _ = load(site, root)
    book = read(root, 'research_insights/reading.json')
    _, curated = annotations(book, papers)
    with TemporaryDirectory() as tmp:
        db = Path(tmp) / 'trial.sqlite'
        with opened(db) as cache:
            facts, details, _ = analyze(papers, site, cache)

        def run(label, rows, *, database=db, **kw):
            start = perf_counter()
            with opened(database) as cache:
                items = generate(rows, facts, details, curated, cache, **kw)
                print(label, len(items), round(perf_counter()-start, 3), dict(cache.stats))
            return items

        earlier = dict(papers)
        earlier.pop('2612.24836', None)
        before = run('before', earlier)
        after = run('after', papers)
        print('added', [(p['a'], p['b'], p['title']) for p in after if p not in before])
        assert after == run('unchanged', papers)

        # Restrict only the analysis inputs, keeping feature extraction and editorial
        # exclusions constant. The new day's rerun must equal a full reconstruction.
        day = max((p.date for p in papers.values() if p.eligible), default=None)
        if day:
            daily = Path(tmp) / 'daily.sqlite'
            previous = {k: p for k, p in papers.items() if not p.eligible or p.date < day}
            previous_items = run('prior-day', previous, database=daily)
            final = run(day, papers, database=daily)
            assert final == after and final[:len(previous_items)] == previous_items
            print('daily additions', [(p['a'], p['b']) for p in final[len(previous_items):]])

        batch = []
        def export(payload):
            batch.append(payload)
            return select_option(payload)

        run('export', papers, selector=export, engine='review-batch-v1')
        print('requests', len(batch), 'UTF-8 bytes', sum(len(encoded(x)) for x in batch))
        if request_file:
            with request_file.open('xb') as f:
                for payload in batch:
                    f.write(encoded(payload) + b'\n')
        if answer_file:
            answers = {}
            for line in answer_file.read_text(encoding='utf-8').splitlines():
                reply = json.loads(line, object_pairs_hook=unique)
                if type(reply) is not dict or not isinstance(reply.get('request'), str):
                    raise ValueError('Missing or malformed request ID')
                rid = reply['request']
                if rid in answers or rid not in {p['request'] for p in batch}:
                    raise ValueError('Duplicate or stale request')
                answers[rid] = reply

            def decide(payload):
                rid = payload['request']
                if rid not in answers:
                    return dict(request=rid, selected=None)
                return answers[rid]

            with opened(Path(tmp) / 'review.sqlite') as cache:
                accepted = generate(papers, facts, details, curated, cache,
                                    selector=decide, engine='review-batch-v1')
                if cache.stats['rejected']:
                    raise ValueError('Invalid evidence selection')
                print('accepted', len(accepted))
                for item in accepted:
                    print(encoded(item).decode('utf-8'))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('site', type=Path)
    cli.add_argument('--requests', type=Path)
    cli.add_argument('--answers', type=Path)
    args = cli.parse_args()
    if args.requests and any(args.requests.resolve().is_relative_to(x)
                             for x in (args.site.resolve(), Path.cwd())):
        cli.error('Keep review batches outside the site and checkout')
    trial(args.site.resolve(), args.requests, args.answers)
