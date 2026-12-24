"""Read the reader projection, never queues, raw model output or private caches."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone, timedelta

from .sections import sections, structured_results
from hashlib import sha256
import json
import re

ID = re.compile(r'[0-9]{4}\.[0-9]{4,5}')


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def digest(value):
    return sha256(encoded(value)).hexdigest()


def read(root, path):
    source = root / path
    if source.resolve() != source.absolute():
        raise ValueError("Symlink in paper input")
    return json.loads(source.read_bytes())


def text(value):
    return value.strip() if isinstance(value, str) else ''


def stamp(value):
    """Only expose ISO timestamps. Unknown timezone is not a historical cutoff."""
    try:
        dt = datetime.fromisoformat(text(value))
        if dt.tzinfo:
            return dt.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    except ValueError:
        pass
    return ''


def valid(row):
    return (ID.fullmatch(text(row.get('id'))) and type(row.get('version')) is int
            and row['version'] > 0 and text(row.get('title')))


@dataclass
class Paper:
    id: str
    version: int
    title: str
    abstract: str = ''
    title_zh: str = ''
    date: str = ''
    l1: str = ''
    brief: str = ''
    report: str = ''
    protocol: str = ''
    partial: bool = False
    tags: tuple = ()
    dates: dict = field(default_factory=dict)
    eligible: bool = False
    screening: tuple = ()
    experiments: list = field(default_factory=list)
    brief_sections: dict = field(default_factory=dict)
    issues: dict = field(default_factory=dict)

    @property
    def key(self):
        return f'{self.id}v{self.version}'

    @property
    def level(self):
        return ('L2' if self.report else '速览' if self.brief else 'L1' if self.l1
                else '摘要' if self.abstract else '题录')

    @property
    def reader(self):
        day = self.date or self.dates['外部首次发现'][:10]
        return f'./?date={day}&paper={self.key}' + ('' if self.date else '&source=fresh')

    def fingerprint(self):
        # Observations and heat may change daily without affecting scientific content.
        return digest([self.key, self.title, self.abstract, self.report, self.protocol,
                       self.partial, self.l1, self.brief, self.screening, self.experiments,
                       self.brief_sections, self.issues])

    def report_body(self, site):
        if not self.report:
            return ''
        if not re.fullmatch(re.escape(self.key) + r'-[a-f0-9]{16}\.md', self.report):
            raise ValueError('Unbound report')
        path = site / 'library/reports' / self.report
        if path.resolve() != path.absolute():
            raise ValueError('Symlinked report')
        data = path.read_bytes()
        if not data.strip() or self.report != f'{self.key}-{sha256(data).hexdigest()[:16]}.md':
            raise ValueError('Changed reading report')
        return data.decode()


def load(site, root):
    """Current reader identity wins. Only join dates for the identical archive version."""
    index = read(site, 'library/index.json')
    papers, archives, external = {}, {}, defaultdict(list)
    days = sorted({date.fromisoformat(d['date']).isoformat() for d in index['days']})
    for day in days:
        details = {(r['id'], r.get('version')): r.get('l1') or {}
                   for r in read(site, f'library/records/{day}.json')}
        flags = root / f'library/records/{day}.json'
        records = {(r['id'], r.get('version')): r for r in read(root, flags.relative_to(root))} if flags.is_file() else {}
        for row in read(site, f'library/days/{day}.json'):
            if not valid(row) or row.get('date') != day:
                continue
            pid, version = row['id'], row['version']
            if pid in papers and papers[pid].version >= version:
                continue
            archive = date.fromisoformat(row.get('archive') or day).isoformat()
            if archive not in archives:
                path = f'data/arxiv/{archive}.json'
                archives[archive] = {(r['id'], r.get('version')): r for r in read(root, path)['papers']}
            source = archives[archive].get((pid, version), {})
            record = records.get((pid, version), {})
            hashes = record.get('content_hashes') or {}
            abstract_hash = sha256(text(source.get('abstract')).encode()).hexdigest()
            title_hash = sha256(row['title'].encode()).hexdigest()
            if (source.get('title') != row['title'] or hashes.get('abstract_sha256', abstract_hash) != abstract_hash
                    or hashes.get('title_sha256', title_hash) != title_hash):
                source = {}
            when = {'首次提交': stamp(source.get('submitted_at')), '公告': day,
                    '版本更新': stamp(source.get('updated_at')), '归档采集': stamp(source.get('collected_at'))}
            eligible = (version == 1 and day == archive == source.get('announcement_date')
                        and not record.get('backfill_only') and source.get('announcement_type') in ('new', 'cross')
                        and when['归档采集'][:10] == day and bool(when['首次提交'])
                        and when['首次提交'][:10] <= day and bool(when['版本更新'])
                        and when['版本更新'][:10] <= day)
            l1 = details.get((pid, version), {})
            initial = record.get('l1') or {}
            screening = ()
            if initial.get('contribution') == l1.get('contribution'):
                screening = (initial.get('model'), initial.get('prompt_version'))
            papers[pid] = Paper(pid, version, row['title'], text(source.get('abstract')),
                                text(row.get('title_zh')), day, text(l1.get('contribution')),
                                report=text(row.get('report')), protocol=text(row.get('protocol')),
                                partial=row.get('status') == 'partial', tags=tuple(row.get('tags') or ()),
                                dates={k: v for k, v in when.items() if v}, eligible=eligible, screening=screening)
            p = papers[pid]
            if source and p.report:
                p.experiments = structured_results(root, record, p.key, p.report)
    for d in sorted(index.get('external_days', [])):
        day = date.fromisoformat(d).isoformat()
        for item in read(site, f'library/external/{day}.json'):
            if ID.fullmatch(text(item.get('id'))):
                external[item['id']].append(dict(item, snapshot=day))
    texts = {}
    for pid, items in external.items():
        row = items[-1]
        first = stamp(row.get('discovered'))
        if not first:
            continue
        p = papers.get(pid)
        if p is None:
            if not row.get('externalOnly') or not valid(row) or row.get('checkVersion'):
                continue
            day = first[:10]
            if row.get('textDay') != day:
                continue
            if day not in texts:
                texts[day] = read(site, f'library/external/text-{day}.json')
            p = Paper(pid, row['version'], row['title'])
            p.abstract = text(texts[day].get(p.key))
            p.dates['首次提交'] = stamp(row.get('published'))
            papers[pid] = p
        if not row.get('checkVersion') and (row.get('libraryDay') == p.date or not p.date):
            p.brief = text(row.get('brief'))
            p.title_zh = p.title_zh or text(row.get('title_zh'))
            reuse_briefs(p, items)
        p.dates['外部首次发现'] = first
        for item in items:
            event = item.get('event') or {}
            name = {'hf': 'HF', 'radar': 'Radar', 'hot': 'Hot'}.get(event.get('source'))
            at = stamp(event.get('at'))
            if name and at and at > p.dates.get(name + ' 观测', ''):
                p.dates[name + ' 观测'] = at
                if re.fullmatch(r'\d{4}-\d{2}-\d{2}', text(event.get('day'))):
                    p.dates[name + ' 归属日'] = event['day']
        p.dates = {k: v for k, v in p.dates.items() if v}
    return papers, days


def reuse_briefs(p, items):
    """V2 is durable. Digest edits belong only to one issue, never to the paper's model cache."""
    def columns(value):
        if not isinstance(value, dict):
            return {}
        data = {k: text(value.get(k)) for k in ('research_question', 'core_idea')}
        return data if all(data.values()) else {}

    for item in items:
        if (item.get('checkVersion') or item.get('version', p.version) != p.version
                or item.get('title', p.title) != p.title or item.get('libraryDay', '') != p.date):
            continue
        v2 = columns(item.get('brief_sections'))
        if v2 and '\n'.join(v2.values()) == p.brief:
            p.brief_sections = v2
            p.issues.clear()
            return
        edit = item.get('issue_brief')
        pair = columns(edit)
        if not pair or p.report:
            continue
        source = edit.get('source')
        event = item.get('event') or {}
        day = item['snapshot']
        # Match the daily reader's source and first-observation constraints.
        if not (event or item.get('discoveryOnly')):
            continue
        if event.get('source') != 'hf' and item['discovered'][:10] != day:
            continue
        if ((source == 'brief' and p.brief and text(item.get('brief')) == p.brief)
                or (source == 'abstract' and not p.brief and p.abstract)):
            issue = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
            p.issues[issue] = dict(pair, source=source, snapshot=day)


