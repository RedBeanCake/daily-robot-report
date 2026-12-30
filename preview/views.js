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
    catalog={...data,topics:data.topics.map(([key,title,en,about,pattern,...boards])=>
      ({key,title,en,about,pattern:new RegExp(pattern,'i'),boards,core:new Set(atlasCatalog.topics[key]?.core)}))};
  }
  return catalog;
}
// Only an explicit, matching edition may inherit editorial membership.
const exactEdition=p=>!p.checkVersion&&Number.isSafeInteger(p.version)&&p.version>0&&/^\d{4}\.\d{4,5}$/.test(p.id);
const belongs=(p,t)=>(exactEdition(p)&&t.core.has(pid(p)))||
  t.pattern.test([p.title,p.title_zh,p.topic,...(p.tags||[])].join(' '));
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
// date locates the library shard. archive dates the actual version, including updates.
const announced=p=>p.archive||p.date;
const hasReport=p=>typeof p.report==='string'&&p.report.startsWith(pid(p)+'-')&&
  /^[a-f0-9]{16}\.md$/.test(p.report.slice(pid(p).length+1));
function editionLink(p,records){
  const row=records.get(p.ax);
  return row&&exactEdition(row)&&pid(row)===p.ax&&hasReport(row)?'#'+paperPath(row):'';
}
let recentIndex;
function indexed(){
  // One snapshot per page load. A failed shard must not poison future navigation.
  return recentIndex??=readIndex().catch(e=>{recentIndex=null;throw e;});
}
async function readIndex(){
  const today=new Date(Date.now()+8*3600000).toISOString().slice(0,10);
  const days=[...baseDays].filter(d=>!legacy[d]&&d<=today).sort().reverse();
  const published=new Set(days),records=new Map();
  for(let i=0;i<days.length;i+=5){
    const batch=await Promise.all(days.slice(i,i+5).map(shard));
    for(const [j,rows] of batch.entries())for(const row of rows){
      if(row.date!==days[i+j]||!exactEdition(row)||!published.has(announced(row))||
         announced(row)<row.date||(!row.archive&&row.version>1))continue;
      const ax=pid(row),prior=records.get(ax);
      // Multiple cards and repeated rows must not create extra announcements.
      const report=hasReport(row)?row.report:null;
      if(!prior||(!prior.report&&report))records.set(ax,{...row,report});
    }
  }
  return {records:new Map([...records].sort((a,b)=>announced(b[1]).localeCompare(announced(a[1])))),days};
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
  const {records,days}=await indexed();
  const group=t=>[...records.values()].filter(p=>belongs(p,t));
  const source='近期索引合并同版核心论文与关键词匹配结果，按该版本的 arXiv 公告日排列。方向内按版本去重，可跨方向。覆盖 '+days.at(-1)+' 至 '+days[0]+'。';
  const block=([title,body,...ids],until=days[0])=>`<h2>${esc(title)}</h2><p>${esc(body)}</p><div class="refs">${ids.map(id=>records.has(id)&&announced(records.get(id))<=until?jumpTo(paperPath(records.get(id)),shortName[id]||id)+' '+publicPaper(id,'原文'):publicPaper(id)).join('　')}</div>`;
  if(!key)return `<div class="wrap">${heading('RESEARCH MAP','研究地图',source)}
    <div class="split"><div><p class="refs">${weeklyArchive()}</p><h2>研究方向</h2><div class="grid">${topics.map(t=>{
      const rows=group(t);
      const section={wam:'模型、动作与记忆',space:'感知与物理交互',imitation:'学习、数据与迁移',agent:'长期自主与系统评测'}[t.key];
      return `${section?'<h3 class="map-group">'+section+'</h3>':''}<a class="topicRow" href="#map/${t.key}" ${panorama.has(t.key)?'data-atlas="'+t.key+'"':''}><small>${t.key==='wam'?'World Action Models':t.en}</small><b>${t.title}<em>近期索引 ${rows.length} 篇</em></b>${panorama.has(t.key)?'<small>'+atlasCounts(atlasCatalog.topics[t.key])+'</small>':''}<span>${t.about}</span><small>${panorama.has(t.key)?'方向综述 · 技术探索 · 科研洞察 · 周报':landscapes[t.key]?'全景 · 周报　':'论文索引　'}${!panorama.has(t.key)&&rows.length?'最近 '+announced(rows[0]):''}</small></a>`;
    }).join('')}</div></div><div class="journal">${atlasCatalog.bridge?'<h2>跨方向对读</h2><a class="entry issueLink" href="#map/agent/survey?id=mission"><strong>'+esc(atlasCatalog.mission)+'</strong><span>→</span></a><a class="entry issueLink" href="#map/data/survey?id=capacity"><strong>'+esc(atlasCatalog.capacity)+'</strong><span>→</span></a><a class="entry issueLink" href="#map/wam/survey?id=physics"><strong>'+esc(atlasCatalog.physics)+'</strong><span>→</span></a><a class="entry issueLink" href="#map/wam/survey?id=bridge"><strong>'+esc(atlasCatalog.article.title.split(' · ').at(-1))+'</strong><span>→</span></a>':''}<h2>科研周读</h2>${weeklyFeature(weeklyRead)}${journals(issues)}<h2>最近收录</h2>${listPapers([...records.values()].filter(p=>p.report).slice(0,5))}<h2>研究书房</h2>${studyLink}</div></div></div>`;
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
