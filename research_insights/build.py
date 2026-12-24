"""Create the research projection from an already prepared, public reader."""
from collections import Counter, defaultdict
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from .cache import opened, revision
from .facets import features, ROUTES, TOPICS
from .memory import digest, encoded, extract, load, read, text
from .relations import candidates, compare, select
from .discovery import discover
from .history import periods
from .synthesis import generate


def annotations(book, papers):
    """Fail closed on superseded notes or an ambiguous link. Never forward arbitrary fields."""
    notes = {}
    for key, entry in book.get('papers', {}).items():
        p = papers.get(key.partition('v')[0])
        if (not p or p.key != key or entry.get('report') != p.report or not entry.get('quote')
                or entry['quote'] not in p.abstract
                or not re.fullmatch(r'https://arxiv\.org/html/' + re.escape(key) + r'#[\w.-]+',
                                    text(entry.get('html')))):
            continue
        fields = ('question', 'method', 'training', 'evaluation', 'limitations', 'locator', 'quote', 'html')
        if all(isinstance(entry.get(k), str) for k in fields):
            notes[p.id] = {k: entry[k] for k in fields}
    pairs = []
    for item in book.get('comparisons', []):
        if item['a'] in notes and item['b'] in notes and item['a'] != item['b']:
            fields = ('a', 'b', 'title', 'common', 'difference', 'caution', 'followup')
            pairs.append({k: text(item.get(k)) for k in fields})
    return notes, pairs


def topics_for(facts, papers, book, notes):
    topics = []
    for topic, (title, question, description) in TOPICS.items():
        reading = []
        routes = []
        for name, (parent, mechanism, limit) in ROUTES.items():
            if parent != topic:
                continue
            ids = [k for k, x in facts.items() if name in x['routes']]
            ids.sort(key=lambda k: (k in notes, bool(papers[k].report), papers[k].date, k), reverse=True)
            if ids:
                routes.append(dict(name=name, mechanism=mechanism, limit=limit, ids=ids))
        if not routes:
            continue
        for step in book.get('reading', {}).get(topic, []):
            pid = step['id']
            if pid in notes and any(pid in r['ids'] for r in routes):
                reading.append(dict(id=pid, why=text(step['why'])))
        topics.append(dict(id=topic, title=title, question=question, description=description,
                           reading=reading, routes=routes))
    return topics


def rolling(days):
    end = date.fromisoformat(days[-1])
    for _ in range(4):
        if end.isoformat() < days[0]:
            break
        yield (end - timedelta(days=6)).isoformat(), end.isoformat()
        end -= timedelta(days=7)


def weekly(days, papers, pairs, facts, retrieve, analyses=(), *, fixed=False):
    """A retrospective by announcement, never a replay of ratings or historical knowledge."""
    if not days:
        return []
    weeks = []
    for start, stop in periods(days) if fixed else rolling(days):
        coverage = sum(start <= d <= stop for d in days)
        current = {k for k, p in papers.items() if p.eligible and start <= p.date <= stop}
        if weeks and coverage < 2 and not fixed:
            break
        items, seen = [], set()
        for pair in pairs:
            a, b = pair['a'], pair['b']
            if (a not in current or not papers[b].eligible or papers[b].date > papers[a].date
                    or a in seen or b in seen):
                continue
            items.append(dict(a=a, b=b, title=pair['title'], change=pair['difference'],
                              caution=pair['caution'], followup=pair['followup']))
            seen.update((a, b))
        for pair in reversed(analyses):
            a, b = pair['a'], pair['b']
            if (a not in current or not papers[b].eligible or papers[b].date > papers[a].date
                    or a in seen or b in seen):
                continue
            items.append(dict(a=a, b=b, title=pair['title'], change=pair['difference'],
                              caution=pair['caution'], followup=pair['followup'], analysis=pair))
            seen.update((a,b))
        # Provide new, evidence-linked reading leads when editorial coverage is sparse.
        # Restrict even the candidate frequencies and competing neighbors to the cutoff.
        eligible = {k: facts[k] for k, p in papers.items() if p.eligible and p.date <= stop}
        links = retrieve(eligible) if coverage >= 2 and current else {}
        used = set()
        target = max(6, len(items) + 2)
        for a in sorted(current, key=lambda k: (papers[k].date, k), reverse=True):
            if len(items) >= target or a in seen:
                continue
            for link in links.get(a, []):
                b = link['id']
                if b in seen or papers[b].date >= start:
                    continue
                route = link['cue']
                if route not in ROUTES or route in used:
                    continue
                _, _, limit = ROUTES[route]
                items.append(dict(a=a, b=b, title=route + ' · 对读线索', change=link['reason'],
                                  caution=link['caution'], followup=limit,
                                  evidence=[facts[k]['support'][route] for k in (a, b)]))
                seen.update((a, b))
                used.add(route)
                break
        label = ('自然周 · 截至当前公告' if date.fromisoformat(stop).weekday() != 6 else '自然周') if fixed else '滚动七日'
        caption = (f'{label} · 按公告日回看，有 {coverage} 个公告日，{len(current)} 篇符合时间条件。'
                   '仅选公告当天采集的主库初版，排除仍标记为回填的记录。精读与报告取自当前版本。'
                   '覆盖与筛选存在差异，无法判断领域热度。')
        weeks.append(dict(start=start, end=stop, coverage=caption, items=items if coverage >= 2 else []))
    return weeks


