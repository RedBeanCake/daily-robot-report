// A Preview build need not coincide with a daily release. Never infer freshness
// from a count, the newest date, or the existence of a matching arXiv ID.
const indexDays=index=>[...new Set(index.map(d=>d.date))]
  .filter(d=>d<=new Date(Date.now()+8*3600000).toISOString().slice(0,10)).sort().reverse();
async function checksum(bytes){
  const hash=await crypto.subtle.digest('SHA-256',bytes);
  return Array.from(new Uint8Array(hash),x=>x.toString(16).padStart(2,'0')).join('');
}
async function readPack(){
  if(!mapDigest||!crypto.subtle)return null;
  try{
    const response=await fetch('map-index.json'+release,{signal:AbortSignal.timeout(3500)});
    const bytes=await response.arrayBuffer();
    if(response.ok&&await checksum(bytes)===mapDigest)return JSON.parse(new TextDecoder().decode(bytes));
  }catch{} // Optional acceleration only.
  return null;
}
let packPromise,firstStamp,fullIndex,mapDays,stamp;
function warmMap(){
  topicsData().catch(()=>{});
  packPromise??=readPack();
  firstStamp??=releaseStamp();
}
async function fresh(path){
  const res=await fetch('../'+path,{cache:'no-cache'});
  if(!res.ok)throw Error(path);
  return res;
}
async function releaseStamp(){
  try{
    const {sha256}=await (await fresh('release.json')).json();
    if(/^[a-f0-9]{64}$/.test(sha256))return sha256;
  }catch{}
  return null;
}
const verifiedPages=new Map();
async function readDay(entry){
  const {date,day_sha256:sha}=entry;
  if(!/^\d{4}-\d{2}-\d{2}$/.test(date))throw Error('Unexpected day');
  const key=sha&&date+':'+sha;
  if(key&&verifiedPages.has(key))return verifiedPages.get(key);
  const bytes=await (await fresh('library/days/'+date+'.json')).arrayBuffer();
  if(sha&&crypto.subtle&&await checksum(bytes)!==sha)throw Error('Release changed');
  const rows=JSON.parse(new TextDecoder().decode(bytes));
  if(!Array.isArray(rows)||rows.length!==entry.count)throw Error('Incomplete day');
  if(key&&crypto.subtle)verifiedPages.set(key,rows);
  return rows;
}
function indexed(){
  // Article links and direction drill-down always use complete, exact-version records.
  return fullIndex??=assemble(mapDays||dayIndex,null).catch(e=>{fullIndex=null;throw e;});
}
async function assemble(index,pack,topics){
  const days=indexDays(index),pages=new Map(index.map(e=>[e.date,e])),groups=new Map();
  if(!days.length)throw Error('No index');
  const missing=[];
  for(const day of days){
    const seed=pack?.pages[day],sha=pages.get(day).day_sha256;
    if(seed&&(sha?seed.sha===sha:stamp&&stamp===pack.release)){
      groups.set(day,unpackDay(day,seed.rows));
    }else missing.push(day);
  }
  while(missing.length)await Promise.all(missing.splice(0,5).map(async day=>{
    const rows=await readDay(pages.get(day));
    groups.set(day,pack?unpackDay(day,packDay(day,rows,topics)):
      rows.map(row=>({...row,report:hasReport(row)?row.report:null})));
  }));
  return combineDays(days,groups);
}
async function overview(index,pack,topics){
  if(!pack||JSON.stringify(pack.patterns)!==JSON.stringify(topics.map(t=>[t.key,t.pattern.source]))){
    const {records,days}=await indexed();
    const all=[...records.values()];
    return {days,counts:topics.map(t=>all.filter(p=>belongs(p,t)).length),recent:all.filter(p=>p.report).slice(0,5)};
  }
  const {records,days}=await assemble(index,pack,topics);
  const all=[...records.values()],picks=all.filter(p=>p.report).slice(0,5);
  // Only read the source day(s) of the five actual titles. Never link a
  // different version or use an old title in a partially switched release.
  const reports=new Map();
  await Promise.all([...new Set(picks.map(p=>p.date))].map(async d=>{
    const rows=await readDay(index.find(e=>e.date===d));
    reports.set(d,rows.filter(p=>validRow(p,d)&&hasReport(p)));
  }));
  const recent=picks.map(p=>reports.get(p.date).find(row=>pid(row)===pid(p)&&announced(row)===announced(p)));
  if(recent.some(p=>!p))throw Error('Report changed');
  return {days,counts:topics.map((_,i)=>all.filter(p=>p.mask&(1<<i)).length),recent};
}
async function fillMap(topics,old){
  const picks=$('#recentPicks'),y=desk.scrollTop;
  const active=()=>picks.isConnected;
  const intact=()=>active()&&desk.scrollTop===y;
  const initial=firstStamp;
  firstStamp=null;
  for(let attempt=0;attempt<2&&active();attempt++){
    try{
      const [before,index,pack]=await Promise.all([
        attempt===0&&initial||releaseStamp(),
        attempt===0&&initial&&dayIndex.length?dayIndex:fresh('library/index.json').then(r=>r.json()).then(d=>d.days),
        packPromise??=readPack()
      ]);
      if(!active())return;
      if(!before||stamp!==before||JSON.stringify(mapDays)!==JSON.stringify(index))fullIndex=null;
      stamp=before;mapDays=index;
      const result=await overview(index,attempt?null:pack,topics);
      if(before!==await releaseStamp())throw Error('Release switched');
      if(!active())return;
      const restore=intact()&&old?.desk;
      const labels=$$('#desk .topicRow em');
      result.counts.forEach((count,i)=>labels[i].textContent='近期索引 '+count+' 篇');
      $('#desk .intro').textContent='近期索引合并同版核心论文与关键词匹配结果，按公告日排列。方向内按版本去重，可跨方向。覆盖 '+result.days.at(-1)+' 至 '+result.days[0]+'。';
      picks.innerHTML=listPapers(result.recent);
      if(restore)desk.scrollTop=restore;
      return;
    }catch{
      if(!active())return;
      fullIndex=null;
    }
  }
  if(active()){
    $('#desk .intro').textContent='近期索引暂不可用，请刷新重试。仍可阅读各方向全景与专题。';
    for(const label of $$('#desk .topicRow em'))label.textContent='';
  }
}
