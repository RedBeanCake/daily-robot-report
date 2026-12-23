from scripts.library_daily import *
from tempfile import TemporaryDirectory
targets=[]
for f in sorted(Path('library/records').glob('*.json')):
 for r in json.loads(f.read_bytes()):
  if r.get('status')=='fetch_pending' and r.get('acquisition')=='not_available':
   p=metadata(r,Path('data/arxiv'))
   targets.append(dict(r,expected_abstract=p['abstract'],planned_l3=False,parse_selection_reason=r['reason']))
targets=[r for r in targets if r['id'] in ('2612.37187','2612.35592')]
import paper_pdf_parser as parser
import re, subprocess
original=parser.extract
def probe(raw,*,first_page=False):
 text=original(raw,first_page=first_page)
 if first_page:
  for opt in ('-raw','-layout','-bbox'):
   sample=subprocess.check_output(['prlimit','--as=1073741824','--cpu=10','--','pdftotext',opt,'-l','1','-','-'],input=raw,timeout=15,stderr=subprocess.DEVNULL).decode()
   print('::notice::',opt,'stamp',parser.STAMP.findall(sample)[:3], 'ids',re.findall(r'2612\.(?:37187|35592)v[0-9]+',sample)[:3], 'bracket',re.findall(r'\[cs\.[A-Z]{2}\]',sample)[:3])
  print('::notice:: default',parser.STAMP.findall(text)[:3],re.findall(r'2612\.(?:37187|35592)v[0-9]+',text)[:3])
 return text
parser.extract=probe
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
  print('::warning::',r['id'],(item.get('html') or {}).get('status'),pdf.get('status'),pdf.get('reason'),pdf.get('verification_basis'),outcome)
 print('::notice::',res['budget'])
