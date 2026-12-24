"""Parse the approved L2 rendering. Block IDs are local locators, not invented URLs."""
from collections import defaultdict
from html import unescape
import re

COLUMNS = {
    '研究问题': 'question', '核心思路': 'method', '技术方法': 'technique', '训练设置': 'training',
    '实验结果': 'evaluation', '科研启发': 'inspiration', '研究局限': 'limitations',
    'Task': 'question', 'Motivation': 'motivation', 'Challenge': 'challenge',
    'Core Idea': 'method', 'Methods': 'technique', 'Difference': 'difference',
    'Training Set': 'training', 'Base Model': 'backbone', 'Benchmark': 'testing',
    'Baselines': 'baselines', 'Results': 'evaluation', 'Limitations': 'limitations',
    'Inspiration': 'inspiration',
}
RESULT_FIELDS = {'benchmark': '基准', 'task': '任务', 'metric': '指标', 'method': '方法',
                 'value': '数值', 'unit': '单位', 'baseline': '基线', 'baseline_value': '基线数值',
                 'condition': '比较条件'}
BLOCK = re.compile(r'\bb[0-9]{6,}\b')


def plain(line):
    return unescape(re.sub(r'\\([\\_*[\]()\x60!|])', r'\1', line.replace('**', '')).strip())


def role(key, value):
    if value.startswith(('作者说明', '作者主张')):
        return '作者说明'
    if key == 'inspiration':
        return '研究建议'
    if key in ('difference', 'limitations', 'challenge') or value.startswith(('分析', '基于证据的分析')):
        return '报告分析'
    return '报告转述'


def structured_results(root, record, key, report):
    """Recover only the whitelist of experiment fields bound to the selected public report."""
    from .memory import read, digest
    if not report or record.get('protocol') != 'ohana-v61' or record.get('report') != report:
        return []
    try:
        first = record['first_key']
        if not re.fullmatch('[0-9a-f]{64}', first):
            return []
        binding = digest([first, record['input_sha256'], record['parse_hashes'], record['source_hash']])
        checksum = record['report_sha256']
        if (report != f'{key}-{checksum[:16]}.md' or record['binding'] != binding or
                record['report_binding'] != digest([binding, record.get('second_key'), checksum])):
            return []
        data = read(root, f'library/reports/{key}-{first[:16]}.json')
        if data['paper'] != dict(id=record['id'], version=record['version'], input_sha256=record['input_sha256']):
            return []
        if digest(data) != record['source_hash']:
            return []
        return [dict(text=' '.join(entry['text'].split()), blocks=entry['block_ids'],
                     fields={label: str(entry[k]) for k, label in RESULT_FIELDS.items()
                             if type(entry.get(k)) in (int, float, str) and str(entry[k]).strip()})
                for entry in data['analysis']['results']]
    except (OSError, AttributeError, TypeError, KeyError, ValueError):
        return []


def sections(body, paper_key='', results=()):
    """Respect the editor's entry numbers, even for their folded remaining results."""
    main, _, draft = body.partition('<summary>Stage 1')
    anchors, refs, matrix = {}, {}, {}
    for block, pid, fragment in re.findall(
            r'\[(b\d+)\]\(https://arxiv\.org/html/(\d{4}\.\d{4,5}v\d+)#([\w.-]+)\)', main):
        if pid == paper_key:
            anchors[block] = fragment
    for line in main.splitlines():
        match = re.fullmatch(r'- (.+?) (\d+) (?:· |→ .+? → )(.+)', line)
        if match and match[1] in COLUMNS:
            # The Stage 1 spot-check section uses different ordinals.
            if match[1].isascii() and ' → ' not in line:
                continue
            refs[match[1], int(match[2])] = list(dict.fromkeys(BLOCK.findall(match[3])))
        match = re.match(r'- \*\*Results (\d+)\*\* (.+)', line)
        if match:
            fields = dict(re.findall(r'\*\*([^*]+)\*\* (.*?)(?= · \*\*|$)', match[2]))
            matrix[int(match[1])] = {k: plain(v) for k, v in fields.items() if k in RESULT_FIELDS.values()}
    # Published two-stage reports carry limitations only in the attached analysis.
    if draft and '**Limitations**' in draft and '**Limitations**' not in main:
        for i, blocks in re.findall(r'- \*\*Limitations (\d+)\*\* 〔(.*?)〕', draft):
            refs['Limitations', int(i)] = BLOCK.findall(blocks)
        main += '\n**Limitations**\n' + draft.split('**Limitations**', 1)[1].split('\n**', 1)[0]
    entries = defaultdict(list)
    heading = ''
    for raw in main.splitlines():
        line = raw.strip()
        if line.startswith(('#', '<', '**')):
            heading = line.strip('#* ').removeprefix('<summary>').removesuffix('</summary>')
            if heading == '其余结果':
                heading = 'Results'
            continue
        if not line or heading not in COLUMNS:
            continue
        kind = COLUMNS[heading]
        n = len(entries[kind]) + 1
        value = plain(line.removeprefix('- '))
        blocks = refs.get((heading, n), [])
        label = role(kind, value)
        if ('原文证据（编号仅供定位）' in main or '编辑条目与原文证据' in main) and not blocks:
            label = '未核实'
        item = dict(text=value, section=heading, number=n, role=label, blocks=blocks)
        if heading == 'Limitations' and draft:
            item['stage'] = 'Stage 1'
        if kind == 'evaluation':
            if heading == 'Results' and matrix.get(n):
                item['experiment'] = matrix[n]
            elif heading == '实验结果' and n <= len(results):
                source = results[n-1]
                if blocks and source['blocks'] == blocks and source['text'] == value and source['fields']:
                    item['experiment'] = source['fields']
        entries[kind].append(item)
    used = {b for group in entries.values() for entry in group for b in entry['blocks']}
    return dict(entries), {b: anchor for b, anchor in anchors.items() if b in used}
