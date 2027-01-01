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