def excerpts(body):
    """Compatibility view, including all paragraphs of each approved column."""
    groups, _ = sections(body)
    return {name: '\n\n'.join(row['text'] for row in rows) for name, rows in groups.items()}


def extract(p, site):
    groups, anchors = sections(p.report_body(site), p.key, p.experiments)
    fields = dict.fromkeys(('question', 'method', 'training', 'evaluation', 'limitations', 'html'), '')
    if groups:
        # Keep short summaries for old clients. Complete entries survive curated overrides.
        for key in fields.keys() & groups.keys():
            fields[key] = groups[key][0]['text']
        fields.update(sections=groups, anchors=anchors, partial=p.partial)
        source = 'L2 报告' + ('（部分报告）' if p.partial else '')
        locator = '各项保留报告栏目和条目编号，b 编号仅在该报告内有效。'
    elif p.brief_sections:
        source, locator = '外部正文速览 · 双栏目', '已核验速览绑定 · 问题与思路，未经独立复现'
        fields.update(question=p.brief_sections['research_question'], method=p.brief_sections['core_idea'])
    elif p.brief or p.l1:
        source, locator = ('外部正文速览 · 旧版', '论文库 · 中文速览') if p.brief else ('L1 初筛', '论文库 · 初筛贡献')
        fields['summary'] = p.brief or p.l1
    else:
        source, locator = ('作者摘要', 'arXiv · Abstract') if p.abstract else ('题录', '')
    if p.issues:
        fields['issues'] = p.issues
    return dict(fields, source=source, locator=locator, report=p.report)
