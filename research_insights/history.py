"""Opt-in, local, append-only replay of published research judgments."""
import argparse
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from os.path import abspath
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from .memory import Paper, digest, encoded, read, valid


def periods(days):
    """Yield the four most recent UTC calendar weeks intersecting the source range."""
    if not days:
        return
    first, last = date.fromisoformat(min(days)), date.fromisoformat(max(days))
    start = last - timedelta(days=last.weekday())
    for _ in range(4):
        sunday = start + timedelta(days=6)
        if sunday < first:
            break
        yield start.isoformat(), min(last, sunday).isoformat()
        start -= timedelta(weeks=1)


def references(report):
    """IDs needed to interpret one week's judgments or one topic's reading path."""
    ids = {pid for route in report.get('routes', []) for pid in route['ids']}
    for field in ('reading', 'examples'):
        ids.update(row['id'] for row in report.get(field, []))
    for field in ('items', 'comparisons', 'analyses'):
        for pair in report.get(field, []):
            ids.update((pair['a'], pair['b']))
    return ids


def evidence(site, index, ids):
    """Only the public passages supporting these judgments, independent of live URLs."""
    papers, shards = {}, {}
    for pid in sorted(ids):
        p = index['papers'][pid]
        if not valid(p) or p['id'] != pid:
            raise ValueError('论文标识不匹配')
        name = p['shard']
        prefix = sha256(pid.encode()).hexdigest()[:2]
        if not re.fullmatch(prefix + r'-[0-9a-f]{16}\.json', name):
            raise ValueError('论文分片名不匹配')
        if name not in shards:
            group = read(site, 'insights/' + name)
            if name != f'{prefix}-{digest(group)[:16]}.json':
                raise ValueError('论文分片校验失败')
            shards[name] = group
        detail = shards[name][pid]
        paper = Paper(pid, p['version'], p['title'], report=detail['report'])
        paper.report_body(site)  # Verify version and content. Never copy full drafts.
        fields = ('source', 'summary', 'quote', 'locator', 'html', 'support', 'dates', 'report',
                  'protocol', 'question', 'method', 'training', 'evaluation', 'limitations',
                  'sections', 'anchors', 'partial', 'issues')
        papers[pid] = {k: p[k] for k in ('version', 'title', 'date', 'level')}
        papers[pid].update({k: detail[k] for k in fields if k in detail})
    return papers


def week_index(index, *, fixed):
    reports = {}
    for week in index['calendar' if fixed else 'weeks']:
        start, end = week['start'], week['end']
        key = start if fixed else end
        day = date.fromisoformat(end)
        expected = day - timedelta(days=day.weekday() if fixed else 6)
        if key in reports or end > index['asOf'] or start != expected.isoformat():
            raise ValueError('周报起止日无效')
        for item in week['items']:
            a, b = (index['papers'][item[k]] for k in ('a', 'b'))
            if not (start <= a['date'] <= end and b['date'] and b['date'] <= a['date']
                    and a['version'] == b['version'] == 1):
                raise ValueError('周报包含非初版或跨截止日的证据')
        reports[key] = week
    return reports


def snapshot(site, tracked):
    index = read(site, 'insights/index.json')
    if index['schema'] != 1 or 'calendar' not in index:
        raise ValueError('需重新构建带自然周的研究索引')
    calendar = week_index(index, fixed=True)
    rolling = week_index(index, fixed=False)
    topics = {}
    for topic in index['topics']:
        members = references(topic)
        judgment = dict(topic)
        for field in ('comparisons', 'analyses'):
            judgment[field] = [p for p in index.get(field, [])
                               if p['a'] in members or p['b'] in members]
        topics[topic['id']] = judgment
    discovery = {row['id']: row for row in index.get('discovery', [])}
    ids = set(tracked).intersection(index['papers'])
    for report in [*calendar.values(), *rolling.values(), *topics.values(), *discovery.values()]:
        ids.update(references(report))
    if not calendar and not rolling and not topics:
        raise ValueError('无可存档的自然周或专题')
    return dict(asOf=index['asOf'], calendar=calendar, rolling=rolling, topics=topics,
                discovery=discovery, papers=evidence(site, index, ids))


