import json,time,requests,os,datetime,pathlib
from paper_signal_sources import alphaxiv as a
from paper_signal_sources.http_utils import HttpBudget
out=pathlib.Path("metrics")
out.mkdir(exist_ok=True)
def save(name,d):
 (out/name).write_text(json.dumps(d))
def stamp():return datetime.datetime.now(datetime.timezone.utc).isoformat()
key=os.getenv('ALPHAXIV_API_KEY')
src=HttpBudget(10,120,25).source("alphaxiv","api.alphaxiv.org",10,key)
parse=a.parse_feed
def capture(result):
 items,part=parse(result)
 save('hot.json',[{k:v for k,v in i.items() if k in ['type','universal_paper_id','title','publication_date','created_at','published','published_at','date','version','abstract','first_publication_date']} for i in items if isinstance(i,dict)])
 save('fields.json',list(items[0]))
 return items,part
a.parse_feed=capture
_,info,_=a.collect([],src,strict_coverage=True)
save('alpha.json',{k:v for k,v in info.items() if type(v) in (int,bool) or k in ['status','authentication','feed_complete']}|dict(at=stamp()))
s=requests.Session()
s.headers['User-Agent']='OhanaResearch/1.0 (+https://github.com/RedBeanCake/daily-robot-report)'
for day in range(8,16):
 date=f'2026-12-{day:02}'
 seen=set(); rows=[]; pages=[]
 for p in range(20):
  time.sleep(1)
  try:
   r=s.get('https://huggingface.co/api/daily_papers',params=dict(date=date,limit=100,p=p),timeout=20)
   pages.append(r.status_code)
   if not r.ok:break
   arr=r.json();pages.append(len(arr))
   if not arr:break
   n=len(seen)
   for t in arr:
    paper=t['paper']; pid=paper['id']
    if pid in seen:continue
    seen.add(pid)
    rows.append(dict(id=pid,title=paper.get('title'),published=paper.get('publishedAt'),listed=t.get('publishedAt'),submitted=paper.get('submittedOnDailyAt'),votes=paper.get('upvotes'),abstract=paper.get('summary')))
   if len(seen)==n:break
  except Exception as e:pages.append(type(e).__name__);break
 save(date+'.json',dict(at=stamp(),pages=pages,rows=rows))
for name in ['picks.xml','feed.xml','curated.json']:
 try:
  r=s.get('https://embodied-ai-radar.com/'+name,timeout=20)
  if r.ok:(out/name).write_bytes(r.content)
 except requests.RequestException:pass
