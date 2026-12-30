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
  switching=true;clearTimeout(delay);++currentLoad;++currentRead;++queryId;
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