def analyze(papers, site, cache):
    rev = revision('facets', 'memory', 'sections')
    pair_rev = revision('relations')
    facts, details, keys = {}, {}, {}
    for pid, p in sorted(papers.items()):
        key = digest([rev, p.fingerprint()])
        x, fields = cache.fetch('paper', key, lambda: [features(p), extract(p, site)])
        facts[pid] = x
        details[pid] = dict(fields, dates=p.dates, quote=x['quote'], support=x['support'])
        keys[pid] = key

    def retrieve(pool):
        edges = {}
        for a, b in sorted(set(candidates(pool))):
            key = digest([pair_rev, keys[a], keys[b]])
            edge = cache.fetch('pair', key, lambda: compare(pool[a], pool[b]))
            if edge:
                edges[a, b] = edge
        return select(edges)

    return facts, details, retrieve


def project(site, root, out, cache):
    papers, days = load(site, root)
    facts, details, retrieve = analyze(papers, site, cache)
    links = retrieve(facts)
    book = read(root, 'research_insights/reading.json')
    notes, pairs = annotations(book, papers)
    topics = topics_for(facts, papers, book, notes)
    analyses = generate(papers, facts, details, pairs, cache)
    weeks = weekly(days, papers, pairs, facts, retrieve, analyses)
    calendar = weekly(days, papers, pairs, facts, retrieve, analyses, fixed=True)
    discovery = discover(papers, facts)
    shards = defaultdict(dict)
    summaries = {}
    for pid, p in papers.items():
        x = facts[pid]
        routes = x['routes']
        parents = list(dict.fromkeys(ROUTES[r][0] for r in routes))
        summaries[pid] = dict(id=pid, version=p.version, title=p.title, title_zh=p.title_zh, date=p.date,
                              reader=p.reader, level=p.level, topics=parents, routes=routes, benchmarks=x['benchmarks'])
        fields = details[pid]
        fields['protocol'] = p.protocol if p.protocol == 'ohana-v61' else ''
        if pid in notes:
            fields.update(notes[pid], source='精读笔记 · 原文方法与实验，含分析判断')
        fields['relations'] = links.get(pid, [])
        for link in fields['relations']:
            cue = link['cue']
            if sentence := x['cues'].get(cue):
                fields['support'].setdefault(cue, sentence)
        shards[sha256(pid.encode()).hexdigest()[:2]][pid] = fields
    out.mkdir()
    for prefix, group in shards.items():
        data = encoded(group)
        filename = prefix + '-' + sha256(data).hexdigest()[:16] + '.json'
        (out / filename).write_bytes(data)
        for pid in group:
            summaries[pid]['shard'] = filename
    index = dict(schema=1, asOf=days[-1] if days else '', papers=summaries, topics=topics,
                 comparisons=pairs, weeks=weeks, analyses=analyses, calendar=calendar, discovery=discovery)
    (out / 'index.json').write_bytes(encoded(index))
    return dict(papers=len(papers), analyses=len(analyses), discovery=len(discovery), eligible=sum(p.eligible for p in papers.values()), notes=len(notes),
                topics=len(topics), links=sum(map(len, links.values())) // 2,
                levels=dict(Counter(p.level for p in papers.values())), **cache.stats)


def publish(site, root, cache_path=None):
    """Stage files first. Mark the entry as available only after successful projection."""
    site, root = site.resolve(), root.resolve()
    if cache_path and any(cache_path.resolve().is_relative_to(p) for p in (site, root)):
        raise ValueError('Keep the disposable cache outside the site and repository')
    assets = ('insights.html', 'insights.js', 'insights.css')
    with TemporaryDirectory(dir=site.parent) as tmp:
        stage = Path(tmp)
        for name in assets:
            if (root / name).resolve() != root / name:
                raise ValueError('Symlinked research asset')
            shutil.copyfile(root / name, stage / name)
        with opened(cache_path) as cache:
            stats = project(site, root, stage / 'insights', cache)
        index = read(site, 'library/index.json')
        (stage / 'index.json').write_bytes(encoded(dict(index, insights=True)))
        for name in ('insights', *assets):
            (stage / name).replace(site / name)
        (stage / 'index.json').replace(site / 'library/index.json')
    return stats
