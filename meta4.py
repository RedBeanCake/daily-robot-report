from pathlib import Path
import time,requests,json,xml.etree.ElementTree as E
from bs4 import BeautifulSoup
out=Path('metrics');out.mkdir(exist_ok=True)
s=requests.Session();s.headers['User-Agent']='OhanaResearch/1.0 (+https://github.com/RedBeanCake/daily-robot-report)'
def dump(name,x):(out/name).write_text(json.dumps(x))
ids=Path('ids4.txt').read_text().splitlines()
log=[];meta={}
for n in range(0,len(ids),50):
 if n:time.sleep(4)
 try:
  res=s.get('https://export.arxiv.org/api/query',params=dict(id_list=','.join(ids[n:n+50]),max_results=50),timeout=30)
  log.append(res.status_code)
  if res.status_code in [403,429]:break
  if res.ok:
   for i in E.fromstring(res.content).findall('{*}entry'):
    k=i.findtext('{*}id').split('/')[-1].split('v')[0]
    if k in ids:meta[k]=[i.findtext('{*}published'),len(i.findtext('{*}summary') or '')]
 except Exception as e:log.append(type(e).__name__)
 dump('metadata.json',meta)
dump('log.json',log)
for i,url in enumerate(['https://www.alphaxiv.org/docs/mcp','https://www.alphaxiv.org/llms.txt']):
 try:
  r=s.get(url,timeout=20)
  dump('docs%d.json'%i,[r.status_code,BeautifulSoup(r.text,'html.parser').get_text(' ',strip=True)[:60000]])
 except:pass
