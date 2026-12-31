"""Strict static academic-survey release. Original approved bytes stay unchanged."""
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
import json
import re
from urllib.parse import urlsplit

SCHEMA=1
TRANSFORM='static-return-link-v1'
SOURCE='survey-source'
LOCK='preview-surveys-review.json'
FIXTURE='OHANA_LOCAL_TEST_FIXTURE_DO_NOT_PUBLISH'
HASH=re.compile(r'[a-f0-9]{64}\Z')
MAX_SIZE=2*1024*1024
TAGS=frozenset('html head meta title style body main header footer article section aside nav div span p a h1 h2 h3 h4 h5 h6 ul ol li dl dt dd table caption thead tbody tfoot tr th td colgroup col sup sub strong b em i code pre small details summary figure figcaption blockquote hr br mark s u'.split())
ATTRS=frozenset('id class lang title role aria-label aria-labelledby aria-describedby tabindex style scope colspan rowspan open dir'.split())
FORBIDDEN=re.compile(r'sk-[A-Za-z0-9_-]{22}|gh[pousr]_|github_pat_|api[_-]?key|sourceMappingURL|/workspace/|research-core|base64,[\w+/]{60}|/\.env|api\.openai|dashscope|libfile_[0-9a-f]+|file_[0-9a-f]{24,}|/agent_notes/',re.I)
CSS_FORBIDDEN=re.compile(r'url\s*\(|@import|@font-face|expression\s*\(|-moz-binding|(?<![-\w])behavior\s*:|javascript\s*:|data\s*:|\\',re.I)
CSP="default-src 'none'; script-src 'none'; connect-src 'none'; img-src 'none'; font-src 'none'; style-src 'unsafe-inline'; object-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'"
HEAD=('<meta name="robots" content="noindex,nofollow,noarchive">\n'
      '<meta name="referrer" content="no-referrer">\n'
      '<meta http-equiv="Content-Security-Policy" content="'+CSP+'">\n'
      '<style>#ohana-preview-return,#ohana-preview-return-end{box-sizing:border-box;'
      'display:block;text-align:center;padding:10px 16px;background:#edf5f5;'
      'color:#13575b;font:600 15px/1.5 system-ui,sans-serif;border-bottom:1px solid #c8dcdc}'
      '#ohana-preview-return a,#ohana-preview-return-end a{color:#13575b;text-decoration:underline;'
      'text-underline-offset:3px}#ohana-preview-return-end{border-top:1px solid #c8dcdc;'
      'border-bottom:0}</style>\n')

def digest(blob):return sha256(blob).hexdigest()

def safe_css(s):
    clean=re.sub(r'/\*.*?\*/','',s,flags=re.S)
    if CSS_FORBIDDEN.search(clean) or '\x00' in clean:
        raise ValueError('Unexpected CSS resource or executable syntax')

class StaticHTML(HTMLParser):
    def __init__(self,source):
        super().__init__(convert_charrefs=True)
        self.ids=set();self.anchors=[];self.tags={};self.in_style=False
        self.feed(source);self.close()
        if any(self.tags.get(k)!=1 for k in ('html','head','body','title','h1')):
            raise ValueError('Expected one complete standalone academic document')
        if any(a not in self.ids for a in self.anchors):
            raise ValueError('Broken academic citation or navigation anchor')
    def handle_decl(self,decl):
        if decl.strip().lower()!='doctype html':raise ValueError('Unexpected HTML declaration')
    def handle_pi(self,data):raise ValueError('Unexpected processing instruction')
    def unknown_decl(self,data):raise ValueError('Unexpected declaration')
    def handle_comment(self,data):
        if data.strip() and (FORBIDDEN.search(data) or '<' in data or '>' in data):
            raise ValueError('Unexpected HTML comment')
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs);self.handle_endtag(tag)
    def handle_starttag(self,tag,pairs):
        if tag not in TAGS:raise ValueError('Unexpected HTML element: '+tag)
        self.tags[tag]=self.tags.get(tag,0)+1
        if len({k for k,v in pairs})!=len(pairs):raise ValueError('Duplicate HTML attribute')
        attrs=dict(pairs)
        for k,v in pairs:
            if k not in ATTRS and not(tag=='a' and k in {'href','target','rel'}) and not(tag=='meta' and k in {'charset','name','content'}):
                raise ValueError('Unexpected HTML attribute: '+tag+' '+k)
            if v is not None and (any(ord(ch)<32 for ch in v) or FORBIDDEN.search(v)):
                raise ValueError('Unexpected material in attribute')
            if k=='style':safe_css(v or '')
        if tag=='meta':
            if attrs=={'charset':'utf-8'}:pass
            elif set(attrs)=={'name','content'} and attrs.get('name')=='viewport' and re.fullmatch(r'[a-z0-9=.,\- ]+',attrs.get('content',''),re.I):pass
            else:raise ValueError('Unexpected source metadata')
        if 'id' in attrs:
            ident=attrs['id']
            if not ident or ident in self.ids or ident.startswith('ohana-preview-return'):
                raise ValueError('Duplicate or reserved HTML ID')
            self.ids.add(ident)
        if tag=='style':self.in_style=True
        if tag=='a':
            href=attrs.get('href','')
            if href.startswith('#'):
                if len(href)<2:raise ValueError('Empty academic anchor')
                self.anchors.append(href[1:])
            else:
                u=urlsplit(href)
                if (not href.startswith('https://') or u.scheme!='https' or not u.hostname or
                    u.username or u.password or u.port or '\\' in href or
                    not re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*',u.hostname,re.I) or
                    u.hostname.endswith(('.local','.internal','.localhost','.test','.invalid'))):
                    raise ValueError('Unexpected academic reference URL')
            if 'target' in attrs and (attrs['target']!='_blank' or 'noopener' not in (attrs.get('rel') or '').split()):
                raise ValueError('Unsafe external-link target')
    def handle_endtag(self,tag):
        if tag not in TAGS:raise ValueError('Unexpected HTML closing element: '+tag)
        if tag=='style':self.in_style=False
    def handle_data(self,data):
        if self.in_style:safe_css(data)

