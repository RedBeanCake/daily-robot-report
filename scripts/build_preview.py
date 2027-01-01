"""Assemble one reviewable Pages subtree from the public reader. Never run during daily."""
from pathlib import Path
from hashlib import sha256
import json
import re
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
src = root / 'preview'
assets = {'results.json','bench.json', 'guide.part', 'topics.json','illustrations.json','wam.json'}
panels = {'wam', 'vla', 'world', 'action', 'memory', 'space', 'hand', 'touch', 'mobile', 'body', 'imitation', 'rl', 'transfer', 'data', 'sim', 'agent', 'runtime', 'eval', 'hri', 'swarm'}
assets.update(('physics.json','capacity.json','mission.json'))
assets |= {slug+'.json' for slug in panels}
inputs = assets | {'catalog.json','results.css','results.js','source.js','locations.json','views.js', 'web.css', 'routes.js','plates.js','plates.css','wam.js','wam.css','editions.js','membership.js','map-home.js'}
core = {'index.html','library.js','library.css'}


def replace(s, old, new):
    if s.count(old) != 1:
        raise ValueError('Recheck reader integration at '+old[:60])
    return s.replace(old, new)


def sources():
    if {p.name for p in src.iterdir()} != inputs | {'plates','pdfjs','survey-source'} or (src/'plates').is_symlink():
        raise ValueError('Unreviewed file set')
    files = {p.name:p.read_text() for p in [*(root/k for k in core),*src.iterdir()]
             if p.is_file() and not p.is_symlink()}
    check = {k:sha256(v.encode()).hexdigest() for k,v in files.items()}
    if check != json.loads((root/'scripts/preview-review.json').read_text()) or set(files)!=inputs|core:
        raise ValueError('Review all changed content before publishing')
    for k, text in files.items():
        if re.search(r'sk-[A-Za-z0-9_-]{22}|gh[pousr]_|github_pat_|api[_-]?key|sourceMappingURL|/workspace/|research-core|base64,[\w+/]{60}|/\.env|api\.openai|dashscope',text,re.I):
            raise ValueError('Unexpected material: '+k)
    if set(json.loads(files['catalog.json'])['topics']) != panels:
        raise ValueError('reviewed panels disagree')
    for name in ('physics','capacity','mission'):
        if json.loads(files['catalog.json'])[name] != json.loads(files[name+'.json'])['title']:
            raise ValueError('reviewed article mismatch')
    for k in ('topics.json','bench.json','catalog.json',*(slug+'.json' for slug in panels)):
        json.loads(files[k])
    return files


def shell(html):
    html = re.sub(r'(<span class="theme-thumb [^"]+"><img alt="") src="[^"]+"',r'\1',html)
    html = html.replace('<img src="avatar.png"', '<img fetchpriority="low" src="avatar.png"')
    html = replace(html, '<head>', '''<head>
<meta name="robots" content="noindex,nofollow,noarchive">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'self'; connect-src 'self' https://arxiv.org/pdf/; worker-src 'self'; frame-src 'self'; font-src 'self' blob:; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; base-uri 'none'; form-action 'none'">''')
    html = re.sub(r'(src|href)="(?=avatar.png|history.html|background-|reader.webp)',r'\1="../',html)
    html = re.sub(r'<div id="modes">.*?</div>', '''<div role="navigation" id="modes" aria-label="主导航">
<button id="quick">每日论文</button><button id="libraryMode">论文库</button>
<button id="atlas">研究地图</button><button id="boards">Benchmark</button><button id="studio">研究书房</button></div>''',html)
    html = replace(html,'<button id="reset">重置筛选</button>','')
    html = replace(html,'<div class="head-right">','''<button id="today" title="今日收藏" aria-label="今日收藏">☆ <b>今日收藏</b><span></span></button><div class="head-right">''')
    html = replace(html,'<section id="issuePicker">','<button id="reset">重置筛选</button><section id="issuePicker">')
    html = replace(html,'</footer>','''<div class="transfer"><button id="exportMarks">导出记录</button><button id="importMarks">导入记录</button><input type="file" accept=".json" id="fileMarks" hidden></div></footer>''')
    return replace(html,'</main>', '''</main>
<div id="desk" hidden tabindex="-1"></div>
<dialog id="ask"><button id="dismiss">关闭 ×</button><h2>带着选段提问</h2>
<textarea aria-label="提问材料" rows="10"></textarea><button id="copyQuestion">复制材料</button>
<small>仅在当前页面编辑，不会自动发送。</small></dialog>''')


