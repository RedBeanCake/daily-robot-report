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
  img.src=custom?src:'avatar.png';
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
    cache.set(url,fetch(url).then(r=>{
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
  if(inIssue)$('#sourceNote').textContent='各平台可能重叠，合计已去重。';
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
    if(browsing){renderStories(reset);return;}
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
    ++currentRead;
    if(!preferred)history.replaceState(null,'',location.pathname);
  }
  appendPage(0);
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
  box.append(info);
  box.onclick=()=>choose(p,true,true);
  box.onkeydown=e=>{if(e.key==='Enter'&&e.target===box)box.click();};
  return box;
}
function url(p){
  const result=new URL(location.pathname,location.href);
  result.searchParams.set('date',state.source==='radar'&&singleDay()?dateRange()[0]:displayDay(p));
  if(externalSource()&&!(inIssue&&state.source==='fresh'))result.searchParams.set('source',state.source);
  result.searchParams.set('paper',pid(p));
  return result;
}
function choose(p,push=false,open=false){
  selected=p;
  if(open)document.body.classList.add('reading');
  const path=url(p);
  if(push&&location.href!==path.href)history.pushState(null,'',path);
  else if(!mobile.matches||open)history.replaceState(null,'',path);
  while(!$('.item[data-id="'+pid(p)+'"]')&&$('#more'))$('#more').click();
  $$('.item').forEach(n=>n.classList.toggle('active',n.dataset.id===pid(p)));
  if(!mobile.matches)$('.item.active')?.scrollIntoView({block:'nearest'});
  updateButtons();
  if(!mobile.matches||document.body.classList.contains('reading'))show(p);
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
function placeEvidence(node,p,data){
  if(data.schema!==1||data.report!==p.report||!p.report.startsWith(pid(p)+'-'))return;
  const sections={idea:['核心思路','Core Idea'],method:['技术方法','Methods'],result:['实验结果','Results']};
  const licences={'licenses/by/4.0':'CC BY 4.0','licenses/by-sa/4.0':'CC BY-SA 4.0','publicdomain/zero/1.0':'CC0 1.0'};
  const children=[...node.children];
  for(const v of [...data.plates].reverse()){
    const names=sections[v.role];
    if(!names||!Number.isInteger(v.n)||!(v.n>0&&v.n<=24)||!Number.isInteger(v.page)||!(v.page>0&&v.page<=24))continue;
    let target=children.find(h=>h.tagName==='H5'&&h.querySelector('small')?.textContent===names[1])||
      children.find(h=>h.tagName==='H4'&&h.textContent===names[0]);
    for(let i=0;i<v.n&&target;i++){
      target=children[children.indexOf(target)+1];
      if(target?.tagName!=='P'){target=null;break;}
    }
    if(!target)continue;
    const label=(v.code.startsWith('tab')?'表 ':'图 ')+v.code.slice(3);
    const source=link('原文第 '+v.page+' 页 ↗','https://arxiv.org/pdf/'+pid(p)+'#page='+v.page);
    const figure=el('figure','plate'),top=el('div','plate-top');
    const title={idea:'主图',method:'方法图',result:'实验对照'}[v.role];
    figure.dataset.code=v.code;
    top.append(el('b','',label),el('strong','',title),source);
    figure.append(top);
    target.after(figure);
    if(v.status!=='image'||!(data.private||licences[data.license])||
        v.images?.length!==2||!v.images.every(key=>/^[a-f0-9]{64}$/.test(key))){
      figure.classList.add('plate-link');
      continue;
    }
    const src=i=>'library/plates/'+v.images[i]+'.png';
    const width=(v.box[2]-v.box[0])*4;
    const open=el('button','plate-image');
    open.setAttribute('aria-label','放大'+label+' '+title);
    const image=el('img');
    image.loading='lazy';image.alt=v.caption;image.width=width;image.height=(v.box[3]-v.box[1])*4;
    image.src=src(0);
    open.append(image);
    const bottom=el('figcaption','plate-bottom'),credit=el('details');
    const expand=el('button','','放大原图 ↗');
    credit.append(el('summary','',data.private?'本地校样 · 查看原注':'原页裁切 · 原注与署名'),
      el('div','',v.caption));
    if(licences[data.license]){
      credit.append(el('div','',data.authors.join(', ')),link(licences[data.license],
        'https://creativecommons.org/'+data.license+'/'));
    }
    bottom.append(credit,expand);
    figure.append(open,bottom);
    image.onerror=()=>{open.remove();expand.remove();};
    open.onclick=expand.onclick=()=>{
      const dialog=el('dialog','plate-dialog');
      dialog.setAttribute('aria-label',label+' '+title);
      const bar=el('div','plate-top'),close=el('button','','关闭'),zoom=el('button','','放大');
      const panel=el('div','plate-panel'), full=el('img');
      full.src=src(1);full.alt=v.caption;
      panel.style.setProperty('--pixel-width',String(width));
      full.onerror=()=>{panel.replaceChildren(link('图像暂不可用，打开论文原页 ↗',source.href));};
      panel.append(full);
      bar.append(el('strong','',label+'　'+title),zoom,close);
      dialog.append(bar,panel);
      document.body.append(dialog);
      dialog.addEventListener('close',()=>dialog.remove(),{once:true});
      dialog.addEventListener('keydown',e=>e.stopPropagation());
      close.onclick=()=>dialog.close();
      const narrow=matchMedia('(max-width: 680px)').matches;
      zoom.onclick=full.onclick=()=>{
        const enlarged=panel.classList.toggle(narrow?'readable':'is-big');
        zoom.textContent=enlarged?(narrow?'看全图':'适应屏幕'):'放大';
        panel.scrollLeft=panel.scrollTop=0;
      };
      dialog.showModal();
      if(narrow)zoom.click();
    };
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
async function show(p){
  showWall(wallChoice);
  const n=++currentRead;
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
  if(p.checkVersion)meta.append('来源版本待核对 · 当前展示 '+pid(p));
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
  box.append(tagList);
  const info=el('div','report');
  let original;
  if(p.report){
    try{
      if(!/^[\w.-]+\.md$/.test(p.report))throw Error();
      const md=await load('library/reports/'+p.report,true);
      if(n!==currentRead)return;
      scores(meta,p);
      renderReport(info,md);
      if(p.plates){
        load('library/plates/'+p.report+'.json').then(data=>{
          if(n===currentRead)placeEvidence(info,p,data);
        }).catch(()=>{}); // Optional illustrations must never replace a readable report.
      }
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
  if(p.l3 && /^[\w.-]+\.md$/.test(p.l3))box.append(link('L3 深度阅读','library/reports/'+p.l3));
  box.append(el('p','notice','模型分析仅供阅读参考，证据编号用于定位原文。关键实验条件与结论请核对原文。'));
}
let timer;
function toast(text){
  $('#toast').textContent=text;$('#toast').hidden=false;
  clearTimeout(timer);timer=setTimeout(()=>$('#toast').hidden=true,2600);
}
function back(){
  document.body.classList.remove('reading');
  if(mobile.matches)history.replaceState(null,'',location.pathname);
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
async function navigate(){
  setMode(false,false);
  const params=new URLSearchParams(location.search);
  const day=params.get('date');
  reset();
  if(externalSource(params.get('source')))sourceMode(params.get('source'));
  state.days=dates.includes(day)?0:defaults.days;
  $('#date').value=state.days===0?day:'';
  if(!params.has('paper'))back();
  await refresh(params.get('paper'));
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
search.oninput=()=>{back();clearTimeout(delay);delay=setTimeout(()=>filter(undefined,true),180);};
document.onkeydown=e=>{

  if(e.key==='/'&&e.target!==search){e.preventDefault();search.focus();}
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
  if(!browsing&&!mobile.matches&&selected)show(selected);
}
mobile.onchange=adaptLayout;
adaptLayout();
window.onpopstate=navigate;
let latestHot=null, latestHotAt=null;
async function init(){
  const index=await load('library/index.json');
  sourceChecks=index.source_checks||{};
  latestHot=index.latest_hot;
  latestHotAt=index.latest_hot_at;
  if(index.external_pending)$('#pendingExternal').textContent='外部库共 '+index.external_pending+' 篇待补元数据，列表可能不全。';
  dates=index.days.map(d=>d.date);
  legacy={...await load('data/legacy-filters.json')};
  for(const day of dates)delete legacy[day];
  for(const day of [...dates,...Object.keys(legacy)])baseDays.add(day);
  for(const day of index.external_days||[])externalDays.add(day);
  dates=[...new Set([...baseDays,...externalDays,...Object.keys(sourceChecks)])].sort().reverse();
  if(!dates.length)throw Error();
  for(const d of dates)$('#date').add(new Option(d,d));
  $('#update').textContent='最近更新  '+dates[0];
  updateToday();
  const days=[...new Set([...baseDays,...Array.from(externalDays,d=>shiftDay(d,1))])]
    .filter(d=>!legacy[d]&&d<=dates[0]).sort().reverse();
  issue.replaceChildren(...days.map(d=>new Option(d,d)));
  if(location.search||!days.length)await navigate();
  else await openIssue();
}
init().catch(()=>list.replaceChildren(el('p','hint','索引暂不可用，请从历史日报浏览。')));

const wallKey='ohana.reader.wall.v1';
const themeKey='ohana.reader.theme-selection.v1';
const wideReader=matchMedia('screen and (min-width:901px)');
const themeDefaults=['stitch','mikasa'];
// Keep the original immersive key for the light-blue successor so saved selections remain valid.
const themeIds=['stitch','anpu-reading','anpu-immersive','mikasa','qin'];
const themePaths={stitch:'reader.webp','anpu-reading':'background-anpu.webp','anpu-immersive':'background-anpu.webp',mikasa:'background-mikasa.webp',qin:'background-qin.webp'};
let wallChoice=null, themeSelection=themeDefaults.slice();
try {
  wallChoice=localStorage.getItem(wallKey);
  const saved=JSON.parse(localStorage.getItem(themeKey));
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
    img.src=local?src:themePaths[theme];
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
$('#qinThumb').src=themePaths.qin;
const themeDialog=$('#themeDialog'), themeCards=$$('#themeDialog input[data-theme-id]');
function syncThemeDialog(){
  themeCards.forEach(c=>c.checked=themeSelection.includes(c.dataset.themeId));
  $('#themeOff').checked=wallChoice==='off';
  $('#themeCustom').textContent=wallChoice?.startsWith('data:')?'已使用本机背景 · 更换图片':'上传本机背景';
}
for(const button of [$('#chooseWall'),$('#digestTheme')])button.onclick=()=>{
  syncThemeDialog();themeDialog.showModal();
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
showWall(wallChoice);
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
  for(const source of p.origins||[]){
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
  const enter=()=>{remember();setMode(false,true);filter(pid(p),true);};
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
async function externalDigest(day,seen){
  if(!externalDays.has(day))return [];
  const rows=new Map(), lookup=new Map();
  for(const x of await load('library/external/'+day+'.json')){
    if(seen.has(x.id)||(!x.event&&!x.discoveryOnly))continue;
    const hf=x.event?.source==='hf';
    if(!hf&&x.discovered?.slice(0,10)!==day)continue;
    if(!rows.has(x.id)){
      if(x.libraryDay&&!lookup.has(x.libraryDay)){
        lookup.set(x.libraryDay,new Map((await shard(x.libraryDay)).map(p=>[p.id,p])));
      }
      const base=lookup.get(x.libraryDay)?.get(x.id);
      if(!base&&!x.title)continue;
      rows.set(x.id,{...x,...base,date:base?.date||day,rangeDay:day,origins:[],hf:false,
        sources:[],events:{},firstSeenInRange:x.discovered?.slice(0,10)===day});
    }
    const p=rows.get(x.id);
    if(x.issue_brief&&!p.checkVersion&&!x.checkVersion&&(!digestPair(p)||digestPair(p).edition)){
      p.brief_sections=x.issue_brief;
      p.title_zh ||= x.issue_brief.title_zh;
      p.brief ||= [x.issue_brief.research_question,x.issue_brief.core_idea].join('\n');
    }
    if(x.library_excerpt?.edition===pid(p))p.library_excerpt=x.library_excerpt;
    if(x.event){
      p.sources.push(x.event.source);
      p.events[x.event.source]=historicalEvent(x.event,day)||{source:x.event.source,day};
    }
    const name=names[x.event?.source]||'外部新增';
    if(!p.origins.includes(name))p.origins.push(name);
    p.hf ||= hf;
    if(x.checkVersion){p.brief=null;p.checkVersion=true;}
  }
  return [...rows.values()].sort(compareExternal);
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
  browsing=quick;
  inIssue=queue;
  $('#freshName').textContent=queue?'外部速读':'外部新增';
  ++currentLoad;
  ++queryId;
  document.body.classList.remove('filtering','reading');
  document.body.classList.toggle('digesting',quick);
  document.body.classList.toggle('issue',queue);
  showWall(wallChoice);
  $('#quick').classList.toggle('active',quick);
  $('#libraryMode').classList.toggle('active',!queue&&state.view!=='today');
  $('#today').classList.toggle('active',!queue&&state.view==='today');
  updateToday();
}
function renderStories(reset){
  const pos=reset?0:digest.scrollTop;
  const previous=shiftDay(issue.value,-1);
  stories.replaceChildren();
  for(const outside of [false,true]){
    const rows=filtered.filter(p=>!!p.origins===outside);
    const button=$(outside?'#jump':'#topStories');
    button.textContent=(outside?'外部速读  ':'今日精选  ')+rows.length;
    if(!rows.length&&filtered.length){button.disabled=true;continue;}
    button.disabled=false;
    const group=el('div','issue-group');
    group.id=outside?'outside':'featured';
    const head=el('h2','',outside?'外部速读':'今日精选');
    head.append(el('small','',(outside?previous:issue.value)+'  ·  '+rows.length+' 篇'));
    group.append(head);
    if(outside)group.append(el('div','subtitle','前一日 HF 收录与首次发现的外部论文 · 已去重'));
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
async function openIssue(){
  setMode(true,true);
  history.replaceState(null,'',location.pathname);
  document.title='每日速读 · Ohana Research';
  const request=currentLoad, day=issue.value, previous=shiftDay(day,-1);
  state.days=0;
  $('#date').value=day;
  $('#issueDate').textContent=day;
  showWall(wallChoice);
  stories.replaceChildren(el('p','hint','正在整理速读…'));
  try{
    const core=baseDays.has(day)?(await shard(day)).filter(p=>p.report)
      .map(p=>({...p,sources:['arxiv']})).sort((a,b)=>rank(a,b,'priority')):[];
    const outside=await externalDigest(previous,new Set(core.map(p=>p.id))).catch(()=>null);
    const rows=[...core,...(outside||[])];
    const snippets=new Map();
    await Promise.all([...new Set(rows.filter(p=>p.report).map(p=>p.date))].map(async d=>{
      snippets.set(d,await load('library/digest/'+d+'.json').catch(()=>null));
    }));
    if(request!==currentLoad)return;
    parts=snippets;
    externalError=!outside;
    papers=rows.map((p,issueIndex)=>({...p,issueIndex,directions:topics(p)}));
    const options=[...new Set(papers.flatMap(tags))].sort();
    $('#tag').replaceChildren(new Option('全部研究标签',''),...options.map(v=>new Option(v,v)));
    if(!options.includes(state.tag))state.tag='';
    $('#tag').value=state.tag;
    await filter(undefined,true);
    if(returnPoint){
      for(const id of returnPoint.expanded){
        stories.querySelector('[data-paper="'+id+'"] .expand')?.click();
      }
      digest.scrollTop=returnPoint.offset;
      returnPoint=null;
    }
  }catch{if(request===currentLoad)stories.textContent='加载失败，请切换日期重试。';}
}
function remember(){
  returnPoint={offset:digest.scrollTop,day:issue.value,filters:{...state},query:search.value,
    expanded:$$('.story .expand[aria-expanded=true]').map(b=>b.closest('.story').dataset.paper)};
}
function resume(){
  if(browsing)return;
  if(browsing)remember();
  if(returnPoint){
    Object.assign(state,returnPoint.filters);
    issue.value=returnPoint.day;
    search.value=returnPoint.query;
  }else reset();
  openIssue();
}
function library(today){
  const query=search.value;
  const prior={...state};
  if(inIssue&&prior.source==='fresh')prior.source='all';
  if(browsing)remember();
  reset();
  if(today){state.view='today';state.days='all';}
  else if(inIssue){Object.assign(state,prior,{days:0});search.value=query;sourceMode(prior.source);}
  setMode(false,false);
  $('#date').value=state.days===0?issue.value:'';
  refresh();
}
$('#quick').onclick=$('#returnQuick').onclick=$('#readerReturn').onclick=resume;
$('#libraryMode').onclick=()=>library(false);
$('#today').onclick=()=>library(true);
issue.onchange=openIssue;
$('#quickFilters').onclick=$('#filter').onclick;
$('#topStories').onclick=()=>digest.scrollTop=0;
$('#jump').onclick=()=>$('#outside')?.scrollIntoView();
window.addEventListener('focus',()=>{
  updateToday();
  if(state.view==='today')filter();
});
