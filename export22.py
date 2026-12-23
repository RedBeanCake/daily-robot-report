from paper_external import *
from decimal import Decimal
d=Path('data/external')
f=d/'digest-2026-12-22.json'
edits=read_json(f,{})
papers=read_json(d/'discovery.json',{})['papers']
r=Path('/tmp/results22')
cache=read_json(r/'briefs.json',{})
ledger=next(iter(read_json(r/'ledger.json',{}).values()))
print(len(cache),Counter(t['status'] for t in ledger.values()),sum(Decimal(t.get('charge','0')) for t in ledger.values()))
seen=set()
for key,e in edits.items():
 pid,v=key.split('v')
 m=papers[pid]['metadata']
 k=binding(m)
 assert str(m['version'])==v
 if k not in cache:
  print(key,ledger.get(pid,{}).get('status'))
  continue
 assert ledger[pid]['status']=='generated'
 a=cached(cache,m)
 assert a and 'core_idea' in a
 e.update(a,binding=k,prompt_sha256=sha256(PROMPT.encode()).hexdigest(),model=cache[k]['model'],run=51254826020)
 seen.add(k)
assert seen==set(cache) and seen
write_json(f,edits)
