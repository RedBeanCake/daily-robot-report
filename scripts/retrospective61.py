"""Offline, read-only simulation over the three pinned Ohana editions."""
import csv
import json
import re
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path


def tier(r,t):
    return 3 if min(r,t)>=4 and max(r,t)==5 else 2 if max(r,t)==5 or r==t==4 else 1


def read():
    seen=set()
    for day in ['2026-12-09','2026-12-10','2026-12-11']:
        for i,edition in enumerate(json.loads(Path(f'library/editions/{day}.json').read_bytes())):
            s=edition['summary']
            if not s.get('report'):
                continue
            pid=s['id']
            assert pid not in seen and s['date']==day
            seen.add(pid)
            raw=Path('library/reports',s['report']).read_bytes()
            digest=sha256(raw).hexdigest()
            assert s['report']==f"{pid}v{s['version']}-{digest[:16]}.md"
            text=raw.decode().split('<summary>R/T 评分依据与证据</summary>')[1]
            def field(pattern):
                value,=re.findall(pattern,text,re.M)
                return value
            r,t=[int(field(r'^- \*\*'+k+r' ([0-5])\*\*')) for k in 'RT']
            exclude=field(r'^- \*\*硬排除\*\* (是|否)')=='是'
            u=field(r'^- \*\*不确定\*\* (是|否)')=='是'
            yield dict(day=day,id=pid,version=s['version'],title=s['title'],r1=s['r'],t1=s['t'],r=r,t=t,
                       old=tier(s['r'],s['t']),tier=0 if exclude else tier(r,t),excluded=exclude,uncertain=u,
                       heat=s['heat'],code=s['code'],stage1=s['stage1'],index=i,report_sha256=digest)


def rank(x,signals):
    return (-x['tier'],-x['r'],-x['t'],-x['heat'] if signals else 0,-int(x['code']) if signals else 0,x['index'])


def compare(rows):
    for day in sorted({x['day'] for x in rows}):
        eligible=[x for x in rows if x['day']==day and not x['excluded']]
        for signals,col in [(False,'rt_rank'),(True,'rank')]:
            for i,x in enumerate(sorted(eligible,key=lambda a:rank(a,signals)),1):
                x[col]=i
        for x in rows:
            if x['day']==day and x['excluded']:
                x.update(rt_rank=None,rank=None)
    return rows


if __name__=='__main__':
    rows=compare(list(read()))
    out=Path(sys.argv[1])
    with (out/'history.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=rows[0])
        w.writeheader()
        for x in rows:
            w.writerow({**x,'title':("'"+x['title'] if x['title'].startswith(('=','+','-','@')) else x['title'])})
    (out/'history.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2))
    for day in sorted({x['day'] for x in rows})+['all','complete']:
        group=[x for x in rows if day=='all' or x['day']==day or day==x['stage1']]
        print(day,len(group),Counter(x['tier'] for x in group),Counter((x['tier']>x['old'])-(x['tier']<x['old']) for x in group),
              sum(x['r']==x['r1'] and x['t']==x['t1'] for x in group),
              [sum(0<(x['rank'] or 999)<=k<(x['rt_rank'] or 999) for x in group) for k in (5,10)])
    print(Counter((x['r'],x['t']) for x in rows if x['tier']))
    for k in 'rt':
        print(k,Counter(x[k]-x[k+'1'] for x in rows))
    print(Counter((x['old'],x['tier']) for x in rows))
