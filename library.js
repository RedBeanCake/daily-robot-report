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
  mail:'M3 5h18v14H3z M3 6l9 7 9-7',
  check:'M5 12l5 5 9-10', save:'M6 3h12v18l-6-4-6 4z',
  calendar:'M4 5h16v16H4z M4 10h16 M8 3v4 M16 3v4',
  tag:'M3 3h9l10 10-9 9L3 12z M8 8h.1',
  device:'M3 4h18v13H3z M12 17v3 M8 20h8',
  sort:'M4 6h13 M4 11h9 M4 16h5 M18 10v11m-3-3 3 3 3-3',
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
const mobile=matchMedia('(max-width:960px)');
const list=$('#list'), article=$('article'), search=$('#search');
const colors=['#139885','#6574c0','#d6923c','#b36c9e','#5598cb','#7aa153','#bc7758'];
const labels={task:'研究任务',motivation:'研究动机',challenge:'技术挑战','core idea':'核心思路',
  difference:'技术差异',methods:'方法流程','base model':'基座模型','training set':'训练数据',
  benchmark:'评测基准',baselines:'对比方法',results:'核心结果',inspiration:'科研启发',limitations:'局限'};
const state={view:'all',days:1,level:'all',topic:'',tag:''};
const storageKey='robot-papers:'+location.pathname.replace(/index\.html$/,'');
let marks={};
try {marks=JSON.parse(localStorage.getItem(storageKey))||{};} catch {$('#local').textContent='此浏览器无法保存阅读记录';}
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
const read=p=>!!marks[p.id]?.read && marks[p.id].read===pid(p);
const saved=p=>!!marks[p.id]?.saved;
const tags=p=>[...new Set([p.topic,...p.tags].filter(Boolean))];
function save(p,field){
  const record=marks[p.id]??={};
  record[field]=field==='read'?(read(p)?null:pid(p)):!saved(p);
  try {localStorage.setItem(storageKey,JSON.stringify(marks));}
  catch {$('#local').textContent='仅在本次访问中保留阅读记录';}
  filter();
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
  $('#bookmark').classList.toggle('on',on&&saved(selected));
  $('#bookmark').setAttribute('aria-pressed', String(on&&saved(selected)));
}
function dateRange(){
  if(!state.days)return [$('#date').value];
  return dates.filter(d=>Date.parse(dates[0])-Date.parse(d)<state.days*86400000);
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
  const range=dateRange();
  $('#listTitle').textContent=state.days===1?'最新论文':state.days?`近 ${state.days} 天`:range[0].slice(5);
  $('#count').textContent='…';
  list.replaceChildren(el('p','hint','正在加载论文索引…'));
  try{
    const pages=await Promise.all(range.map(shard));
    if(request!==currentLoad)return;
    papers=[...new Map(pages.flat().map(p=>[p.id,p])).values()];
    const counts=new Map();
    for(const p of papers)if(p.topic)counts.set(p.topic,(counts.get(p.topic)||0)+1);
    $('#topics').replaceChildren();
    [...counts].sort((a,b)=>b[1]-a[1]).slice(0,7).forEach(([topic,count],i)=>{
      const b=el('button'),dot=el('span','dot');
      dot.style.background=colors[i];
      b.append(dot,topic,el('span','',count));
      b.dataset.topic=topic;
      b.onclick=()=>{state.topic=state.topic===topic?'':topic;filter();};
      $('#topics').append(b);
    });
    if(!counts.has(state.topic))state.topic='';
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
function rank(a,b){
  const mode=$('#sort').value;
  const time=b.date.localeCompare(a.date);
  const heat=(b.heat||0)-(a.heat||0);
  const rt=(b.r??-1)-(a.r??-1)||(b.t??-1)-(a.t??-1)||(b.score||0)-(a.score||0);
  return (mode==='time'?time:mode==='heat'?heat:rt)||rt||heat||Number(!!b.code)-Number(!!a.code)||time;
}
const views={all:()=>true,read,unread:p=>!read(p),saved};
let queryId=0;
async function filter(preferred,reset=false) {
  const q=++queryId;
  for(const name of ['view','level','days','topic']){
    $$('[data-'+name+']').forEach(b=>b.classList.toggle('on',b.dataset[name]===String(state[name])));
  }
  const terms=search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  let subset=papers.filter(p=>(state.level==='all'||state.level===(p.report?'l2':'l1'))&&
    (!state.topic||state.topic===p.topic)&&(!state.tag||tags(p).includes(state.tag)));
  if(terms.length){
    const days=[...new Set(subset.map(p=>p.archive||p.date))];
    let incomplete=false;
    while(days.length && q===queryId){
      await Promise.all(days.splice(0,4).map(day=>abstracts(day).catch(()=>{incomplete=true;})));
    }
    if(q!==queryId)return;
    if(incomplete)toast('部分摘要不可用，已搜索其余数据');
    subset=subset.filter(p=>{
      const abstract=abstractCache.get(p.archive||p.date)?.get(pid(p));
      const text=[p.id,p.title,p.title_zh,...tags(p),abstract].join(' ').toLowerCase();
      return terms.every(word=>text.includes(word));
    });
  }
  for(const [name,match] of Object.entries(views)){
    $('[data-view="'+name+'"] span').textContent=subset.filter(match).length;
  }
  filtered=subset.filter(views[state.view]).sort(rank);
  $('#count').textContent=filtered.length;
  const prior=selected;
  selected=filtered.find(p=>preferred?pid(p)===preferred:p===selected)||filtered[0];
  if(preferred&&preferred!==(selected&&pid(selected)))toast('该版本不在当前索引中');
  list.replaceChildren();
  if(!selected){
    list.append(el('p','hint','没有符合条件的论文，请调整日期或筛选项。'));
    document.body.classList.remove('reading');
    article.replaceChildren();
    ++currentRead;
    history.replaceState(null,'',location.pathname);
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
  if(p.report){
    if(p.status==='edit_pending')return 'L2 原稿';
    if(p.stage1==='partial')return 'L2 部分可用';
    if(p.stage2==='partial')return 'L2 局部恢复';
    return 'L2 全文';
  }
  if(p.status==='screen_pending')return '待初筛';
  if(p.status==='l1')return p.category==='D'?'L1 · D':'L1 初筛';
  return '待处理';
}
function badge(p){
  return el('span','badge '+(p.report?'l2':p.status==='l1'?'':'wait'),status(p));
}
function scores(container,p){
  if(p.r!=null&&p.t!=null)container.append(el('span','score','R '+p.r),el('span','score t','T '+p.t));
  if(p.score!=null)container.append(el('span','score','V2 · '+p.score+'/10'));
}
function heat(p){
  const node=el('span','hot');
  const f=p.signals||{};
  if(f.hf_upvotes)node.append('HF '+f.hf_upvotes.value);
  if(f.github_stars)node.append(icon('star',14),String(f.github_stars.value));
  if(!node.childNodes.length&&f.alphaxiv_rank)node.append('α #'+f.alphaxiv_rank.value);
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
  row.append(badge(p),p.date);
  const book=el('button','book'+(saved(p)?' on':''));
  book.setAttribute('aria-label',saved(p)?'取消收藏':'收藏');
  book.append(icon('save',16));
  book.onclick=e=>{e.stopPropagation();save(p,'saved');};
  row.append(book);
  const info=el('div','row');
  scores(info,p);
  if(tags(p).length)info.append(el('span','topic',tags(p)[0]));
  info.append(heat(p));
  box.append(row,el('h2','',p.title),info);
  box.onclick=()=>choose(p,true,true);
  box.onkeydown=e=>{if(e.key==='Enter'&&e.target===box)box.click();};
  return box;
}
function url(p){
  const result=new URL(location.pathname,location.href);
  result.searchParams.set('date',p.date);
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
  let section=0;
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
      h.append(el('span','',String((section++%4)+1).padStart(2,'0')),line.slice(5));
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
async function show(p){
  const n=++currentRead;
  const box=el('div');
  document.title=p.title+' · Robot Papers';
  article.replaceChildren(box);article.scrollTop=0;
  const meta=el('div','meta');
  const origin=link('arXiv '+pid(p),'https://arxiv.org/abs/'+pid(p));
  origin.append(icon('arrow',14));
  meta.append(badge(p),p.date,'·',origin);
  const tagList=el('div','tags');
  for(const name of tags(p)){
    const button=el('button','',name);
    button.onclick=()=>{$('#tag').value=state.tag=name;back();filter();};
    tagList.append(button);
  }
  const row=el('div','row review');
  row.append(p.score!=null?'历史初筛':'L1 初筛');
  scores(row,p);
  const info=el('div','report');
  box.append(meta,el('h2','',p.title),tagList,row,info);
  if(p.report){
    try{
      if(!/^[\w.-]+\.md$/.test(p.report))throw Error();
      const md=await load('library/reports/'+p.report,true);
      if(n!==currentRead)return;
      const rt=md.split('\n')[0].match(/R (\d) \/ T (\d)/);
      row.append('· 全文复评');
      if(rt)scores(row,{r:rt[1],t:rt[2]});else row.append('暂无有效评分');
      if(p.report.endsWith('-c14.md'))row.append(el('span','badge','历史实验'));
      if(p.stage1==='partial')info.append(el('p','notice','部分分析可用，请结合原文核对缺失内容。'));
      renderReport(info,md);
    }catch{
      info.append(el('p','notice','阅读稿暂时无法加载，请稍后重试或查看原文。'));
    }
  }else{
    if(!p.score&&p.status!=='l1')info.append(el('p','notice','该版本仍在处理中，暂无全文报告。'));
    if(p.title_zh)info.append(el('h4','',p.title_zh));
    if(p.reasonV2)info.append(el('p','',p.reasonV2));
    try{
      if(!p.score){
        const records=await load('library/records/'+p.date+'.json');
        const l1=records.find(r=>pid(r)===pid(p))?.l1;
        if(l1){
          for(const field of ['contribution','inspiration_reason','exclude_reason','uncertainty_reason']){
            if(l1[field])info.append(el('p','',l1[field]));
          }
        }
      }
      const abstract=(await abstracts(p.archive||p.date)).get(pid(p));
      if(abstract)info.append(el('h4','','原文摘要'),el('p','',abstract));
    }catch{info.append(el('p','notice','请前往 arXiv 查看摘要。'));}
  }
  if(p.l3 && /^[\w.-]+\.md$/.test(p.l3))info.append(link('L3 深度阅读','library/reports/'+p.l3));
  info.append(el('p','notice','模型分析仅供阅读参考，证据编号用于定位原文。关键实验条件与结论请核对原文。'));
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
function reset(){
  Object.assign(state,{view:'all',level:'all',topic:'',tag:''});
  $('#tag').value=search.value='';
  $('#sort').value='rt';
}
async function navigate(){
  const params=new URLSearchParams(location.search);
  const day=params.get('date');
  reset();
  state.days=dates.includes(day)&&day!==dates[0]?0:1;
  $('#date').value=state.days?'':day;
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
$('#reset').onclick=()=>{reset();state.days=1;$('#date').value='';refresh();};
$('#sort').onchange=()=>filter(undefined,true);
$('#tag').onchange=e=>{state.tag=e.target.value;filter();};
$('#date').onchange=e=>{state.days=e.target.value?0:1;refresh();};
let delay;
search.oninput=()=>{clearTimeout(delay);delay=setTimeout(()=>filter(undefined,true),180);};
document.onkeydown=e=>{
  if(e.key==='/'&&e.target!==search){e.preventDefault();search.focus();}
  if(e.key==='Escape')document.body.classList.remove('filtering');
};
for(const name of ['days','level','view']){
  $$('[data-'+name+']').forEach(b=>b.onclick=()=>{
    if(name==='days'){
      state.days=Number(b.dataset.days);$('#date').value='';refresh();
    }else{state[name]=b.dataset[name];filter(undefined,true);}
  });
}
mobile.onchange=()=>{if(!mobile.matches&&selected)show(selected);};
window.onpopstate=navigate;
async function init(){
  const index=await load('library/index.json');
  dates=index.days.map(d=>d.date);
  legacy={...await load('data/legacy-filters.json')};
  for(const day of dates)delete legacy[day];
  dates=[...dates,...Object.keys(legacy)].sort().reverse();
  if(!dates.length)throw Error();
  for(const d of dates)$('#date').add(new Option(d,d));
  $('#update').textContent='最近公告  '+dates[0];
  await navigate();
}
init().catch(()=>list.replaceChildren(el('p','hint','索引暂不可用，请从历史日报浏览。')));