def editions(js, reader):
    """Bridge the pinned reader to issue-indexed exports without touching the site root."""
    start = js.index('async function externalDigest(day,seen){')
    end = js.index('function compareExternal(',start)
    js = js[:start] + reader + js[end:]
    js = js[:js.index('async function openIssue()')] + js[js.index('function remember()'):]
    changes = [
        ("dates=[...new Set([...baseDays,...externalDays,...Object.keys(sourceChecks)])]",
         "issueDays=index.issue_days||null;\n  dates=[...new Set([...baseDays,...externalDays,...Object.keys(sourceChecks),...Object.keys(issueDays||{})])]"),
        ("const days=[...new Set([...baseDays,...Array.from(externalDays,d=>shiftDay(d,1))])]",
         "const editions=issueDays?Object.keys(issueDays):Array.from(externalDays,d=>shiftDay(d,1));\n  const days=[...new Set([...baseDays,...editions])]"),
        ("!legacy[d]&&d<=dates[0]", "!legacy[d]&&(issueDays||d<=dates[0])"),
        ("  const previous=shiftDay(issue.value,-1);\n", ""),
        ("(outside?previous:issue.value)", "issue.value"),
        ("前一日 HF 收录与首次发现的外部论文 · 已去重", "本期新增及补采 · 同篇论文只列一次"),
        ("for(const source of p.origins||[]){",
         "const note=versionNote(p);\n  if(note)meta.append(el('span','',note));\n  for(const source of p.origins||p.sources.filter(k=>k!=='arxiv').map(k=>names[k])){"),
        ("if(p.checkVersion)meta.append('来源版本待核对 · 当前展示 '+pid(p));",
         "const note=versionNote(p);\n  if(note)meta.append(el('span','',note));\n  if(p.checkVersion)meta.append(note?'来源版本待核对':'来源版本待核对 · 当前展示 '+pid(p));"),
        ("paperTitle(box,p);\n  box.append(info);",
         "paperTitle(box,p);\n  const note=versionNote(p);\n  if(note)box.append(el('div','meta',note));\n  box.append(info);"),
    ]
    for old,new in changes:
        js=replace(js,old,new)
    return js


