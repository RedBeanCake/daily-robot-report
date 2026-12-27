// Independent, immutable manifests. The small pointer index can change after this build.
const plateRoot='illustrations/',legacyRoot='library/plates/';
const release=new URL(document.currentScript.src).search;
let plateIndex;
async function plateRecord(report){
  if(!/^\d{4}\.\d{4,5}v\d+-[a-f0-9]{16}\.md$/.test(report))return;
  async function get(key){
    if(!/^[a-f0-9]{64}$/.test(key))return;
    const response=await fetch(plateRoot+key+'.json',{cache:'force-cache'});
    if(!response.ok)return;
    const raw=await response.arrayBuffer();
    if(raw.byteLength>65536)return;
    const digest=await crypto.subtle.digest('SHA-256',raw);
    if(Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,'0')).join('')!==key)return;
    const obj=JSON.parse(new TextDecoder().decode(raw));
    if(obj.report===report&&Array.isArray(obj.plates))return obj;
  }
  try{
    if(!plateIndex||Date.now()-plateIndex.at>120000){
      plateIndex={at:Date.now(),result:fetch(plateRoot+'index.json',{cache:'no-cache'}).then(r=>r.json())};
    }
    const state=(await plateIndex.result)[report];
    if(!state)return;
    const [old,map]=await Promise.all([get(state.digest).catch(()=>null),get(state.location).catch(()=>null)]);
    const record=old?.schema===2?old:null;
    if(map?.schema!==3)return record;
    return mergeLocations(record,map);
  }catch{plateIndex=null;}
}
