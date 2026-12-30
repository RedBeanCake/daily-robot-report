// Only an explicit, matching edition may inherit editorial membership.
const exactEdition=p=>!p.checkVersion&&Number.isSafeInteger(p.version)&&p.version>0&&/^\d{4}\.\d{4,5}$/.test(p.id);
const belongs=(p,t)=>(exactEdition(p)&&t.core.has(pid(p)))||
  t.pattern.test([p.title,p.title_zh,p.topic,...(p.tags||[])].join(' '));
// date locates the library shard. archive dates the actual version, including updates.
const announced=p=>p.archive||p.date;
const hasReport=p=>typeof p.report==='string'&&p.report.startsWith(pid(p)+'-')&&
  /^[a-f0-9]{16}\.md$/.test(p.report.slice(pid(p).length+1));

// Shared by Node at Preview build and the browser when new announcements arrive.
function topicRules(rows,atlas){
  return rows.map(([key,title,en,about,pattern,...boards])=>
    ({key,title,en,about,pattern:new RegExp(pattern,'i'),boards,core:new Set(atlas[key]?.core)}));
}
function validRow(row,day){
  return row.date===day&&exactEdition(row)&&announced(row)>=day&&
    (row.archive||row.version===1);
}
function packDay(day,rows,topics){
  if(topics.length>30)throw Error('Map mask needs a new format');
  return rows.filter(p=>validRow(p,day)).map(p=>[
    pid(p),announced(p)===day?'':announced(p),topics.reduce((m,t,i)=>belongs(p,t)?m|(1<<i):m,0),
    hasReport(p)?1:0
  ]);
}
// Use the same tie-break as the full index, including cases where one copy has L2.
function combineDays(days,groups){
  const dates=new Set(days),records=new Map();
  for(const day of days)for(const row of groups.get(day)){
    if(!validRow(row,day)||!dates.has(announced(row)))continue;
    const prior=records.get(pid(row));
    if(!prior||(!prior.report&&row.report))records.set(pid(row),row);
  }
  return {records:new Map([...records].sort((a,b)=>announced(b[1]).localeCompare(announced(a[1])))),days};
}
function unpackDay(day,rows){
  return rows.map(([ax,archive,mask,report])=>{
    const [id,v]=ax.split('v');
    return {id,version:Number(v),date:day,archive:archive||day,mask,report};
  });
}