def records(archive):
    """Check order and integrity before trusting any replay or extending the log."""
    archive = Path(abspath(archive))
    previous = ''
    for n, path in enumerate(sorted(archive.glob('revision-*.json')), 1):
        row = read(archive, path.name)
        checksum = row.pop('sha256')
        if (path.name != f'revision-{n:08}.json' or row['revision'] != n
                or row['schema'] != 1 or row['previous'] != previous or digest(row) != checksum):
            raise ValueError(f'快照断档或校验失败 {path.name}')
        previous = checksum
        yield dict(row, sha256=checksum)


def capture(site, archive):
    root = Path(__file__).resolve().parents[1]
    site, archive = site.resolve(), Path(abspath(archive))
    if (archive != archive.resolve() or archive.is_relative_to(root)
            or archive.is_relative_to(site) or site.is_relative_to(archive)):
        raise ValueError('请使用仓库和站点之外的独立本地目录，禁止符号链接')
    last, tracked = None, set()
    for last in records(archive):
        tracked.update(last['snapshot']['papers'])
    data = snapshot(site, tracked)
    if last and data == last['snapshot']:
        return last
    n = last['revision'] + 1 if last else 1
    now = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
    row = dict(schema=1, revision=n, recordedAt=now,
               previous=last['sha256'] if last else '', snapshot=data)
    row['sha256'] = digest(row)
    archive.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Publish complete bytes atomically. A concurrent writer can never replace a revision.
    with NamedTemporaryFile(dir=archive) as stage:
        stage.write(encoded(row))
        stage.flush()
        Path(stage.name).chmod(0o400)
        (archive / f'revision-{n:08}.json').hardlink_to(stage.name)
    return row


def metadata(row):
    return dict(revision=row['revision'], recordedAt=row['recordedAt'],
                asOf=row['snapshot']['asOf'], sha256=row['sha256'])


def choose(archive, revision, scope=None):
    selected = None
    for row in records(archive):
        if scope and scope[1] not in row['snapshot'][scope[0]]:
            continue
        if (revision == 'latest' or revision == str(row['revision'])
                or revision == 'first' and selected is None):
            selected = row
    if not selected:
        raise ValueError('找不到匹配的存档版本、周一日期或专题 ID')
    return selected


def view(row, scope=None, include=()):
    data = row['snapshot']
    if not scope:
        return data
    group, key = scope
    report = data[group].get(key)
    ids = references(report or {}).union(include)
    return {group: {key: report} if report else {},
            'papers': {k: v for k, v in data['papers'].items() if k in ids}}


def named(items, field):
    """Compare judgments by identity while preserving changes in reading order."""
    if field == 'routes':
        return {r['name']: r for r in items}
    if field == 'reading':
        return {r['id']: r for r in items}
    return {r['a'] + '/' + r['b']: r for r in items}


def changes(a, b, path=()):
    if a == b:
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(a.keys() | b.keys()):
            yield from changes(a.get(key), b.get(key), (*path, key))
    elif (len(path) == 3 and path[-1] in ('routes', 'reading', 'items', 'comparisons', 'analyses')
          and isinstance(a, list) and isinstance(b, list)):
        left, right = named(a, path[-1]), named(b, path[-1])
        if len(left) != len(a) or len(right) != len(b):
            yield dict(path=path, before=a, after=b)
            return
        if list(left) != list(right):
            yield dict(path=(*path, 'order'), before=list(left), after=list(right))
        yield from changes(left, right, path)
    else:
        yield dict(path=path, before=a, after=b)


def difference(before, after, scope=None):
    if before['revision'] > after['revision']:
        raise ValueError('起始版本晚于终止版本')
    left, right = view(before, scope), view(after, scope)
    if scope:
        if not left[scope[0]] and not right[scope[0]]:
            raise ValueError('两次记录均无该周报或专题')
        # Re-check every old reference even when it no longer appears in the report.
        right = view(after, scope, left['papers'])
        left = view(before, scope, right['papers'])
    missing = {}
    for group in ('calendar', 'rolling'):
        missing[group] = sorted(left.get(group, {}).keys() - right.get(group, {}).keys())
        if missing[group]:
            left = {**left, group: {k: v for k, v in left[group].items() if k in right[group]}}
    return dict(before=metadata(before), after=metadata(after), absentWeeks=missing['calendar'],
                absentRolling=missing['rolling'], changes=list(changes(left, right)))


