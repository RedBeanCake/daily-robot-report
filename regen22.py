from scripts.external_daily import *
import scripts.external_daily as daily
edits=ext.read_json(ROOT/'digest-2026-12-22.json',{})
papers=ext.read_json(ROOT/'discovery.json',{})['papers']
cache=ext.read_json(ROOT/'briefs.json',{})
rows=[]
for key in edits:
 pid,v=key.split('v')
 p=papers[pid]
 m=p['metadata']
 assert str(m['version'])==v and m['id']==pid and ext.binding(m) not in cache
 rows.append(dict(id=pid,action='brief_candidate',external=p))
assert len(rows)==97
print(len(rows),rows[0]['external'].keys())
daily.ROOT=Path('regen')
daily.ROOT.mkdir(exist_ok=True)
a=Account(daily.ROOT/'ledger.json', datetime.now(timezone.utc).date().isoformat(),min(Decimal(os.getenv('LIMIT','3')),Decimal('3')),time.monotonic()+6500)
print(len(pending(rows,{},a)))
if os.getenv('GITHUB_REF')=='refs/heads/ops/regen22':
 with TemporaryDirectory() as tmp:
  print(process(rows,Path(tmp),a,lambda:None))