def adapt(js):
    changes = [
        ("async function refresh(preferred){", "async function refresh(preferred){\n  syncSafariDate($('#date'));"),
        ("const index=await load('library/index.json');",
         "hintIssue();\n  const [index,historyFilters]=await Promise.all([load('library/index.json'),load('data/legacy-filters.json')]);\n  dayIndex=index.days;"),
        ("issue.replaceChildren(...days.map", "hintIssue(baseDays.has(days[0])?days[0]:'');\n  issue.replaceChildren(...days.map"),
        ("legacy={...await load('data/legacy-filters.json')};","legacy={...historyFilters};"),
        ("$('#qinThumb').src=themePaths.qin;", ""),
        ("syncThemeDialog();themeDialog.showModal();", "loadThemeChoices();syncThemeDialog();themeDialog.showModal();"),
        ("\nshowWall(wallChoice);\nwideReader.onchange", "\nwideReader.onchange"),
        ("showWall(wallChoice);\n  $('#quick').classList", "$('#quick').classList"),
        ("img.src=local?src:themePaths[theme];",
         "if(panel===(document.body.classList.contains('digesting')?digestPanel:reader))img.src=local?src:themePaths[theme];"),
        ("img.src=custom?src:'avatar.png';","img.fetchPriority='low';img.src=custom?src:'avatar.png';"),
        ("function setMode(quick,queue){","function setMode(quick,queue){\n  pendingIssue=null;"),
        ("if(inIssue)$('#sourceNote')", "if(inIssue&&pendingIssue)pendingCounts();else if(inIssue)$('#sourceNote')"),
        ("button.textContent=(outside?", "if(outside&&pendingIssue){button.textContent='外部速读 …';button.disabled=false;continue;}\n    button.textContent=(outside?"),
        ("$('#jump').onclick=()=>$('#outside')?.scrollIntoView();", "$('#jump').onclick=jumpOutside;"),
        ("contains('reading'))show(p);","contains('reading'))pendingArticle=show(p);"),
        ("'avatar.png'","'../avatar.png'"),
        ("fetch(url)","fetch('../'+url,{cache:'no-cache'})"),
        ("i=>'library/plates/'","i=>'../library/plates/'"),
        ("'library/reports/'+p.l3","'../library/reports/'+p.l3"),
        ("'ohana.reader.wall.v1'","storageKey+':wall'"),
        ("'ohana.reader.theme-selection.v1'","storageKey+':themes'"),
        ("localStorage.getItem(themeKey)","localStorage.getItem(themeKey)??localStorage.getItem('ohana.reader.theme-selection.v1')"),
        ("if(!preferred)history.replaceState(null,'',location.pathname);",""),
        ("if(mobile.matches)history.replaceState(null,'',location.pathname);","syncReader();"),
        ("const path=url(p);\n  if(push&&location.href!==path.href)history.pushState(null,'',path);\n  else if(!mobile.matches||open)history.replaceState(null,'',path);",
         "if(open)readAddress(p,push);"),
        ("const enter=()=>{remember();", "const enter=()=>{snapshot();remember();readAddress(p,true);"),
        ("box.append(tagList);","box.append(tagList);connectPaper(box,p);"),
        ("if(browsing){renderStories(reset);return;}","if(browsing){renderStories(reset);syncReader();return;}"),
        ("appendPage(0);","appendPage(0);\n  if(!preferred)syncReader();"),
        ("window.onpopstate=navigate;",""),
        ("if(location.search||!days.length)await navigate();\n  else await openIssue();","loaded=true;await route();"),
        ("init().catch(()=>list.replaceChildren(el('p','hint','索引暂不可用，请从历史日报浏览。')));",""),
        ("$('#quick').onclick=$('#returnQuick').onclick=$('#readerReturn').onclick=resume;", ""),
        ("$('#libraryMode').onclick=()=>library(false);",""),
        ("$('#today').onclick=()=>library(true);",""),
        ("issue.onchange=openIssue;","issue.onchange=()=>go('#daily?date='+issue.value);"),
        ("if(state.view==='today')filter();","if(state.view==='today'&&desk.hidden)filter();"),
        ("search.oninput=()=>{back();","search.oninput=()=>{if(!desk.hidden)return;back();"),
        ("if(!browsing&&!mobile.matches&&selected)show(selected);","if(!browsing&&!mobile.matches&&selected&&desk.hidden)show(selected);"),
        ("if(e.key==='/'&&e.target!==search)","if(e.target.tagName!=='TEXTAREA'&&e.key==='/'&&e.target!==search)"),
    ]
    for old,new in changes:
        js=replace(js,old,new)
    js = re.sub(r"'((?:reader|background-[a-z]+)\.webp)'",r"'../\1'",js)
    js = js[:js.index('function url(p)')] + js[js.index('function choose(p,'):]
    js = js[:js.index('async function navigate()')] + js[js.index("$('#prev').onclick"):]
    js = js[:js.index('function resume()')] + js[js.index('issue.onchange='):]
    return js


def illustrations(f, target):
    # The release lock covers the complete manifest. The manifest pins every binary.
    expected = set()
    for report,data in json.loads(f['illustrations.json']).items():
        if data['report']!=report or data['schema']!=2 or not re.fullmatch(r'\d{4}\.\d{4,5}v\d+-[a-f0-9]{16}\.md',report):
            raise ValueError('Invalid report binding')
        for v in data['plates']:
            if v['status']!='image':
                if {'images','caption','box'} & v.keys():
                    raise ValueError('Unexpected content in link')
                continue
            if (data.get('license') not in {'licenses/by/4.0','licenses/by-sa/4.0','publicdomain/zero/1.0'}
                    or not data.get('authors') or len(v['images']) not in (1,2) or not v.get('caption')):
                raise ValueError('Missing credit')
            expected.update(h+'.webp' for h in v['images'])
    folder = src/'plates'
    if {p.name for p in folder.iterdir()}!=expected:
        raise ValueError('Unexpected asset set')
    dest = target/'plates'
    dest.mkdir()
    for name in expected:
        path = folder/name
        if path.is_symlink() or not path.is_file() or path.stat().st_size>3*1024**2:
            raise ValueError('Unsafe asset')
        blob = path.read_bytes()
        if (sha256(blob).hexdigest()+'.webp'!=name or blob[:4]!=b'RIFF' or
                blob[8:12]!=b'WEBP' or int.from_bytes(blob[4:8],'little')+8!=len(blob)):
            raise ValueError('Bad WebP')
        (dest/name).write_bytes(blob)


