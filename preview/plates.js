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
