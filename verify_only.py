from scripts.library_daily import *
from tempfile import TemporaryDirectory
targets=[]
for f in sorted(Path('library/records').glob('*.json')):
 for r in json.loads(f.read_bytes()):
  if r.get('status')=='fetch_pending' and r.get('acquisition')=='not_available':
   p=metadata(r,Path('data/arxiv'))
   targets.append(dict(r,expected_abstract=p['abstract'],planned_l3=False,parse_selection_reason=r['reason']))
assert len(targets)==11
with TemporaryDirectory() as tmp:
 d=Path(tmp)
 res=acquire(targets,cache_dir=d,require_local_body=True,mode='l2-fallback')
 for r,item in zip(targets,res['results']):
  pdf=item.get('pdf') or {}
  try:
   req=prepare(r,item,d)
   if req: check_request(req)
   outcome=(req.parser_version,len(req.block_ids),len(json.loads(req.user_message)['paper_markdown'])) if req else 'pending'
  except Exception as e:
   outcome=type(e).__name__ if not isinstance(e,PDFError) else str(e)
  print('::notice::',r['id'],(item.get('html') or {}).get('status'),pdf.get('status'),pdf.get('reason'),pdf.get('verification_basis'),outcome)
 print('::notice::',res['budget'])