def illustrated(js, reader):
    js=replace(js,"async function show(p){","async function show(p,explicit=false){")
    js=replace(js,"contains('reading'))show(p);" if "pendingArticle=show(p);" not in js else "pendingArticle=show(p);",
               "contains('reading'))show(p,open&&(push||intent===pid(p)));intent=null;" if "pendingArticle=show(p);" not in js else "pendingArticle=show(p,open&&(push||intent===pid(p)));intent=null;")
    js=replace(js,"const enter=()=>{","const enter=()=>{intent=pid(p);")
    js=replace(js,"function back(){","function back(){if(mobile.matches)advanceReader();")
    js=replace(js,"function choose(p,push=false,open=false){","let intent=null;\nfunction choose(p,push=false,open=false){")
    start = js.index('function placeEvidence(')
    end = js.index('async function paperInfo(',start)
    js = js[:start] + """const plateRoot='plates/',legacyRoot='../library/plates/';
async function plateRecord(report){
  const record=(await resource('illustrations.json'))[report];
  if(!sourceReports.has(report))return record;
  try{
    const map=await fetch('locations/'+report+'.json'+release,{cache:'force-cache'}).then(r=>r.json());
    if(map.report!==report||map.schema!==3||!Array.isArray(map.plates))return record;
    if(!record)return map;
    if(record.pdf!==map.pdf)return record;
    const plates=record.plates.map(old=>{
      const v=map.plates.find(x=>x.code===old.code&&x.page===old.page);
      return v?.rect&&old.status!=='image'?{...old,...v}:old;
    });
    for(const v of map.plates)if(!plates.some(x=>x.code===v.code)&&plates.length<5)plates.push(v);
    return {...record,plates,size:map.size};
  }catch{return record;}
}
""" + reader + '\n' + js[end:]
    start = js.index('      if(p.plates){')
    end = js.index('      // Display the existing Core Idea',start)
    return js[:start]+"      attachPlates(info,p,n,explicit).catch(()=>{});\n      attachResults(info,p,n).catch(()=>{});\n"+js[end:]


def maps(f,target):
    # pdfjs-dist 6.5.438 from npm, unmodified build/*.min.mjs and license only.
    vendor = src/'pdfjs'
    pins={
        'LICENSE':'0d542e0c8804e39aa7f37eb00da5a762149dc682d7829451287e11b938e94594',
        'pdf.min.mjs':'3a88402882cfa3e7e72c2c9b5149f52f0f88baf1c5b62aa11a41abdbc2072440',
        'pdf.worker.min.mjs':'1e64c8240e54735ec5913b37acd5134747799cb8c6bb3777c70adbc01232d2aa',
    }
    if vendor.is_symlink() or set(p.name for p in vendor.iterdir())!=pins.keys():
        raise ValueError('Unexpected vendor files')
    (target/'pdfjs').mkdir()
    for name,digest in pins.items():
        p=vendor/name
        if p.is_symlink() or not p.is_file() or sha256(p.read_bytes()).hexdigest()!=digest:
            raise ValueError('Unexpected PDF.js build')
        (target/'pdfjs'/name).write_bytes(p.read_bytes())
    (target/'locations').mkdir()
    for report,m in json.loads(f['locations.json']).items():
        if (not re.fullmatch(r'[0-9]{4}\.[0-9]{4,5}v[0-9]+-[a-f0-9]{16}\.md',report)
            or report!=m['report'] or m['schema']!=3 or not re.fullmatch('[a-f0-9]{64}',m['pdf'])
            or set(m)!={'schema','report','size','pdf','rule','plates'}
            or not 0<m['size']<=40*1024**2 or len(m['plates'])>5):
            raise ValueError('Invalid edition')
        for v in m['plates']:
            if (v.keys()-{'view','rect','rotation','rights','status','page','code','fragment','kind','section','role','n'}
                or not re.fullmatch(r'(fig|tab)([IVX]{1,5}|[0-9]{1,2})',v['code'])
                or not 1<=v['page']<=24 or not 1<=v['n']<=48
                or v['status'] not in ('bounds','geometry','local','render','review')
                or not re.fullmatch(r'[a-z]+',v['kind'])
                or not re.fullmatch(r'[a-zA-Z0-9_.:-]{0,100}',v['fragment'])):
                raise ValueError('Invalid location')
            if v['status']=='local':
                l,b,r,t=v['view']
                x,y,u,w=v['rect']
                if v['rotation']!=0 or not (-3000<=l<=x<u<=r<=3000 and -3000<=b<=y<w<=t<=3000):
                    raise ValueError('Invalid geometry')
        payload=json.dumps(m,separators=(',',':'),allow_nan=False)
        if len(payload)>10240:raise ValueError('Large location')
        (target/'locations'/(report+'.json')).write_text(payload)