def transform(blob,slug,*,test_only=False):
    if len(blob)>MAX_SIZE or len(blob)<500:raise ValueError('Unexpected survey size: '+slug)
    source=blob.decode('utf-8',errors='strict')
    if '\x00' in source or FORBIDDEN.search(source):
        raise ValueError('Unexpected private or executable material: '+slug)
    if FIXTURE in source and not test_only:raise ValueError('Local fixture cannot be published')
    StaticHTML(source)
    if source.count('<head>')!=1 or source.count('</body>')!=1:
        raise ValueError('Unexpected standalone markup: '+slug)
    match=list(re.finditer(r'<body(?:\s+[^<>]*)?>',source))
    if len(match)!=1:raise ValueError('One body expected: '+slug)
    back=f'../#map/{slug}/survey'
    top=f'<div id="ohana-preview-return"><a href="{back}">← 返回研究地图 · 方向综述</a></div>'
    bottom=f'<div id="ohana-preview-return-end"><a href="{back}">← 返回研究地图 · 方向综述</a></div>'
    content=source.replace('<head>','<head>'+HEAD,1)
    content=content.replace(match[0].group(),match[0].group()+top,1)
    content=content.replace('</body>',bottom+'</body>',1)
    assert content.replace(HEAD,'',1).replace(top,'',1).replace(bottom,'',1).encode('utf-8')==blob
    return content.encode('utf-8')

def strict_json(path):
    if path.is_symlink() or not path.is_file():raise ValueError('Missing or unsafe survey approval manifest')
    def unique(pairs):
        d={}
        for k,v in pairs:
            if k in d:raise ValueError('Duplicate manifest key')
            d[k]=v
        return d
    return json.loads(path.read_text(encoding='utf-8'),object_pairs_hook=unique)

def read_sources(folder,panels):
    if not folder.is_dir() or folder.is_symlink() or {p.name for p in folder.iterdir()}!={k+'.html' for k in panels}:
        raise ValueError('Exact 20 approved survey source files required')
    blobs={}
    for k in sorted(panels):
        p=folder/(k+'.html')
        if p.is_symlink() or not p.is_file() or p.stat().st_size>MAX_SIZE:
            raise ValueError('Unsafe survey input: '+k)
        blobs[k]=p.read_bytes()
    return blobs

def make_manifest(folder,panels,expected,*,test_only=False):
    """Create pins from explicit independent-review input, never auto-approve."""
    if set(expected)!=panels or any(not isinstance(h,str) or not HASH.fullmatch(h) for h in expected.values()):
        raise ValueError('Exact independently approved SHA-256s required for all 20 topics')
    blobs=read_sources(folder,panels);out={}
    for k,b in blobs.items():
        if digest(b)!=expected[k]:raise ValueError('Original approved SHA-256 mismatch: '+k)
        out[k]={'source_sha256':expected[k],'published_sha256':digest(transform(b,k,test_only=test_only))}
    return {'schema':SCHEMA,'transform':TRANSFORM,'review':'local-test-only' if test_only else 'approved','surveys':out}

def checked(root,panels,*,test_only=False):
    manifest=strict_json(root/'scripts'/LOCK)
    if set(manifest)!={'schema','transform','review','surveys'} or manifest['schema']!=SCHEMA or manifest['transform']!=TRANSFORM:
        raise ValueError('Invalid survey release manifest')
    if manifest['review']!=('local-test-only' if test_only else 'approved'):
        raise ValueError('Survey release must contain independent approvals, never local fixtures')
    pins=manifest['surveys']
    if not isinstance(pins,dict) or set(pins)!=panels:raise ValueError('Exact survey panel manifest required')
    if any(not isinstance(p,dict) or set(p)!={'source_sha256','published_sha256'} or any(not isinstance(v,str) or not HASH.fullmatch(v) for v in p.values()) for p in pins.values()):
        raise ValueError('Invalid approved/published survey hashes')
    blobs=read_sources(root/'preview'/SOURCE,panels);transformed={}
    for k,b in blobs.items():
        if digest(b)!=pins[k]['source_sha256']:raise ValueError('Unapproved survey bytes: '+k)
        final=transform(b,k,test_only=test_only)
        if digest(final)!=pins[k]['published_sha256']:raise ValueError('Unreviewed survey transformation: '+k)
        transformed[k]=final
    token=json.dumps(manifest,sort_keys=True,separators=(',',':'),ensure_ascii=False)
    return transformed,token
