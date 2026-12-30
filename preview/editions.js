// The published issue index is independent of observation and storage days.
// Match the public daily reader. Only older exports without issue_days infer a day.
let issueDays=null;
function versionNote(p){
  if(p.firstVersion===undefined||p.firstVersion===p.version)return '';
  const first=p.firstVersion?'外部首录 v'+p.firstVersion:'外部首录版本未知';
  const current=p.version?'v'+p.version:'版本未知';
  return first+' · 当前展示 '+current;
}

async function externalDigest(edition,core){
  const featured=new Map(core.map(p=>[p.id,p]));
  const previous=shiftDay(edition,-1);
  // A shard is a storage location, never a second reason to recommend a paper.
  const keys=issueDays?issueDays[edition]||[]:externalDays.has(previous)?[previous]:[];
  const rows=new Map(), lookup=new Map();
  for(const day of keys)for(const x of await load('library/external/'+day+'.json')){
    const main=featured.get(x.id);
    if(issueDays){
      if(!x.issueDay||x.issueDay>edition||(!main&&x.issueDay!==edition))continue;
    }else if((!x.event&&!x.discoveryOnly)||(x.event?.source!=='hf'&&x.discovered?.slice(0,10)!==day))continue;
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
      if(x.libraryDay&&!lookup.has(x.libraryDay)){
        lookup.set(x.libraryDay,new Map((await shard(x.libraryDay)).map(p=>[p.id,p])));
      }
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
