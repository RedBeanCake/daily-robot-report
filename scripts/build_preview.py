"""Assemble one reviewable Pages subtree from the public reader. Never run during daily."""
from pathlib import Path
from hashlib import sha256
import json
import re
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
src = root / 'preview'
assets = {'bench.json', 'guide.part', 'topics.json','illustrations.json'}
inputs = assets | {'views.js', 'web.css', 'routes.js','plates.js','plates.css'}
core = {'index.html','library.js','library.css'}


def replace(s, old, new):
    if s.count(old) != 1:
        raise ValueError('Recheck reader integration at '+old[:60])
    return s.replace(old, new)


def sources():
    if {p.name for p in src.iterdir()} != inputs | {'plates'} or (src/'plates').is_symlink():
        raise ValueError('Unreviewed file set')
    files = {p.name:p.read_text() for p in [*(root/k for k in core),*src.iterdir()]
             if p.is_file() and not p.is_symlink()}
    check = {k:sha256(v.encode()).hexdigest() for k,v in files.items()}
    if check != json.loads((root/'scripts/preview-review.json').read_text()) or set(files)!=inputs|core:
        raise ValueError('Review all changed content before publishing')
    for k, text in files.items():
        if re.search(r'sk-[A-Za-z0-9_-]{22}|gh[pousr]_|github_pat_|api[_-]?key|sourceMappingURL|/workspace/|research-core|base64,[\w+/]{60}|/\.env|api\.openai|dashscope',text,re.I):
            raise ValueError('Unexpected material: '+k)
    for k in ('topics.json','bench.json'):
        json.loads(files[k])
    return files


def shell(html):
    html = replace(html, '<head>', '''<head>
<meta name="robots" content="noindex,nofollow,noarchive">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; base-uri 'none'; form-action 'none'">''')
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


def adapt(js):
    changes = [
        ("contains('reading'))show(p);","contains('reading'))pendingArticle=show(p);"),
        ("'avatar.png'","'../avatar.png'"),
        ("fetch(url)","fetch('../'+url,{cache:'no-cache'})"),
        ("i=>'library/plates/'","i=>'../library/plates/'"),
        ("'library/reports/'+p.l3","'../library/reports/'+p.l3"),
        ("'ohana.reader.wall.v1'","storageKey+':wall'"),
        ("'ohana.reader.theme-selection.v1'","storageKey+':themes'"),
        ("localStorage.getItem(themeKey)","localStorage.getItem(themeKey)??localStorage.getItem('ohana.reader.theme-selection.v1')"),
        ("history.replaceState(null,'',location.pathname);\n  document.title","syncReader();\n  document.title"),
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
                    or not data.get('authors') or len(v['images'])!=2 or not v.get('caption')):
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


def illustrated(js, reader, *, production=False):
    start = js.index('function placeEvidence(')
    end = js.index('async function paperInfo(',start)
    boot = """const plateRoot='plates/',legacyRoot='../library/plates/';
async function plateRecord(report){return (await resource('illustrations.json'))[report];}
"""
    if production:
        boot = """const plateRoot='illustrations/',legacyRoot='library/plates/';
let shelf;
async function plateRecord(report){
  if(!shelf)shelf=fetch(plateRoot+'index.json',{cache:'no-cache'})
    .then(r=>r.status===404?{}:r.json()).catch(e=>{shelf=null;throw e;});
  const entry=(await shelf)[report];
  if(!entry?.digest)return entry;
  if(!/^[a-f0-9]{64}$/.test(entry.digest))throw Error('Unexpected record');
  return load(plateRoot+entry.digest+'.json');
}
"""
    js = js[:start] + boot + reader + '\n' + js[end:]
    start = js.index('      if(p.plates){')
    end = js.index('      // Display the existing Core Idea',start)
    return js[:start]+"      attachPlates(info,p,n).catch(()=>{});\n"+js[end:]


def build(target):
    f=sources()
    js=illustrated(adapt(f['library.js']),f['plates.js'])+'\n'+f['views.js']+'\n'+f['routes.js']
    js="(()=>{\n"+js+"\n})();"
    css=f['library.css']+'\n'+f['web.css']+'\n'+f['plates.css']
    h=shell(f['index.html'])
    version=sha256((js+css+h+''.join(f[k] for k in sorted(assets))).encode()).hexdigest()[:16]
    h=re.sub(r'library\.(css|js)\?v=[^"]+',r'library.\1?v='+version,h)
    target.mkdir(exist_ok=False)
    for k,v in {'index.html':h,'library.js':js,'library.css':css,**{k:f[k] for k in assets}}.items():
        (target/k).write_text(v)
    illustrations(f,target)
    subprocess.run(['node','--check',str(target/'library.js')],check=True)
    print('Preview', version)


if __name__=='__main__':
    build(Path(sys.argv[1]))