def label(meta):
    return f"#{meta['revision']}  记录于 {meta['recordedAt']}  主库公告截至 {meta['asOf']}"


def show(data):
    for week in [*data.get('calendar', {}).values(), *data.get('rolling', {}).values()]:
        print(f"\n{week['start']} 至 {week['end']} UTC　{week['coverage']}")
        for item in week['items']:
            print(f"\n{item['title']}\n{item['change']}\n限制　{item['caution']}\n待查　{item['followup']}")
            for pid in (item['a'], item['b']):
                p = data['papers'][pid]
                print(f"  https://arxiv.org/abs/{pid}v{p['version']}　{p['title']}　{p['source']}　{p['locator']}")
    for topic in data.get('topics', {}).values():
        print(f"\n{topic['title']}　{topic['question']}\n{topic['description']}")
        for step in topic['reading']:
            print(f"  {step['id']}v{data['papers'][step['id']]['version']}　{step['why']}")
        for route in topic['routes']:
            print(f"  {route['name']}（{len(route['ids'])} 篇）　{route['mechanism']}　{route['limit']}")
        for item in topic['comparisons']:
            print(f"  精读　{item['title']}　{item['a']} / {item['b']}　{item['difference']}")
        if topic['analyses']:
            print(f"  另有 {len(topic['analyses'])} 组自动对读，完整证据见 --json。")
    for candidate in data.get('discovery', {}).values():
        print(f"\n候选专题　{candidate['title']}　{candidate['reason']}")


def brief(value):
    if value is None or value == '':
        return '无'
    if isinstance(value, dict):
        return (value.get('title') or value.get('why') or value.get('name')
                or f'{len(value)} 个字段，详见 --json')
    if isinstance(value, list) and value and isinstance(value[0], dict):
        return f'{len(value)} 条，详见 --json'
    return str(value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True, help='仓库、站点外的专用本地目录')
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('capture').add_argument('site', type=Path)
    commands.add_parser('list')
    for action in ('show', 'diff'):
        command = commands.add_parser(action)
        if action == 'diff':
            command.add_argument('before', help='起始版本号或 first')
        command.add_argument('revision', nargs='?', default='latest', help='版本号、first 或 latest')
        command.add_argument('--json', action='store_true')
        group = command.add_mutually_exclusive_group()
        group.add_argument('--week', help='周一日期 YYYY-MM-DD')
        group.add_argument('--rolling', help='滚动七天截止日 YYYY-MM-DD')
        group.add_argument('--topic', help='专题 ID')
    args = parser.parse_args()
    try:
        if args.action == 'capture':
            print(label(metadata(capture(args.site, args.archive))))
            return
        if args.action == 'list':
            for row in records(args.archive):
                data = row['snapshot']
                print(label(metadata(row)), '周一', *data['calendar'], '滚动截止', *data['rolling'],
                      '专题', *data['topics'])
            return
        choices = [('calendar', args.week), ('rolling', args.rolling), ('topics', args.topic)]
        scope = next(((group, key) for group, key in choices if key), None)
        if args.action == 'show':
            row = choose(args.archive, args.revision, scope)
            data = view(row, scope)
            if args.json:
                print(encoded(dict(metadata(row), snapshot=data)).decode())
            else:
                print(label(metadata(row)), '· 归档时的回顾判断，可能包含公告截止日以后的材料')
                show(data)
            return
        before = choose(args.archive, args.before, scope if args.before == 'first' else None)
        result = difference(before, choose(args.archive, args.revision), scope)
        if args.json:
            print(encoded(result).decode())
        else:
            print('原记录', label(result['before']), '\n后续记录', label(result['after']))
            for kind, key in [('自然周起始', 'absentWeeks'), ('滚动截止', 'absentRolling')]:
                for week in result[key]:
                    print(kind, week, '已不在当前周报中，保留原记录，仅核对后续论文证据。')
            print(f"共 {len(result['changes'])} 处变化")
            for change in result['changes']:
                print(' · '.join(change['path']), brief(change['before']), '→', brief(change['after']))
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