def build(target, read_public=None, *, _survey_test_only=False):
    if __package__:
        from .map_snapshot import snapshot
        from .survey_release import checked as checked_surveys
    else:
        from map_snapshot import snapshot
        from survey_release import checked as checked_surveys
    f=sources()
    surveys,survey_pins=checked_surveys(root,panels,test_only=_survey_test_only)
    reader="const sourceReports=new Set("+json.dumps(sorted(json.loads(f['locations.json'])))+");\n"+f['source.js']+'\n'+f['plates.js']
    results=json.loads(f['results.json'])
    for key,d in results.items():
        if (not re.fullmatch(r'\d{4}\.\d{4,5}v[1-9]\d*-[a-f0-9]{16}\.md',key)
            or set(d)!={'edition','sha256','items'} or d['edition']!=key.split('-')[0]
            or not re.fullmatch('[a-f0-9]{64}',d['sha256']) or not 1<=len(d['items'])<=3):
            raise ValueError('edition')
        for t in d['items']:
            if (set(t)!={'number','anchor','title','context','fields','rows','bands','fold'}
                or not re.fullmatch(r'[A-Za-z0-9.:-]{1,80}',t['anchor'])
                or not re.fullmatch(r'[IVX]+|[0-9]+',t['number'])
                or not 2<=len(t['fields'])<=10 or not 1<=len(t['rows'])<=16
                or any(len(row)!=len(t['fields']) for row in t['rows'])
                or any(not isinstance(v,str) or len(v)>180 or re.search(r'[<>\x00-\x1f]',v)
                    for v in [t['title'],t['context'],*t['fields'],*t['bands'].values(),*(v for row in t['rows'] for v in row)])):
                raise ValueError('fact slice')
    reader+='\nconst resultReports=new Set('+json.dumps(sorted(results))+');\n'+f['results.js']
    # Summarize the pinned editions without loading every panorama on the map.
    catalog=json.loads(f['catalog.json'])
    variants={}
    for slug, topic in catalog['topics'].items():
        papers=json.loads(f[slug+'.json'])['papers']
        for p in papers:
            if p['ax'] in catalog['shared']:
                variants.setdefault(p['ax'],{}).setdefault(slug,[]).append([p['id'],p['name']])
        topic.update(editions=len({p['ax'] for p in papers}), methods=len(papers),
                     core=sorted({p['ax'] for p in papers if p['role']=='核心'}))
    catalog['variants']={ax:targets for ax, targets in variants.items()
                         if any(len(cards)>1 for cards in targets.values())}
    pack=snapshot(read_public or (lambda key:(target.parent/key).read_bytes()),f,catalog)
    validator=sha256(pack).hexdigest() if pack else ''
    daily=editions(f['library.js'],f['editions.js'])
    js=illustrated(adapt(daily),reader)+'\n'+f['membership.js']+'\nconst mapDigest='+json.dumps(validator)+';\n'+f['map-home.js']+'\n'+f['views.js']+'\n'+'const atlasCatalog='+json.dumps(catalog,ensure_ascii=False)+';\n'+f['wam.js']+'\n'+f['routes.js']
    js=js.replace('++currentRead','advanceReader()')
    js="(()=>{\n"+js+"\n})();"
    css=f['library.css']+'\n'+f['web.css']+'\n'+f['plates.css']+'\n'+f['results.css']+'\n'+f['wam.css']
    h=shell(f['index.html'])
    version=sha256((js+css+h+f['locations.json']+survey_pins+''.join(f[k] for k in sorted(assets))).encode()).hexdigest()[:16]
    h=re.sub(r'library\.(css|js)\?v=[^"]+',r'library.\1?v='+version,h)
    target.mkdir(exist_ok=False)
    for k,v in {'index.html':h,'library.js':js,'library.css':css,**{k:f[k] for k in assets}}.items():
        (target/k).write_text(v)
    if pack:(target/'map-index.json').write_bytes(pack)
    (target/'surveys').mkdir()
    for slug, blob in surveys.items():
        (target/'surveys'/(slug+'.html')).write_bytes(blob)
    illustrations(f,target)
    maps(f,target)
    subprocess.run(['node','--check',str(target/'library.js')],check=True)
    print('Preview', version)


if __name__=='__main__':
    build(Path(sys.argv[1]))
