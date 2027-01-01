(()=>{
'use strict';
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
function el(name, cls='', text='') {
  const node = document.createElement(name);
  node.className=cls;
  node.textContent=text;
  return node;
}
const icons = {
  search:'M16 16l5 5 M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0',
  history:'M3 4v6h6 M3 10a9 9 0 1 1 1 7 M12 7v5l3 2',
  layers:'M3 7l9-5 9 5-9 5z M3 12l9 5 9-5 M3 17l9 5 9-5',
  arxiv:'M12 2L2 12l10 10 10-10z M12 8l-4 4 4 4 4-4z',
  smile:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M8 14q4 5 8 0 M8 9h.2 M16 9h.2',
  list:'M3 4h18v16H3z M7 8h10 M7 12h10 M7 16h10',
  circle:'M19 12a7 7 0 1 1-14 0 7 7 0 1 1 14 0',
  book:'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14',
  check:'M5 12l5 5 9-10',
  filter:'M3 6h8m4 0h6M3 17h5m4 0h9M11 3v6m-3 5v6',
  left:'M15 6l-6 6 6 6',right:'M9 6l6 6-6 6',
  link:'M10 14l4-4 M8 11l-3 3a4 4 0 1 0 5 5l3-3 M11 8l3-3a4 4 0 1 1 5 5l-3 3',
  arrow:'M6 18L18 6 M7 6h11v11',
  star:'M12 2l3 7 7 .5-5.5 5 1.8 7-6.3-4-6.3 4 1.8-7L2 9.5 9 9z',
  code:'M7 7l-5 5 5 5 M17 7l5 5-5 5 M15 4l-6 16',
};
function icon(name,size=17) {
  const node=el('i');
  node.setAttribute('aria-hidden','true');
  // Only static paths from the local icon set enter this template.
  node.innerHTML=`<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[name]}"/></svg>`;
  return node;
}
$$('[data-icon]').forEach(n=>n.replaceWith(icon(n.dataset.icon)));
const mobile=matchMedia('(max-width:900px)');
const list=$('#list'), article=$('article'), search=$('#search');
const sources={
  all:['ALL PAPERS','论文动态'],
  arxiv:['ARXIV COLLECTION','具身科研'],
  fresh:['FIRST SEEN · 首次发现日','外部新增'],
  hf:['DAILY PAPERS','Hugging Face'],
  hot:['HOT · 榜单观测日','alphaXiv Hot'],
  radar:['CURATED · 加入日','Embodied AI Radar']
};
// These are browsing facets only. Never infer a source from HF votes or rewrite research labels.
const directions=[
  ['具身智能',/具身|机器人|操作策略|策略学习|空间智能|世界模型|\b(robot\w*|embodied|vla|wam|world models?|manipulation|locomotion|imitation learning)\b/i],
  ['基座模型与系统',/基座模型|基础模型架构|大模型架构|计算系统|\b(foundation models?|transformers?|attention|moe|scaling|inference systems?)\b/i],
  ['多模态模型',/多模态|视觉语言|\b(multi[- ]?modal\w*|vision[- ]language|vlms?|mllms?)\b/i],
  ['Agent 与推理',/智能体|推理|\b(agent\w*|reasoning|planning|tool use)\b/i],
  ['视觉与生成',/视觉|生成|扩散|\b(vision|visual|video|diffusion|generative|generation|flow matching)\b/i]
];
function topics(p){
  const fields=[p.topic,...p.tags,p.title,p.title_zh].filter(Boolean).join(' ');
  return directions.filter(([,pattern])=>pattern.test(fields)).map(([name])=>name);
}
for(const name of ['全部方向',...directions.map(([name])=>name)]){
  const button=el('button');
  button.dataset.topic=name==='全部方向'?'':name;
  button.append(el('i'),name,el('span'));
  $('#topics').append(button);
}
const labels={task:'研究任务',motivation:'研究动机',challenge:'技术挑战','core idea':'核心思想',
  difference:'技术差异',methods:'核心方法','base model':'基座模型','training set':'训练数据',
  benchmark:'评测基准',baselines:'对比方法',results:'实验结果',inspiration:'科研启发',limitations:'局限性'};
const defaults={source:'all',view:'all',days:null,level:null,linkLevel:null,topic:'',tag:''};
const state={...defaults};
let browsing=false, inIssue=false;
// Preserve marks created before the Ohana rebrand.
const storageKey='robot-papers:'+location.pathname.replace(/index\.html$/,'');
let marks={};
try {marks=JSON.parse(localStorage.getItem(storageKey))||{};} catch {$('#local').textContent='此浏览器无法保存阅读记录';}
const logoKey=storageKey+':avatar';
function setLogo(src){
  const mark=$('#brandMark');
  const custom=src && /^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(src);
  const img=el('img');
  img.alt='';
  mark.classList.toggle("default-avatar",!custom);
  img.fetchPriority='low';img.src=custom?src:'../avatar.png';
  mark.replaceChildren(img);
  $('#removeLogo').hidden=!custom;
}
try {setLogo(localStorage.getItem(logoKey));} catch {setLogo(null);}
$('#brandMark').onclick=()=>$('#logoUpload').click();
$('#logoUpload').onchange=async e=>{
  const file=e.target.files[0];
  e.target.value='';
  if(!file)return;
  if(!/^image\/(png|jpeg|webp|gif)$/.test(file.type)||file.size>5*1024*1024){
    toast('请选择 5 MiB 以内的 PNG、JPEG、WebP 或 GIF 图片');
    return;
  }
  try{
    const img=await createImageBitmap(file);
    const side=Math.min(img.width,img.height);
    const canvas=el('canvas');
    canvas.width=canvas.height=144;
    canvas.getContext('2d').drawImage(img,(img.width-side)/2,(img.height-side)/2,side,side,0,0,144,144);
    img.close();
    const src=canvas.toDataURL('image/png');
    setLogo(src);
    try {localStorage.setItem(logoKey,src);toast('头像已保存在此浏览器');}
    catch {toast('头像仅在本次访问中生效');}
  }catch{toast('无法读取这张图片，请换一张');}
};
$('#removeLogo').onclick=()=>{
  setLogo(null);
  try{localStorage.removeItem(logoKey);}catch{toast('仅在本次访问中恢复默认头像');}
};
const cache=new Map();
function load(url,raw=false) {
  if (!cache.has(url)) {
    cache.set(url,fetch('../'+url,{cache:'no-cache'}).then(r=>{
      if(!r.ok) throw Error('Unavailable');
      return raw?r.text():r.json();
    }).catch(e=>{cache.delete(url);throw e;}));
    if(cache.size>80)cache.delete(cache.keys().next().value);
  }
  return cache.get(url);
}
let dates=[], papers=[], filtered=[], selected=null, legacy=false, currentLoad=0, currentRead=0;
const pid=p=>p.version?p.id+'v'+p.version:p.id;
const localDay=()=>new Date().toLocaleDateString('sv-SE');
const todaySaved=id=>marks[id]?.saved && marks[id].savedDay===localDay();
function updateToday(){
  $('#today span').textContent=Object.keys(marks).filter(todaySaved).length;
}
const read=p=>!!marks[p.id]?.read && marks[p.id].read===pid(p);
const saved=p=>!!marks[p.id]?.saved;
const tags=p=>[...new Set([p.topic,...p.tags].filter(Boolean))];
function save(p,field){
  const record=marks[p.id]??={};
  record[field]=field==='read'?(read(p)?null:pid(p)):!saved(p);
  if(field==='saved')record.savedDay=record.saved?localDay():null;
  updateToday();
  try {localStorage.setItem(storageKey,JSON.stringify(marks));}
  catch {$('#local').textContent='仅在本次访问中保留阅读记录';}
  if(!browsing||state.view==='saved')filter();
}
function updateButtons() {
  const on=!!selected;
  const index=filtered.indexOf(selected);
  $('#position').textContent=on?`${index+1} / ${filtered.length}`:'';
  $('#prev').disabled=index<=0;
  $('#next').disabled=!on||index>=filtered.length-1;
  $$('.actions button').forEach(b=>b.disabled=!on);
  $('#read span').textContent=on&&read(selected)?'已读':'标记已读';
  $('#read').classList.toggle('on',on&&read(selected));
  $('#bookmark span').textContent=on&&saved(selected)?'已收藏':'收藏';
  $('#bookmark').classList.toggle('on',on&&saved(selected));
  $('#bookmark').setAttribute('aria-pressed', String(on&&saved(selected)));
}
// Only broaden implicit defaults. Keep dates and levels the reader explicitly selected.
const rangeDays=()=>state.days??7;
// A direct visit to bookmarks includes older papers. Preserve explicit browsing constraints.
const externalSource=(key=state.source)=>['hf','hot','radar','fresh'].includes(key);
let sourceChecks={}, externalError=false;
const baseDays=new Set(), externalDays=new Set();
const names={hf:'HF',radar:'Radar',hot:'alphaXiv',arxiv:'arXiv'};
function eventLabel(e){
  if(e.source==='hf')return 'HF 收录 '+e.day+(e.upvotes==null?'':' · ↑ '+e.upvotes);
  if(e.source==='hot')return 'alphaXiv 观测 '+e.day+(e.position==null?'':' · #'+e.position);
  return 'Radar 加入 '+e.day+(e.rating==null?'':' · 评分 '+e.rating);
}
function displayDay(p){
  if(!inIssue&&state.source==='fresh')return p.discovered.slice(0,10);
  return p.events?.[state.source]?.day||p.rangeDay||p.date;
}
// Membership follows the platform day. Dynamic fields belong to one UTC snapshot.
function historicalEvent(raw,end){
  const {source,day}=raw;
  const cutoff=Date.parse(end)+86400000;
  if(source==='hot'){
    const ts=Date.parse(raw.at);
    if(!(ts<cutoff)||new Date(ts).toISOString().slice(0,10)!==day)return null;
    return {source,day,at:raw.at,position:raw.position,version:raw.version};
  }
  const history=raw.observations??[[raw.at,source==='hf'?raw.upvotes:raw.rating,raw.version,raw.position]];
  let latest;
  for(const entry of history){
    const ts=Date.parse(entry[0]);
    if(ts<cutoff&&(!latest||ts>Date.parse(latest[0])))latest=entry;
  }
  const [at,value,version,position]=latest||[];
  return {source,day,at,version,position,[source==='hf'?'upvotes':'rating']:value};
}
function historicalSignals(p,end){
  const entries=Object.entries(p.signals||{});
  const visible=entries.filter(([,s])=>Date.parse(s?.observed_at)<Date.parse(end)+86400000);
  // A composite level cannot be reconstructed from a subset of its inputs.
  if(visible.length!==entries.length||!entries.length){
    p.signals=Object.fromEntries(visible);
    p.heat=null;
  }
}
async function addExternal(byId,days){
  const lookups=new Map();
  const end=days[0];
  const windowDays=singleDay()?dates.filter(d=>d<=end&&Date.parse(end)-Date.parse(d)<7*86400000):days;
  for(const day of windowDays){
    if(!externalDays.has(day))continue;
    const extraDay=!days.includes(day);
    const items=await load('library/external/'+day+'.json');
    for(const item of items){
      const {libraryDay,event:raw,...extra}=item;
      if(extraDay&&raw?.source!=='radar')continue;
      let event=raw&&historicalEvent(raw,end);
      const stamp=sourceChecks[day]?.hotAt;
      if(raw?.source==='hot'&&(!event||(stamp&&Date.parse(raw.at)!==Date.parse(stamp)))){
        if(extra.discovered.slice(0,10)!==day)continue;
        event=null;
      }
      let paper=byId.get(extra.id);
      if(!raw&&!extra.discoveryOnly){
        if(paper?.date===day){
          paper.brief=extra.brief;
          paper.brief_sections=extra.brief_sections;
          paper.title_zh ||= extra.title_zh;
        }
        continue;
      }
      if(!paper){
        if(libraryDay&&!lookups.has(libraryDay)){
          lookups.set(libraryDay,new Map((await shard(libraryDay)).map(p=>[p.id,p])));
        }
        const row=libraryDay?lookups.get(libraryDay).get(extra.id):{...extra,date:day};
        if(!row)continue;
        paper={...row,rangeDay:day,sources:[],directions:topics(row),radarOnly:extraDay};
        byId.set(row.id,paper);
      }
      if(extraDay&&!paper.radarOnly){
        if(!paper.rollingRadar)paper.rollingRadar=event;
        paper.rollingConflict ||= extra.checkVersion;
        continue;
      }
      if(extra.observedSources)paper.observedSources=extra.observedSources;
      paper.events??={};
      if(event&&!paper.events[event.source]){
        paper.sources.push(event.source);
        paper.events[event.source]=event;
      }
      paper.discovered=extra.discovered;
      paper.firstSeenInRange=days.includes(extra.discovered.slice(0,10));
      paper.published=extra.published;
      if(extra.checkVersion)paper.checkVersion=true;
      paper.title_zh ||= extra.title_zh;
      paper.brief=extra.brief;
      paper.brief_sections=extra.brief_sections;
    }
  }
}
function allBookmarks(){
  return state.days===null&&!state.level&&!state.topic&&!state.tag&&!search.value.trim()&&state.source==='all';
}
const singleDay=()=>state.days===0||state.days===1;
function dateRange(){
  const days=rangeDays();
  if(days==='all')return [...dates];
  if(!days)return [$('#date').value];
  return dates.filter(d=>Date.parse(dates[0])-Date.parse(d)<days*86400000);
}
async function shard(day){
  if(!legacy[day])return load('library/days/'+day+'.json');
  const runs=await Promise.all(legacy[day].map(f=>load('data/paper-filter/'+f)));
  return runs.flatMap(run=>run.papers.filter(p=>p.status==='success'&&p.announcement_date===day).map(p=>({
    id:p.id,title:p.title,title_zh:p.title_zh,date:p.announcement_date,score:p.score,
    reasonV2:p.reason,tags:[],status:'l1'
  })));
}
async function refresh(preferred){
  const request=++currentLoad;
  ++queryId;
  const days=dateRange();
  const range=days.filter(d=>baseDays.has(d));
  $('#count').textContent='…';
  list.replaceChildren(el('p','hint','正在加载论文索引…'));
  try{
    const pages=[];
    while(range.length){
      pages.push(...await Promise.all(range.splice(0,4).map(shard)));
      if(request!==currentLoad)return;
    }
    const byId=new Map();
    for(const page of pages){
      for(const p of page){
        if(!byId.has(p.id))byId.set(p.id,{...p,sources:['arxiv'],directions:topics(p)});
      }
    }
    let failed=false;
    try{await addExternal(byId,days);}
    catch{failed=true;toast('部分外部来源暂不可用');}
    if(request!==currentLoad)return;
    externalError=failed;
    papers=[...byId.values()];
    for(const p of papers)historicalSignals(p,days[0]);
    // Legacy shares used base IDs. Never substitute a different explicitly requested version.
    const linked=preferred && papers.find(p=>pid(p)===preferred||p.id===preferred);
    if(linked)preferred=pid(linked);
    // A shared paper always takes precedence over the landing-page preference.
    state.linkLevel=preferred?(linked?levelOf(linked):'all'):null;
    const options=[...new Set(papers.flatMap(tags))].sort((a,b)=>a.localeCompare(b,'zh'));
    $('#tag').replaceChildren(new Option('全部研究标签',''),...options.map(v=>new Option(v,v)));
    if(!options.includes(state.tag))state.tag='';
    $('#tag').value=state.tag;
    await filter(preferred,true);
  }catch{
    if(request===currentLoad)list.replaceChildren(el('p','hint','索引加载失败，请刷新重试。'));
  }
}
const abstractCache=new Map();
async function abstracts(day){
  if(!abstractCache.has(day)){
    if(day.startsWith('external:')){
      const index=await load('library/external/text-'+day.slice(9)+'.json');
      return new Map(Object.entries(index));
    }
    const data=await load('data/arxiv/'+day+'.json');
    const items=new Map();
    for(const p of data.papers){
      items.set(pid(p),p.abstract);
      items.set(p.id,p.abstract);
    }
    abstractCache.set(day,items);
    if(abstractCache.size>32)abstractCache.delete(abstractCache.keys().next().value);
  }
  return abstractCache.get(day);
}
function fullRating(p){
  const v=p.fulltext_rt;
  return v && [v.r,v.t].every(x=>Number.isInteger(x)&&x>=0&&x<=5)
    && typeof v.excluded==='boolean' && typeof v.uncertain==='boolean' ? v : null;
}
function priorityGroup(p,rating){
  if(!p.report)return 3;
  if(!rating||rating.excluded)return 2;
  return rating.r>=4&&rating.t>=4?0:1;
}
function rank(a,b,mode=$('#sort').value){
  if(mode==='native'&&externalSource()){
    if(state.source==='fresh')return b.discovered.localeCompare(a.discovered)||a.id.localeCompare(b.id);
    const x=a.events[state.source], y=b.events[state.source];
    return y.day.localeCompare(x.day)||(x.position??Infinity)-(y.position??Infinity)||a.id.localeCompare(b.id);
  }
  if(mode==='title')return a.title.localeCompare(b.title,'en');
  const x=a.report?fullRating(a):a, y=b.report?fullRating(b):b;
  const r=(y?.r??-1)-(x?.r??-1), t=(y?.t??-1)-(x?.t??-1);
  const heat=(b.heat||0)-(a.heat||0);
  const group=priorityGroup(a,x)-priorityGroup(b,y);
  // Within the top group R then T gives 5/5, 5/4, 4/5, 4/4.
  // Stable sort preserves the loaded index order on exact ties.
  const primary=mode==='priority'?group:mode==='time'?displayDay(b).localeCompare(displayDay(a)):
    mode==='heat'?heat:mode==='tr'?t:r;
  return primary||r||t||(b.score||0)-(a.score||0)||heat||Number(!!b.code)-Number(!!a.code);
}
const views={today:p=>todaySaved(p.id),all:()=>true,read,unread:p=>!read(p),saved};
const levelNames={brief:'仅中文速览',l2:'全文论文',l1:'相关论文',all:'全部论文'};
function levelOf(p){
  if(p.report)return 'l2';
  return ['A','B'].includes(p.category)&&p.status!=='screen_pending'?'l1':'all';
}
function currentLevel(view,source=state.source){
  if(inIssue||view==='today')return state.level||'all';
  if(state.level)return state.level;
  if(externalSource(source))return 'all';
  if(search.value.trim()||view==='saved'||view==='read')return 'all';
  if(source===state.source&&state.linkLevel)return state.linkLevel;
  const pool=papers.filter(p=>facets.source(p,source));
  if(pool.some(p=>inSource(p,source).report))return 'l2';
  if(source==='all'&&pool.some(p=>p.externalOnly))return 'all';
  if(pool.some(p=>levelOf(p)==='l1'))return 'l1';
  // Older V2 records have no R/T category. Do not invent one.
  return pool.length&&pool.every(p=>p.score!=null)?'all':'l2';
}
const facets={
  source:(p,value)=>{
    if(value==='radar')return Boolean(p.rollingRadar||p.events?.radar);
    if(p.radarOnly)return false;
    if(inIssue&&value==='fresh')return Boolean(p.origins);
    if(value==='fresh')return state.days===null?p.discovered?.slice(0,10)===dates[0]:p.firstSeenInRange;
    if(value==='hot'&&state.days===null&&latestHotAt)return p.events?.hot?.at===latestHotAt;
    return value==='all'||p.sources.includes(value);
  },
  topic:(p,value)=>!value||p.directions.includes(value),
  level:(p,value)=>value==='all'||(value==='brief'?Boolean(p.brief&&!p.report):levelOf(p)===value),
  view:(p,value)=>views[value](p)
};
function matches(p,filters,except){
  return Object.entries(facets).every(([name,match])=>name===except||match(p,filters[name]));
}
// Do not attach the main edition's report to an incompatible external version.
function inSource(p,source){
  if(source==='arxiv'||(source==='all'&&p.sources.includes('arxiv')))return p;
  const event=source==='radar'&&p.rollingRadar||p.events?.[source];
  const mismatch=p.checkVersion||(source==='radar'&&p.rollingConflict)||
    (event?.version&&event.version!==p.version);
  if(!mismatch&&!(source==='radar'&&p.rollingRadar))return p;
  const row={...p};
  if(p.rollingRadar&&source==='radar'){
    row.events={...p.events,radar:event};
    row.sources=[...new Set([...p.sources,'radar'])];
  }
  if(mismatch)Object.assign(row,{checkVersion:true,report:null,brief:null,brief_sections:null,fulltext_rt:null});
  return row;
}
function sourceCounts(subset,filters){
  // Match the target view, including its implicit level and version checks.
  for(const button of $$('#sources [data-source]')){
    const source=button.dataset.source;
    const level=currentLevel(filters.view,source);
    const target={...filters,source,level};
    const count=subset.filter(p=>facets.source(p,source)&&matches(inSource(p,source),target,'source')).length;
    const field=button.querySelector('span');
    field.textContent=count;
    field.title=levelNames[level]+' · '+count+' 篇';
  }
}
function sourceNote(){
  const end=dateRange()[0], check=sourceChecks[end]||{};
  const radar=papers.map(p=>p.rollingRadar||p.events?.radar).filter(Boolean);
  const newest=radar.map(e=>e.day).sort().pop();
  const stamp=check.radar&&Date.parse(check.at)<Date.parse(end)+86400000&&check.at||radar.map(e=>e.at).filter(Boolean).sort().pop();
  const notes=[];
  if(state.source==='fresh')notes.push('按 Ohana 首次发现日期');
  if(!state.level&&currentLevel(state.view,'all')!==currentLevel(state.view,'hf'))
    notes.push('主库默认看 L2，外部默认看全部');
  if(singleDay())notes.push('Radar 单列近7日精选');
  if(state.days===null)notes.push('外部新增、Hot 仅计最新');
  if(state.source==='radar'){
    if(newest)notes.push('最新加入 '+newest);
    if(stamp)notes.push('采集 '+stamp.slice(0,16).replace('T',' ')+' UTC');
    if(check.radar&&check.radar!=='success')notes.push('采集失败，保留历史记录');
    else if(!check.radar&&stamp?.slice(0,10)!==end)notes.push('缺少同期观测');
  }
  if(state.source==='hot'&&check.hot!=='success'&&(check.hot||!singleDay()))
    notes.push(check.hot==='partial'?'榜单部分可识别':check.hot?'榜单获取失败':'缺少快照状态');
  if(state.source==='hf'&&!check.hf?.[end])notes.push(check.hf?'当日列表不完整':'缺少同期采集状态');
  if(externalError||(!externalDays.size&&!Object.keys(check).length))notes.push('缺少外部数据');
  if(singleDay()&&!check.hot&&!papers.some(p=>p.events?.hot))notes.push('无 Hot 快照');
  if(singleDay()&&state.source==='fresh'&&!Object.keys(check).length)notes.push('无采集记录');
  if(['radar','hf'].includes(state.source)&&(state.source==='radar'?radar.some(e=>!e.at):papers.some(p=>p.events?.hf&&!p.events.hf.at)))
    notes.push('含按收录日补录的论文');
  $('#sourceNote').textContent=notes.join(' · ');
}
let queryId=0;
async function filter(preferred,reset=false) {
  $('#today').classList.toggle("active",state.view==="today");
  $('#libraryMode').classList.toggle("active",!browsing&&state.view!=="today");
  const q=++queryId;
  const filters={...state,days:rangeDays(),level:currentLevel(state.view)};

  for(const name of [...Object.keys(facets),'days']){
    $$('[data-'+name+']').forEach(b=>{
      const on=b.dataset[name]===String(filters[name]);
      b.classList.toggle('on',on);
      b.setAttribute('aria-pressed',String(on));
    });
  }
  const [scope,title]=sources[state.source];
  const latest=state.days===null&&['fresh','hot'].includes(state.source);
  $('#scope').textContent=inIssue?'每日速读 · '+issue.value:scope;
  if(latest)$('#scope').textContent+=' · '+(state.source==='fresh'?dates[0]:latestHot||'暂无观测');
  const pending=$('#pendingExternal');
  pending.hidden=!externalSource()||!pending.textContent;
  $('#listTitle').textContent=state.view==='saved'?'我的收藏':
    externalSource()?title:levelNames[filters.level];
  const terms=search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  let subset=papers.filter(p=>!state.tag||tags(p).includes(state.tag));
  if(terms.length){
    const groups=new Map();
    for(const p of subset){
      const day=p.externalOnly?'external:'+p.textDay:p.archive||p.date;
      if(!groups.has(day))groups.set(day,[]);
      groups.get(day).push(p);
    }
    let incomplete=false;
    const hits=new Set();
    const days=[...groups.keys()];
    while(days.length && q===queryId){
      await Promise.all(days.splice(0,4).map(async day=>{
        const texts=await abstracts(day).catch(()=>{incomplete=true;});
        for(const p of groups.get(day)){
          const text=[p.id,p.title,p.title_zh,p.brief,...tags(p),texts?.get(pid(p))].join(' ').toLowerCase();
          if(terms.every(word=>text.includes(word)))hits.add(p);
        }
      }));
    }
    if(q!==queryId)return;
    if(incomplete)toast('部分摘要不可用，已搜索其余数据');
    subset=subset.filter(p=>hits.has(p));
  }
  sourceCounts(subset,filters);
  if(inIssue&&pendingIssue)pendingCounts();else if(inIssue)$('#sourceNote').textContent='各平台可能重叠，合计已去重。';
  else sourceNote();
  subset=subset.filter(p=>facets.source(p,state.source)).map(p=>inSource(p,state.source));
  for(const [name,match] of Object.entries(facets)){
    if(name==='source')continue;
    const group=subset.filter(p=>matches(p,filters,name));
    for(const b of $$('[data-'+name+']')){
      const value=b.dataset[name];
      // Read/saved views can relax the implicit L2 filter. Count what selecting them shows.
      const level=name==='view'?currentLevel(value):filters.level;
      const pool=level===filters.level?group:subset.filter(p=>matches(p,{...filters,level},name));
      let count=pool.filter(p=>match(p,value)).length;
      if(name==='view'&&value==='saved'&&allBookmarks()){
        count=Object.values(marks).filter(m=>m?.saved).length;
      }
      b.querySelector('span').textContent=count;
    }
  }
  filtered=subset.filter(p=>matches(p,filters)).sort(rank);
  $('#count').textContent=filtered.length;
  if(inIssue){
    filtered.sort((a,b)=>a.issueIndex-b.issueIndex);
    $('#listTitle').textContent='本期速读';
    if(browsing){renderStories(reset);syncReader();return;}
  }
  if(state.view==='today')$('#listTitle').textContent='今日收藏';
  const prior=selected;
  selected=preferred ? filtered.find(p=>pid(p)===preferred) : !reset && filtered.find(p=>p===prior);
  if(!preferred)selected ||= filtered[0];
  list.replaceChildren();
  if(!selected){
    const message=preferred?'该版本不在当前索引中，请从列表选择其他论文。':
      state.source==='hf'&&!externalDays.size?'Hugging Face 论文库尚未接入。':'没有符合条件的论文，请调整日期或筛选项。';
    list.append(el('p','hint',message));
    if(!preferred&&filters.level!=='all'){
      const widen=el('button','widen','查看全部层级');
      widen.onclick=()=>$('#levels [data-level="all"]').click();
      list.append(widen);
    }
    document.body.classList.remove('reading');
    article.replaceChildren(el('p','hint','请选择论文'));
    document.title='Ohana Research · 个人科研论文库';
    advanceReader();
    
  }
  appendPage(0);
  if(!preferred)syncReader();
  if(reset||prior!==selected)list.scrollTop=0;
  if(selected&&(reset||prior!==selected))choose(selected,false,!!preferred);
  updateButtons();
}
function appendPage(start){
  let end=Math.min(filtered.length,start+50);
  if(!start&&selected)end=Math.max(end,filtered.indexOf(selected)+1);
  for(const p of filtered.slice(start,end))list.append(card(p));
  if(end<filtered.length){
    const more=el('button','hint','加载更多论文');
    more.id='more';
    more.onclick=()=>{more.remove();appendPage(end);};
    list.append(more);
  }
}
function status(p){
  if(p.brief_sections?.source==='abstract'&&!p.checkVersion)return '仅据摘要';
  if(p.checkVersion&&!p.report)return '版本待核对';
  if(p.status==='report_invalid')return '报告待核对';
  if(p.externalOnly)return p.brief?'正文速览':'基础信息';
  if(!p.report&&!p.brief&&['pending','fetch_pending'].includes(p.status))return p.status==='pending'?'待全文分析':'全文待重试';
  if(p.brief&&!p.report)return '正文速览';
  if(p.report)return p.core_incomplete?'L2 核心信息不全':'L2 全文';
  if(p.status==='screen_pending')return '待初筛';
  return p.category?'L1 · '+p.category:'L1 初筛';
}
function badge(p){
  return el('span','badge '+(p.core_incomplete||p.status==='screen_pending'?'wait':p.report?'l2':''),status(p));
}
function paperTitle(container,p){
  const title=el('h2','',p.title);
  title.lang='en';
  container.append(title);
  const zh=typeof p.title_zh==='string'?p.title_zh.trim():'';
  if(zh && zh!==p.title)container.append(el('p','title-zh',zh));
}
function scores(container,p,initial=false){
  if(p.report&&!initial){
    const v=fullRating(p);
    if(!v){container.append('暂无有效复评');return;}
    container.append(el('span','score','复评 R '+v.r),el('span','score t','T '+v.t));
    if(v.excluded)container.append('复评排除');
    if(v.uncertain)container.append('待核实');
    return;
  }
  if(p.r!=null&&p.t!=null)container.append(el('span','score','R '+p.r),el('span','score t','T '+p.t));
  if(p.score!=null)container.append(el('span','score','V2 · '+p.score+'/10'));
}
function heat(p){
  const node=el('span','hot');
  const event=p.events?.[state.source];
  if(event){
    const value=event.source==='radar'?event.rating:event.upvotes??event.position;
    if(value!=null)node.append((event.source==='hot'?'#':event.source==='hf'&&event.upvotes!=null?'↑ ':event.source==='radar'?'评分 ':'顺序 ')+value);
    node.title=eventLabel(event);
    return node;
  }
  const f=p.signals||{};
  if(f.hf_upvotes?.value!=null)node.append('HF '+f.hf_upvotes.value);
  if(f.github_stars?.value!=null)node.append(icon('star',14),String(f.github_stars.value));
  if(!node.childNodes.length&&f.alphaxiv_rank?.value!=null)node.append('α #'+f.alphaxiv_rank.value);
  if(p.code)node.append(icon('code',15));
  node.title='观测时的信号。α 表示返回列表位置，代码标记表示有可访问实现候选';
  return node;
}
function card(p){
  const box=el('div','item');
  box.classList.toggle('active',p===selected);
  box.classList.toggle('seen',read(p));
  box.tabIndex=0;
  box.dataset.id=pid(p);
  const row=el('div','row');
  if(!read(p))row.append(el('span','unread'));
  const date=el('time','',displayDay(p).slice(5));
  date.dateTime=date.title=displayDay(p);
  const label=externalSource()&&state.source!=='fresh'?names[state.source]:
    (p.observedSources||p.sources).map(k=>names[k]).join(' · ')||'外部新增';
  row.append(el('span','badge blue',label),badge(p),date);
  const book=el('button','book'+(saved(p)?' on':''));
  book.setAttribute('aria-label',saved(p)?'取消收藏':'收藏');
  book.append(icon('star',17));
  book.onclick=e=>{e.stopPropagation();save(p,'saved');};
  row.append(book);
  const info=el('div','row');
  scores(info,p);
  const direction=p.directions[0]||p.topic;
  if(direction)info.append(el('span','topic',direction));
  info.append(heat(p));
  box.append(row);
  paperTitle(box,p);
  const note=versionNote(p);
  if(note)box.append(el('div','meta',note));
  box.append(info);
  box.onclick=()=>choose(p,true,true);
  box.onkeydown=e=>{if(e.key==='Enter'&&e.target===box)box.click();};
  return box;
}
let intent=null;
function choose(p,push=false,open=false){
  selected=p;
  if(open)document.body.classList.add('reading');
  if(open)readAddress(p,push);
  while(!$('.item[data-id="'+pid(p)+'"]')&&$('#more'))$('#more').click();
  $$('.item').forEach(n=>n.classList.toggle('active',n.dataset.id===pid(p)));
  if(!mobile.matches)$('.item.active')?.scrollIntoView({block:'nearest'});
  updateButtons();
  if(!mobile.matches||document.body.classList.contains('reading'))pendingArticle=show(p,open&&(push||intent===pid(p)));intent=null;
}
function link(text,href){
  const a=el('a','',text);
  a.href=href;a.target='_blank';a.rel='noopener noreferrer';
  return a;
}
// Render only the controlled report grammar. No HTML or arbitrary URLs from paper/model strings.
function inline(node,line){
  const pattern=/\[([\w.-]+)\]\((https:\/\/arxiv\.org\/html\/[\d.]+v\d+#[\w.:-]+)\)|\*\*([^*]+)\*\*/g;
  let at=0;
  for(const m of line.matchAll(pattern)){
    node.append(line.slice(at,m.index),m[3]?el('strong','',m[3]):link(m[1],m[2]));
    at=m.index+m[0].length;
  }
  node.append(line.slice(at));
}
function renderReport(node,md){
  const stack=[node];

  for(let line of md.split('\n')){
    line=line.trim();
    if(!line)continue;
    const parent=stack.at(-1);
    if(line==='<details>'){
      const detail=el('details');
      parent.append(detail);stack.push(detail);continue;
    }
    if(line==='</details>'){if(stack.length>1)stack.pop();continue;}
    if(line.startsWith('<summary>')&&line.endsWith('</summary>')){
      parent.append(el('summary','',line.slice(9,-10)));continue;
    }
    if(line.startsWith('#### ')){
      const h=el('h4');
      h.textContent=line.slice(5);
      parent.append(h);continue;
    }
    if(line.startsWith('**研究标签**')&&stack.length===1)continue;
    const field=line.match(/^\*\*([^*]+)\*\*$/);
    if(field){
      const name=labels[field[1].toLowerCase()];
      const h=el('h5','',name||field[1]);
      if(name)h.append(el('small','',field[1]));
      parent.append(h);continue;
    }
    const p=el('p',line.startsWith('- ')?'bullet':'');
    inline(p,line.replace(/^- /,'').replace(/\\([*_\[\]`])/g,'$1'));
    parent.append(p);
  }
}
// The manifest contains versioned local image digests, never URLs supplied by a paper.
const plateRoot='plates/',legacyRoot='../library/plates/';
async function plateRecord(report){
  const record=(await resource('illustrations.json'))[report];
  if(!sourceReports.has(report))return record;
  try{
    const map=await fetch('locations/'+report+'.json'+release,{cache:'force-cache'}).then(r=>r.json());
    if(map.report!==report||map.schema!==3||!Array.isArray(map.plates))return record;
    if(!record)return map;
    if(record.pdf!==map.pdf)return record;
    const plates=record.plates.map(old=>{
      const v=map.plates.find(x=>x.code===old.code&&x.page===old.page);
      return v?.rect&&old.status!=='image'?{...old,...v}:old;
    });
    for(const v of map.plates)if(!plates.some(x=>x.code===v.code)&&plates.length<5)plates.push(v);
    return {...record,plates,size:map.size};
  }catch{return record;}
}
const sourceReports=new Set(["2612.04896v1-db5325d7e8062afc.md", "2612.11851v1-71d2daebe49ec226.md", "2612.12116v1-c2fca33242872503.md", "2612.12304v1-2e34b557839148cc.md", "2612.12606v1-e89388aa96fa7108.md", "2612.12927v1-7711328f52731949.md", "2612.13532v1-f803204cc89620ba.md", "2612.14078v1-b566deb231f8ad90.md", "2612.14495v1-e4d9987cbf675076.md", "2612.14646v1-f3a0a5deedd3059c.md", "2612.16079v1-bfd1e5c73c5c4306.md", "2612.16256v1-0e981a153ba468c3.md", "2612.16438v1-adbec1f076a7fabf.md", "2612.17896v1-175aaa409b73d1d8.md", "2612.18343v1-d23451344718be6a.md", "2612.18383v1-8730916a0308d46e.md", "2612.19715v1-7ad1f6382b5d8115.md", "2612.19717v1-96c655d664b8ec08.md", "2612.20459v1-8d17b8bd2134b8b4.md", "2612.20826v1-d428af9fb2cdf022.md", "2612.22905v1-03e01f1fbb710906.md", "2612.23894v1-c58d74b4b457eeae.md", "2612.24268v1-5841fe072ba0e29f.md", "2612.24500v1-0fb7a2d818bd08a2.md", "2612.24602v1-8bcf9558923afc73.md", "2612.24836v1-b03efe238ba6e455.md", "2612.25122v1-e7a4be22fbf5d142.md", "2612.26675v1-27c6e7cef367a9b0.md", "2612.26898v1-0d19fd944c991812.md", "2612.26909v1-ffd9b1ad591a7e5c.md", "2612.27170v1-e60decb27eb42cc6.md", "2612.28310v2-6bac4d58939aa7f1.md", "2612.28519v1-a2e48a66fb84adf6.md", "2612.28983v2-f3bfd83ee5d062a8.md", "2612.29037v1-f4b80ae42afd30d2.md", "2612.29333v1-4262ce1ababbf2fb.md", "2612.29342v1-ff00d8d132a8b02b.md", "2612.29375v1-510318d1e6799361.md", "2612.30283v1-95203927a85f3597.md", "2612.30622v1-bab036b07587c639.md", "2612.30832v1-6de3f4dc7ce8cb33.md", "2612.30834v1-bfdc3e9044418e51.md", "2612.31136v1-1aebeb62e7f9d237.md", "2612.31641v1-a9a9f9f7bd5fd8be.md", "2612.31969v1-65ce6ff85221e922.md", "2612.32225v1-e5e92afe5ed36957.md", "2612.32909v2-6ad8db9e97c53153.md", "2612.34092v1-57f4cf0253910736.md", "2612.34257v1-cac9277fa4badf5c.md", "2612.35034v1-d3edf15f9fa668bd.md", "2612.35153v1-4f007ce533d4fff7.md", "2612.35193v1-3315b0384782fc90.md", "2612.35259v1-04e9016f76343c60.md", "2612.36088v1-5d9dbe05cdb8aa52.md", "2612.36161v1-ed847c6a09fed5cf.md", "2612.36166v1-611be3ff88e8939f.md", "2612.36281v1-49e44c0d03753872.md", "2612.36753v1-dc94089fe16da554.md", "2612.37516v2-fdf6883735c5bce6.md", "2612.37657v1-679bf1e1a69bba88.md", "2612.37900v1-5de416cd4a09b31b.md", "2612.38068v1-7325e2462c9bd05b.md", "2612.38306v1-f68ad7f6bcaaa837.md", "2612.38342v1-f89915cb80536693.md", "2612.38446v1-bd44fc93f9c2e4f8.md", "2612.38632v1-314b7aa70c0e737e.md", "2612.38679v1-cbf5d992472ed5a0.md", "2612.38769v1-88a8f3069eeaf4b9.md", "2612.38820v1-256f23b9b8f26226.md", "2612.39037v1-bddb295b4e4f6da9.md", "2612.39173v2-635f5846e1280e69.md", "2612.39254v1-19221cd2da97ca14.md", "2612.39633v1-dbd7f187757cc480.md", "2612.39639v1-87b5ea546a82b0bd.md", "2612.39768v1-6dc6396f9031f48e.md", "2612.39884v1-cfc72c822e851c0c.md", "2612.39984v1-ba0c2b8f52b3c5f3.md", "2612.40013v1-8d20f05545292aff.md", "2612.40587v1-c4e3c917aabf9863.md", "2612.40834v1-bc42607a43a41195.md", "2612.40948v1-2c7aca766cee476f.md", "2612.41035v1-859a1cf84a14f6cc.md", "2612.41074v1-258bc9197f89e32c.md", "2612.41132v1-21840b98c9803603.md", "2612.41437v1-b7cf905b8a5814c8.md", "2612.41448v1-50d55148cedafc0d.md", "2612.41454v1-cd75cc45e3d04c76.md"]);
// One exact-edition document per active report. No persistent PDF, external script or upload.
let activeSource=null,nextSourceRead=0;
const trafficKey='ohana.arxiv.next.v1';
const constrained=()=>{
  const c=navigator.connection;
  return c?.saveData||/2g|3g/.test(c?.effectiveType)||(c?.downlink>0&&c.downlink<5);
};
function autoEligible(size){
  return !document.hidden&&navigator.onLine&&!constrained()&&size<=(mobile.matches?4:8)*1048576;
}
async function getOriginal(edition,size,signal,progress){
  if(!/^\d{4}\.\d{4,5}v\d+$/.test(edition)||!Number.isSafeInteger(size)||size<=0||size>41943040)throw Error();
  const reserve=()=>{
    signal.throwIfAborted();
    let due=nextSourceRead;
    try{due=Math.max(due,Number(localStorage.getItem(trafficKey))||0);}catch{}
    if(Date.now()<due)throw Error('wait');
    nextSourceRead=Date.now()+16000;
    try{localStorage.setItem(trafficKey,String(nextSourceRead));}catch{}
  };
  if(navigator.locks)await navigator.locks.request(trafficKey,{signal},reserve);
  else reserve();
  const response=await fetch('https://arxiv.org/pdf/'+edition,{
    mode:'cors',redirect:'error',credentials:'omit',referrerPolicy:'no-referrer',signal,cache:'default'
  });
  if(response.status!==200||!/^application\/pdf\b/i.test(response.headers.get('content-type')||'')||
    (response.headers.has('content-length')&&Number(response.headers.get('content-length'))!==size)){
    await response.body?.cancel();
    throw Error();
  }
  const reader=response.body.getReader(),bytes=new Uint8Array(size);
  let pos=0;
  while(true){
    const {done,value}=await reader.read();
    if(done)break;
    if(value.length>size-pos){await reader.cancel();throw Error('edition');}
    bytes.set(value,pos);pos+=value.length;progress(pos);
  }
  if(pos!==size)throw Error('edition');
  return bytes.buffer;
}

function advanceReader(){
  activeSource?.stop();
  activeSource=null;
  document.querySelector('dialog.plate-dialog[open]')?.close();
  return currentRead+=1;
}
function sourceTools(record,p,targets,epoch){
  const tools=el('div','source-tools'),choose=el('button','','选取本机 PDF'),file=el('input');
  const hint=el('small','plate-note'),message=el('small','plate-note');
  file.type='file';file.accept='application/pdf,.pdf';file.hidden=true;
  message.setAttribute('role','status');
  choose.onclick=()=>file.click();
  const direct=el('button','read-source','从 arXiv 载入原图');
  hint.textContent=pid(p)+' · '+(record.size/1048576).toFixed(1)+' MiB · 点击后直连原站，或选本机文件，仅在本页处理';
  const cancel=el('button','stop-source','取消');
  cancel.hidden=true;
  let cancelled=false,last=-1,complete=false;
  function progress(bytes){
    const pct=Math.floor(bytes*100/record.size);
    if(last!==pct&&!cancelled&&live()){
      message.textContent='正在读取原文 '+pct+'% · '+(bytes/1048576).toFixed(1)+' MiB';
      last=pct;
    }
  }
  function request(auto){
    if(complete||!live()||choose.disabled)return;
    if(auto&&(!autoEligible(record.size)||tools.hidden||!tools.isConnected))return;
    if(!auto&&(record.size>(mobile.matches?8:16)*1048576||constrained())&&
      !confirm('将从 arXiv 读取 '+(record.size/1048576).toFixed(1)+' MiB 原文，继续吗？'))return;
    readDocument(signal=>getOriginal(pid(p),record.size,signal,progress));
  }
  direct.onclick=()=>request(false);
  tools.append(direct,choose,file,cancel,hint,message);
  for(const {figure} of targets){
    const ask=figure.querySelector('.inline-source');
    if(!ask)continue;
    const label=ask.textContent;
    const sync=()=>{
      const busy=!cancel.hidden;
      ask.hidden=!!figure.querySelector('.plate-image');
      ask.textContent=busy?'取消 · '+message.textContent:complete?'请查看原页':label;
      ask.disabled=complete;
      ask.onclick=()=>busy?cancel.click():direct.click();
      let status=figure.querySelector('.inline-error');
      if(!status){status=el('small','inline-error plate-note');figure.append(status);}
      status.textContent=busy||complete?'':message.textContent;
    };
    const observer=new MutationObserver(sync);
    observer.observe(message,{childList:true,subtree:true});
    observer.observe(cancel,{attributes:true,attributeFilter:['hidden']});
  }
  let task,render,controller,timer,urls=[],queue=Promise.resolve(),stopped=false;
  const live=()=>!stopped&&epoch===currentRead;
  const check=()=>{if(!live()||cancelled)throw Error();};
  function releaseDoc(){
    clearTimeout(timer);controller?.abort();render?.cancel();
    task?.destroy().catch(()=>{});task=null;
  }
  function interrupt(){
    if(!cancel.hidden){
      cancelled=true;
      releaseDoc();
    }
  }
  cancel.onclick=interrupt;
  activeSource={interrupt,auto:()=>request(true),stop(){
    stopped=true;releaseDoc();
    urls.forEach(u=>URL.revokeObjectURL(u));
  }};
  function enqueue(fn){
    const job=queue.then(fn);
    queue=job.catch(()=>{});
    return job;
  }
  async function draw(doc,v,hd){
    check();
    const page=await doc.getPage(v.page);
    check();
    if(page.rotate!==0||v.rotation!==0||page.userUnit!==1||
       page.view.some((x,i)=>Math.abs(x-v.view[i])>.02))throw Error();
    const [x,y,u,w]=v.rect;
    const ratio=Math.min(hd?(mobile.matches?4:5):2,(hd?3200:1300)/Math.max(u-x,w-y),
      Math.sqrt((hd?(mobile.matches?3200000:5000000):1400000)/((u-x)*(w-y))));
    if(!(ratio>=1&&x<u&&y<w))throw Error();
    const view=page.getViewport({scale:ratio});
    const [left,top]=view.convertToViewportPoint(x,w);
    const canvas=el('canvas');
    canvas.width=Math.ceil((u-x)*ratio);canvas.height=Math.ceil((w-y)*ratio);
    try{
      render=page.render({canvas,viewport:view,transform:[1,0,0,1,-left,-top],annotationMode:0});
      await render.promise;
      const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
      check();
      if(!blob)throw Error();
      const url=URL.createObjectURL(blob);
      urls.push(url);
      return url;
    }finally{
      canvas.width=canvas.height=0;
      render=null;page.cleanup();
    }
  }
  async function readDocument(getBytes){
    if(choose.disabled||!live()||complete)return;
    direct.disabled=choose.disabled=true;
    cancelled=false;cancel.hidden=false;last=-1;
    for(const {figure,v} of targets){
      const [x,y,u,w]=v.rect;
      const area=el('div','source-space');
      area.style.aspectRatio=(u-x)+'/'+(w-y);
      figure.append(area);
    }
    message.textContent='正在核对原文版本…';
    controller=new AbortController();
    let expired=false;
    timer=setTimeout(()=>{expired=true;releaseDoc();},90000);
    try{
      const bytes=await getBytes(controller.signal);
      if(bytes.byteLength!==record.size||bytes.byteLength>41943040)throw Error('edition');
      check();
      const hash=await crypto.subtle.digest('SHA-256',bytes);
      if(Array.from(new Uint8Array(hash),n=>n.toString(16).padStart(2,'0')).join('')!==record.pdf)
        throw Error('edition');
      check();
      message.textContent='正在读取原图…';
      const pdf=await import('./pdfjs/pdf.min.mjs'+release);
      check();
      if(expired)throw Error();
      pdf.GlobalWorkerOptions.workerSrc=new URL('./pdfjs/pdf.worker.min.mjs'+release,location.href).href;
      task=pdf.getDocument({data:bytes,stopAtErrors:true,disableWorkerRendering:true,
        useWasm:false,useSystemFonts:true,maxImageSize:32000000,canvasMaxAreaInBytes:24000000,
        enableXfa:false,isEvalSupported:false});
      const doc=await task.promise;
      if(doc.numPages>500)throw Error();
      let count=0;
      for(const {figure,v,label,title,source} of targets){
        check();
        if(expired)break;
        try{
          const url=await enqueue(()=>draw(doc,v,false));
          check();
          const open=el('button','plate-image'),image=el('img');
          open.setAttribute('aria-label','放大 '+label+' '+title);
          image.alt=label+' · '+title;
          const [x,y,u,w]=v.rect;
          image.width=(u-x)*2;image.height=(w-y)*2;
          image.src=url;
          await image.decode();
          check();
          const bottom=el('figcaption','plate-bottom'),expand=el('button','','查看高清 ↗');
          open.append(image);
          bottom.append(el('small','plate-note','原文局部 · '+pid(p)),expand);
          let high;
          open.onclick=expand.onclick=e=>{
            high??=enqueue(()=>draw(doc,v,true)).catch(()=>null);
            plateViewer(e.currentTarget,source.href,image.alt,url,image.alt,(u-x)*5,(w-y)*5,high);
          };
          const old=figure.getBoundingClientRect();
          const before=article.scrollTop;
          figure.querySelector('.source-space')?.remove();
          figure.querySelector('.plate-note')?.remove();
          figure.classList.remove('plate-link');
          figure.append(open,bottom);
          if(old.bottom<article.getBoundingClientRect().top)
            article.scrollTop=before+figure.getBoundingClientRect().height-old.height;
          count++;
        }catch{check();}
      }
      check();
      if(!count)throw Error();
      complete=true;
      clearTimeout(timer);
      message.textContent='已从原文载入 '+count+' / '+targets.length+' 张'+(count<targets.length?'，其余请看原页':'');
    }catch(err){
      releaseDoc();
      if(!live())return;
      for(const {figure} of targets){
        figure.querySelector('.plate-image')?.remove();
        figure.querySelector('.plate-bottom')?.remove();
        figure.classList.add('plate-link');
      }
      urls.forEach(u=>URL.revokeObjectURL(u));urls=[];
      direct.disabled=choose.disabled=false;
      if(cancelled){message.textContent='已取消读取';return;}
      if(err.message==='wait'){message.textContent='请稍候再读取，避免频繁请求原站。';return;}
      message.textContent=err.message==='edition'?'文件与记录的版本不符，请使用指定版本原件。':'无法载入，请选取本机原件或打开原页。';
    }finally{
      cancel.hidden=true;
      for(const {figure} of targets)figure.querySelector('.source-space')?.remove();
    }
  }
  file.onchange=()=>{
    const f=file.files[0];
    file.value='';
    if(!f)return;
    if(f.size!==record.size||f.size>41943040){message.textContent='文件大小不符，请检查论文版本。';return;}
    readDocument(()=>f.arrayBuffer());
  };
  return tools;
}

// Local approved assets or a user-initiated exact-edition source.
const plateNames={architecture:'模型与流程',task:'任务示意',detail:'方法细节',qualitative:'定性对比',
  main:'主要实验',ablation:'消融实验',real:'真机实验',dataset:'数据与任务',transfer:'泛化评测',
  speed:'效率对照',analysis:'实验分析',comparison:'方法对照',overview:'研究概览',prediction:'预测评测'};
const plateReasons={rights:'转载许可待确认',geometry:'页面坐标待复核',bounds:'裁切边界待复核',render:'原图生成失败',
  unavailable:'图表索引暂不可用',pending:'原文图表尚未处理',mismatch:'论文版本不匹配',
  download:'PDF 获取失败',empty:'未识别到合适的图表',failed:'图表解析失败',budget:'图表容量待复核',
  review:'图表待复核',missing:'PDF 暂不可用'};
const plateKey='ohana.figures.v2.'+plateRoot;
function plateViewer(trigger,source,label,url,caption,width,height,high){
  const dialog=el('dialog','plate-dialog'),bar=el('div','plate-top');
  const panel=el('div','plate-panel'),full=el('img'),stage=el('div','plate-stage');
  const close=el('button','','关闭'),fit=el('button','','适应屏幕'),plus=el('button','','＋'),minus=el('button','','−');
  plus.setAttribute('aria-label','放大');minus.setAttribute('aria-label','缩小');
  dialog.setAttribute('aria-label',label);
  bar.append(el('strong','',label),plus,minus,fit,close);
  const origin=article.scrollTop;
  dialog.onkeydown=e=>e.stopPropagation();
  dialog.onclose=()=>{
    dialog.remove();
    if(trigger.isConnected){trigger.focus({preventScroll:true});article.scrollTop=origin;}
  };
  close.onclick=()=>dialog.close();
  dialog.onclick=e=>{if(e.target===dialog)dialog.close();};
  full.alt=caption;full.draggable=false;
  full.onerror=()=>{panel.replaceChildren(link('高清图加载失败，打开论文原页 ↗',source));};
  stage.append(full);panel.append(stage);dialog.append(bar,panel);
  document.body.append(dialog);dialog.showModal();
  let scale=1;
  function resize(value,x=panel.clientWidth/2,y=panel.clientHeight/2){
    const old=full.getBoundingClientRect(),frame=panel.getBoundingClientRect();
    const rx=old.width?(x+frame.left-old.left)/old.width:.5;
    const ry=old.height?(y+frame.top-old.top)/old.height:.5;
    scale=Math.min(10,Math.max(1,value));
    const w=Math.min(panel.clientWidth,panel.clientHeight*width/height)*scale;
    full.style.width=w+'px';full.style.height=w*height/width+'px';
    panel.scrollLeft=rx*w-x;panel.scrollTop=ry*w*height/width-y;
    panel.classList.toggle('is-big',scale>1);
    minus.disabled=scale===1;plus.disabled=scale===10;
    fit.textContent=scale>1?'全图':'原尺寸';
  }
  plus.onclick=()=>resize(scale*1.5);minus.onclick=()=>resize(scale/1.5);
  fit.onclick=()=>resize(scale>1?1:width/full.offsetWidth);
  const touches=new Map();
  const span=()=>{const [a,b]=touches.values();return b?Math.hypot(a.x-b.x,a.y-b.y):0;};
  let moved=false;
  panel.onpointerdown=e=>{
    if(e.button!==0||!full.isConnected)return;
    if(!touches.size)moved=false;
    panel.setPointerCapture(e.pointerId);touches.set(e.pointerId,e);
  };
  panel.onpointermove=e=>{
    const last=touches.get(e.pointerId);
    if(!last)return;
    const start=span();
    touches.set(e.pointerId,e);
    if(touches.size===2&&start){
      const [a,b]=touches.values(),r=panel.getBoundingClientRect();
      resize(scale*span()/start,(a.x+b.x)/2-r.left,(a.y+b.y)/2-r.top);
    }else{
      panel.scrollLeft+=last.x-e.x;panel.scrollTop+=last.y-e.y;
    }
    if(Math.abs(last.x-e.x)+Math.abs(last.y-e.y)>1||touches.size>1)moved=true;
  };
  panel.onpointerup=e=>{
    if(!touches.delete(e.pointerId)||moved||touches.size)return;
    const r=panel.getBoundingClientRect();
    resize(scale>1?1:2.5,e.x-r.left,e.y-r.top);
  };
  panel.onlostpointercapture=panel.onpointercancel=e=>touches.delete(e.pointerId);
  full.src=url;
  if(high)high.then(src=>{
    if(!dialog.open)return;
    if(src)full.src=src;
    else bar.querySelector('strong').textContent=label+' · 普清';
  });
  resize(1);
  const observer=new ResizeObserver(()=>resize(scale));
  observer.observe(panel);dialog.addEventListener('close',()=>observer.disconnect(),{once:true});
}

async function attachPlates(node,p,n,explicit){
  let record;
  try{record=await plateRecord(p.report);}catch{record={status:'unavailable'};}
  if(!record&&p.plates){
    try{record=await load('library/plates/'+p.report+'.json');}catch{record={status:'unavailable'};}
  }
  if(n!==currentRead)return;
  const message=key=>node.append(el('small','plate-note',plateReasons[key]||plateReasons.pending));
  if(!record||record.status){
    if(typeof resultReports!=='undefined'&&resultReports.has(p.report))return;
    message(record?.status);
    if(p.report.startsWith(pid(p)+'-'))node.append(link('查看该版本原文 ↗','https://arxiv.org/abs/'+pid(p)));
    return;
  }
  if(![1,2,3].includes(record.schema)||record.report!==p.report||!p.report.startsWith(pid(p)+'-')||
     !Array.isArray(record.plates))return message('mismatch');
  const sections={task:['研究问题','Task'],idea:['核心思路','Core Idea'],method:['技术方法','Methods'],result:['实验结果','Results']};
  const licences={'licenses/by/4.0':'CC BY 4.0','licenses/by-sa/4.0':'CC BY-SA 4.0','publicdomain/zero/1.0':'CC0 1.0'};
  const children=[...node.children].filter(e=>!e.matches('.study-result,.result-supplement')),placed=[],targets=[];
  const toggle=el('button','plate-toggle');
  const key=plateKey+'.mode3';
  const select=el('select','plate-mode');
  select.setAttribute('aria-label','图表阅读方式');
  for(const [name,value] of [['节省流量','manual'],['个人图文','personal'],['纯文字','text']])
    select.add(new Option(name,value));
  try{
    const mode=localStorage.getItem(key);
    if(['personal','text','manual'].includes(mode))select.value=mode;
  }catch{}
  let mode=select.value,hidden=false,controls;
  try{hidden=localStorage.getItem(plateKey)==='off';}catch{}
  function display(){
    const text=mode==='text';
    toggle.hidden=text;
    toggle.setAttribute('aria-expanded',String(!hidden));
    toggle.textContent=(hidden?'显示':'收起')+'原文图表 · '+placed.length;
    if(controls)controls.hidden=hidden||text;
    if(hidden||text)activeSource?.interrupt();
    for(const fig of placed){
      fig.hidden=hidden&&!text;
      fig.classList.toggle('plate-text',text);
      const img=fig.querySelector('img');
      if(!text&&!hidden&&img&&!img.closest('[hidden]')&&!img.hasAttribute('src'))img.src=img.dataset.src;
    }
  }
  select.onchange=()=>{
    if(select.value==='personal'&&!confirm('确认我有权个人阅读，并同意在本机主动选中论文后直接向 arXiv 请求该版本 PDF。原站会看到 IP 与论文编号。大文件、慢速网络仍需手动载入。')){
      select.value=mode;return;
    }
    if(mode==='personal')activeSource?.interrupt();
    mode=select.value;hidden=false;
    try{localStorage.setItem(key,mode);localStorage.setItem(plateKey,'on');}catch{}
    display();
    if(mode==='personal')activeSource?.auto();
  };
  toggle.onclick=()=>{
    hidden=!hidden;display();
    try{localStorage.setItem(plateKey,hidden?'off':'on');}catch{}
  };
  for(const v of record.plates.slice(0,5).reverse()){
    const names=sections[v.role];
    if(!Array.isArray(names)||!Number.isInteger(v.n)||v.n<1||v.n>48||!Number.isInteger(v.page)||
       v.page<1||v.page>24||!/^(fig|tab)(\d{1,2}|[IVX]{1,5})$/.test(v.code))continue;
    let target=children.find(h=>h.tagName==='H5'&&h.querySelector('small')?.textContent===names[1])||
      children.find(h=>h.tagName==='H4'&&h.textContent===names[0]);
    for(let i=0;i<v.n&&target;i++){
      target=children[children.indexOf(target)+1];
      if(target?.tagName!=='P')target=null;
    }
    if(!target)continue;
    const table=v.code.startsWith('tab'),label=(table?'Table ':'Figure ')+v.code.slice(3);
    const title=plateNames[v.kind]||(table?'实验对照':'论文插图');
    const figure=el('figure','plate'),top=el('div','plate-top');
    figure.dataset.code=v.code;
    const source=link('原文 p.'+v.page+' ↗','https://arxiv.org/pdf/'+pid(p)+'#page='+v.page);
    top.append(el('b','',label),el('strong','',(v.section?'本节参考 · ':'')+title),source);
    if(v.fragment&&/^[\w.:-]{1,100}$/.test(v.fragment))top.append(link('HTML ↗','https://arxiv.org/html/'+pid(p)+'#'+v.fragment));
    figure.append(top);target.after(figure);placed.push(figure);
    if(table&&typeof integrateOriginal==='function')integrateOriginal(node,figure);
    if(v.status!=='image'||!Object.hasOwn(licences,record.license)||!record.authors?.length||
       ![1,2].includes(v.images?.length)||!v.images.every(key=>/^[a-f0-9]{64}$/.test(key))){
      figure.classList.add('plate-link');
      if(v.status==='local'&&v.rect&&v.view&&record.size<=41943040){
        targets.unshift({v,figure,label,title,source});
        const ask=el('button','inline-source', (table?'查看原表':v.kind==='architecture'?'查看架构图':'查看原图')+' · '+(record.size/1048576).toFixed(1)+' MiB');
        ask.onclick=()=>controls?.querySelector('.read-source').click();
        figure.append(ask);
        continue;
      }
      figure.append(el('small','plate-note',plateReasons[v.status]||plateReasons.rights));
      continue;
    }
    const src=i=>record.schema===2?plateRoot+v.images[Math.min(i,v.images.length-1)]+'.webp':legacyRoot+v.images[i]+'.png';
    const open=el('button','plate-image'),image=el('img');
    open.setAttribute('aria-label','放大 '+label+' '+title);
    image.width=(v.box[2]-v.box[0])*2;image.height=(v.box[3]-v.box[1])*2;
    image.loading='lazy';image.decoding='async';image.alt=v.caption;image.dataset.src=src(0);
    open.append(image);
    const bottom=el('figcaption','plate-bottom'),credit=el('details'),expand=el('button','','查看高清 ↗');
    credit.append(el('summary','','原文图注与出处'),el('div','',v.caption),
      el('div','',p.title+' · '+pid(p)),el('div','',record.authors.join(', ')),
      el('span','','从原页裁切并缩放 · '),link(licences[record.license],'https://creativecommons.org/'+record.license+'/'));
    bottom.append(credit,expand);
    const ask=el('button','inline-source',table?'查看原表':v.kind==='architecture'?'查看架构图':'查看原图');
    ask.setAttribute('aria-expanded','false');
    open.hidden=bottom.hidden=true;
    ask.onclick=()=>{
      open.hidden=bottom.hidden=!open.hidden;
      ask.setAttribute('aria-expanded',String(!open.hidden));
      ask.textContent=ask.textContent.replace(/^(查看|收起)/,open.hidden?'查看':'收起');
      if(!open.hidden&&!image.hasAttribute('src'))image.src=image.dataset.src;
    };
    figure.append(ask,open,bottom);
    image.onerror=()=>{open.replaceWith(el('small','plate-note','图片加载失败，可打开原文'));};
    const zoom=v.images.length===1?3:4;
    open.onclick=expand.onclick=e=>plateViewer(e.currentTarget,source.href,label+' · '+title,src(1),v.caption,zoom*(v.box[2]-v.box[0]),zoom*(v.box[3]-v.box[1]));
  }
  if(!placed.length)return message('empty');
  if(targets.length){
    controls=sourceTools(record,p,targets,n);
    node.prepend(controls);

  }
  const bar=el('div','reading-plates');
  bar.append(toggle,select);node.prepend(bar);display();
  if(explicit&&mode==='personal'&&!hidden)activeSource?.auto();
}

const resultReports=new Set(["2612.14078v1-b566deb231f8ad90.md", "2612.20459v1-8d17b8bd2134b8b4.md", "2612.21654v1-721453252f1d676e.md", "2612.23210v1-78c86ca4e7905032.md", "2612.24268v1-5841fe072ba0e29f.md", "2612.28177v1-57b60ade4e790590.md", "2612.32909v2-6ad8db9e97c53153.md", "2612.33834v1-1f49bfc29b531c4a.md", "2612.38632v1-314b7aa70c0e737e.md", "2612.40588v1-da15e9e17f6e4fd3.md", "2612.41454v1-cd75cc45e3d04c76.md"]);
// Read only the published evidence links. Older, edited L2s renumbered the Results list.
function resultSources(node,edition){
  const prefix='https://arxiv.org/html/'+edition+'#';
  const targets=new Map(),edits=new Map();
  for(const row of node.querySelectorAll(':scope > details > p')){
    const label=row.textContent;
    const edit=label.match(/^Results (\d+) → results:(\d+) →/);
    if(edit){
      edits.set(+edit[1],edits.has(+edit[1])?0:+edit[2]);
      continue;
    }
    const match=label.match(/^(?:实验结果|Results) (\d+) · /);
    if(!match)continue;
    const refs=[...row.querySelectorAll('a')].map(a=>a.getAttribute('href'));
    if(refs.length&&refs.every(ref=>ref?.startsWith(prefix)))
      targets.set(+match[1],targets.has(+match[1])?[]:refs.map(ref=>ref.slice(prefix.length)));
  }
  return n=>targets.get(edits.size?edits.get(n):n)||[];
}

// A link to a full table may refer to other rows or protocols than the displayed slice.
// Require two distinct results from the visible data as well as an exact edition anchor.
function resultAnchor(paragraphs,sources,item){
  const values=new Set();
  for(const row of item.rows){
    for(const cell of row.slice(1)){
      const m=cell.match(/^([−+-]?\d+(?:\.\d+)?)\s*(?:%|±|$)/);
      if(m)values.add(m[1].replace('−','-'));
    }
  }
  const matching=paragraphs.filter((p,i)=>{
    if(!sources(i+1).some(x=>x===item.anchor||x.startsWith(item.anchor+'.')))return false;
    const numbers=p.textContent.replaceAll('−','-').match(/[+-]?\d+(?:\.\d+)?/g)||[];
    return new Set(numbers.filter(x=>values.has(x))).size>=2;
  });
  // When one slice spans multiple cited tasks, place it after the last supported task.
  return matching.at(-1);
}

// Human-reviewed projections only. Never infer rankings or inject source markup.
async function attachResults(node,p,epoch){
  if(!resultReports.has(p.report)||!p.report.startsWith(pid(p)+'-'))return;
  const list=(await resource('results.json'))[p.report];
  if(epoch!==currentRead||list?.edition!==pid(p))return;
  const sections=[...node.children];
  const start=sections.findIndex(h=>h.tagName==='H4'&&h.textContent==='实验结果'||
    h.tagName==='H5'&&h.querySelector('small')?.textContent==='Results');
  if(start<0)return;
  const sources=resultSources(node,list.edition),tails=new Map();
  let supplement;
  const paragraphs=[];
  for(const item of sections.slice(start+1)){
    if(/^H[45]$/.test(item.tagName))break;
    if(item.tagName==='P')paragraphs.push(item);
  }
  for(const t of list.items){
    const anchor=resultAnchor(paragraphs,sources,t);
    const card=el(t.fold?'details':'div','study-result');
    card.dataset.table=t.number;card.dataset.edition=list.edition;
    const title=el(t.fold?'summary':'div','result-title',t.title);
    const scroll=el('div','result-scroll'),table=el('table');
    scroll.tabIndex=0;scroll.setAttribute('role','region');
    scroll.setAttribute('aria-label',t.title+'，可横向滚动');
    table.setAttribute('aria-label',t.title);
    const tools=el('div','result-tools'),copy=el('button','','复制数据');
    const url='https://arxiv.org/html/'+list.edition+'#'+t.anchor;
    tools.append(link('原表 '+t.number+' ↗',url),copy);
    const head=table.createTHead(),first=head.insertRow();
    const grouped=t.fields.some(f=>f.includes('/'));
    const sub=grouped?head.insertRow():null;
    let last;
    for(const field of t.fields){
      const [group,label]=field.split('/');
      const top=el('th','',group);
      top.scope='col';
      if(label){
        if(last?.textContent===group)last.colSpan++;
        else{first.append(top);last=top;top.scope='colgroup';}
        const cell=el('th','',label);cell.scope='col';sub.append(cell);
      }else{top.rowSpan=grouped?2:1;first.append(top);last=null;}
    }
    const rows=table.createTBody(),lines=[t.title,t.context,url,t.fields.join('\t')];
    for(const [j,values] of t.rows.entries()){
      if(t.bands[j]){
        const band=el('th','result-band',t.bands[j]);
        band.colSpan=values.length;rows.insertRow().append(band);lines.push(t.bands[j]);
      }
      const tr=rows.insertRow();
      values.forEach((value,k)=>{
        const cell=el(k?'td':'th','',value);if(!k)cell.scope='row';
        tr.append(cell);
      });
      lines.push(values.map(x=>/^[=@+\-]/.test(x)&&!/^[-+]\d+(\.\d+)?$/.test(x)?"'"+x:x).join('\t'));
    }
    copy.onclick=async()=>{
      try{await navigator.clipboard.writeText(lines.join('\n'));copy.textContent='已复制';}
      catch{const r=document.createRange();r.selectNodeContents(table);
        const s=getSelection();s.removeAllRanges();s.addRange(r);copy.textContent='已选中，请复制';}
      setTimeout(()=>copy.textContent='复制数据',2000);
    };
    scroll.append(table);
    card.append(title,el('div','result-context',t.context),scroll,tools);
    if(anchor){
      (tails.get(anchor)||anchor).after(card);
      tails.set(anchor,card);
    }else{
      if(!supplement){
        supplement=el('section','result-supplement');
        supplement.append(el('strong','','补充实验结果'),el('span','','同篇论文的其他对照，条件见各表。'));
        let end=paragraphs.at(-1)||sections[start];
        while(end.nextElementSibling?.matches('figure.plate,.study-result'))end=end.nextElementSibling;
        end.after(supplement);
      }
      supplement.append(card);
    }
    const fig=node.querySelector('figure[data-code="tab'+t.number+'"]');
    if(fig)integrateOriginal(node,fig);
  }
}

function integrateOriginal(node,figure){
  const card=node.querySelector('.study-result[data-table="'+figure.dataset.code.slice(3)+'"]');
  if(!card)return;
  const top=figure.querySelector('.plate-top');
  if(top){
    top.querySelectorAll('strong,b,a[href*="/html/"]').forEach(x=>x.remove());
    figure.classList.add('result-original');
    card.append(figure);
  }
}

async function paperInfo(node,p){
  node.append(el('h4','','论文信息'),el('p','','来源 · '+[...new Set([...(p.externalOnly?[]:['arxiv']),...(p.observedSources||p.sources)])].map(k=>names[k]).join(' / ')),
    el('p','',p.externalOnly?'首次发现 · '+p.discovered:'公告日期 · '+p.date),el('p','','论文标识 · '+pid(p)+'（当前阅读版本）'));
  if(p.published)node.append(el('p','','首次提交 · '+p.published));
  if(!p.externalOnly&&p.discovered)node.append(el('p','','外部首次发现 · '+p.discovered));
  for(const event of Object.values(p.events||{})){
    node.append(el('p','',eventLabel(event)+(event.at?' · 采集于 '+event.at:' · 后续补录')));
  }
  if(p.events?.radar)node.append(link('Embodied AI Radar · CC BY 4.0','https://embodied-ai-radar.com/'));
  if(p.directions.length)node.append(el('p','','浏览方向 · '+p.directions.join('、')));
  if(p.report?.endsWith('-c14.md'))node.append(el('p','','历史 L2 实验 · Run 49004307789'));
  const initial=el('div','meta',p.score!=null?'历史初筛':'L1 初筛');
  scores(initial,p,true);
  if(p.category)initial.append('分类 '+p.category);
  if(!p.externalOnly)node.append(initial);
  const signalNames={hf_upvotes:'HF Upvotes',github_stars:'GitHub Stars',alphaxiv_rank:'alphaXiv 榜单位置',
    radar_rating:'Radar 评分',radar_curated:'Radar Curated',radar_picks:'Radar Recent Picks'};
  for(const [name,label] of Object.entries(signalNames)){
    const signal=p.signals?.[name];
    if(signal?.value==null)continue;
    const value=typeof signal.value==='boolean'?(signal.value?'已收录':'未收录'):signal.value;
    node.append(el('p','',label+' · '+value+'  '+(signal.observed_at||'').slice(0,10)));
  }
  if(p.code)node.append(el('p','','有可访问的代码实现候选，未核验可复现性。'));
  await addAbstract(node,p);
}
async function addAbstract(node,p){
  try{
    const abstract=(await abstracts(p.externalOnly?"external:"+p.textDay:p.archive||p.date)).get(pid(p));
    if(abstract){
      node.append(el('h4','','原文摘要'),el('p','',abstract));
      return;
    }
  }catch{/* Missing archives must not hide available analysis. */}
  node.append(el('p','notice','请前往 arXiv 查看摘要。'));
}
async function screening(node,p){
  if(p.status!=='l1')node.append(el('p','notice',p.status==='screen_pending'?'该版本尚待初筛。':'已完成初筛，暂无全文报告。'));
  if(p.reasonV2)node.append(el('p','',p.reasonV2));
  if(p.score==null){
    try{
      const records=await load('library/records/'+p.date+'.json');
      const l1=records.find(r=>pid(r)===pid(p))?.l1;
      for(const field of ['contribution','inspiration_reason','exclude_reason','uncertainty_reason']){
        if(l1?.[field])node.append(el('p','',l1[field]));
      }
    }catch{node.append(el('p','notice','初筛详情暂时无法加载。'));}
  }
  await addAbstract(node,p);
}
async function show(p,explicit=false){
  showWall(wallChoice);
  const n=advanceReader();
  const box=el('div');
  document.title=p.title+' · Ohana Research';
  article.replaceChildren(box);
  article.scrollTop=0;
  const meta=el('div','meta');
  const origin=link('arXiv','https://arxiv.org/abs/'+pid(p));
  origin.append(icon('arrow',14));
  const historical=p.report?.endsWith('-c14.md');
  meta.append(badge(p),origin);
  if(!p.externalOnly)meta.append('公告 '+p.date);
  for(const e of Object.values(p.events||{}))meta.append(el('span','badge blue',eventLabel(e)));
  const note=versionNote(p);
  if(note)meta.append(el('span','',note));
  if(p.checkVersion)meta.append(note?'来源版本待核对':'来源版本待核对 · 当前展示 '+pid(p));
  if(historical)meta.append(el('span','badge blue','历史 L2 实验'));
  const tagList=el('div','tags');
  for(const name of tags(p)){
    const button=el('button','',name);
    button.onclick=()=>{
      $('#tag').value=state.tag=name;
      back();
      filter();
    };
    tagList.append(button);
  }
  box.append(meta);
  paperTitle(box,p);
  box.append(tagList);connectPaper(box,p);
  const info=el('div','report');
  let original;
  if(p.report){
    try{
      if(!/^[\w.-]+\.md$/.test(p.report))throw Error();
      const md=await load('library/reports/'+p.report,true);
      if(n!==currentRead)return;
      scores(meta,p);
      renderReport(info,md);
      attachPlates(info,p,n,explicit).catch(()=>{});
      attachResults(info,p,n).catch(()=>{});
      // Display the existing Core Idea verbatim. Never generate a replacement.
      const idea=[...info.children].find(h=>h.tagName==='H5'&&h.querySelector('small')?.textContent==='Core Idea');
      if(idea?.nextElementSibling?.matches('p.bullet')){
        const brief=el('div','brief');
        brief.append(el('strong','','核心思想 / CORE IDEA'),idea.nextElementSibling.textContent);
        box.append(brief);
      }
      original=[...info.children].find(d=>d.matches('details')&&d.querySelector('summary')?.textContent.startsWith('Stage 1'));
    }catch{
      info.append(el('p','notice','阅读稿暂时无法加载，请稍后重试或查看原文。'));
    }
  }else{
    scores(meta,p);
    if(digestPair(p))renderBrief(info,p);
    else if(p.brief)info.append(el('h4','','正文速览'),el('p','',p.brief));
    else if(p.externalOnly){
      info.append(el('p','notice','暂无中文速览，先查看原文摘要。'));
      addAbstract(info,p);
    }else screening(info,p);
  }
  const tabs=el('div','tabs');
  const panels=el('div');
  function tab(name,panel,init){
    const button=el('button','',name);
    button.onclick=()=>{
      for(const b of tabs.children){
        b.classList.toggle('on',button===b);
        b.setAttribute('aria-pressed',String(button===b));
      }
      if(init){init(panel);init=null;}
      panels.replaceChildren(panel);
    };
    tabs.append(button);
    if(tabs.children.length===1)button.click();
  }
  tab(p.report?'L2 阅读报告':(p.brief||digestPair(p))?'外部速览':p.externalOnly?'原文摘要':'L1 初筛',info);
  if(p.brief&&!p.externalOnly&&!p.report)tab('L1 初筛',el('div','report'),panel=>screening(panel,p));
  if(original)tab('完整分析',el('div','report'),panel=>{
    for(const child of original.children){
      if(child.tagName!=='SUMMARY')panel.append(child.cloneNode(true));
    }
    panel.querySelectorAll('details').forEach(d=>d.open=true);
  });
  tab('论文信息',el('div','report'),panel=>paperInfo(panel,p));
  box.append(tabs,panels);
  if(p.l3 && /^[\w.-]+\.md$/.test(p.l3))box.append(link('L3 深度阅读','../library/reports/'+p.l3));
  box.append(el('p','notice','模型分析仅供阅读参考，证据编号用于定位原文。关键实验条件与结论请核对原文。'));
}
let timer;
function toast(text){
  $('#toast').textContent=text;$('#toast').hidden=false;
  clearTimeout(timer);timer=setTimeout(()=>$('#toast').hidden=true,2600);
}
function back(){if(mobile.matches)advanceReader();
  document.body.classList.remove('reading');
  syncReader();
}
function sourceMode(source){
  state.source=source;
  state.linkLevel=null;
  const sort=$('#sort');
  sort.querySelector('[value=native]').hidden=!externalSource();
  sort.value=externalSource()?'native':'priority';
}
function reset(){
  Object.assign(state,defaults);
  $('#tag').value=search.value='';
  sourceMode('all');
}
$('#prev').onclick=()=>choose(filtered[filtered.indexOf(selected)-1],true,true);
$('#next').onclick=()=>choose(filtered[filtered.indexOf(selected)+1],true,true);
$('#bookmark').onclick=()=>save(selected,'saved');
$('#read').onclick=()=>save(selected,'read');
$('#share').onclick=async()=>{
  try{await navigator.clipboard.writeText(url(selected).href);toast('已复制论文链接');}
  catch{window.prompt('复制论文链接',url(selected).href);}
};
$('#filter').onclick=()=>document.body.classList.add('filtering');
$('#close').onclick=()=>document.body.classList.remove('filtering');
$('#back').onclick=back;
$('#reset').onclick=$('#clear').onclick=()=>{if(inIssue){reset();openIssue();return;}back();reset();$('#date').value='';refresh();};
$('#sort').onchange=()=>filter(undefined,true);
$('#tag').onchange=e=>{state.tag=e.target.value;filter();};
$('#date').onchange=e=>{state.days=e.target.value?0:defaults.days;refresh();};
let delay;
search.oninput=()=>{if(!desk.hidden)return;back();clearTimeout(delay);delay=setTimeout(()=>filter(undefined,true),180);};
document.onkeydown=e=>{

  if(e.target.tagName!=='TEXTAREA'&&e.key==='/'&&e.target!==search){e.preventDefault();search.focus();}
  if(e.key==='Escape')document.body.classList.remove('filtering');
};
for(const name of ['days',...Object.keys(facets)]){
  $$('[data-'+name+']').forEach(b=>b.onclick=()=>{
    if(name==='days'){
      state.days=b.dataset.days==='all'?'all':Number(b.dataset.days);$('#date').value='';refresh();
    }else{
      if(name==='source'&&inIssue)state.source=b.dataset.source;
      else if(name==='source')sourceMode(b.dataset.source);
      else state[name]=b.dataset[name];
      if(name==='view'&&state.view==='saved'&&allBookmarks()){
        state.days='all';
        refresh();
      }else filter(undefined,true);
    }
  });
}
const searchHint=search.placeholder;
function adaptLayout(){
  search.placeholder=mobile.matches?'搜索论文':searchHint;
  if(!browsing&&!mobile.matches&&selected&&desk.hidden)show(selected);
}
mobile.onchange=adaptLayout;
adaptLayout();

let latestHot=null, latestHotAt=null;
async function init(){
  hintIssue();
  const [index,historyFilters]=await Promise.all([load('library/index.json'),load('data/legacy-filters.json')]);
  dayIndex=index.days;
  sourceChecks=index.source_checks||{};
  latestHot=index.latest_hot;
  latestHotAt=index.latest_hot_at;
  if(index.external_pending)$('#pendingExternal').textContent='外部库共 '+index.external_pending+' 篇待补元数据，列表可能不全。';
  dates=index.days.map(d=>d.date);
  legacy={...historyFilters};
  for(const day of dates)delete legacy[day];
  for(const day of [...dates,...Object.keys(legacy)])baseDays.add(day);
  for(const day of index.external_days||[])externalDays.add(day);
  issueDays=index.issue_days||null;
  dates=[...new Set([...baseDays,...externalDays,...Object.keys(sourceChecks),...Object.keys(issueDays||{})])].sort().reverse();
  if(!dates.length)throw Error();
  for(const d of dates)$('#date').add(new Option(d,d));
  $('#update').textContent='最近更新  '+dates[0];
  updateToday();
  const editions=issueDays?Object.keys(issueDays):Array.from(externalDays,d=>shiftDay(d,1));
  const days=[...new Set([...baseDays,...editions])]
    .filter(d=>!legacy[d]&&(issueDays||d<=dates[0])).sort().reverse();
  hintIssue(baseDays.has(days[0])?days[0]:'');
  issue.replaceChildren(...days.map(d=>new Option(d,d)));
  loaded=true;await route();
}


const wallKey=storageKey+':wall';
const themeKey=storageKey+':themes';
const wideReader=matchMedia('screen and (min-width:901px)');
const themeDefaults=['stitch','mikasa'];
// Keep the original immersive key for the light-blue successor so saved selections remain valid.
const themeIds=['stitch','anpu-reading','anpu-immersive','mikasa','qin'];
const themePaths={stitch:'../reader.webp','anpu-reading':'../background-anpu.webp','anpu-immersive':'../background-anpu.webp',mikasa:'../background-mikasa.webp',qin:'../background-qin.webp'};
let wallChoice=null, themeSelection=themeDefaults.slice();
try {
  wallChoice=localStorage.getItem(wallKey);
  const saved=JSON.parse(localStorage.getItem(themeKey)??localStorage.getItem('ohana.reader.theme-selection.v1'));
  if(Array.isArray(saved)){const valid=themeIds.filter(t=>saved.includes(t));if(valid.length)themeSelection=valid;}
} catch {}
function stableTheme(key){
  let h=2166136261;
  for(const char of key)h=Math.imul(h^char.charCodeAt(0),16777619);
  return themeSelection[(h>>>0)%themeSelection.length];
}
function showWall(src){
  wallChoice=src;
  const reader=$('#reader'), digestPanel=$('#digest');
  const local=!!src && /^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(src);
  const choices = [
    [digestPanel,stableTheme('date:'+($('#issue')?.value||'initial'))],
    [reader,stableTheme('paper:'+(selected?.id||'initial'))]
  ];
  for(const [panel,theme] of choices){
    panel.querySelector('.peek')?.remove();
    panel.dataset.theme=local?'custom':src==='off'?'off':theme;
    if(src==='off'||!wideReader.matches||(local&&panel===reader))continue;
    const img=el('img','peek '+(local?'custom-wall':theme.startsWith('anpu')?'anpu':theme==='mikasa'?'mikasa':theme==='qin'?'qin':''));
    img.alt='';img.fetchPriority='low';img.onerror=()=>img.remove();panel.prepend(img);
    if(panel===(document.body.classList.contains('digesting')?digestPanel:reader))img.src=local?src:themePaths[theme];
  }
  reader.classList.toggle('has-wall',local);
  reader.style.setProperty('--wall',local?'url('+src+')':'none');
  document.body.dataset.activeTheme=document.body.classList.contains('digesting')?digestPanel.dataset.theme:reader.dataset.theme;
  for(const [panel,theme] of choices){
    for(const chip of panel.querySelectorAll('[data-quick-theme]')){
      const on=chip.dataset.quickTheme===panel.dataset.theme;
      chip.setAttribute('aria-pressed',String(on));
      chip.classList.toggle('active',on);
    }
  }
  const current=document.body.dataset.activeTheme;
  const names={stitch:'史迪仔','anpu-reading':'安溥·阅读','anpu-immersive':'安溥·淡蓝',mikasa:'三笠',qin:'五指拳心剑 · 淡墨',custom:'自定义',off:'关闭'};
  for(const button of [$('#chooseWall'),$('#digestTheme')]){
    button.title='当前背景：'+names[current]+' · 点击选择';
    button.setAttribute('aria-label',button.title);
  }
}
function persistThemes(){
  try {
    localStorage.setItem(themeKey,JSON.stringify(themeSelection));
    if(wallChoice===null)localStorage.removeItem(wallKey);
    else localStorage.setItem(wallKey,wallChoice);
  } catch {toast('仅在本次访问中生效');}
}

const themeDialog=$('#themeDialog'), themeCards=$$('#themeDialog input[data-theme-id]');
function syncThemeDialog(){
  themeCards.forEach(c=>c.checked=themeSelection.includes(c.dataset.themeId));
  $('#themeOff').checked=wallChoice==='off';
  $('#themeCustom').textContent=wallChoice?.startsWith('data:')?'已使用本机背景 · 更换图片':'上传本机背景';
}
for(const button of [$('#chooseWall'),$('#digestTheme')])button.onclick=()=>{
  loadThemeChoices();syncThemeDialog();themeDialog.showModal();
};
$$('[data-quick-theme]').forEach(button=>button.onclick=()=>{
  const id=button.dataset.quickTheme;
  if(!themeIds.includes(id))return;
  themeSelection=[id];showWall(null);persistThemes();syncThemeDialog();
});
themeCards.forEach(c=>c.onchange=()=>{
  themeSelection=themeIds.filter(t=>themeCards.find(c=>c.dataset.themeId===t).checked);
  if(!themeSelection.length){themeSelection=themeDefaults.slice();toast('未选背景时恢复默认');}
  if(wallChoice?.startsWith('data:'))wallChoice=null;
  showWall(wallChoice);persistThemes();syncThemeDialog();
});
$('#themeOff').onchange=e=>{showWall(e.target.checked?'off':null);persistThemes();syncThemeDialog()};
$('#themeDefaults').onclick=()=>{themeSelection=themeDefaults.slice();showWall(null);persistThemes();syncThemeDialog()};
$('#themeCustom').onclick=()=>$('#wallFile').click();
$('#themeDone').onclick=$('#themeClose').onclick=()=>themeDialog.close();
wideReader.onchange=()=>showWall(wallChoice);
$('#wallFile').onchange=async e=>{
  const file=e.target.files[0];
  e.target.value='';
  if(!file)return;
  if(!/^image\/(png|jpeg|webp)$/.test(file.type)||file.size>5*1024*1024){
    toast('请选择 5 MiB 以内的 PNG、JPEG 或 WebP 图片');
    return;
  }
  try{
    const img=await createImageBitmap(file);
    // The supplied pair is two square portraits side by side.
    const pair=Math.abs(img.width/img.height-2)<.02;
    // Match the portrait crop in the supplied 2048 × 1152 landscape.
    const peek=Math.abs(img.width/img.height-16/9)<.005;
    const width=peek?img.width*804/2048:pair?img.width/2:img.width;
    const left=peek?img.width*688/2048:img.width-width;
    const scale=Math.min(1,960/Math.max(width,img.height));
    const canvas=el('canvas');
    canvas.width=Math.max(1,Math.round(width*scale));
    canvas.height=Math.max(1,Math.round(img.height*scale));
    const ctx=canvas.getContext('2d');
    if(peek)ctx.setTransform(-1,0,0,1,canvas.width,0);
    ctx.drawImage(img,left,0,width,img.height,0,0,canvas.width,canvas.height);
    img.close();
    const src=canvas.toDataURL('image/png');
    showWall(src);themeDialog.close();
    try{localStorage.setItem(wallKey,src);toast('阅读背景仅保存在此浏览器');}
    catch{toast('背景仅在本次访问中生效');}
  }catch{toast('无法读取背景图片');}
};

// Keep the same filtered reading queue in both layouts.
const digest=$('#digest'), issue=$('#issue'), stories=$('#stories');
const shiftDay=(day,n)=>new Date(Date.parse(day)+86400000*n).toISOString().slice(0,10);
function digestPair(p){
  if(!p.checkVersion && p.brief_sections?.research_question?.trim() &&
      p.brief_sections?.core_idea?.trim() &&
      p.brief_sections.research_question.trim()!==p.brief_sections.core_idea.trim())return p.brief_sections;
  if(p.library_excerpt?.edition===pid(p))return p.library_excerpt;
}
function renderBrief(item,p){
  const pair=digestPair(p);
  if(pair.excerpt){
    const source=pair.edition?'本库 '+pair.edition+' · 摘要摘录':pair.source==='abstract'?'摘要原文摘录':'原速览摘录';
    item.append(el('div','subtitle',source+(pair.title_as_question?' · 以标题标示研究主题':'')));
  }
  for(const [key,label] of [['research_question','研究问题'],['core_idea','核心思路']]){
    const text=el('p');
    text.append(el('b','',label),pair[key]);
    item.append(text);
  }
}
function story(p,index,parts){
  const item=el('section','story');
  item.dataset.paper=p.id;
  const meta=el('div','meta');
  meta.append(el('strong','',String(index+1).padStart(2,'0')));
  const note=versionNote(p);
  if(note)meta.append(el('span','',note));
  for(const source of p.origins||p.sources.filter(k=>k!=='arxiv').map(k=>names[k])){
    const votes=p.events.hf?.upvotes, pos=p.events.hot?.position;
    const suffix=source==='HF'&&votes!=null?' ↑ '+votes:source==='alphaXiv'&&pos!=null?' #'+pos:'';
    meta.append(el('span','badge blue',source+suffix));
  }
  if((p.brief||digestPair(p))&&!p.report)meta.append(badge(p));
  if(p.report){meta.append(badge(p));scores(meta,p);}
  const star=el('button');
  const sync=()=>{star.textContent=saved(p)?'★ 已收藏':'☆ 收藏';star.setAttribute('aria-pressed',saved(p));};
  sync();
  star.onclick=()=>{save(p,'saved');sync();};
  meta.append(star);
  const title=el('h3');
  const enter=()=>{intent=pid(p);snapshot();remember();readAddress(p,true);setMode(false,true);filter(pid(p),true);};
  const open=el('button','story-title',p.title);
  open.onclick=enter;
  title.append(open);
  item.append(meta,title);
  if(p.title_zh)item.append(el('div','subtitle',p.title_zh));
  if(p.report&&parts?.question?.[0]&&parts?.idea?.[0]){
    const more=[];
    for(const [key,label] of [['question','研究问题'],['idea','核心思路']]){
      if(!parts?.[key])continue;
      const text=el('p');
      text.append(el('b','',label),parts[key][0]);
      for(const paragraph of parts[key].slice(1)){
        const rest=el('span','',paragraph);
        rest.hidden=true;
        more.push(rest);
        text.append(rest);
      }
      item.append(text);
    }
    if(more.length){
      const expand=el('button','expand','展开余段');
      expand.setAttribute('aria-expanded','false');
      expand.onclick=()=>{
        const open=more[0].hidden;
        for(const rest of more)rest.hidden=!open;
        expand.textContent=open?'收起余段':'展开余段';
        expand.setAttribute('aria-expanded',open);
      };
      item.append(expand);
    }
  }else if(digestPair(p))renderBrief(item,p);
  else item.append(el('p','',p.brief||'暂无正文速览，可点击标题阅读原文。'));
  const go=el('button','go',p.report?'阅读全文分析 →':'查看论文信息 →');
  go.onclick=enter;
  item.append(go);
  return item;
}
// The published issue index is independent of observation and storage days.
// Match the public daily reader. Only older exports without issue_days infer a day.
let issueDays=null;
function versionNote(p){
  if(p.firstVersion===undefined||p.firstVersion===p.version)return '';
  const first=p.firstVersion?'外部首录 v'+p.firstVersion:'外部首录版本未知';
  const current=p.version?'v'+p.version:'版本未知';
  return first+' · 当前展示 '+current;
}

function issueKeys(edition){
  const previous=shiftDay(edition,-1);
  // A shard is a storage location, never a second reason to recommend a paper.
  return issueDays?issueDays[edition]||[]:externalDays.has(previous)?[previous]:[];
}

async function externalDigest(edition,core){
  const featured=new Map(core.map(p=>[p.id,p]));
  const rows=new Map(), lookup=new Map(), eligible=[];
  const keys=issueKeys(edition);
  for(let i=0;i<keys.length;i+=4){
    const batch=keys.slice(i,i+4);
    const pages=await Promise.all(batch.map(day=>load('library/external/'+day+'.json')));
    for(const [j,day] of batch.entries())for(const x of pages[j]){
      const main=featured.has(x.id);
      if(issueDays){
        if(!x.issueDay||x.issueDay>edition||(!main&&x.issueDay!==edition))continue;
      }else if((!x.event&&!x.discoveryOnly)||(x.event?.source!=='hf'&&x.discovered?.slice(0,10)!==day))continue;
      eligible.push([day,x]);
      if(!main&&x.libraryDay)lookup.set(x.libraryDay,null);
    }
  }
  const missing=[...lookup.keys()];
  while(missing.length)await Promise.all(missing.splice(0,4).map(async d=>{
    lookup.set(d,new Map((await shard(d)).map(p=>[p.id,p])));
  }));
  for(const [day,x] of eligible){
    const main=featured.get(x.id);
    const events=x.issueEvents||(x.event?[historicalEvent(x.event,day)].filter(Boolean):[]);
    if(main){
      main.firstVersion=x.firstVersion;
      main.events??={};
      for(const e of events){
        if(e.version&&e.version!==main.version)continue;
        if(!main.sources.includes(e.source))main.sources.push(e.source);
        main.events[e.source]=e;
      }
      continue;
    }
    if(!rows.has(x.id)){
      const base=lookup.get(x.libraryDay)?.get(x.id);
      if(!base&&!x.title)continue;
      const p={...x,...base,date:base?.date||day,rangeDay:day,origins:[],hf:false,
        sources:[],events:{},firstSeenInRange:x.discovered?.slice(0,10)===day};
      if(base?.date>edition){
        // A later main-library upgrade belongs to its own issue.
        delete p.report;
        delete p.fulltext_rt;
      }
      rows.set(x.id,p);
    }
    const p=rows.get(x.id);
    if(x.issue_brief&&!p.checkVersion&&!x.checkVersion&&(!digestPair(p)||digestPair(p).edition)){
      p.brief_sections=x.issue_brief;
      p.title_zh ||= x.issue_brief.title_zh;
      p.brief ||= [x.issue_brief.research_question,x.issue_brief.core_idea].join('\n');
    }
    if(x.library_excerpt?.edition===pid(p))p.library_excerpt=x.library_excerpt;
    for(const e of events){
      if(!p.sources.includes(e.source))p.sources.push(e.source);
      p.events[e.source]=e;
      if(!p.origins.includes(names[e.source]))p.origins.push(names[e.source]);
      p.hf ||= e.source==='hf';
    }
    if(!p.origins.length)p.origins.push('外部新增');
    if(x.checkVersion){p.brief=null;p.checkVersion=true;}
  }
  return [...rows.values()].sort(compareExternal);
}

let pendingIssue=null, dayIndex=[];
function loadThemeChoices(){
  for(const card of themeCards){
    const img=card.closest('label').querySelector('img');
    if(!img.hasAttribute('src'))img.src=themePaths[card.dataset.themeId];
  }
}
function pendingCounts(){
  for(const button of $$('#sources [data-source]')){
    if(externalSource(button.dataset.source))button.querySelector('span').textContent='…';
  }
  $('#sourceNote').textContent='外部来源加载中…';
}
function jumpOutside(){
  if(!pendingIssue)return $('#outside')?.scrollIntoView();
  pendingIssue.jump=true;
  pendingIssue.start();
}

// For ordinary visits, resolve the route as soon as the main cards are readable.
// Back/restore and direct paper links need the whole issue before resolving.
async function openIssue(progressive){
  setMode(true,true);
  document.title='每日速读 · Ohana Research';
  const request=currentLoad, day=issue.value, snippets=new Map();
  const active=()=>request===currentLoad&&day===issue.value&&browsing&&desk.hidden;
  $('#date').value=$('#issueDate').textContent=day;
  state.days=0;
  stories.replaceChildren(el('p','hint','正在整理速读…'));
  async function excerpt(d){
    snippets.set(d,await load('library/digest/'+d+'.json').catch(()=>null));
  }
  async function present(rows,reset){
    parts=snippets;
    papers=rows.map((p,issueIndex)=>({...p,issueIndex,directions:topics(p)}));
    const options=[...new Set(papers.flatMap(tags))].sort();
    $('#tag').replaceChildren(new Option('全部研究标签',''),...options.map(v=>new Option(v,v)));
    if(!options.includes(state.tag))state.tag='';
    $('#tag').value=state.tag;
    await filter(undefined,reset);
  }
  const main=baseDays.has(day)?Promise.all([shard(day),excerpt(day)]):[[]];
  showWall(wallChoice);
  const [page]=await main;
  if(!active())return;
  const core=page.filter(p=>p.report).map(p=>({...p,sources:['arxiv']})).sort((a,b)=>rank(a,b,'priority'));
  async function complete(job){
    if(!active())return;
    const outside=await externalDigest(day,core).catch(()=>null);
    if(!active())return;
    const dates=new Set((outside||[]).filter(p=>p.report&&!snippets.has(p.date)).map(p=>p.date));
    await Promise.all([...dates].map(excerpt));
    if(!active())return;
    const expanded=job?$$('.story .expand[aria-expanded=true]').map(b=>b.closest('.story').dataset.paper):[];
    pendingIssue=null;
    externalError=!outside;
    await present([...core,...(outside||[])],!job);
    if(!active())return;
    for(const id of expanded)stories.querySelector('[data-paper="'+id+'"] .expand[aria-expanded=false]')?.click();
    if(job?.jump)$('#outside')?.scrollIntoView();
  }
  if(!progressive||!core.length||!issueKeys(day).length)return complete(null);
  const job=pendingIssue={};
  let started=false;
  job.start=()=>{
    if(started||pendingIssue!==job||!active())return;
    started=true;
    complete(job).catch(()=>{if(active()){pendingIssue=null;toast('外部速读暂不可用');}});
  };
  externalError=false;
  await present(core.map(p=>({...p,sources:[...p.sources]})),true);
  setTimeout(()=>window.requestIdleCallback?requestIdleCallback(job.start,{timeout:300}):job.start(),100);
}

// Remember only a routing hint for the current Beijing day, never cached cards.
// Validate both mutable resources over HTTP. Only the fresh index selects the issue.
function hintIssue(day){
  if(location.search||location.hash)return;
  const key=storageKey+':last-issue';
  const today=new Date(Date.now()+8*3600000).toISOString().slice(0,10);
  try{
    if(day!==undefined){
      sessionStorage.setItem(key,today+'/'+day);
      return;
    }
    const [saved,d]=sessionStorage.getItem(key)?.split('/')||[];
    if(saved!==today||!/^\d{4}-\d\d-\d\d$/.test(d))return;
    for(const folder of ['days','digest'])load('library/'+folder+'/'+d+'.json').catch(()=>{});
  }catch{} // Storage can be disabled.
}
function compareExternal(a,b){
  const lane=p=>p.events.hf?0:p.events.hot?1:p.events.radar?2:3;
  const group=lane(a)-lane(b);
  if(group)return group;
  if(a.events.hf){
    const votes=(b.events.hf.upvotes??-1)-(a.events.hf.upvotes??-1);
    return votes||(a.events.hf.position??Infinity)-(b.events.hf.position??Infinity)||a.id.localeCompare(b.id);
  }
  if(a.events.hot)return (a.events.hot.position??Infinity)-(b.events.hot.position??Infinity)||a.id.localeCompare(b.id);
  return 0; // Preserve every curated pick and stable discovery order.

}
let parts=new Map(), returnPoint=null;
function setMode(quick,queue){
  pendingIssue=null;
  browsing=quick;
  inIssue=queue;
  $('#freshName').textContent=queue?'外部速读':'外部新增';
  ++currentLoad;
  ++queryId;
  document.body.classList.remove('filtering','reading');
  document.body.classList.toggle('digesting',quick);
  document.body.classList.toggle('issue',queue);
  $('#quick').classList.toggle('active',quick);
  $('#libraryMode').classList.toggle('active',!queue&&state.view!=='today');
  $('#today').classList.toggle('active',!queue&&state.view==='today');
  updateToday();
}
function renderStories(reset){
  const pos=reset?0:digest.scrollTop;
  stories.replaceChildren();
  for(const outside of [false,true]){
    const rows=filtered.filter(p=>!!p.origins===outside);
    const button=$(outside?'#jump':'#topStories');
    if(outside&&pendingIssue){button.textContent='外部速读 …';button.disabled=false;continue;}
    button.textContent=(outside?'外部速读  ':'今日精选  ')+rows.length;
    if(!rows.length&&filtered.length){button.disabled=true;continue;}
    button.disabled=false;
    const group=el('div','issue-group');
    group.id=outside?'outside':'featured';
    const head=el('h2','',outside?'外部速读':'今日精选');
    head.append(el('small','',issue.value+'  ·  '+rows.length+' 篇'));
    group.append(head);
    if(outside)group.append(el('div','subtitle','本期新增及补采 · 同篇论文只列一次'));
    if(!rows.length)group.append(el('p','hint','没有符合条件的论文'));
    const pending=el('details','waiting');
    let missing=0;
    rows.forEach((p,i)=>{
      const card=story(p,i,parts.get(p.date)?.[p.report]);
      if(!p.report&&!p.brief&&!digestPair(p)){pending.append(card);missing++;}
      else group.append(card);
    });
    if(missing){
      head.querySelector('small').textContent+='（含待补充 '+missing+' 篇）';
      pending.prepend(el('summary','','待补充速览 · '+missing+' 篇'));
      group.append(pending);
    }
    stories.append(group);
  }
  if(externalError)stories.append(el('p','hint','外部来源加载失败'));
  digest.scrollTop=pos;
}
function remember(){
  returnPoint={offset:digest.scrollTop,day:issue.value,filters:{...state},query:search.value,
    expanded:$$('.story .expand[aria-expanded=true]').map(b=>b.closest('.story').dataset.paper)};
}
issue.onchange=()=>go('#daily?date='+issue.value);
$('#quickFilters').onclick=$('#filter').onclick;
$('#topStories').onclick=()=>digest.scrollTop=0;
$('#jump').onclick=jumpOutside;
window.addEventListener('focus',()=>{
  updateToday();
  if(state.view==='today'&&desk.hidden)filter();
});

// Only an explicit, matching edition may inherit editorial membership.
const exactEdition=p=>!p.checkVersion&&Number.isSafeInteger(p.version)&&p.version>0&&/^\d{4}\.\d{4,5}$/.test(p.id);
const belongs=(p,t)=>(exactEdition(p)&&t.core.has(pid(p)))||
  t.pattern.test([p.title,p.title_zh,p.topic,...(p.tags||[])].join(' '));
// date locates the library shard. archive dates the actual version, including updates.
const announced=p=>p.archive||p.date;
const hasReport=p=>typeof p.report==='string'&&p.report.startsWith(pid(p)+'-')&&
  /^[a-f0-9]{16}\.md$/.test(p.report.slice(pid(p).length+1));

// Shared by Node at Preview build and the browser when new announcements arrive.
function topicRules(rows,atlas){
  return rows.map(([key,title,en,about,pattern,...boards])=>
    ({key,title,en,about,pattern:new RegExp(pattern,'i'),boards,core:new Set(atlas[key]?.core)}));
}
function validRow(row,day){
  return row.date===day&&exactEdition(row)&&announced(row)>=day&&
    (row.archive||row.version===1);
}
function packDay(day,rows,topics){
  if(topics.length>30)throw Error('Map mask needs a new format');
  return rows.filter(p=>validRow(p,day)).map(p=>[
    pid(p),announced(p)===day?'':announced(p),topics.reduce((m,t,i)=>belongs(p,t)?m|(1<<i):m,0),
    hasReport(p)?1:0
  ]);
}
// Use the same tie-break as the full index, including cases where one copy has L2.
function combineDays(days,groups){
  const dates=new Set(days),records=new Map();
  for(const day of days)for(const row of groups.get(day)){
    if(!validRow(row,day)||!dates.has(announced(row)))continue;
    const prior=records.get(pid(row));
    if(!prior||(!prior.report&&row.report))records.set(pid(row),row);
  }
  return {records:new Map([...records].sort((a,b)=>announced(b[1]).localeCompare(announced(a[1])))),days};
}
function unpackDay(day,rows){
  return rows.map(([ax,archive,mask,report])=>{
    const [id,v]=ax.split('v');
    return {id,version:Number(v),date:day,archive:archive||day,mask,report};
  });
}

const mapDigest="ff8a9b00da9d1994f93cb144791a18aa509f0f782c7664f947a647a265e621ea";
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

const release=new URL(document.currentScript.src).search;
const resources=new Map();
function resource(name){
  if(!resources.has(name))resources.set(name,fetch(name+release,{cache:'no-cache'}).then(r=>{
    if(!r.ok)throw Error();
    return name.endsWith('.json')?r.json():r.text();
  }).catch(e=>{resources.delete(name);throw e;}));
  return resources.get(name);
}
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const jumpTo=(path,label)=>'<a href="#'+esc(path)+'">'+esc(label)+'</a>';
const out=(url,label)=>'<a href="'+esc(url)+'" target="_blank" rel="noreferrer">'+esc(label)+' ↗</a>';
const benchPath=n=>'bench/'+encodeURIComponent(n);
const paperPath=p=>'paper/'+pid(p)+'?date='+p.date;
const shortName={'1610.00696':'Visual MPC','1507.06527':'DRQN','2612.21654v1':'WAMU','2612.24777v1':'SLAP','2612.29375v1':'WAMology','2612.24268v1':'WMH','2612.35153v1':'REARVIEW','2612.14078v1':'GPS-VLA','2612.20826v1':'DuplexWAM','2612.24836v1':'AMiND'};
const publicPaper=(id,title=shortName[id]||id)=>out('https://arxiv.org/abs/'+id,title);
const heading=(tag,title,intro)=>`<div class="kicker">${esc(tag)}</div><h1>${esc(title)}</h1><p class="intro">${esc(intro)}</p>`;
let catalog;
async function topicsData(){
  if(!catalog){
    const data=await resource('topics.json');
    catalog={...data,topics:topicRules(data.topics,atlasCatalog.topics)};
  }
  return catalog;
}
async function connectPaper(box,p){
  if (history.state?.wamBack===pid(p)){
    const backToMap=el('button','w-paper-back','← 返回研究全景');
    backToMap.onclick=()=>history.back();
    box.prepend(backToMap);
  }
  try{
    const {topics}=await topicsData();
    const links=topics.filter(t=>belongs(p,t)).map(t=>jumpTo('map/'+t.key,t.title));
    if(links.length){
      const row=el('div','related');
      row.innerHTML='研究地图　'+links.join('　');
      box.querySelector('.tags')?.after(row);
    }
  }catch{} // Optional navigation cannot suppress a report.
}
function editionLink(p,records){
  const row=records.get(p.ax);
  return row&&exactEdition(row)&&pid(row)===p.ax&&hasReport(row)?'#'+paperPath(row):'';
}
const listPapers=rows=>rows.map(p=>`<a class="entry" href="#${esc(paperPath(p))}"><time>${esc(announced(p).slice(5))}</time><span>${esc(p.title_zh||p.title)}${p.title_zh?'<small>'+esc(p.title)+'</small>':''}</span><small>${p.report?'L2':'索引'}</small></a>`).join('')||'<p>当前索引中没有匹配的论文。</p>';
const journals=issues=>issues.map(a=>`<a class="entry issueLink" href="#map/${a.topic}/${a.id}"><time>${a.dates}</time><strong>${esc(a.title)}</strong><span>→</span></a>`).join('');
const studyLink=jumpTo('study/act','从 ACT 到 π₀');
const atlasCounts=t=>'全景收录 '+t.editions+' 个论文版本（去重） · 矩阵 '+t.methods+' 项方法及变体';
// Only the fixed, reviewed reader text travels with the existing topic catalogue.
const weeklyPath='map/weekly';
const weeklyArchive=()=>jumpTo(weeklyPath,'科研周读 · 全部周报 →');
const weeklyFeature=w=>`<a class="entry issueLink" href="#${weeklyPath}/${w.end}">
  <time>${esc(w.dates)}</time><strong>${esc(w.title)}</strong><span>→</span></a>`;
function weeklyPage(section,issues,w){
  if(section===w.end)return `<div class="wrap prose w9">${jumpTo(weeklyPath,'← 科研周读')}
    ${heading('专题　/　'+w.dates,w.title,'世界模型 · WAM · 移动操作 · 记忆 · 实时推理')}
    ${w.text}<hr>${jumpTo(weeklyPath,'回到 20 个方向与往期专题 →')}</div>`;
  if(section)throw Error('unknown edition');
  return `<div class="wrap prose w9">${jumpTo('map','← 研究地图')}
    ${heading('WEEKLY','科研周读','2026 年第 52 周 · 12 月 21–27 日，附 29 日增量')}
    ${weeklyFeature(w)}
    <h2>往期专题</h2>${journals(issues)}
    <h2>20 个方向，各追问一步</h2>
    <p class="caption">按当版公告日分组，方向内去重，允许交叉。依次为 12 月 14–20 日、21–27 日、29 日。28 日休刊。两周共用一份封存索引，只有两个完整自然周，29 日单列。全景含后续资料，本期为回顾。</p>
    ${w.rows.map(([slug,name,prev,thisWeek,day,note])=>`<section class="weekly-note"><h3>${jumpTo('map/'+slug+'/weekly',name+' →')}</h3>
      <div class="caption">前周 ${prev} 版 · 本周 ${thisWeek} 版　｜　29 日 ${day} 版</div>
      <p>${note}</p></section>`).join('')}
    ${weeklyFeature(w)}${jumpTo('map','← 研究地图')}</div>`;
}

async function atlas(key,section){
  const {topics,landscapes,issues,weeklyRead}=await topicsData();
  if(key==='weekly')return weeklyPage(section,issues,weeklyRead);
  const wamHistory=panorama.has(key)&&section==='weekly';
  if(panorama.has(key)&&!wamHistory&&panorama.valid(section))return panorama.render(section,null,key);
  const {records,days}=key?await indexed():{days:indexDays(dayIndex)};
  const group=t=>[...records.values()].filter(p=>belongs(p,t));
  const source='近期索引合并同版核心论文与关键词匹配结果，按该版本的 arXiv 公告日排列。方向内按版本去重，可跨方向。覆盖 '+days.at(-1)+' 至 '+days[0]+'。';
  const block=([title,body,...ids],until=days[0])=>`<h2>${esc(title)}</h2><p>${esc(body)}</p><div class="refs">${ids.map(id=>records.has(id)&&announced(records.get(id))<=until?jumpTo(paperPath(records.get(id)),shortName[id]||id)+' '+publicPaper(id,'原文'):publicPaper(id)).join('　')}</div>`;
  if(!key)return `<div class="wrap">${heading('RESEARCH MAP','研究地图','近期索引按版本去重，论文可跨方向收录。')}
    <div class="split"><div><p class="refs">${weeklyArchive()}</p><h2>研究方向</h2><div class="grid">${topics.map(t=>{

      const section={wam:'模型、动作与记忆',space:'感知与物理交互',imitation:'学习、数据与迁移',agent:'长期自主与系统评测'}[t.key];
      return `${section?'<h3 class="map-group">'+section+'</h3>':''}<a class="topicRow" href="#map/${t.key}${panorama.has(t.key)?'/survey':''}" ${panorama.has(t.key)?'data-atlas="'+t.key+'"':''}><small>${t.key==='wam'?'World Action Models':t.en}</small><b>${t.title}<em>近期索引 …</em></b>${panorama.has(t.key)?'<small>'+atlasCounts(atlasCatalog.topics[t.key])+'</small>':''}<span>${t.about}</span><small>${panorama.has(t.key)?'深度综述 · 技术探索 · 科研洞察 · 周报':landscapes[t.key]?'全景 · 周报　':'论文索引　'}</small></a>`;
    }).join('')}</div></div><div class="journal">${atlasCatalog.bridge?'<h2>跨方向对读</h2><a class="entry issueLink" href="#map/agent/survey?id=mission"><strong>'+esc(atlasCatalog.mission)+'</strong><span>→</span></a><a class="entry issueLink" href="#map/data/survey?id=capacity"><strong>'+esc(atlasCatalog.capacity)+'</strong><span>→</span></a><a class="entry issueLink" href="#map/wam/survey?id=physics"><strong>'+esc(atlasCatalog.physics)+'</strong><span>→</span></a><a class="entry issueLink" href="#map/wam/survey?id=bridge"><strong>'+esc(atlasCatalog.article.title.split(' · ').at(-1))+'</strong><span>→</span></a>':''}<h2>科研周读</h2>${weeklyFeature(weeklyRead)}${journals(issues)}<h2>最近收录</h2><div id="recentPicks"></div><h2>研究书房</h2>${studyLink}</div></div></div>`;
  const t=topics.find(x=>x.key===key);if(!t)throw Error();
  const nav=jumpTo('map','← 研究地图');
  const weekly=issues.filter(a=>a.topic===key);
  const links=t.boards.map(n=>jumpTo(benchPath(n),n)).join('　');
  if(section&&!wamHistory){
    const a=weekly.find(a=>a.id===section);if(!a)throw Error();
    return `<div class="wrap prose">${jumpTo('map/'+key+(panorama.has(key)?'/weekly':''),'← '+t.title)}
      ${heading('专题周报　 /　'+a.dates,a.title,a.lead)}
      ${a.sections.map(row=>block(row,a.id.slice(-10))).join('')}<hr><p class="caption">依据该周公告回顾整理 · 2026.12.27 编。结果来自论文自报，原文链接可核对协议。</p>${links}</div>`;
  }
  const rows=group(t), end=days[0];
  const windowText=offset=>{
    const daysIn=d=>d>=shiftDay(end,-6-offset)&&d<=shiftDay(end,-offset);
    return shiftDay(end,-6-offset)+' 至 '+shiftDay(end,-offset)+'　'+rows.filter(p=>daysIn(announced(p))).length+' 篇 · '+days.filter(daysIn).length+' 个公告日';
  };
  if(wamHistory)return panorama.render('weekly', `<div class="split"><div class="long">
    ${weeklyArchive()}${weeklyFeature(weeklyRead)}
    ${weekly.length?'<h2>专题周报</h2>'+journals(weekly):''}
    ${landscapes[key]?'<details><summary>往期技术路线笔记</summary>'+landscapes[key].map(row=>block(row)).join('')+'</details>':''}
    <h2 id="recent">近期索引 · ${rows.length} 篇</h2><p class="caption">${source}</p>${listPapers(rows)}</div>
    <div class="journal"><h2>最近两个窗口</h2><div class="window">${windowText(0)}<br>${windowText(7)}</div>
    <p class="caption">按最近公告日回溯。收录量变化不直接说明技术路线变化。专题按原刊日期保存。</p>
    ${links?'<h2>相关 Benchmark</h2>'+links:''}<h2>延伸阅读</h2>${studyLink}</div></div>`,key);
  return `<div class="wrap">${nav}${heading(t.en,t.title,t.about)}
    <div class="split"><div class="long">${landscapes[key]?'<div class="kicker">方向全景　 /　技术路线</div>'+landscapes[key].map(row=>block(row)).join(''):'<p>当前提供论文索引，技术路线综述尚未整理。</p>'}
    <h2 id="recent">近期索引 · ${rows.length} 篇</h2><p class="caption">${source}</p>${listPapers(rows.slice(0,30))}${rows.length>30?'<details><summary>查看更早论文</summary>'+listPapers(rows.slice(30))+'</details>':''}</div>
    <div class="journal"><h2>每周科研趋势</h2><div class="window">${windowText(0)}<br>${windowText(7)}</div>
    <p class="caption">滚动窗口，按最近公告日计算。收录量变化不能直接说明技术路线变化。</p>
    ${weekly.length?journals(weekly):'暂无已整理周报'}
    ${links?'<h2>相关 Benchmark</h2>'+links:''}
    ${['wam','vla','action'].includes(key)?'<h2>延伸阅读</h2>'+studyLink:''}
    <h2>最近收录</h2>${listPapers(rows.slice(0,4))}<button id="allRelated">查看近期索引 ${rows.length} 篇 ↓</button></div></div></div>`;
}

const scopeOf={'RoboTwin 2.0':'双臂操作 · 50 项','RoboMME':'记忆 · 16 项','RoboMemArena':'记忆 · 26 项','LIBERO':'持续学习 · 四套','LIBERO-Plus':'鲁棒性 · 七类扰动','RoboDojo':'操作 · 多赛道','RoboDojo Real':'操作 · 三种平台','RMBench':'记忆 · 9 项','PushT':'平面推物','R2R-CE':'语言导航','GOAT-Bench':'多目标导航','HM3D-OVON':'开放词汇导航','VLABench':'语言操作','CALVIN':'长程操作','OGBench':'目标条件学习','BEHAVIOR-1K':'家庭活动','SimplerEnv':'仿真迁移','Meta-World':'多任务操作','RLBench':'操作规划','ManiSkill3':'技能学习','RoboCasa':'厨房操作','RoboCasa365':'厨房操作'};
const ability=n=>scopeOf[n]||(/Mem/i.test(n)?'记忆操作':n.startsWith('LIBERO')?'操作泛化':'操作');
const sheet=(labels,body)=>`<div class="sheet" tabindex="0"><table><thead><tr>${labels.map(x=>'<th>'+esc(x)+'</th>').join('')}</tr></thead><tbody>${body}</tbody></table></div>`;
const tr=cells=>'<tr>'+cells.map(s=>'<td>'+s+'</td>').join('')+'</tr>';
const ranked=(data,track,m)=>data.groups[track].filter(r=>Number.isFinite(r.v[m])).sort((a,b)=>b.v[m]-a.v[m]);
const unit=(d,m)=>esc(d.units[m]);
const leader=(d,t,m)=>{
  if(!d||d.kind==='第三方汇编')return '—';
  const a=ranked(d,t,m);
  if(!a.length)return '—';
  return esc(a.filter(x=>x.v[m]===a[0].v[m]).map(x=>x.name).join(' / '))+' · '+a[0].v[m]+unit(d,m);
};
const picker=(id,label,opts,at)=>`<label>${label} <select id="${id}">${opts.map((s,i)=>`<option value="${i}" ${at===i?'selected':''}>${esc(s)}</option>`).join('')}</select></label>`;
async function benchmark(key,args){
  const {boards,papers,cutoff,checked}=await resource('bench.json');
  const {topics}=await topicsData();
  const names=[...new Set(['RoboTwin 2.0','RoboMME',...Object.keys(boards),...papers.map(p=>p.b).sort()])];
  const context=n=>topics.filter(t=>t.boards.includes(n)).map(t=>jumpTo('map/'+t.key,t.title)).join(' / ')||'操作';
  const env=n=>n==='RoboDojo Real'?'真机':n==='PushT'?'见论文':'仿真';
  if(!key)return `<div class="wrap broad">${heading('BENCHMARK　 /　'+names.length+' 项','评测总表','历史快照 · '+checked+' 核对归档，论文自报截至 '+cutoff+'。默认列首个赛道的主指标，点击名称查看其他协议。')}
    <div class="tools"><input type="search" id="findBench" placeholder="查找评测或方向" aria-label="查找评测或方向"><small>项目表内读数受训练条件影响。第三方汇编和自报不列榜首。</small></div>
    ${sheet(['评测','能力 / 范围','方向','环境','指标 / 赛道','表内领先','来源','版本 / 公告','历史'],names.map(n=>{
      const h=boards[n], d=h?.at(-1), t=d&&Object.keys(d.groups)[0];
      const self=papers.filter(p=>p.b===n).sort((a,b)=>b.day.localeCompare(a.day));
      return tr([jumpTo(benchPath(n),n),ability(n),context(n),env(n),d?esc(d.labels[0])+'<small>'+esc(t)+'</small>':'成功率',leader(d,t,0),d?out(d.source,d.kind):publicPaper(self[0].pid,'论文自报'),d?.on||self[0].day,h?h.length+' 期':self.length+' 条']);
    }).join(''))}<p id="noResults" hidden>没有匹配项，请换个关键词。</p></div>`;
  const n=decodeURIComponent(key);if(!names.includes(n))throw Error();
  const self=papers.filter(p=>p.b===n), h=boards[n];
  let html=`<div class="wrap broad">${jumpTo('bench','← 评测总表')}${heading('BENCHMARK　/　'+env(n),n,ability(n)+'　·　归档核对 '+checked)}${context(n)}`;
  if(h){
    const at=(k,a,def=0)=>args.has(k)&&/^\d+$/.test(args.get(k))&&Number(args.get(k))<a.length?Number(args.get(k)):def;
    const i=at('edition',h,h.length-1),d=h[i],tracks=Object.keys(d.groups),j=at('track',tracks),t=tracks[j],m=at('metric',d.labels);
    const rows=ranked(d,t,m);
    html+=`<p>${out(d.source,d.kind)}　${out(d.revision,'版本原表')}　${esc(d.info)}</p>
    <div class="tools">${picker('track','协议',tracks,j)}${picker('metric','排序',d.labels,m)}${picker('edition','版本',h.map(v=>v.on),i)}</div>`;
    if(h.length>1)html+=`<details><summary>历次表内领先 · ${esc(t)} / ${esc(d.labels[m])}</summary>${h.map(v=>v.groups[t]?'<p>'+out(v.revision,v.on)+'　'+leader(v,t,m)+'</p>':'').join('')}</details>`;
    let rankNumber=0;
    html+=sheet(['序','方法',...d.labels,'原表说明'],rows.map((r,pos)=>{
      if(!pos||r.v[m]!==rows[pos-1].v[m])rankNumber=pos+1;
      return tr([d.kind==='第三方汇编'?'—':rankNumber,esc(r.name),...r.v.map((v,k)=>v==null?'—':(k===m?'<b>':'')+esc(v)+unit(d,k)+(k===m?'</b>':'')),esc(r.note)]);
    }).join(''));
  }
  if(self.length){
    html+='<h2>论文自报 · '+self.length+' 条</h2><p>按公告日期排列。子集、预算与训练方式各异，不合并排名。点击版本号查看原文。</p>';
    html+=sheet(['方法','成功率','评测范围','训练与测试条件','论文版本','公告日'],self.sort((a,b)=>b.day.localeCompare(a.day)).map(r=>tr([esc(r.model),esc(r.n)+'%',esc(r.track),'<div class="condition">'+esc(r.detail)+'</div>',publicPaper(r.pid)+' <span data-record="'+esc(r.pid)+'"></span>',esc(r.day)])).join(''));
  }
  return html+'</div>';
}

async function study(key){
  if(!key)return `<div class="wrap prose">${heading('STUDY　/　研究书房','从 ACT 到 π₀','机器人一次预测两秒的动作，是否要等两秒才会重新看一眼？')}
    <div class="timeline"><b>ACT</b><span>动作块与时间集成</span><b>Diffusion Policy</b><span>多峰动作分布与滚动执行</span><b>π₀</b><span>视觉语言条件与连续流</span></div>
    <p>沿着同一段抓取动作，拆开预测长度、执行长度和生成步数。对照三篇论文的训练目标、推理数据流与实机实验。</p>
    <a class="start" href="#study/act">开始阅读 →</a>　${jumpTo('study/act/practice','先做一道练习')}
    <h2>接着读</h2>${jumpTo('map/action','动作生成与控制')}　${jumpTo('map/wam','世界动作模型')}　${jumpTo('bench/PushT','PushT 评测')}</div>`;
  if(key!=='act')throw Error();
  return `<div class="wrap lesson"><div id="contents">${jumpTo('study','← 研究书房')}<div></div><button id="askText">选段提问</button></div>
    <div class="prose" id="textbook">${heading('动作生成　/　经典重读','从 ACT 到 π₀','')}${await resource('guide.part')}<hr>${jumpTo('map/action','研究地图 · 动作生成')}　${jumpTo('map/wam/wam-2026-12-20','WAM 专题周报')}</div></div>`;
}
function lesson(section,old){
  const chapters=$$('#textbook h2');
  $('#contents div').innerHTML=chapters.map(h=>jumpTo('study/act/'+h.id,h.dataset.short)).join('');
  for(const a of $$('#textbook a')){a.target='_blank';a.rel='noreferrer';}
  $('.sim-slot').innerHTML=`<label>50 Hz 控制 · 先执行 <output id="prefix"></output> 步<input type="range" min="1" max="50" value="25" id="execute"></label><div id="bars"></div><span id="interval"></span>`;
  const slider=$('#execute');
  slider.oninput=()=>{
    const e=Number(slider.value);
    $('#prefix').value=e;
    $('#bars').innerHTML=Array.from({length:50},(_,i)=>'<i class="'+(i<e?'used':'')+'"></i>').join('');
    $('#interval').textContent='蓝色为实际执行段。每 '+(e/50).toFixed(2)+' 秒重算，每秒约 '+(50/e).toFixed(1)+' 次，未计推理耗时。';
  };
  slider.oninput();
  $('[data-recall]').innerHTML='<p>以 50 Hz 控制，每次采样 10 轮，预测 50 个动作，执行 10 步。忽略延迟，多久重算？</p><div class="tools">'+['0.1 秒','0.2 秒','1 秒'].map(s=>'<button>'+s+'</button>').join('')+'</div><p aria-live="polite"></p>';
  $$('[data-recall] button').forEach((b,i)=>b.onclick=()=>{
    $('[data-recall] p:last-child').textContent=['采样轮次不是控制周期。试着用执行步数除以控制频率。','正确。10 步 ÷ 50 Hz = 0.2 秒。','一秒是整段预测覆盖的时间，实际只执行前十步。'][i];
  });
  for(const b of $$('#textbook [data-paper]'))b.onclick=()=>window.open('https://arxiv.org/abs/'+b.dataset.paper,'_blank','noopener');
  let selection='';
  document.onselectionchange=()=>{
    const sel=getSelection();
    if(sel&&!sel.isCollapsed&&$('#textbook')?.contains(sel.anchorNode)&&$('#textbook').contains(sel.focusNode))selection=sel.toString().slice(0,2400);
  };
  $('#askText').onclick=()=>{
    const h=chapters.filter(n=>n.getBoundingClientRect().top<200).at(-1)||chapters[0];
    $('#ask textarea').value='我在读《从 ACT 到 π₀》'+h.textContent+'。\n'+(selection||h.nextElementSibling?.textContent.slice(0,360)||'')+'\n请解释这段话的机制和适用条件，区分论文结果和推断。\n'+$$('#textbook .refs a').map(a=>a.href).join('\n');
    $('#ask').showModal();
  };
  if(section&&!old)chapters.find(n=>n.id===section)?.scrollIntoView();
}
$('#dismiss').onclick=()=>$('#ask').close();
$('#ask').onclose=()=>$('#ask textarea').value='';
$('#copyQuestion').onclick=async()=>{
  try{await navigator.clipboard.writeText($('#ask textarea').value);$('#ask').close();toast('已复制');}
  catch{$('#ask textarea').select();}
};
async function renderView(page,key,section,args){
  document.onselectionchange=null;
  if(page==='study')return study(key);
  if(page==='bench')return benchmark(key,args);
  return atlas(key,section);
}
function activate(page,key,section,args,old){
  if(page==='map'&&!key)fillMap(catalog.topics,old);
  if(page==='study'&&key)lesson(section,old);
  if($('.wam'))panorama.bind(old?.wam);
  if($('#allRelated'))$('#allRelated').onclick=()=>$('#recent').scrollIntoView();
  for(const id of ['track','edition','metric']){
    const s=$('#'+id);if(s)s.onchange=()=>{args.set(id,s.value);go('#bench/'+key+'?'+args);};
  }
  const find=$('#findBench');
  if(find){
    find.oninput=()=>{
      const rows=$$('.sheet tbody tr');
      rows.forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(find.value.trim().toLowerCase()));
      $('#noResults').hidden=rows.some(r=>!r.hidden);scheduleSave();
    };
    find.value=old?.board||'';find.oninput();
  }
  const nodes=$$('#desk [data-record],#desk [data-paper]');
  if(nodes.length)indexed().then(({records})=>{
    for(const b of nodes){
      const p=records.get(b.dataset.record||b.dataset.paper);
      if(!p||!b.isConnected)continue;
      if(b.dataset.record)b.innerHTML=jumpTo(paperPath(p),'精读');
      else b.onclick=()=>go('#'+paperPath(p));
    }
  }).catch(()=>{});
}

const atlasCatalog={"article": {"body": ["先做一个思想实验。机器人接到指令，把两只相同的杯子中靠左的那只放到托盘。遮挡结束后它发现夹爪空了。现在桌边有人补充了一句“放右边”。这句话改的是目标杯子，还是托盘上的位置？杯子已经放好，还是中途滑落？不妨先把请求澄清、暂时不动和保留两种选择都当作基线，歧义未必能从记忆里解开。这段场景为讨论而设，下文引用的论文各自只检验其中一部分。", "从视觉语言动作策略看，最先要作废的可能是句子里已经完成的动作。[vla.planmix] 在一组到达放置位置的恢复状态上比较整段计划与删去已完成阶段的指令。保留更多正确文字，反而可能把动作拉回上一步。这提醒我把“指令仍是真的”和“指令现在还应该驱动手”分开。恢复状态来自特定构造，不能由此建议所有模型都删历史。", "从记忆看，删掉过去同样危险。夹爪空了，仍需要记住当时选择了哪只杯子。[memory.jev] 里打乱循环状态会让一些原先成功的回合失败，也会让少数原先失败的回合成功。应该长留的是目标身份，应该随着新测量更新的是持有关系。一次成功抓取可以同时生成这两条记录，但它们没有理由一起失效。", "从世界模型看，纠错还有第三种寿命，刚才那份预测误差能解释下一拍多久？[world.cwm] 把同一次物理事件换动作重试和随后连续行动分开。同一事件下，只有换动作后仍共享的那部分预测误差能抵消。若动作改变接触方式，这个条件可能失效。把残差带到下一拍，还要它对下一拍的误差有预测力。无扰动的对照里，回到同一事件再试仍有提高，继续向前重规划却下降。遇到持续故障又有不同结果。所以成功解释一次滑落的残差，未必应该写进下一次抓取。", "从 WAM 看，即使预测能指出杯子要掉，控制路径还得给它一次否决旧动作的机会。[beyond] 的池内上界和学习选择器之间有明显落差。若只在生成结束后展示未来，夹爪仍按原计划运动，改进这段视频不会自动带来挽救。与此相对，[ology] 的测试期替换表明某些策略确实读取了这路信息。依赖存在、有更好选择和挽救成功，是三份需要分别拿到的证据。", "从动作控制看，真正的截止时间还要扣掉队列。[streaming] 让已承诺的前缀同时影响两个分支；[action.pace] 的调速意味着同样数目的路径点可能占用不同时间。再看 [vla.recover]，在指令尚未确定时先走一段能保留多个目标的动作，是另一种利用时间的办法。它有预知目标集合与预解码的条件，不能把仿真步预算直接当作真机延迟。", "五条路线能共用一份很小的记录。现在追踪谁，已经真的做到哪一步，哪种偏差还会持续，哪些动作不能再改。这里有两处可能的替代。新视角能辨认杯子时，可以减少对旧外观的依赖；误差很快消散时，可以让当前测量取代上次的残差。它们都替代不了不可见的任务约定，也不能让已经发出去的命令撤回。", "我会先用现有策略做一个交叉试验。从同一模拟器初态分支。只在画面上遮蔽身份标志，不改物体。接触时注入等幅的一次扰动或从该刻开始的持续偏置。再控制纠正消息在队列锁定之前或之后送达。每种组合内部共用决策前的历史、观测、候选和随机数。比较原策略、只更新阶段、只更新持有关系、两者都更新，以及两者都更新后再沿用上次残差。第一轮给正确字段，第二轮再让模型自己估计，这样能把读不出来与读了也没用分开。", "评价先冻结动作候选，看各条件下纠正挽回多少、又害掉多少。再开放重新提议，检查可行方案是否从无到有。[memory.pass] 的 45 次挽救和 24 次损害是记录双向变化的好例子，只是同种子并未固定整池候选。匹配计算时间、候选数和选择器，再用同一执行器检验新候选。只有新增了能成功的路径，才有理由先改提议覆盖。如果只在持续故障下有益，就应该优先估计偏差会延续多久。", "最能让我改变方向的结果，是简单的阶段标志配上及时反馈，已经复现上面的收益。那时下一步应该改善观测与执行对时。如果观测同样及时，利用历史仍能在相同预算内减小任务损失，我才会为那项关系专门设计记忆。两种状态并不需要动作方向相反，向右运动时安全速度区间互不重叠就够了。"], "diagram": {"note": "这是待检验的分工。共同的约束是信息到达时还有哪一拍可以改。", "rows": [["目标身份", "由指令指定", "改目标时再改"], ["物体仍在手中", "由接触建立", "滑落后须更新"], ["最近一次误差", "来自实测和预测之差", "先辨认是否持续"]], "title": "同一动作留下三种不同期限的信息"}, "id": "bridge", "insight": "age", "lead": "我会优先研究一件看起来不太像记忆的问题。策略刚刚拿到一条纠正，怎样知道它只在刚才那一次有效？", "question": "handoff", "refs": ["beyond", "ology", "streaming"], "route": "plan", "title": "跨方向专题 · 机器人应该在什么时候放弃原计划？"}, "bridge": ["wam", "vla", "world", "action", "memory"], "capacity": "具身智能的能力究竟从哪里来？数据、交互、物理先验与模型规模", "citations": {"action.pace": "RoboPace", "action.rtc": "RTC", "agent.arena": "RUA-Arena · 冻结测试", "agent.cohere": "COHERE · 工位演化", "agent.continual": "Continual RUA", "agent.mech": "LongRua-Mech", "agent.option": "Option-Critic", "agent.plami": "PLAMI · 常规反馈", "agent.planmix": "PlanMix 组合诊断", "agent.recover": "延迟指令与可恢复性", "agent.reset": "ReSET-RUA", "agent.rounds": "123 轮技能发现", "agent.visible": "VA-TAMP", "body.capture": "变高捕获", "body.cone": "矩形接触力锥", "body.herzog": "Herzog 等", "data.budgetmix": "BudgetMix", "data.grok": "Grokking", "data.lin": "Lin 等的真机规模实验", "data.openvla": "OpenVLA", "data.phase": "PhaseDiag", "data.render": "ManyWorlds", "data.schedule": "W-WAM 与 Q-VLA 的训练预算", "eval.clutter": "RoboClutter", "eval.guard": "WAM-Guard", "eval.hg": "HG-DAgger", "eval.pgr": "EmbRSI-Bench", "eval.reset": "ReSET", "eval.twin": "TwinTrial", "eval.wmpsf": "WMPSF", "hand.cross": "CrossFunGrasp", "hand.gauge": "DexGauge", "hand.qp": "GraspQP", "hand.reuse": "REUSE", "hri.cook": "COOK-E", "hri.correct": "Correct Me (Not) · 32 人主试", "imitation.dag": "DAgger", "imitation.genie": "Genie", "imitation.lapa": "LAPA", "imitation.play": "MimicPlay", "imitation.vpt": "VPT", "memory.come": "CoMeBench", "memory.jev": "MemJev", "memory.pass": "Pass-Critic", "memory.rma": "RMA", "mobile.cam": "CameraCtrl", "mobile.raft": "RAFT-3D", "rl.aopsi": "AOPSI", "rl.gb": "GigaBrain-R0", "rl.hil": "HIL-SERL", "rl.pressure": "Under Pressure", "rl.ranks": "同排序的视觉奖励", "rl.sip": "SIP", "rl.wiewiora": "Wiewiora · JAIR 2003", "runtime.anchor": "Reference Forcing", "runtime.energy": "异步执行能耗配对实验", "runtime.fit": "FIT", "runtime.save": "SAVE-WAM", "runtime.spec": "Spec-WAM", "sim.ap": "AP-SysID", "sim.dualjob": "Learning On The Job", "sim.gns": "GNS", "sim.nabla": "NablaEngine", "sim.palp": "触压辨识界", "sim.swap": "One Touch, Two Futures", "sim.taskprobe": "任务导向探索", "space.map": "Persistent Embodied WM", "space.nice": "NICE-SLAM", "space.stopper": "停止误差诊断", "swarm.quiet": "Quiet Multi-Agent Systems", "swarm.repair": "ReScope-H", "swarm.seek": "CoSeek", "touch.gel": "GelSlim 初滑检测", "touch.mimic": "TacMimic", "touch.swap": "One Touch, Two Futures", "transfer.cross": "CrossFunGrasp", "transfer.field": "3DFlowAction", "transfer.morph": "RoboMorpher", "transfer.pi05": "π₀.₅", "vla.droid": "DROID · 场景对照", "vla.planmix": "PlanMix 组合诊断", "vla.probe": "力与位移探测记忆", "vla.recover": "延迟指令与可恢复性", "vla.rtx": "RT-2-X", "vla.saycan": "SayCan", "wam.beyond": "Beyond Visual Quality", "wam.ology": "WAMology · Full", "wam.streaming": "Streaming-WAM", "world.cwm": "Counterfactual WM", "world.flow": "FlowDreamer", "world.gns": "GNS", "world.identity": "OPIE · 分支对应", "world.pets": "PETS", "world.rel": "Interaction Networks"}, "mission": "机器人为什么能完成一步，却做不完一件事？", "physics": "如果机器人能够准确预测运动，它是否就理解了物理世界？", "shared": {"1011.0686v3": {"data": "dag", "hri": "dag", "imitation": "dag"}, "1502.00956v2": {"mobile": "orb", "space": "orb"}, "1605.07157v4": {"mobile": "cdna", "sim": "cdna", "wam": "cdna", "world": "cdna"}, "1608.01335v2": {"agent": "ffrob", "mobile": "ffrob"}, "1610.00696v2": {"action": "visual", "runtime": "visual", "wam": "visual", "world": "visual"}, "1611.02779v2": {"agent": "rl2", "memory": "rl2", "rl": "rl2"}, "1612.00222v1": {"sim": "rel", "world": "rel"}, "1703.06907v1": {"eval": "tobin", "sim": "tobin"}, "1706.03741v4": {"hri": "pref", "rl": "pref"}, "1709.10087v2": {"hand": "dapg", "imitation": "dapg", "rl": "dapg"}, "1710.06537v3": {"eval": "peng", "sim": "peng"}, "1802.08705v5": {"agent": "stream", "mobile": "stream"}, "1803.10122v4": {"wam": "world", "world": "world"}, "1804.02717v3": {"body": "deep", "imitation": "deep"}, "1804.10332v2": {"body": "tan", "sim": "tan"}, "1805.12114v2": {"rl": "pets", "world": "pets"}, "1806.01411v3": {"mobile": "pointflow", "transfer": "pointflow"}, "1806.10293v3": {"data": "qt", "hand": "qt", "rl": "qt"}, "1810.01566v2": {"sim": "dpi", "world": "dpi"}, "1810.02890v2": {"data": "hg", "eval": "hg", "hri": "hg"}, "1811.04551v5": {"agent": "planet", "runtime": "planet", "wam": "planet", "world": "planet"}, "1812.00568v1": {"mobile": "sna", "rl": "sna", "world": "sna"}, "1906.01563v3": {"sim": "hnn", "world": "hnn"}, "1911.08265v2": {"wam": "muzero", "world": "muzero"}, "1912.01603v3": {"rl": "dreamer", "wam": "dreamer", "world": "dreamer"}, "2002.09405v2": {"sim": "gns", "world": "gns"}, "2003.08934v2": {"mobile": "nerf", "space": "nerf"}, "2008.11200v1": {"hand": "grab", "imitation": "grab", "transfer": "grab"}, "2010.03409v4": {"sim": "mesh", "world": "mesh"}, "2011.03506v1": {"rl": "ve", "world": "ve"}, "2012.00726v2": {"mobile": "raft", "runtime": "raft"}, "2012.08456v2": {"sim": "tacto", "touch": "tacto"}, "2104.02180v2": {"body": "amp", "imitation": "amp"}, "2107.04034v1": {"body": "rma", "eval": "rma", "memory": "rma", "sim": "rma", "transfer": "rma"}, "2108.03298v2": {"data": "robomimic", "imitation": "mimic"}, "2109.12098v1": {"action": "clip", "vla": "cliport"}, "2112.03227v4": {"agent": "calvin", "eval": "calvin"}, "2203.04955v2": {"agent": "td", "world": "td"}, "2204.01691v2": {"agent": "saycan", "mobile": "saycan", "vla": "saycan"}, "2205.09991v2": {"action": "diffuser", "wam": "diffuser"}, "2206.08686v2": {"hand": "bidex", "swarm": "bidex"}, "2206.11251v2": {"action": "bet", "imitation": "bet"}, "2206.14176v1": {"runtime": "day", "sim": "day", "world": "day"}, "2207.05608v1": {"agent": "inner", "hri": "inner"}, "2209.05451v2": {"action": "peract", "vla": "peract"}, "2210.02747v2": {"action": "flow", "runtime": "flow"}, "2210.04887v1": {"hand": "hora", "sim": "hora"}, "2210.14215v1": {"memory": "distill", "rl": "distill"}, "2212.06817v2": {"data": "rt", "eval": "rt", "vla": "rt1"}, "2302.00111v3": {"action": "unipi", "imitation": "unipi", "wam": "unipi"}, "2302.12422v2": {"imitation": "play", "transfer": "play"}, "2303.04137v5": {"action": "dp", "imitation": "dp", "runtime": "dp", "vla": "dp", "wam": "dp"}, "2303.10880v4": {"hand": "touchrot", "touch": "rotate"}, "2304.13705v1": {"action": "act", "hand": "act", "imitation": "act", "mobile": "act", "runtime": "act", "swarm": "act", "vla": "act", "wam": "act"}, "2306.03310v2": {"agent": "libero", "eval": "libero", "memory": "libero"}, "2306.11706v2": {"memory": "cat", "rl": "cat", "transfer": "cat"}, "2307.04577v3": {"hri": "tele", "transfer": "tele"}, "2310.03191v1": {"body": "digit", "swarm": "digit"}, "2310.08576v1": {"action": "avdc", "imitation": "avdc", "mobile": "avdc", "wam": "avdc"}, "2310.08864v9": {"data": "oxe", "eval": "rtx", "transfer": "rtx", "vla": "rtx"}, "2312.13139v2": {"vla": "gr1", "wam": "gr1"}, "2401.02117v1": {"data": "aloha", "hri": "aloha", "mobile": "aloha", "swarm": "aloha"}, "2402.10329v3": {"data": "umi", "hri": "umi", "runtime": "umi"}, "2402.15391v1": {"imitation": "genie", "wam": "genie", "world": "genie"}, "2403.04436v1": {"body": "h2o", "imitation": "h2o", "transfer": "h2o"}, "2403.12945v2": {"data": "droid", "vla": "droid"}, "2404.02101v2": {"mobile": "cam", "runtime": "cam"}, "2405.12213v2": {"transfer": "octo", "vla": "octo"}, "2406.09246v3": {"data": "openvla", "transfer": "openvla", "vla": "openvla"}, "2410.11758v2": {"imitation": "lapa", "vla": "lapa", "wam": "lapa"}, "2410.11792v1": {"body": "okami", "imitation": "okami", "transfer": "okami"}, "2410.21845v3": {"hri": "hil", "rl": "hil"}, "2410.24164v4": {"action": "pi0", "agent": "pi0", "imitation": "pi0", "runtime": "pi0", "transfer": "pi0", "vla": "pi0", "wam": "pi0"}, "2501.09747v1": {"action": "fast", "vla": "fast"}, "2502.01143v3": {"body": "asap", "sim": "asap"}, "2502.19417v2": {"agent": "hirobot", "hri": "hirobot", "mobile": "hirobot", "vla": "hirobot"}, "2502.19645v2": {"action": "oft", "vla": "oft"}, "2503.02881v3": {"runtime": "rdp", "touch": "rdp"}, "2503.07819v2": {"mobile": "pop", "space": "pop"}, "2503.14734v2": {"transfer": "groot", "vla": "groot"}, "2504.02792v3": {"imitation": "uwm", "wam": "uwm"}, "2504.16054v1": {"agent": "pi05", "mobile": "pi05", "transfer": "pi05", "vla": "pi05"}, "2505.01974v1": {"hri": "kine", "touch": "kine"}, "2505.05495v1": {"mobile": "map", "space": "map", "world": "map"}, "2505.10075v1": {"space": "flow", "transfer": "flow", "world": "flow"}, "2505.11920v4": {"imitation": "augment", "transfer": "augment"}, "2505.15659v1": {"vla": "flare", "wam": "flare"}, "2505.24853v1": {"hand": "machina", "imitation": "machina", "transfer": "machina"}, "2506.07339v2": {"action": "rtc", "runtime": "rtc", "vla": "rtc", "wam": "rtc"}, "2506.09985v1": {"vla": "vjepa", "world": "jepa"}, "2508.07118v3": {"imitation": "fruit", "touch": "fruit"}, "2510.00491v3": {"imitation": "traj", "transfer": "traj"}, "2510.16755v1": {"body": "inekf", "runtime": "inekf"}, "2510.21026v1": {"imitation": "hrt", "mobile": "hrt", "transfer": "hrt"}, "2511.14759v2": {"imitation": "recap", "rl": "recap", "vla": "recap"}, "2512.01031v2": {"action": "vlash", "mobile": "vlash", "runtime": "vlash", "vla": "vlash", "wam": "vlash"}, "2512.05964v2": {"action": "trainrtc", "runtime": "trainrtc", "wam": "trainrtc"}, "2512.12230v1": {"body": "rise", "eval": "up", "transfer": "up"}, "2512.13030v1": {"imitation": "motus", "wam": "motus"}, "2512.18477v1": {"agent": "storm", "rl": "storm", "world": "storm"}, "2602.15922v1": {"runtime": "dreamzero", "wam": "dreamflash"}, "2603.01229v4": {"agent": "rm", "memory": "rm"}, "2603.16666v1": {"agent": "fastwam", "imitation": "fastidm", "wam": "fastidm"}, "2604.27367v1": {"sim": "dot", "touch": "dot"}, "2605.22896v1": {"agent": "agentic", "memory": "agentic"}, "2606.00576v1": {"memory": "dream", "mobile": "dream", "space": "dynamic"}, "2606.09215v1": {"body": "mw", "mobile": "mw"}, "2607.21582v2": {"data": "bias", "eval": "bias"}, "2607.26789v2": {"agent": "check", "mobile": "check"}, "2608.07065v1": {"action": "auto", "hri": "auto"}, "2608.07079v2": {"memory": "floor", "mobile": "floor", "space": "cross"}, "2608.08749v1": {"agent": "evo", "eval": "evo", "memory": "evo"}, "2608.10232v2": {"rl": "fact", "wam": "fact"}, "2608.17601v1": {"runtime": "pf", "touch": "pf"}, "2608.25798v3": {"runtime": "stream", "touch": "stream"}, "2609.16074v1": {"wam": "survey", "world": "survey"}, "2609.24745v1": {"action": "beyond", "agent": "beyond", "eval": "beyond", "rl": "beyond", "wam": "beyond"}, "2609.28927v1": {"action": "streaming", "mobile": "streaming", "runtime": "streaming", "wam": "streaming"}, "2609.29555v1": {"mobile": "nav", "world": "nav"}, "2610.04616v2": {"eval": "perturb", "vla": "perturb"}, "2610.07949v1": {"action": "commit", "runtime": "commit", "wam": "commit"}, "2610.09696v2": {"action": "pace", "mobile": "pace", "runtime": "pace"}, "2611.00734v1": {"agent": "most", "mobile": "most"}, "2611.03584v1": {"agent": "tamp", "mobile": "tamp"}, "2611.34655v2": {"mobile": "nav4", "space": "manip"}, "2611.37025v1": {"body": "impel", "mobile": "impel"}, "2611.39268v1": {"wam": "identity", "world": "identity"}, "2612.05268v1": {"transfer": "crosswam", "wam": "crosswam"}, "2612.05317v1": {"agent": "pass", "eval": "pass", "memory": "pass", "rl": "pass"}, "2612.05625v1": {"memory": "tacmi", "touch": "tacmi"}, "2612.08042v1": {"data": "phase", "eval": "phase"}, "2612.09072v1": {"sim": "grip", "wam": "grip"}, "2612.11970v1": {"eval": "touch", "sim": "swap", "touch": "swap"}, "2612.12304v1": {"agent": "explore", "rl": "explore"}, "2612.18403v2": {"memory": "wm", "wam": "memory"}, "2612.20995v1": {"data": "drift", "eval": "drift"}, "2612.21396v1": {"touch": "probe", "vla": "probe"}, "2612.21654v1": {"eval": "wamu", "wam": "wamu"}, "2612.23210v1": {"mobile": "four", "wam": "four", "world": "four"}, "2612.24268v1": {"action": "wmh", "wam": "wmh"}, "2612.24602v1": {"eval": "pressure", "rl": "pressure"}, "2612.24820v3": {"agent": "reset", "eval": "reset"}, "2612.26742v1": {"agent": "astra", "memory": "astra"}, "2612.26898v1": {"imitation": "waim", "transfer": "waim", "wam": "waim"}, "2612.27860v1": {"agent": "lesson", "memory": "lesson"}, "2612.30212v1": {"hand": "uni", "transfer": "uni"}, "2612.30279v1": {"agent": "near", "rl": "near"}, "2612.30380v1": {"agent": "planmix", "eval": "planmix", "vla": "planmix"}, "2612.31068v1": {"agent": "continual", "hri": "continual"}, "2612.32650v1": {"agent": "recover", "eval": "recover", "hri": "recover", "vla": "recover"}, "2612.34244v1": {"memory": "ring", "space": "ring"}, "2612.36489v1": {"data": "lucky", "eval": "luck", "sim": "luck"}, "2612.38068v1": {"eval": "guard", "wam": "guard"}, "2612.38303v1": {"eval": "gauge", "hand": "gauge"}, "2612.38306v1": {"agent": "rua", "world": "rua"}, "2612.38805v1": {"hand": "cross", "transfer": "cross"}, "2612.39037v1": {"agent": "skim", "memory": "skim"}, "2612.39884v1": {"action": "swift", "eval": "swift", "runtime": "swift", "wam": "swift"}, "2612.40583v1": {"hand": "lean", "imitation": "lean", "transfer": "lean"}, "2612.41181v1": {"agent": "forget", "hri": "forget", "memory": "forget"}, "2612.41454v1": {"data": "schedule", "eval": "schedule"}}, "topics": {"action": {"en": "Action Generation", "presets": [["整块连续回归", "openloop:yes,lone:yes"], ["只生成动作的扩散", "diffusion:yes,trajectory:no"], ["用未来选择前缀", "future:yes,adapt:yes"], ["训练模拟接管", "offset:yes,queue:yes"], ["块内切换候选", "switch:yes,branch:yes"]], "title": "动作表示、生成与闭环控制", "editions": 29, "methods": 29, "core": ["2109.12098v1", "2206.11251v2", "2209.05451v2", "2403.03954v7", "2501.09747v1", "2502.19645v2", "2512.03724v2", "2512.24673v1", "2606.18589v1", "2608.07065v1", "2609.24745v1", "2609.28927v1", "2610.07949v1", "2610.09696v2", "2610.21434v1", "2612.24268v1", "2612.39884v1"]}, "agent": {"en": "Planning & Agents", "presets": [["冻结基座且执行期间可写经验", "fixed:yes,write:yes"], ["事先积累、计分时只读", "freeze:yes,write:no"], ["外部判分可进入经验", "outcome:yes,across:yes"], ["自评写入、无环境成败", "write:yes,outcome:no"], ["交互后更新参数", "adapt:yes"], ["自主选择下一目标", "own:yes,goal:yes"], ["主动补看", "probe:yes"], ["预演与搜索", "preview:yes,search:yes"], ["途中发现问题并恢复", "during:yes,repair:yes"], ["同状态分支", "branch:yes"], ["跨指令现场", "persist:yes"], ["计入时间", "clock:yes"]], "title": "长时程规划与具身 Agent", "editions": 55, "methods": 56, "core": ["2203.04955v2", "2207.05608v1", "2209.07753v4", "2304.11477v3", "2306.03310v2", "2307.00329v4", "2307.06135v1", "2410.24164v4", "2502.19417v2", "2504.16054v1", "2512.18477v1", "2603.01229v4", "2603.16666v1", "2605.22896v1", "2607.26789v2", "2608.08749v1", "2609.24745v1", "2609.31760v1", "2611.00734v1", "2611.03584v1", "2611.16213v1", "2612.05317v1", "2612.12304v1", "2612.19034v1", "2612.20074v1", "2612.22791v1", "2612.24678v1", "2612.24820v3", "2612.25287v2", "2612.26742v1", "2612.27471v2", "2612.27860v1", "2612.30380v1", "2612.31068v1", "2612.32650v1", "2612.36158v1", "2612.37516v1", "2612.38306v1", "2612.39037v1", "2612.41181v1"]}, "body": {"en": "Whole-Body Control", "presets": [["显式接触力与全身求解", "force:yes,wbc:yes"], ["关节限制如何进入控制", "limit:yes"], ["在线历史与特权监督", "hist:yes,teacher:yes"], ["实机动作迁移与残差", "real:yes,residual:yes"], ["跟踪运动与先验生成", "trace:yes,prior:yes"], ["手臂承重与身体分工", "load:yes,split:yes"], ["真机与规模对照", "real:yes,scale:yes"], ["只支持末端受力", "load:yes,multi:no"]], "title": "足式运动、人形与全身控制", "editions": 45, "methods": 45, "core": ["2104.02180v2", "2107.04034v1", "2109.11978v3", "2310.03191v1", "2403.04436v1", "2406.10454v1", "2410.11792v1", "2502.01143v3", "2502.13013v2", "2505.06776v2", "2506.05115v1", "2506.09366v1", "2506.12779v3", "2509.00294v1", "2509.15443v2", "2509.19545v1", "2510.04353v1", "2510.10851v2", "2510.11539v6", "2510.16755v1", "2511.00840v2", "2511.15200v2", "2511.21169v1", "2512.12230v1", "2512.13093v2", "2512.24698v2", "2603.12263v1", "2606.09215v1", "2608.06375v2", "2611.35954v1", "2611.37025v1", "2612.18396v1", "2612.22298v1", "2612.26246v2", "2612.30428v1", "2612.30626v1", "2612.39768v1"]}, "data": {"en": "Robot Data", "presets": [["真机与训练时长", "real:yes,duration:yes"], ["任务广度与数量", "scale:yes,cover:yes"], ["配平数据量", "fixed:yes"], ["手持与穿戴", "wear:yes"], ["跨本体汇集", "cross:yes"], ["估计人类动作", "human:yes,pseudo:yes"], ["合成后再筛", "augment:yes,filter:yes"], ["专家实际接管", "take:yes"], ["自采与失败", "auto:yes,fail:yes"], ["拟合规模曲线", "law:yes"], ["同预算对照", "budget:yes"], ["延迟泛化证据", "delay:yes"], ["误差双下降", "dip:yes"]], "title": "机器人数据、采集与规模", "editions": 46, "methods": 46, "core": ["2212.06817v2", "2308.12952v3", "2310.08864v9", "2310.17596v1", "2401.02117v1", "2402.05546v1", "2402.10329v3", "2403.07788v2", "2403.12945v2", "2406.09246v3", "2410.18647v4", "2412.01770v3", "2602.16710v1", "2604.11351v2", "2607.21582v2", "2607.23108v1", "2609.40341v1", "2612.05650v2", "2612.06147v1", "2612.08042v1", "2612.08489v1", "2612.10240v1", "2612.13357v1", "2612.18043v1", "2612.20995v1", "2612.29261v1", "2612.29411v2", "2612.36489v1", "2612.38122v1", "2612.39999v1", "2612.41454v1", "2612.43752v1"]}, "eval": {"en": "Generalization & Safety", "presets": [["仿真与实机均有证据", "sim:yes,real:yes"], ["改变视角且含实机实验", "camera:yes,real:yes"], ["物性变化与仿真", "physics:yes,sim:yes"], ["局中扰动", "shift:yes"], ["组合留出", "combo:yes"], ["动作应当改变", "act:yes"], ["传感扰动且含实机实验", "noise:yes,real:yes"], ["中间状态配对续做", "branch:yes,paired:yes"], ["只看运行中的局", "running:yes"], ["整局误报", "trajectory:yes"], ["真机违规或扰动", "cost:yes,real:yes"], ["跨回合写回", "backflow:yes"], ["统计离散与配对", "spread:yes,paired:yes"], ["训练数据暴露", "expose:yes"]], "title": "泛化、鲁棒性、安全与评测", "editions": 53, "methods": 53, "core": ["2107.04034v1", "2212.06817v2", "2306.03310v2", "2310.08864v9", "2405.05941v1", "2510.03827v2", "2510.13626v3", "2511.10008v2", "2512.12230v1", "2512.22539v4", "2603.13616v1", "2606.23085v1", "2607.21582v2", "2608.08749v1", "2609.24745v1", "2609.26292v1", "2610.04616v2", "2611.38981v1", "2612.05317v1", "2612.06735v1", "2612.08042v1", "2612.08379v1", "2612.11851v1", "2612.11970v1", "2612.16633v1", "2612.20880v1", "2612.20995v1", "2612.21654v1", "2612.24602v1", "2612.24820v3", "2612.25122v1", "2612.25945v1", "2612.26425v1", "2612.30380v1", "2612.32650v1", "2612.38068v1", "2612.38303v1", "2612.38688v1", "2612.39884v1", "2612.41454v1"]}, "hand": {"en": "Dexterity", "presets": [["力闭合与优化", "closure:yes,opt:yes"], ["看见物体后在线纠偏", "vision:yes,pick:yes"], ["本体参与连续旋转", "joints:yes,repeat:yes"], ["对准目标姿态", "goal:yes"], ["实际工具使用", "tool:yes"], ["双手交接", "dual:yes,passobj:yes"], ["跨手型人手参考", "varied:yes,human:yes"], ["按阶段拆解", "seg:yes,trade:yes"]], "title": "灵巧操作、抓取与双臂协同", "editions": 41, "methods": 41, "core": ["1910.07113v1", "2103.14127v1", "2206.08686v2", "2210.02697v2", "2210.04887v1", "2212.08333v2", "2303.10880v4", "2304.13705v1", "2305.12127v1", "2410.24185v2", "2411.04005v1", "2412.01791v2", "2504.05287v3", "2505.24853v1", "2506.16822v1", "2508.08896v4", "2508.15002v1", "2605.21330v1", "2611.37300v1", "2612.14616v1", "2612.16579v1", "2612.30207v1", "2612.30212v1", "2612.32913v1", "2612.36161v1", "2612.36388v1", "2612.38303v1", "2612.38805v1", "2612.40583v1"]}, "hri": {"en": "Human–Robot Interaction", "presets": [["真机主动求助", "ask:yes,real:yes"], ["真人参与的遥操作", "people:yes,tele:yes"], ["显式目标信念", "belief:yes"], ["执行中改目标", "live:yes,change:yes"], ["同一状态换条件", "branch:yes"], ["追踪旧信息更新", "revision:yes"], ["人的偏好", "preference:yes"], ["人工决定切入", "manual:yes"], ["自动切入并交还", "gate:yes,handback:yes"], ["无纠正执行另测", "solo:yes"], ["共同作业或递物", "share:yes"], ["使用主观量表", "survey:yes"], ["人的等待与受阻", "delay:yes"]], "title": "人机交互与共享自主", "editions": 41, "methods": 41, "core": ["1706.00155v1", "2207.05608v1", "2301.02555v1", "2305.05658v2", "2306.10376v6", "2307.01928v2", "2307.04577v3", "2401.02117v1", "2407.01512v2", "2410.21845v3", "2502.19417v2", "2504.00907v5", "2511.19543v2", "2608.07065v1", "2612.17870v1", "2612.18798v1", "2612.19197v1", "2612.20185v1", "2612.20904v1", "2612.21044v1", "2612.22771v1", "2612.26165v1", "2612.27404v1", "2612.31897v1", "2612.33920v1", "2612.37610v2"]}, "imitation": {"en": "Imitation Learning", "presets": [["未来到动作", "inverse:yes,video:yes"], ["人类计划", "human:yes,plan:yes"], ["分块控制", "chunk:yes"]], "title": "模仿与人类视频学习", "editions": 32, "methods": 33, "core": ["1011.0686v3", "1606.03476v1", "1805.01954v2", "2104.02180v2", "2108.03298v2", "2206.11251v2", "2206.11795v1", "2302.12422v2", "2403.04436v1", "2410.11792v1", "2410.24164v4", "2504.02792v3", "2505.11920v4", "2505.24853v1", "2508.07118v3", "2510.00491v3", "2510.21026v1", "2511.14759v2", "2511.21428v2", "2512.13030v1", "2603.16666v1", "2612.26898v1", "2612.40583v1"]}, "memory": {"en": "Embodied Memory", "presets": [["交换或打乱记忆", "shuffle:yes,sim:yes"], ["三维信息检索", "space:yes,query:yes"], ["跨回合存库，冻结底座", "bankcarry:yes,base:no"], ["持续学习不回放", "sequence:yes,replay:no"], ["动作候选由记忆打分", "rank:yes"], ["评测中追加历史", "evalwrite:yes,across:yes"]], "title": "具身记忆、适应与持续学习", "editions": 40, "methods": 40, "core": ["2107.04034v1", "2306.03310v2", "2508.19236v2", "2511.06202v2", "2603.01229v4", "2605.22896v1", "2606.00576v1", "2608.07079v2", "2608.08749v1", "2608.14986v1", "2611.35688v1", "2612.05317v1", "2612.05625v1", "2612.14495v1", "2612.18403v2", "2612.26742v1", "2612.27860v1", "2612.30283v1", "2612.30528v1", "2612.31800v1", "2612.33253v1", "2612.34244v1", "2612.35054v1", "2612.36576v1", "2612.38929v1", "2612.39037v1", "2612.41181v1"]}, "mobile": {"en": "Mobile Manipulation", "presets": [["虚拟换视并放大", "virtual:yes,zoom:yes"], ["驱动相机重新观察", "move:yes"], ["以抓取结果检验停靠", "end:yes,stage:yes"], ["撤销旧体素", "voxel:yes,revoke:yes"], ["双臂或双手示范共训", "mix:yes,hands:yes,demo:yes"], ["相机位姿注入视频", "pose:yes"], ["运动点与辐射场", "flow:yes,field:yes"], ["动作条件的连续预测或规划", "command:yes,roll:yes"], ["选底盘站位", "base:yes"], ["不等图像生成完就出动作", "feature:yes,decode:no"], ["对齐冻结策略的相机", "move:yes,align:yes"]], "title": "移动操作与主动视角", "editions": 54, "methods": 54, "core": ["2304.00410v5", "2305.04866v4", "2306.11565v2", "2309.09556v2", "2312.06639v3", "2401.02117v1", "2401.12202v2", "2401.14403v2", "2410.06237v1", "2411.04999v2", "2412.10447v1", "2504.16054v1", "2510.21026v1", "2601.08325v1", "2603.12193v1", "2606.00576v1", "2606.09215v1", "2607.26789v2", "2609.39375v2", "2610.03476v1", "2611.00513v1", "2611.00734v1", "2611.03584v1", "2611.34655v2", "2611.37025v1", "2612.14377v2", "2612.14488v1", "2612.20144v1"]}, "rl": {"en": "Reinforcement Learning", "presets": [["真机在线学习", "real:yes,online:yes"], ["只改世界模型", "tune:yes,actor:no"], ["离线估值与拟合", "bank:yes,weighted:yes"], ["从经验池各取一半", "mix:yes"], ["奖励塑形对照", "potential:yes,ablate:yes"], ["重标已达目标", "relabel:yes"], ["梯度如何归因", "grad:yes,adv:yes"], ["失败动作不模仿", "badbc:no"], ["有世界模型的选优", "model:yes,rank:yes"], ["测试期改参数", "rank:yes,testupdate:yes"], ["冻结策略做选择", "rank:yes,testupdate:no"], ["仿真可以分叉", "sim:yes,branch:yes"]], "title": "强化学习、奖励与后训练", "editions": 49, "methods": 49, "core": ["1805.12114v2", "1812.00568v1", "1910.00177v3", "2006.04779v3", "2006.09359v6", "2106.06860v2", "2110.06169v1", "2210.00030v2", "2302.02948v4", "2401.16013v4", "2410.21845v3", "2509.09674v1", "2510.10975v3", "2511.14759v2", "2512.18477v1", "2603.28730v3", "2608.10232v2", "2609.24745v1", "2612.05317v1", "2612.06153v1", "2612.07980v1", "2612.12304v1", "2612.12818v1", "2612.13296v1", "2612.19296v1", "2612.19717v1", "2612.24602v1", "2612.26856v1", "2612.30083v1", "2612.33811v1", "2612.36350v1"]}, "runtime": {"en": "Real-Time Control", "presets": [["异步接管且读前缀", "async:yes,commit:yes"], ["从接管状态出发", "projected:yes,delay:yes"], ["逐步与分块纠偏", "adjust:yes"], ["核查候选再放行", "resid:yes,gate:yes"], ["多速率真机反馈", "fast:yes,arm:yes"], ["一步策略及蒸馏", "single:yes,distill:yes"], ["分段细化未来", "stagger:yes"], ["以实测重建历史", "write:yes"], ["动作与投影几何", "kin:yes"], ["明确检查截止时间", "deadline:yes"], ["边缘硬件实测", "edge:yes"], ["递推滤波", "posterior:yes"]], "title": "实时推理、状态估计与部署", "editions": 49, "methods": 49, "core": ["2206.14176v1", "2303.04137v5", "2304.13705v1", "2402.10329v3", "2410.21257v1", "2410.24164v4", "2503.02881v3", "2506.07339v2", "2508.21260v2", "2510.16755v1", "2512.01031v2", "2512.05964v2", "2602.15922v1", "2603.12480v3", "2607.09191v1", "2608.17601v1", "2608.25798v3", "2609.28927v1", "2609.38057v1", "2610.07949v1", "2610.09696v2", "2611.36361v1", "2612.05027v1", "2612.10255v1", "2612.10747v1", "2612.12567v1", "2612.13438v1", "2612.17132v2", "2612.22650v2", "2612.24836v1", "2612.25689v2", "2612.26939v2", "2612.28590v1", "2612.29141v1", "2612.30630v1", "2612.31771v1", "2612.37657v1", "2612.38437v1", "2612.39884v1"]}, "sim": {"en": "Simulation & Identification", "presets": [["接触求导", "contact:yes,diff:yes"], ["步内碰撞时刻", "toi:yes"], ["学习导数场", "vector:yes"], ["逐步图模拟", "graph:yes,step:yes"], ["具名参数在线更新", "explicit:yes,online:yes"], ["拟合随机化分布", "distribution:yes"], ["实机隐状态适应", "real:yes,hidden:yes"], ["模拟偏差修正", "residual:yes"]], "title": "物理仿真、辨识与 Sim2Real", "editions": 46, "methods": 46, "core": ["1810.01566v2", "1810.05687v4", "1906.01728v1", "2003.04630v2", "2006.01952v2", "2106.13281v1", "2107.04034v1", "2108.10470v2", "2201.08434v2", "2205.03532v1", "2210.04887v1", "2304.06372v3", "2305.00092v1", "2502.01143v3", "2506.14186v2", "2510.20483v2", "2607.13451v1", "2611.34288v2", "2612.07122v1", "2612.11970v1", "2612.14423v1", "2612.20345v1", "2612.22624v1", "2612.25700v1", "2612.28265v1", "2612.33252v1", "2612.40433v1", "2612.41311v1"]}, "space": {"en": "Spatial Intelligence", "presets": [["重定位与闭环", "reloc:yes,loop:yes"], ["深度跟踪", "infer:yes,depth:yes"], ["体素里存什么", "grid:yes"], ["高斯与选视角", "gs:yes,explore:yes"], ["语言落到路线", "sem:yes,route:yes"], ["给定理想定位的导航", "oracle:yes,sim:yes"], ["看过后还要更新", "update:yes"], ["固定轨迹重判", "play:yes"]], "title": "空间智能、三维感知与导航", "editions": 42, "methods": 42, "core": ["2004.02857v2", "2004.05155v1", "2007.00643v2", "2007.11898v2", "2103.12352v2", "2108.10869v2", "2112.12130v1", "2210.05714v4", "2309.16650v1", "2310.07896v1", "2312.02126v3", "2312.14132v3", "2403.17846v2", "2503.11651v1", "2506.01600v1", "2510.24118v2", "2605.09869v2", "2606.00576v1", "2608.07079v2", "2611.34655v2", "2612.07064v1", "2612.10264v1", "2612.12694v2", "2612.14392v1", "2612.34244v1", "2612.35894v1", "2612.38632v1", "2612.41122v1"]}, "swarm": {"en": "Multi-Robot Systems", "presets": [["集中训练与本机决策", "central:yes,local:yes"], ["价值分解", "joint:yes,mix:yes"], ["陌生队友", "new:yes,cross:yes"], ["不靠网络的配合", "local:yes,network:no"], ["选择性传输", "select:yes,msg:yes"], ["跨机回环", "mapping:yes,loop:yes"], ["断联或丢包", "drop:yes"], ["任务竞价", "task:yes,auction:yes"], ["冲突与代价界", "conflict:yes,guarantee:yes"], ["故障后重排", "verify:yes,replan:yes"], ["群体与时延", "flock:yes,delay:yes"], ["不同本体的真机任务", "real:yes,hetero:yes"], ["共同施力与规模", "load:yes,size:yes"], ["身体内部协调", "body:yes"]], "title": "多机器人协作与分布式决策", "editions": 39, "methods": 39, "core": ["2301.06230v3", "2307.04738v1", "2402.02833v1", "2402.08772v3", "2509.12702v2", "2509.22469v3", "2510.26536v1", "2603.20285v1", "2604.12852v2", "2605.17300v1", "2606.12352v1", "2611.22275v3", "2611.30310v1", "2612.17096v1", "2612.18679v1", "2612.19599v1", "2612.23704v1", "2612.25705v1", "2612.27881v1", "2612.35942v1", "2612.40565v1"]}, "touch": {"en": "Touch & Contact", "presets": [["去策略输入仍预测目标力", "input:no,target:yes"], ["实物破坏与试件复用", "real:yes,repeat:yes,damage:yes"], ["局部滑移的判据", "slip:yes"], ["主动探测与记忆", "active:yes,memory:yes"], ["块内修订与计算计时", "revise:yes,delay:yes"], ["预测接触并用实机评估", "future:yes,real:yes"], ["无专用传感器推断", "proxy:yes"], ["运行禁用与移除重训", "disable:yes,retrain:yes"]], "title": "触觉、力觉与接触控制", "editions": 44, "methods": 46, "core": ["2210.13403v3", "2303.10880v4", "2303.12076v1", "2309.15681v1", "2503.01789v1", "2503.02881v3", "2503.08222v2", "2504.15535v2", "2505.01974v1", "2507.17294v2", "2508.07118v3", "2509.15876v1", "2510.27048v3", "2604.27367v1", "2605.04649v3", "2607.22530v3", "2608.05725v1", "2608.15897v3", "2608.17601v1", "2608.25798v3", "2608.30368v2", "2609.05266v1", "2610.09536v3", "2610.18118v2", "2612.05625v1", "2612.11970v1", "2612.14276v1", "2612.21396v1", "2612.24864v1", "2612.25707v2", "2612.30045v1", "2612.30622v1", "2612.35391v1", "2612.35689v2", "2612.36281v1", "2612.37035v1"]}, "transfer": {"en": "Cross-Embodiment", "presets": [["留出身体", "hold:yes,multi:yes"], ["身体几何", "morph:yes,geometry:yes"], ["人类接触", "human:yes,contact:yes"], ["执行修正", "refine:yes"]], "title": "跨本体迁移与通用策略", "editions": 34, "methods": 34, "core": ["2007.04976v1", "2107.04034v1", "2203.11931v1", "2302.12422v2", "2306.11706v2", "2307.04577v3", "2310.08864v9", "2403.04436v1", "2405.12213v2", "2406.09246v3", "2410.11792v1", "2410.24164v4", "2502.16372v3", "2503.14734v2", "2504.16054v1", "2505.11920v4", "2505.14986v1", "2505.24853v1", "2506.06199v1", "2510.00491v3", "2510.07773v1", "2510.21026v1", "2512.12230v1", "2602.16712v2", "2611.24816v1", "2612.05268v1", "2612.06185v1", "2612.26898v1", "2612.30212v1", "2612.38805v1", "2612.40583v1"]}, "vla": {"en": "VLA", "presets": [["图文混训与数据消融", "web:yes,data:yes"], ["离散监督与连续专家", "aux:yes,flow:yes"], ["并行读出对照", "ar:no,decoder:yes"], ["换指令并干预中间量", "swap:yes,patch:yes"], ["异步动作块", "asyncp:yes,chunk:yes"], ["留出组合与训练来源", "combo:yes,data:yes"]], "title": "视觉语言动作模型", "editions": 44, "methods": 44, "core": ["2307.15818v1", "2310.08864v9", "2312.13139v2", "2405.12213v2", "2406.09246v3", "2407.08693v3", "2410.11758v2", "2410.24164v4", "2501.09747v1", "2501.15830v5", "2502.19417v2", "2502.19645v2", "2503.14734v2", "2503.20020v1", "2504.16054v1", "2505.15659v1", "2505.23705v1", "2506.01844v1", "2510.25616v1", "2511.14759v2", "2604.15483v2", "2607.17786v2", "2609.12641v1", "2610.04616v2", "2612.05699v1", "2612.30380v1", "2612.32213v1", "2612.32650v1", "2612.33834v1"]}, "wam": {"en": "World Action Models", "presets": [["双分支与梯度", "dual:yes,grad:yes"], ["辅助监督，推理不出视频", "aux:yes,explicit:no"], ["分噪声调度", "schedule:yes"], ["几何表示", "geometry:yes"], ["测试时干预未来", "intervention:yes"], ["命令推算接管状态", "projected:yes"], ["世界特征交叉注意", "cross:yes"]], "title": "世界动作模型", "editions": 61, "methods": 70, "core": ["2412.14803v2", "2503.00200v3", "2504.02792v3", "2505.15659v1", "2507.12898v4", "2508.00795v1", "2512.13030v1", "2601.21998v2", "2602.15922v1", "2603.16666v1", "2608.02365v3", "2608.02578v1", "2608.04404v1", "2608.10232v2", "2608.11204v1", "2608.11605v2", "2609.24745v1", "2609.28927v1", "2610.07949v1", "2610.39367v1", "2611.39268v1", "2611.40464v1", "2612.05268v1", "2612.09072v1", "2612.18403v2", "2612.21654v1", "2612.22905v1", "2612.23210v1", "2612.24268v1", "2612.24777v1", "2612.26898v1", "2612.28177v1", "2612.29375v1", "2612.39884v1", "2612.40588v1", "2612.40741v1"]}, "world": {"en": "World Models", "presets": [["生成视频来选动作", "decode:yes,search:yes"], ["隐空间规划不解码", "lat:yes,search:yes,decode:no"], ["用模型训练策略", "learn:yes,roll:yes"], ["换动作检验响应", "branch:yes,act:yes"], ["末端价值补远期", "tail:yes,search:yes"], ["实机滚动重规划", "real:yes,close:yes"]], "title": "具身世界模型", "editions": 37, "methods": 37, "core": ["1805.12114v2", "1810.01566v2", "1812.00568v1", "2203.04955v2", "2206.14176v1", "2301.04104v2", "2310.16828v2", "2411.04983v2", "2505.05495v1", "2505.10075v1", "2506.09985v1", "2512.18477v1", "2609.29555v1", "2611.24778v1", "2611.39268v1", "2612.09871v1", "2612.23210v1", "2612.38306v1"]}}, "variants": {"2603.16666v1": {"agent": [["fastwam", "Fast-WAM"], ["fastjoint", "Fast-WAM-Joint"]], "imitation": [["fastidm", "Fast-WAM-IDM"], ["fastjoint", "Fast-WAM-Joint"]], "wam": [["fastidm", "Fast-WAM-IDM"], ["fastjoint", "Fast-WAM-Joint"], ["fastwam", "Fast-WAM"]]}, "2612.21654v1": {"eval": [["wamu", "WAMU"]], "wam": [["wamu", "WAMU · Self"], ["wamucross", "WAMU · Cross"]]}, "2505.01974v1": {"hri": [["kine", "KineDex"]], "touch": [["kine", "KineDex"], ["kine-off", "KineDex · 去策略触觉输入"]]}, "2512.13030v1": {"imitation": [["motus", "Motus · 联合模式"]], "wam": [["motus", "Motus · 联合模式"], ["motusvla", "Motus · VLA 模式"]]}, "2608.10232v2": {"rl": [["fact", "FACT · 进度选优"]], "wam": [["fact", "FACT · 进度选优"], ["factone", "FACT · 单次动作"]]}, "2602.15922v1": {"runtime": [["dreamzero", "DreamZero"]], "wam": [["dreamflash", "DreamZero-Flash"], ["dreamzero", "DreamZero"]]}, "2312.13139v2": {"vla": [["gr1", "GR-1"]], "wam": [["gr1", "GR-1"], ["gr1plain", "GR-1 · 去视频目标与预训练"]]}}};
// Share presentation across topics. Load just the requested article and keep independent reading state.
const panorama=(()=>{
  const tabs={survey:['深度综述','Survey'],explore:['技术探索','Explore'],insights:['科研洞察','Insights'],weekly:['每周趋势','Weekly']};
  const modes={matrix:'技术矩阵',evolution:'思想演化',questions:'科学问题',compare:'方法对比'};
  const states={yes:'已确认',no:'明确没有',nr:'未报告',unknown:'待核实',na:'不适用'};
  const symbols={yes:'✓',no:'×',nr:'…',unknown:'?',na:'—'};
  const properties={goal:'目标与假设',mechanism:'结构与信息流',training:'训练与数据',inference:'推理与执行',limit:'验证与局限'};
  let topic='wam',key='ohana.wam.v1.';
  const has=k=>Object.hasOwn(atlasCatalog.topics,k);
  const storage=k=>'ohana.'+k+'.v1.';
  const valid=section=>!section||Object.hasOwn(tabs,section);
  const number=i=>String(i+1).padStart(2,'0');
  const unique=list=>[...new Set(list)];
  const path=(tab,args={})=>{
    const q=new URLSearchParams();
    for(const [k,v] of Object.entries(args))if(v)q.set(k,v);
    return '#map/'+topic+'/'+tab+(q.size?'?'+q:'');
  };
  const explore=args=>path('explore',args);
  const link=(href,label,attrs='')=>`<a href="${esc(href)}" ${attrs}>${esc(label)}</a>`;
  const currentAttr=test=>test?' aria-current="page"':'';
  const option=(id,label,selected)=>`<option value="${esc(id)}"${selected?' selected':''}>${esc(label)}</option>`;
  const keep=(name,value)=>{try{localStorage.setItem(key+name,value);}catch{}};
  const load=name=>{try{return localStorage.getItem(key+name);}catch{return null;}};
  function resume(k){
    let t;
    try{t=localStorage.getItem(storage(k)+'tab');}catch{}
    return '#map/'+k+'/'+(valid(t)&&t||'survey');
  }
  let data,axes,methods,tracks,tags,facts,params,tab,view,basket,controller,raf,termPattern,terms;
  const list=ids=>unique((ids||'').split(',').filter(id=>methods.has(id)));
  function index(payload){
    if(data===payload)return;
    data=payload;
    methods=new Map(data.papers.map(p=>[p.id,p]));
    tracks=new Map(data.routes.map(r=>[r.id,r]));
    tags=new Map(data.axes.flatMap(axis=>Object.entries(axis.tags)));
    facts=new Map();
    for(const p of data.papers){
      const fields=new Map();
      for(const e of p.evidence)for(const state of ['yes','no','nr','na']){
        for(const tag of e[state]||[])fields.set(tag,{state,e});
      }
      facts.set(p.id,fields);
    }
    // Hide only globally unrecorded columns. Keep the full tag map for saved links.
    const recorded=new Set([...facts.values()].flatMap(fields=>[...fields.keys()]));
    axes=data.axes.map(axis=>({...axis,tags:Object.fromEntries(
      Object.entries(axis.tags).filter(([k])=>recorded.has(k))
    )})).filter(axis=>Object.keys(axis.tags).length);
    terms=new Map([...tags].filter(([k,v])=>recorded.has(k)&&v.length>=4&&/^[\u4e00-\u9fffa-zA-Z ]+$/.test(v)).map(([k,v])=>[v,k]));
    const labels=[...terms.keys()].sort((a,b)=>b.length-a.length);
    termPattern=new RegExp(['\\[([a-z0-9_.-]+)\\]',...labels].join('|'),'g');
  }
  const status=(id,k)=>facts.get(id).get(k)?.state||'unknown';
  const routeMatch=(p,k)=>!k||p.route===k||status(p.id,k)==='yes';
  const fieldChip=(id,k,label)=>{
    const s=status(id,k);
    const title=tags.get(k)+' · '+states[s];
    return `<button class="w-field w-${s}" title="${esc(title)}" aria-label="${esc(methods.get(id).name+' · '+title)}" data-method="${esc(id)}" data-field="${esc(k)}">${esc(label||symbols[s])}</button>`;
  };
  function marker(id,inline=false){
    const p=methods.get(id);
    return p?`<button class="w-marker${inline?' w-inline':''}" data-method="${esc(id)}" title="${esc(p.title)}">${esc(p.name)}</button>`:'';
  }
  function prose(text,seen){
    return esc(text).replace(termPattern,(s,id)=>{
      if(id?.includes('.')&&Object.hasOwn(atlasCatalog.citations||{},id)){
        const [slug,method]=id.split('.');
        return link('#map/'+slug+'/explore?paper='+method,atlasCatalog.citations[id]+' ↗','class="w-term"');
      }
      if(id)return methods.has(id)?marker(id,true):s;
      if(!seen||seen.has(s))return s;
      seen.add(s);
      return link(explore({filters:terms.get(s)+':yes'}),s,'class="w-term" title="在技术矩阵查看有原文依据的方法"');
    });
  }
  const body=(paragraphs,seen)=>paragraphs.map(text=>/^\$.+\$$/.test(text)?
    `<div role="math" class="w-equation">${esc(text.slice(1,-1))}</div>`:`<p>${prose(text,seen)}</p>`).join('');
  const references=ids=>`<div class="w-refs">${unique(ids).map(id=>marker(id)).join('')}</div>`;
  function routeLink(route){
    return tracks.has(route)?link(explore({route}),'技术路线 · '+tracks.get(route).title):'';
  }
  function related(items,id,url,label){
    const item=items.find(x=>x.id===id);
    return item?`<a href="${esc(url)}" class="w-related"><span>${label}</span>${esc(item.title)} ↗</a>`:'';
  }
  const questionLink=id=>related(data.questions,id,explore({view:'questions',id}),'科学问题');
  const insightLink=id=>related(data.insights,id,path('insights',{id}),'科研洞察');
  const also=(...items)=>`<div class="w-next">${items.join('')}</div>`;
  function diagram(d){
    if(!d)return '';
    return `<figure class="w-diagram"><b>${esc(d.title)}</b>${d.rows.map(row=>
      `<div class="w-stream">${row.map(x=>`<span>${esc(x)}</span>`).join('<i aria-hidden="true">→</i>')}</div>`).join('')}
      <figcaption>${prose(d.note)}</figcaption></figure>`;
  }
  const which=(id,args)=>tab==='explore'?explore({view:'questions',id}):path(tab,{id,...args});
  function contents(items,title){
    return `<div class="w-contents" aria-label="${title}">
      <div class="w-index">${title}</div>
      <div class="w-toc">${items.map((item,i)=>`<a href="${esc(which(item.id))}" data-target="${esc(item.id)}">
        <span>${number(i)}</span>${esc(item.title)}</a>`).join('')}</div>
      <select aria-label="${title}" class="w-select">${items.map((o,i)=>option(o.id,number(i)+'　'+o.title)).join('')}</select>
    </div>`;
  }
  function feature(article){
    const sections=article.parts;
    return `<div class="w-layout">${contents(sections,'专题目录')}
      <div class="w-essay">
        ${sections.map((s,i)=>`<section class="w-chapter" data-chapter="${esc(s.id)}">
          ${i===0?`<div class="w-preface">跨方向专题 ${link(path('survey'),'← 返回'+atlasCatalog.topics[topic].title)}</div>
            <h2>${esc(article.title)}</h2><p class="w-lead">${prose(article.lead)}</p>`:''}
          <h2><span>${number(i)}</span>${esc(s.title)}</h2>${body(s.body)}
        </section>`).join('')}
        ${also(link(path('survey'),'← 返回方向综述'),...Object.keys(atlasCatalog.topics).filter(k=>k!==topic).map(k=>link('#map/'+k+'/survey',atlasCatalog.topics[k].title+' →')))}
      </div></div>`;
  }
  function survey(){
    const url='surveys/'+topic+'.html';
    return `<div class="w-direct-survey">
      <div class="w-survey-tools">
        <details class="w-cross-topics"><summary>跨方向专题</summary>
          <div class="w-next">${['mission','capacity','physics'].map(id=>link(path('survey',{id}),atlasCatalog[id]+' →')).join('')}
          ${atlasCatalog.bridge?.includes(topic)?link('#map/wam/survey?id=bridge','机器人应该在什么时候放弃原计划？ →'):''}</div>
        </details>
        ${link(url,'全屏阅读 ↗','class="w-deep-link"')}
      </div>
      <iframe class="w-survey-frame" title="${esc(atlasCatalog.topics[topic].title+' · 学术深度综述')}" src="${url}" sandbox="allow-same-origin allow-popups allow-popups-to-escape-sandbox" referrerpolicy="no-referrer"></iframe>
    </div>`;
  }
  // The cross-direction bridge is a separate editorial article, not the old overview.
  function bridgeArticle(){
    const s=atlasCatalog.article;
    return `<div class="w-layout">${contents([s],'专题目录')}<div class="w-essay">
      <section class="w-chapter" data-chapter="bridge"><h2>${esc(s.title)}</h2>
      <p class="w-lead">${prose(s.lead)}</p>${body(s.body.slice(0,1),new Set())}${diagram(s.diagram)}${body(s.body.slice(1),new Set())}
      <details><summary>代表论文与原文 · ${s.refs.length}</summary>${references(s.refs)}</details>
      ${also(routeLink(s.route),questionLink(s.question),insightLink(s.insight),link(path('survey'),'← 返回深度综述'))}</section>
      </div></div>`;
  }
  function insights(){
    return `<div class="w-layout">${contents(data.insights,'洞察索引')}
      <div class="w-essay">
        <div class="w-preface"><span>Ohana 综合判断</span><span>含待验证假设</span></div>
        ${data.insights.map((s,i)=>`<section class="w-insight w-chapter" data-chapter="${esc(s.id)}">
          <h2><span>${number(i)}</span>${esc(s.title)}</h2>
          <p class="w-lead">${prose(s.lead)}</p>${body(s.body)}
          <h3>另一种解释</h3><p>${prose(s.rival)}</p>
          <div class="w-pair">
            <div><b>支持材料</b>${references(s.support)}</div>
            <div><b>反例与限制</b>${references(s.against)}</div>
          </div>
          <p class="w-bound"><b>判断的边界　</b>${prose(s.bound)}</p>
          <div class="w-notebook"><h3>怎样区分</h3><p>${prose(s.test)}</p>
            <h3>下一步研究与修订</h3><p>${prose(s.next)}</p></div>
          ${also(routeLink(s.route),questionLink(s.question),link(explore({view:'compare',ids:unique([...s.support,...s.against]).join(',')}),'对比相关方法 ↗'))}
        </section>`).join('')}
      </div></div>`;
  }
  function pairing(g){
    const question=data.questions.find(q=>q.id===g.question);
    const names=g.ids.map(id=>methods.get(id).name).join(' × ');
    return link(explore({view:'compare',ids:g.ids.join(',')}),question.title+'　'+names+' ↗','class="w-recommend"');
  }
  function suggestions(open=false){
    return `<details class="w-sets"${open?' open':''}><summary>按科研问题选一组方法</summary>
      ${data.comparisons.map(g=>pairing(g)).join('')}</details>`;
  }
  // Only show an editorial explanation for the exact set it was written for.
  function focus(selected,g){
    const split=[],shared=[],relevant=[];
    const fields=g?.fields||[];
    for(const k of unique([...fields,...tags.keys()])){
      const v=selected.map(p=>status(p.id,k));
      if(v.includes('yes')&&v.includes('no'))split.push(k);
      else if(v.every(x=>x==='yes'))shared.push(k);
      else if(fields.includes(k)&&v.some(x=>x==='yes'||x==='no'))relevant.push(k);
    }
    return [...split,...shared,...relevant];
  }
  function context(g){
    const q=data.questions.find(x=>x.id===g.question);
    return `<div class="w-context"><b>${esc(q.title)}</b>
      <p>${g.ids.map(id=>marker(id,true)).join(' × ')}</p>
      <p>${esc(g.why)}${esc(g.contrast)}</p>
      <p><strong>怎样区分　</strong>${esc(g.test)}</p>
      <p><strong>不可直接比　</strong>${esc(g.caution)}　${link(explore({view:'questions',id:q.id}),'查看问题与反例 ↗')}</p></div>`;
  }
  function questions(){
    return `<div class="w-layout">${contents(data.questions,'问题地图')}
      <div class="w-essay">${data.questions.map((q,i)=>`<section class="w-question w-chapter" data-chapter="${esc(q.id)}">
        <h2><span>${number(i)}</span>${esc(q.title)}</h2>
        <p class="w-lead">${prose(q.view)}</p>
        <h3>反例与限制</h3><p>${prose(q.counter)}</p>
        <h3>待解决</h3><p>${prose(q.open)}</p>
        ${data.comparisons.filter(g=>g.question===q.id).map(pairing).join('')}
        ${references(q.refs)}${also(...q.routes.map(routeLink),insightLink(q.insight),link(explore({view:'compare',ids:q.refs.join(',')}),'对比这些工作 ↗'))}
      </section>`).join('')}</div></div>`;
  }
  function toggle(id,compact=false){
    const on=basket.has(id);
    return `<button type="button" class="w-toggle${compact?' w-compact':''}" data-add="${esc(id)}" aria-pressed="${on}" aria-label="${on?'移出':'加入'}对比 · ${esc(methods.get(id).name)}">${compact?(on?'✓':'+'):(on?'移出对比':'+ 加入对比')}</button>`;
  }
  // Published shards can acquire a report after the editorial snapshot. Do not
  // block the article on them or substitute an earlier/later version of a paper.
  const linkToL2=p=>`<span hidden data-edition="${esc(p.ax)}"></span>`;
  function attachReports(root){
    const slots=root.querySelectorAll('[data-edition]');
    if(!slots.length)return;
    indexed().then(({records})=>{
      for(const slot of slots){
        if(!slot.isConnected)continue;
        const href=editionLink({ax:slot.dataset.edition},records);
        if(href)slot.outerHTML=link(href,'精读','class="w-l2"');
      }
    }).catch(()=>{}); // Original paper and evidence remain available offline.
  }
  function methodHeading(p){
    return `<div class="w-identity">${toggle(p.id,true)}<div>${marker(p.id)}<small>${p.year} · ${esc(p.role)}　${linkToL2(p)}</small></div></div>`;
  }
  function selectRoute(route){
    return `<select id="wRoute" aria-label="选择技术路线">${option('','全部路线',!route)}
      ${data.routes.map(r=>option(r.id,r.title,r.id===route)).join('')}</select>`;
  }
  function lineage(){
    const route=tracks.get(params.get('route'));
    const edges=data.edges.filter(e=>!route||[e.from,e.to].some(id=>routeMatch(methods.get(id),route.id)));
    const all=unique(edges.flatMap(e=>[e.from,e.to])).map(id=>methods.get(id)).sort((a,b)=>a.year-b.year);
    const focus=all.find(m=>m.id===params.get('node'));
    const show=edges.filter(e=>!focus||e.from===focus.id||e.to===focus.id);
    const pivot=focus?`<div class="w-focus">
      <div>${marker(focus.id)} ${linkToL2(focus)} ${routeLink(focus.route)}</div>
      <p>${prose(focus.mechanism)}</p>
      <p class="w-bound">解读限制 · ${prose(focus.limit)}</p></div>`:'';
    const years=new Map();
    for(const e of show){
      const year=Math.max(...[e.from,e.to].map(id=>methods.get(id).year));
      if(!years.has(year))years.set(year,[]);
      years.get(year).push(e);
    }
    return `<div class="w-bar">${selectRoute(route?.id)}
      <select id="wNode" aria-label="聚焦一个方法">${option('','按方法聚焦',!focus)}
        ${all.map(m=>option(m.id,m.year+' · '+m.name,m===focus)).join('')}</select>
      ${focus?link(explore({view:'evolution',route:route?.id}),'退出聚焦'):' '}</div>
      ${pivot}
      <p class="caption">按两端中较晚的首发年组织。时序不能证明继承。点方法查原文，点聚焦看相邻分支。</p>
      <div class="w-lineage">${[...years.keys()].sort().map(y=>`<div class="w-era"><strong>${y}</strong><div>
        ${years.get(y).map(e=>`<div class="w-edge"><div class="w-nodes">
          ${marker(e.from)}<span class="${/继承|引用|沿用|延续|明引|直接应用/.test(e.kind)?'w-direct':''}">${esc(e.kind)}</span>${marker(e.to)}</div>
          <div><p>${prose(e.why)}</p><div class="w-next">
            ${[e.from,e.to].map(id=>link(explore({view:'evolution',node:id}),'聚焦 '+methods.get(id).name)).join('')}
            ${link(explore({view:'compare',ids:[e.from,e.to].join(',')}),'对比两端 →')}</div>
            ${e.refs.some(id=>id!==e.from&&id!==e.to)?references(e.refs):''}</div></div>`).join('')}</div></div>`).join('')||'<p>当前路线还没有已核实的关系。</p>'}</div>
        ${route?also(routeLink(route.id),...data.questions.filter(q=>q.routes.includes(route.id)).map(q=>link(which(q.id),q.title))):''}`;
  }
  function selectedFilters(){
    const selected=new Map();
    for(const term of (params.get('filters')||'').split(',')){
      const [k,s]=term.split(':');
      if(tags.has(k)&&Object.hasOwn(states,s))selected.set(k,s);
    }
    return selected;
  }
  function filtered(filters,route,axis){
    return explore({axis,route,filters:[...filters].map(pair=>pair.join(':')).join(',')});
  }

  function matrix(){
    if(!axes.length)return '<p>技术属性尚未整理。</p>';
    const filters=selectedFilters();
    const route=tracks.get(params.get('route'));
    const axis=axes.find(x=>x.id===params.get('axis'))||
      axes.find(x=>Object.hasOwn(x.tags,filters.keys().next().value))||axes[0];
    const all=data.papers.filter(p=>routeMatch(p,route?.id));
    const matches=all.filter(p=>[...filters].every(([k,s])=>status(p.id,k)===s));
    const columns=unique([...filters.keys(),...Object.keys(axis.tags)]);
    // Keep variants together. Move papers without evidence on these columns
    // below papers with evidence; never impute a value from a sibling variant.
    const documented=new Set(matches.filter(p=>columns.some(k=>status(p.id,k)!=='unknown')).map(p=>p.ax));
    matches.sort((a,b)=>Number(documented.has(b.ax))-Number(documented.has(a.ax)));
    const unresolved=all.filter(p=>[...filters.keys()].some(k=>status(p.id,k)==='unknown')).length;
    const choose=extra=>filtered(new Map([...filters,...extra]),route?.id,axis.id);
    return `${suggestions()}<div class="w-filters">
      <div class="w-bar">${selectRoute(route?.id)}
        <select id="wField" aria-label="技术属性">${axes.map(a=>`<optgroup label="${esc(a.title)}">${Object.entries(a.tags).map(([k,v],i)=>option(k,v,a===axis&&i===0)).join('')}</optgroup>`).join('')}</select>
        <select id="wState" aria-label="证据状态">${Object.entries(states).map(([k,v])=>option(k,v)).join('')}</select>
        <button id="wApply">添加条件</button>${link(explore({axis:axis.id}),'清空','id="wReset"')}</div>
      ${route?`<p class="w-bound">${esc(route.summary)}</p>`:''}
      <div class="w-samples">${filters.size?'同时满足'+[...filters].map(([k,s])=>{
        const rest=new Map(filters);rest.delete(k);
        return link(filtered(rest,route?.id,axis.id),tags.get(k)+' · '+states[s]+' ×','title="移除此条件"');
      }).join(''):'试一试'+atlasCatalog.topics[topic].presets.filter(([,term])=>term.split(',').every(t=>tags.has(t.split(':')[0]))).map(([label,term])=>link(choose(term.split(',').map(t=>t.split(':'))),label)).join('')}</div>
    </div>
    <div class="w-overline">矩阵列</div><div class="w-axis">${axes.map(a=>link(filtered(filters,route?.id,a.id),a.title,currentAttr(a===axis))).join('')}</div>
    <div class="w-key"><span id="wCount" role="status">${matches.length} / ${all.length} 项方法或变体
      ${matches.length?'<button id="wJump" aria-label="跳至技术矩阵">看表 ↓</button>':''}</span>
      <div class="w-legend">${Object.keys(states).map(s=>`<span><b class="w-${s}">${symbols[s]}</b> ${states[s]}</span>`).join('')}</div>
      ${matches.length?`<select id="wFind" aria-label="按名称查看方法">${option('','按名称查看…',true)}${[...matches].sort((a,b)=>a.name.localeCompare(b.name)).map(p=>option(p.id,p.name)).join('')}</select>`:''}</div>
    ${filters.size?`<div class="w-bound">${unresolved} 项有属性待核实。未匹配不代表领域内没有。</div>`:''}
    ${matches.length?`<div class="w-scroll" tabindex="0" role="region" aria-label="方法矩阵，可横向滚动"><table class="w-matrix">
      <thead><tr><th>方法 / 变体</th>${columns.map(k=>`<th>${link(choose([[k,'yes']]),tags.get(k),'title="筛选已确认此属性的方法"')}</th>`).join('')}</tr></thead>
      <tbody>${matches.map(p=>`<tr><td>${methodHeading(p)}</td>${columns.map(k=>`<td>${fieldChip(p.id,k)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`:
    `<div class="w-empty"><b>暂无满足全部条件的记录</b><p>现有证据不足以断定这种组合不存在。逐一移除条件，或单独检索待核实项。</p>${link(explore(),'查看全部方法 →')}</div>`}
    <p class="caption">点表头筛选，点单元格查原文。“+” 加入对比。优先列出本组属性有记录的论文。各变体单独标注。首发年用于定位，具体依据以所列版本为准。</p>`;
  }
  function differences(selected){
    const split=[],shared=[];
    for(const k of tags.keys()){
      const values=selected.map(p=>status(p.id,k));
      if(values.includes('yes')&&values.includes('no'))split.push(k);
      if(values.every(s=>s==='yes'))shared.push(k);
    }
    const rows=split.map(k=>`<div><b>${esc(tags.get(k))}</b> ${selected.filter(p=>['yes','no'].includes(status(p.id,k)))
      .map(p=>fieldChip(p.id,k,symbols[status(p.id,k)]+' '+p.name)).join('')}</div>`).join('');
    return `<details class="w-diff"><summary>${split.length?'有明确相反记录的设计 · '+split.map(k=>esc(tags.get(k))).join('、'):'暂无可确认的相反设计'}　</summary>
      ${rows}
      ${shared.length?`<p>共同确认 · ${shared.map(k=>esc(tags.get(k))).join('、')}</p>`:''}
      <p>只比较有明确肯定与否定依据的属性。未报告、待核实、不适用均无法说明两种方法做法相同或相反。</p></details>`;
  }
  function compare(){
    const options=data.papers.filter(m=>!basket.has(m.id));
    const group=data.comparisons.find(g=>g.ids.length===basket.size&&g.ids.every(id=>basket.has(id)));
    // The prose refers to these columns in editorial order. Free comparisons keep pick order.
    const selected=(group?.ids||[...basket]).map(id=>methods.get(id));
    const priority=selected.length>1?focus(selected,group):[];
    // A single documented cell is a reading lead, never a design difference.
    const known=k=>selected.filter(p=>['yes','no'].includes(status(p.id,k))).length;
    priority.sort((a,b)=>Number(known(a)<2)-Number(known(b)<2));
    const fieldName=k=>{
      const count=known(k);
      return tags.get(k)+(count&&count<selected.length?' '+count+'/'+selected.length:'');
    };
    const rest=[...tags.keys()].filter(k=>!priority.includes(k));
    const line=(label,make)=>`<tr><th scope="row">${esc(label)}</th>${selected.map(p=>`<td>${make(p)}</td>`).join('')}</tr>`;
    const attributes=keys=>keys.map(k=>line(fieldName(k),p=>fieldChip(p.id,k,symbols[status(p.id,k)]+' '+states[status(p.id,k)]))).join('');
    return `${suggestions(!selected.length)}<div class="w-bar">
      <select id="wPick" aria-label="添加对比方法">${option('','添加方法或变体…',true)}${options.map(m=>option(m.id,m.name)).join('')}</select>
      ${link(explore(),'返回矩阵')}${link(explore({view:'compare',ids:'-'}),'清空对比','id="wClear"')}</div>
      ${selected.length<2?'<p>任选两个或更多方法对比。你也可以从矩阵点 “+” 加入。</p>':''}
      ${group?context(group):''}
      ${selected.length>1?differences(selected):''}
      ${selected.length>1&&!priority.length?'<p>暂无可直接对照的共同机制或相反记录。可先读信息流和适用条件，未核实的属性仍可展开。</p>':''}
      ${selected.length?`<p class="w-bound">属性旁的分数表示有明确肯定或否定记录的方法数占比。只有一方有记录时，不能推断差异。不同协议的结果不作排名。</p>
        <div class="w-scroll" tabindex="0" role="region" aria-label="方法对比，可横向滚动"><table class="w-compare">
        <thead><tr><th>设计选择</th>${selected.map(p=>`<th>${methodHeading(p)}</th>`).join('')}</tr></thead>
        <tbody>${attributes(priority)}${Object.entries(properties).map(([k,label])=>line(label,p=>prose(p[k]))).join('')}
        ${line('版本依据',p=>publicPaper(p.ax,p.ax)+' '+linkToL2(p))}
        </tbody></table></div>
        ${rest.length?`<details class="w-rest"><summary>展开其余 ${rest.length} 项属性 · 含待核实和不适用</summary>
          <div class="w-scroll" tabindex="0" role="region" aria-label="其余属性"><table class="w-compare">
          <thead><tr><th>其余属性</th>${selected.map(p=>`<th>${marker(p.id)}</th>`).join('')}</tr></thead>
          <tbody>${attributes(rest)}</tbody></table></div></details>`:''}
        <div class="w-key">${Object.keys(states).map(s=>`<span><b class="w-${s}">${symbols[s]}</b> ${states[s]}</span>`).join('')}</div>`:''}`;
  }
  function comparisonLink(){
    return link(explore({view:'compare',ids:[...basket].join(',')||'-'}),modes.compare+' '+basket.size,'id="wCompareLink"'+currentAttr(view==='compare'));
  }
  function browser(){
    const pages={matrix,evolution:lineage,questions,compare};
    return `<div class="w-modes${view==='matrix'||view==='compare'?' w-pinned':''}">${['matrix','evolution','questions'].map(k=>link(explore({view:k}),modes[k],currentAttr(view===k))).join('')}${comparisonLink()}</div>
      ${pages[view]()}`;
  }
  async function render(section,weekly,slug){
    if(!has(slug))return '';
    const requested=new URLSearchParams(location.hash.split('?')[1]).get('id');
    const essay=['mission','capacity','physics'].find(id=>requested?.startsWith(id));
    const [payload,article]=await Promise.all([resource(slug+'.json'),
      section==='survey'&&essay?resource(essay+'.json'):null]);
    if(current()!=='map/'+slug+'/'+section)return '';
    topic=slug;
    key=storage(topic);
    const meta=atlasCatalog.topics[topic];
    index(slug==='wam'&&atlasCatalog.article?{...payload,sections:[...payload.sections,atlasCatalog.article]}:payload);
    tab=section||'survey';
    params=new URLSearchParams(location.hash.split('?')[1]);
    view=Object.hasOwn(modes,params.get('view'))?params.get('view'):'matrix';
    basket=new Set(list(tab==='explore'&&view==='compare'&&params.has('ids')?params.get('ids'):load('compare')));
    const bridge=tab==='survey'&&slug==='wam'&&requested==='bridge'&&atlasCatalog.article;
    const content=article?feature(article):bridge?bridgeArticle():tab==='survey'?survey():tab==='explore'?browser():tab==='insights'?insights():weekly;
    return `<div class="wrap wam w-${tab}">
      <div class="w-mast"><div><a href="#map">研究地图</a><span> / </span><span>${esc(meta.en)}</span></div>
        <h1>${esc(meta.title)}</h1>${article||bridge?'<small>跨方向专题</small>':tab==='survey'?'':
          `<small>资料截至 ${esc(data.asof)}</small><div>${atlasCounts(meta)}</div>`}</div>
      <div class="w-tabs">${Object.entries(tabs).map(([k,[cn,en]])=>`<a href="${path(k)}"${currentAttr(k===tab)}>${cn}<small>${en}</small></a>`).join('')}<div class="w-progress"></div></div>
      ${content}<dialog id="wamEvidence" aria-labelledby="wHeading"></dialog>
    </div>`;
  }
  function otherTopics(p){
    // Same edition can contain different policies, including opposite ablations.
    const variants=atlasCatalog.variants?.[p.ax];
    return Object.entries(atlasCatalog.shared[p.ax]||{}).filter(([k])=>k!==topic).flatMap(([k,id])=>{
      const cards=variants?.[k]||[[id,'']];
      return [...cards].sort((a,b)=>Number(b[1]===p.name)-Number(a[1]===p.name))
        .map(([target,name])=>link('#map/'+k+'/explore?paper='+target,
          '同版论文 · '+atlasCatalog.topics[k].title+(name?' · '+name:'')+' ↗'));
    });
  }
  function evidence(p,field){
    const dialog=$('#wamEvidence');
    const active=facts.get(p.id).get(field);
    const source=e=>{
      const url=e.fragment?'https://arxiv.org/html/'+p.ax+'#'+e.fragment:'https://arxiv.org/pdf/'+p.ax+(e.page?'#page='+e.page:'');
      const label=(e.page?'PDF p.'+e.page+' · ':'')+e.loc;
      const quality=['yes','no','nr','na'].flatMap(s=>(e[s]||[]).map(k=>
        link(explore({filters:k+':'+s}),tags.get(k)+' · '+states[s],`class="w-${s}" title="在矩阵中筛选此项"`))).join('');
      return `<div class="w-source">
        ${out(url,label)}<p>${esc(e.fact)}</p>
        <div class="w-labels">${quality}</div></div>`;
    };
    dialog.dataset.method=p.id;
    dialog.dataset.field=field||'';
    dialog.innerHTML=`<div class="w-heading"><h2 id="wHeading">${esc(p.name)}</h2>
      ${toggle(p.id)}<button id="wClose" aria-label="关闭证据" autofocus>关闭</button></div>
      <div class="w-detail">
        <div class="w-citation">${esc(p.title)}</div>
        <div class="w-next"><span>${p.year} · ${esc(p.role)}</span>
          ${publicPaper(p.ax,p.ax)}${out('https://arxiv.org/pdf/'+p.ax,'原文')}${linkToL2(p)}
          ${field?'':'<button id="wSources">查依据 ↓</button>'}</div>
        ${field?`<div class="w-match"><b>${esc(tags.get(field))} · ${states[status(p.id,field)]}</b>
          ${active?source(active.e):'<p>尚未核实这个属性，不能据此推断该方法没有采用它。</p>'}</div>`:''}
        <dl>${Object.entries(properties).map(([k,label])=>`<dt>${label}</dt><dd>${esc(p[k])}</dd>`).join('')}</dl>
        ${also(...otherTopics(p))}
        <h3>${active?'其他':''}原文依据</h3>
        ${p.evidence.filter(e=>e!==active?.e).map(source).join('')||'<p>暂无其他记录。</p>'}
        ${also(routeLink(p.route),data.edges.some(e=>e.from===p.id||e.to===p.id)?link(explore({view:'evolution',node:p.id}),'查看相关演化 →'):'')}
      </div>`;
    attachReports(dialog);
    dialog.showModal();
    dialog.scrollTop=0;
    scheduleSave();
  }
  function chooseMethod(id){
    if(!methods.has(id))return;
    if(basket.has(id))basket.delete(id);
    else basket.add(id);
    const ids=[...basket].join(',');
    keep('compare',ids);
    if(tab==='explore'&&view==='compare'){
      go(explore({view:'compare',ids:ids||'-'}));
      return;
    }
    const on=basket.has(id);
    for(const button of $$('.w-toggle')){
      if(button.dataset.add!==id)continue;
      button.setAttribute('aria-pressed',String(on));
      button.setAttribute('aria-label',(on?'移出':'加入')+'对比 · '+methods.get(id).name);
      button.textContent=button.classList.contains('w-compact')?(on?'✓':'+'):(on?'移出对比':'+ 加入对比');
    }
    if($('#wCompareLink'))$('#wCompareLink').outerHTML=comparisonLink();
  }
  function surveyFrame(old,signal){
    const frame=$('.w-survey-frame');
    if(!frame)return;
    let mounted;
    function ready(){
      if(signal.aborted)return;
      try{
        const doc=frame.contentDocument;
        if(!doc?.querySelector('h1')||doc===mounted)return;
        mounted=doc;
        for(const id of ['ohana-preview-return','ohana-preview-return-end']){
          const el=doc.getElementById(id);if(el){el.hidden=true;el.style.display='none';}
        }
        // References open externally rather than navigating the embedded reader.
        for(const a of doc.querySelectorAll('a[href^="https://"]')){
          a.target='_blank';a.rel='noopener noreferrer';
        }
        const win=frame.contentWindow;
        if(old?.surveyY)win.scrollTo(0,old.surveyY);
        win.addEventListener('scroll',scheduleSave,{passive:true,signal});
        const progress=$('.w-progress');
        const track=()=>{if(!signal.aborted)progress.style.transform='scaleX('+Math.min(1,win.scrollY/Math.max(1,doc.documentElement.scrollHeight-win.innerHeight))+')';};
        win.addEventListener('scroll',track,{passive:true,signal});
        track();
      }catch{} // Standalone link remains available even if embedding fails.
    }
    frame.addEventListener('load',ready,{signal});
    if(frame.contentDocument?.readyState==='complete')ready();
  }
  function save(){
    if(!$('.wam'))return;
    const d=$('#wamEvidence');
    let surveyY=0;try{surveyY=$('.w-survey-frame')?.contentWindow?.scrollY||0;}catch{}
    return {surveyY,scrolls:$$('.wam .w-scroll').map(s=>[s.scrollLeft,s.scrollTop]),
      opened:$$('.wam details').map((item,i)=>item.open?i:-1).filter(i=>i>=0),
      method:d.open?d.dataset.method:null,field:d.dataset.field,dialogY:d.scrollTop,
      fieldChoice:$('#wField')?.value,state:$('#wState')?.value};
  }
  function leave(){
    controller?.abort();
    cancelAnimationFrame(raf);
    $('#wamEvidence[open]')?.close();
  }
  function bind(old){
    keep('tab',tab);
    controller=new AbortController();
    const {signal}=controller;
    const root=$('.wam'),d=$('#wamEvidence'),s=$('.w-scroll');
    const fields=$('#wField'),state=$('#wState'),route=$('#wRoute');
    attachReports(root);
    root.addEventListener('click',e=>{
      if(e.target.closest('#wClear')&&!e.ctrlKey&&!e.metaKey&&!e.shiftKey&&!e.altKey)keep('compare','');
      const button=e.target.closest('button');
      if(button?.dataset.method)evidence(methods.get(button.dataset.method),button.dataset.field);
      else if(button?.dataset.add)chooseMethod(button.dataset.add);
      else if(button?.id==='wClose'||e.target===d)d.close();
      else if(button?.id==='wJump'){
        const bars=$('.w-tabs').offsetHeight+$('.w-pinned').offsetHeight;
        desk.scrollTop+=s.getBoundingClientRect().top-desk.getBoundingClientRect().top-bars-5;
        s.focus({preventScroll:true});
      }else if(button?.id==='wSources'){
        d.scrollTop+=$('.w-detail h3').getBoundingClientRect().top-d.getBoundingClientRect().top-$('.w-heading').offsetHeight-8;
        $('.w-source a').focus({preventScroll:true});
      }else if(button?.id==='wApply'){
        const filters=selectedFilters();
        filters.set(fields.value,state.value);
        go(filtered(filters,route.value,params.get('axis')));
      }
    },{signal});
    root.addEventListener('change',e=>{
      const t=e.target;
      if(t.classList.contains('w-select'))go(which(t.value));
      else if(t.id==='wPick')chooseMethod(t.value);
      else if(t.id==='wFind'&&methods.has(t.value)){evidence(methods.get(t.value));t.value='';}
      else if(t.id==='wNode')go(explore({view:'evolution',node:t.value,route:route.value}));
      else if(t.id==='wRoute')go(view==='evolution'?explore({view,route:t.value}):filtered(selectedFilters(),t.value,params.get('axis')));
    },{signal});
    root.addEventListener('toggle',scheduleSave,{signal,capture:true});
    d.addEventListener('close',scheduleSave,{signal});
    d.addEventListener('keydown',e=>e.stopPropagation(),{signal});
    if(old){
      if(fields&&tags.has(old.fieldChoice)){fields.value=old.fieldChoice;state.value=old.state;}
      $$('.wam details').forEach((item,i)=>{item.open=old.opened?.includes(i);});
      $$('.wam .w-scroll').forEach((box,i)=>{
        const [x,y]=old.scrolls?.[i]||(i===0?[old.x,old.y]:[]);
        box.scrollLeft=x||0;
        box.scrollTop=y||0;
      });
      if(methods.has(old.method)){
        evidence(methods.get(old.method),old.field);
        d.scrollTop=old.dialogY;
      }
    }
    if(!old&&methods.has(params.get('paper')))evidence(methods.get(params.get('paper')));
    surveyFrame(old,signal);
    const chapters=$$('.w-chapter');
    if(!chapters.length)return;
    const menu=$('.w-select'),progress=$('.w-progress'),rail=$('.w-toc'),links=$$('.w-toc a');
    const top=()=>desk.getBoundingClientRect().top+$('.w-tabs').offsetHeight+
        (menu.offsetHeight?$('.w-contents').offsetHeight:0);
    const target=chapters.find(el=>el.dataset.chapter===params.get('id'));
    if(!old&&target)desk.scrollTop+=target.getBoundingClientRect().top-top()-12;
    let active;
    function track(){
      const offset=top()+32;
      const r=desk.scrollTop/Math.max(1,desk.scrollHeight-desk.clientHeight);
      progress.style.transform=`scaleX(${r})`;
      const i=r>=.999?chapters.length-1:Math.max(0,chapters.findLastIndex(el=>el.getBoundingClientRect().top<=offset));
      if(i===active)return;
      active=i;
      menu.value=chapters[i].dataset.chapter;
      links.forEach((a,k)=>k===i?a.setAttribute('aria-current','location'):a.removeAttribute('aria-current'));
      if(!rail.clientHeight)return;
      const a=links[i].getBoundingClientRect(),b=rail.getBoundingClientRect();
      if(a.bottom>b.bottom||a.top<b.top)rail.scrollTop+=a.top-b.top-b.height/2;
    }
    function update(){cancelAnimationFrame(raf);raf=requestAnimationFrame(track);}
    desk.addEventListener('scroll',update,{signal});
    window.addEventListener('resize',update,{signal});
    update();
  }
  return {has,valid,resume,render,bind,snapshot:save,leave};
})();

// Fragments contain only public IDs and dates. Keep searches and reading positions local.
const desk=$('#desk'), modes={daily:'quick',library:'libraryMode',map:'atlas',bench:'boards',study:'studio'};
const current=()=>location.hash.slice(1).split('?')[0]||'daily';
let turn=0, switching=false, loaded=false, activeHash='', delayedSave;
history.scrollRestoration='manual';

function snapshot(){
  if(switching||activeHash!==location.hash||!loaded)return;
  const data={hash:location.hash,wam:panorama.snapshot(),wamBack:history.state?.wamBack,desk:desk.scrollTop,table:$('.sheet')?.scrollLeft,
    board:$('#findBench')?.value,query:search.value,sort:$('#sort').value,
    filters:{...state},issue:issue.value,date:$('#date').value,digest:digest.scrollTop,
    list:list.scrollTop,reader:article.scrollTop,items:$$('.item').length,tab:$('.tabs .on')?.textContent,
    expanded:$$('.story .expand[aria-expanded=true]').map(b=>b.closest('.story').dataset.paper)};
  if(location.hash.startsWith('#map/') && JSON.stringify(history.state)===JSON.stringify(data))return;
  try{history.replaceState(data,'');}catch{}
}
function scheduleSave(){
  clearTimeout(delayedSave);
  delayedSave=setTimeout(snapshot,120);
}
document.addEventListener('scroll',scheduleSave,true);
document.addEventListener('click',snapshot,true);
document.addEventListener('click',e=>{
  const a=e.target.closest('a[href^="#"]');
  if(!a||e.defaultPrevented||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey||e.button)return;
  e.preventDefault();go(a.hash);
});
window.addEventListener('pagehide',snapshot);
function go(hash){
  snapshot();
  const fromMap=$('.wam')&&hash.startsWith('#paper/')?{wamBack:hash.slice(7).split('?')[0]}:null;
  if(hash!==location.hash)history.pushState(fromMap,'',hash);
  route();
}
function setAddress(hash,push){
  if(hash!==location.hash)history[push?'pushState':'replaceState'](null,'',hash);
  activeHash=location.hash;
  scheduleSave();
}
function syncReader(){
  if(!loaded||switching||!desk.hidden)return;
  const here=browsing?'#daily?date='+issue.value:'#library';
  if(!browsing&&current().startsWith('paper/')&&document.body.classList.contains('reading')&&selected)
    return scheduleSave();
  setAddress(here,false);
}
function url(p){
  const result=new URL(location.pathname,location.href);
  const params=new URLSearchParams({date:state.source==='radar'&&singleDay()?dateRange()[0]:displayDay(p)});
  if(inIssue)params.set('issue',issue.value);
  else if(externalSource())params.set('source',state.source);
  result.hash='paper/'+pid(p)+'?'+params;
  return result;
}
function readAddress(p,push){
  if(!switching&&desk.hidden)setAddress(url(p).hash,push);
}
async function route(){
  const bare=/^#map\/([a-z]+)\/?$/.exec(location.hash.split('?')[0]);
  if(bare&&panorama.has(bare[1]))history.replaceState(null,'',panorama.resume(bare[1])+location.hash.slice(bare[0].length));
  const mine=++turn, hash=location.hash;
  const [page,key,section]=current().split('/');
  const args=new URLSearchParams(hash?hash.split('?')[1]||'':location.search);
  const old=history.state?.hash===hash?history.state:null;
  const paper=page==='paper'?key:args.get('paper');
  const edition=hash&&page==='daily'&&!paper?args.get('date'):args.get('issue');
  const quick=page==='daily'&&!paper&&!(!hash&&location.search);
  const tab=page==='map'?'map':quick||edition?'daily':paper||!hash?'library':page;
  const extra=['map','bench','study'].includes(page);
  pendingIssue=null;
  panorama.leave();
  switching=true;clearTimeout(delay);++currentLoad;advanceReader();++queryId;
  document.body.classList.remove('filtering','reading');
  document.body.classList.toggle('explore',extra);
  desk.hidden=!extra;
  desk.replaceChildren();desk.scrollTop=0;
  if(extra)delete document.body.dataset.activeTheme;
  $('#ask').close();
  $('#search').placeholder=extra?'搜索论文库 ↵':(mobile.matches?'搜索论文':searchHint);
  for(const [name,id] of Object.entries(modes))$('#'+id).classList.toggle('active',name===tab);
  $('#today').classList.remove('active');
  returnPoint=null;
  try{
    reset();
    if(extra){
      desk.textContent='正在打开…';
      const view=await renderView(page,key,section,args);
      if(turn!==mine)return;
      desk.innerHTML=view;
      activate(page,key,section,args,old);
      document.title=($('#desk h1')?.textContent||'阅读')+' · Ohana Research';
    }else{
      if(!loaded)throw Error();
      const d=args.get('date');
      if(old){
        Object.assign(state,old.filters);
        sourceMode(old.filters.source);
        search.value=old.query;
        $('#sort').value=old.sort;
      }
      if(quick||edition){
        issue.value=edition||old?.issue||issue.options[0]?.value;
        if(!issue.value)throw Error();
        await openIssue(!paper&&!old);
        if(mine!==turn)return;
        if(paper){
          setMode(false,true);
          await filter(paper,true);
          if(!selected)toast('本期未找到该版本，请从论文库检索');
        }else{
          for(const id of old?.expanded||[])stories.querySelector('[data-paper="'+id+'"] .expand')?.click();
          digest.scrollTop=old?.digest||0;
        }
      }else{
        setMode(false,false);
        if(!old){
          if(args.get('view')==='today'){state.view='today';state.days='all';}
          if(args.has('q')){search.value=args.get('q');state.days='all';}
          if(externalSource(args.get('source')))sourceMode(args.get('source'));
          if(dates.includes(d))state.days=0;
        }
        $('#date').value=state.days===0?old?.date||d:'';
        await refresh(paper);
        if(mine!==turn)return;
        if(old){
          while($('#more')&&$$('.item').length<old.items)$('#more').click();
          list.scrollTop=old.list;
        }
      }
      if(old?.reader||old?.tab){
        if(pendingArticle)await pendingArticle;
        if(mine!==turn)return;
        $$('.tabs button').find(b=>b.textContent===old.tab)?.click();
        article.scrollTop=old.reader;
      }
    }
    if(mine!==turn)return;
    if(extra&&old){
      desk.scrollTop=old.desk;
      if($('.sheet'))$('.sheet').scrollLeft=old.table||0;
    }
  }catch{
    if(mine===turn)failure();
  }finally{
    if(mine===turn){switching=false;activeHash=hash;scheduleSave();}
  }
}
function failure(){
  document.body.classList.add('explore');
  desk.hidden=false;
  desk.innerHTML='<div class="wrap"><h1>暂时无法打开这一页</h1><p>请检查链接或稍后重试。</p><button id="retry">刷新重试</button><a href="../history.html">查看历史日报</a></div>';
  $('#retry').onclick=()=>location.reload();
}
let pendingArticle;
window.onpopstate=route;
for(const [name,id] of Object.entries(modes))$('#'+id).onclick=()=>go('#'+name);
$('#today').onclick=()=>go('#library?view=today');
$('#readerReturn').onclick=$('#returnQuick').onclick=()=>{
  if(returnPoint)history.back();
  else go('#daily?date='+issue.value);
};
search.onkeydown=e=>{
  if(!desk.hidden&&e.key==='Enter'&&search.value.trim())go('#library?q='+encodeURIComponent(search.value.trim()));
};
$('#exportMarks').onclick=()=>{
  const a=el('a');a.download='ohana-reading.json';
  a.href=URL.createObjectURL(new Blob([JSON.stringify({format:'ohana-reading-v1',marks})],{type:'application/json'}));
  a.click();setTimeout(()=>URL.revokeObjectURL(a.href),3000);
};
$('#importMarks').onclick=()=>$('#fileMarks').click();
$('#fileMarks').onchange=async e=>{
  try{
    const file=e.target.files[0];if(!file||file.size>5000000)throw Error();
    const data=JSON.parse(await file.text());
    if(data.format!=='ohana-reading-v1')throw Error();
    const merged={...marks};
    for(const [id,m] of Object.entries(data.marks)){
      if(!/^\d{4}\.\d{4,5}$/.test(id)||typeof m!=='object'||!m)throw Error();
      const r=merged[id]={...merged[id]};
      if(m.saved===true){r.saved=true;if(/^\d{4}-\d\d-\d\d$/.test(m.savedDay))r.savedDay=m.savedDay;}
      if(m.read===id||typeof m.read==='string'&&m.read.startsWith(id)&&/^v\d+$/.test(m.read.slice(id.length)))r.read??=m.read;
    }
    localStorage.setItem(storageKey,JSON.stringify(merged));marks=merged;
    updateToday();route();toast('已合并收藏与已读记录');
  }catch{toast('无法导入，请检查记录文件与可用空间');}
  e.target.value='';
};
if(current()==='map')warmMap();
init().catch(()=>{if(['map','bench','study'].includes(current().split('/')[0]))route();else failure();});

})();