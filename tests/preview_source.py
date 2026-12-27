"""Run against a loopback Preview export with a verified local edition. No external requests."""
from pathlib import Path
import sys
import shutil
from playwright.sync_api import sync_playwright

url, path=sys.argv[1:]
assert url.startswith('http://127.0.0.1:')
raw=Path(path).read_bytes()
k=Path(path).stem
assert k in url
with sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path=shutil.which('chromium') or shutil.which('google-chrome'))
    for mode in ('broken','different','switch','file','direct'):
        p=browser.new_page(viewport=dict(width=390,height=824))
        p.set_default_timeout(15000)
        p.on("dialog", lambda dialog: dialog.accept())
        events=[]
        errors=[]
        p.on('pageerror',lambda e:errors.append(str(e)))
        def serve(route):
            if route.request.url.startswith('http://127.0.0.1:'):
                return route.continue_()
            events.append(route.request.url)
            assert route.request.url=='https://arxiv.org/pdf/'+k
            assert 'cookie' not in route.request.headers and 'referer' not in route.request.headers
            if mode=='broken':return route.abort()
            content=raw if mode!='different' else b'!'+raw[1:]
            route.fulfill(body=content,content_type='application/pdf',headers={'Access-Control-Allow-Origin':'*'})
        p.route('**/*',serve)
        p.goto(url)
        controls=p.locator('.source-tools')
        controls.wait_for()
        assert not events and not p.workers
        if mode=='file':
            controls.locator('input').set_input_files(path)
        else:controls.locator('.read-source').click()
        if mode=='switch':
            p.evaluate("location.hash='#map'")
            p.wait_for_timeout(750)
            assert not p.locator('figure.plate img').count() and not p.workers
        elif mode in ('different','broken'):
            controls.get_by_text('版本不符' if mode=='different' else '无法载入').wait_for()
            assert not p.locator('figure.plate img').count() and p.locator('.report p').count()>0
        else:
            controls.get_by_text('已从原文载入').wait_for()
            imgs=p.locator('figure.plate img')
            assert imgs.count() and len(p.workers)==1
            im=imgs.first
            im.evaluate("e=>e.scrollIntoView({block:'center'})")
            before=p.locator('article').evaluate('e=>e.scrollTop')
            im.click()
            full=p.locator('.plate-dialog img')
            assert full.evaluate("""async (e,w)=>{
                for(let i=0;i<120;i++){
                  if(e.naturalWidth>w)return true;
                  await new Promise(r=>setTimeout(r,50));
                }return false;
            }""",im.evaluate("e=>e.naturalWidth"))
            p.keyboard.press('Escape')
            p.wait_for_timeout(200)
            assert abs(p.locator('article').evaluate('e=>e.scrollTop')-before)<=2
            p.evaluate("location.hash='#map'")
            p.wait_for_timeout(800)
            assert not p.workers
        assert len(events)==(0 if mode=='file' else 1) and not errors,(events,errors)
        print(mode,'ok',flush=True)
        p.close()
    browser.close()
