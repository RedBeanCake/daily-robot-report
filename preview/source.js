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
