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
