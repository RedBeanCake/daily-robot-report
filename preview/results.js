// Human-reviewed projections only. Never infer rankings or inject source markup.
async function attachResults(node,p,epoch){
  if(!resultReports.has(p.report)||!p.report.startsWith(pid(p)+'-'))return;
  const list=(await resource('results.json'))[p.report];
  if(epoch!==currentRead||list?.edition!==pid(p))return;
  const sections=[...node.children];
  const start=sections.findIndex(h=>h.tagName==='H4'&&h.textContent==='实验结果'||
    h.tagName==='H5'&&h.querySelector('small')?.textContent==='Results');
  if(start<0)return;
  let cursor=sections[start];
  const paragraphs=[];
  for(const item of sections.slice(start+1)){
    if(/^H[45]$/.test(item.tagName))break;
    if(item.tagName==='P')paragraphs.push(item);
  }
  for(const [i,t] of list.items.entries()){
    const terms=t.title.match(/[a-zA-Z][a-zA-Z0-9-]{3,}|真机|消融/g)||[];
    const anchor=paragraphs.find(p=>terms.some(word=>p.textContent.includes(word)))||paragraphs[Math.min(i,paragraphs.length-1)];
    if(anchor&&anchor!==cursor&&cursor.compareDocumentPosition(anchor)&4)cursor=anchor;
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
    cursor.after(card);cursor=card;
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
