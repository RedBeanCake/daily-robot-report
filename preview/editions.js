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
  syncSafariDate(issue);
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

// Keep the select as the routing/filter state. Avoid the native popup's
// flashing selection bar on desktop Safari, including when dates are restored.
function syncSafariDate(select){
  if(!/Macintosh.*Version\/[\d.]+.*Safari\//.test(navigator.userAgent)||
     navigator.maxTouchPoints>0||matchMedia('(pointer: coarse)').matches)return;
  const id=select.id+'-dates';
  let trigger=document.getElementById(id+'-trigger');
  if(!trigger){
    trigger=el('button','safari-date');
    trigger.type='button';
    trigger.id=id+'-trigger';
    trigger.setAttribute('role','combobox');
    trigger.setAttribute('aria-label',select.getAttribute('aria-label'));
    trigger.setAttribute('aria-expanded','false');
    trigger.setAttribute('aria-controls',id);
    const menu=el('div','safari-dates');
    menu.id=id;
    menu.hidden=true;
    menu.setAttribute('role','listbox');
    menu.setAttribute('aria-label',select.getAttribute('aria-label'));
    document.body.append(menu);
    select.after(trigger);
    select.hidden=true;
    let active, pointerX, pointerY;
    // WebKit sends synthetic moves when keyboard scrolling slides a row
    // under a stationary pointer. Only real movement should take over.
    function trackPointer(e){
      const moved=e.clientX!==pointerX||e.clientY!==pointerY;
      pointerX=e.clientX;
      pointerY=e.clientY;
      const row=e.target.closest('[role=option]');
      if(moved&&row&&row!==active)highlight(row,false);
    }
    menu.onpointermove=trackPointer;
    menu.onwheel=()=>{pointerX=pointerY=undefined;};
    function close(){
      menu.hidden=true;
      trigger.setAttribute('aria-expanded','false');
      trigger.removeAttribute('aria-activedescendant');
    }
    function highlight(row,scroll){
      if(!row)return;
      active?.classList.remove('current');
      active=row;
      row.classList.add('current');
      trigger.setAttribute('aria-activedescendant',row.id);
      if(scroll){
        if(row.offsetTop<menu.scrollTop)menu.scrollTop=row.offsetTop;
        else if(row.offsetTop+row.offsetHeight>menu.scrollTop+menu.clientHeight)
          menu.scrollTop=row.offsetTop+row.offsetHeight-menu.clientHeight;
      }
    }
    function choose(row){
      close();
      if(row.dataset.value===select.value)return;
      select.value=row.dataset.value;
      select.dispatchEvent(new Event('change',{bubbles:true}));
    }
    function open(){
      trigger.focus({preventScroll:true});
      menu.replaceChildren(...Array.from(select.options,(option,index)=>{
        const row=el('div','',option.text);
        row.id=id+'-'+index;
        row.dataset.value=option.value;
        row.setAttribute('role','option');
        row.setAttribute('aria-selected',String(option.selected));
        row.onclick=()=>choose(row);
        return row;
      }));
      const box=trigger.getBoundingClientRect();
      const below=innerHeight-box.bottom-12, above=box.top-12;
      const up=below<272&&above>below;
      Object.assign(menu.style,{left:box.left+'px',width:box.width+'px',
        maxHeight:Math.min(272,up?above:below)+'px',
        top:up?'auto':box.bottom+4+'px',bottom:up?innerHeight-box.top+4+'px':'auto'});
      menu.hidden=false;
      menu.scrollTop=0;
      trigger.setAttribute('aria-expanded','true');
      highlight(menu.children[select.selectedIndex]||menu.firstElementChild,true);
    }
    trigger.onclick=()=>menu.hidden?open():close();
    trigger.onblur=close;
    menu.onmousedown=e=>e.preventDefault(); // Keep keyboard focus on the combobox.
    trigger.onkeydown=e=>{
      if(e.key==='Tab'){close();return;}
      if(menu.hidden&&!['ArrowDown','ArrowUp','Home','End'].includes(e.key))return;
      if(!['ArrowDown','ArrowUp','Home','End','Escape','Enter',' '].includes(e.key))return;
      e.preventDefault();
      e.stopPropagation();
      if(menu.hidden)open();
      if(e.key==='Escape')close();
      else if(e.key==='Enter'||e.key===' ')choose(active);
      else highlight({Home:menu.firstElementChild,End:menu.lastElementChild,
        ArrowDown:active.nextElementSibling,ArrowUp:active.previousElementSibling}[e.key],true);
    };
    document.addEventListener('pointerdown',e=>{
      if(!menu.hidden&&!trigger.contains(e.target)&&!menu.contains(e.target))close();
    });
    document.addEventListener('scroll',e=>{
      if(!menu.hidden&&e.target!==menu&&!menu.contains(e.target))close();
    },true);
    for(const event of ['blur','resize','popstate'])window.addEventListener(event,close);
  }
  trigger.textContent=select.selectedOptions[0]?.text||'';
}
