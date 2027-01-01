"""Offline byte and browser gate for the twenty approved survey routes."""
from pathlib import Path
from functools import partial
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
from threading import Thread
from shutil import which
from urllib.parse import urlsplit
import os
import sys
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from build_preview import panels
from survey_release import checked,FIXTURE

class Static(SimpleHTTPRequestHandler):
    def log_message(self,*args):pass

def check_files(site,test_only=False):
    expected,_=checked(ROOT,panels,test_only=test_only)
    folder=site/'preview/surveys'
    assert {p.name for p in folder.iterdir()}=={slug+'.html' for slug in panels}
    for slug,blob in expected.items():
        assert (folder/(slug+'.html')).read_bytes()==blob
        assert FIXTURE.encode() not in blob or test_only
    return len(expected)

def check_routes(base):
    with sync_playwright() as pw:
        browser=pw.chromium.launch(**({} if os.environ.get('PLAYWRIGHT_BROWSERS_PATH') else {'executable_path':which('google-chrome') or which('chromium')}))
        for width,height in [(1440,900),(390,844)]:
            page=browser.new_page(viewport={'width':width,'height':height})
            page.set_default_timeout(20000);errors=[]
            page.on('pageerror',lambda err:errors.append(str(err)))
            page.on('response',lambda r:errors.append(f'{r.status} {r.url}') if r.status>=400 and r.url.startswith(base) else None)
            page.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base) else route.abort())
            for slug in sorted(panels):
                route=base+'preview/#map/'+slug+'/survey'
                page.goto(route);link=page.locator('.w-deep-link');link.wait_for()
                assert link.get_attribute('href')=='surveys/'+slug+'.html',slug
                assert page.locator('.w-essay .w-chapter').count()==0,slug
                assert page.locator('.w-next a').count()>=3,slug
                embedded=page.frame_locator('.w-survey-frame')
                embedded.locator('h1').wait_for()
                assert not embedded.locator('#ohana-preview-return').is_visible(),slug
                assert page.locator('.w-survey-frame').get_attribute('sandbox')=='allow-same-origin allow-popups allow-popups-to-escape-sandbox'
                assert embedded.locator('h1').inner_text(),slug
                assert embedded.locator('html').evaluate('(el)=>el.scrollWidth <= el.clientWidth+2'),(slug,width)
                assert page.locator('#desk').evaluate('(el)=>el.scrollWidth<=el.clientWidth+2'),(slug,width)
                first=embedded.locator('a[href^="#"]:visible').first
                if first.count():
                    destination=first.get_attribute('href')
                    first.click()
                    assert embedded.locator('html').evaluate('()=>location.hash')==destination,(slug,destination)
                for ref in embedded.locator('a[href^="https://"]').all()[:1]:
                    assert ref.get_attribute('target')=='_blank',slug

                link.click();page.wait_for_url(base+'preview/surveys/'+slug+'.html')
                data=page.evaluate("""() => ({
                    heading:document.querySelector('h1')?.textContent,
                    scripts:document.scripts.length,
                    csp:document.querySelector('meta[http-equiv="Content-Security-Policy"]')?.content,
                    robots:document.querySelector('meta[name="robots"]')?.content,
                    referrer:document.querySelector('meta[name="referrer"]')?.content,
                    broken:[...document.querySelectorAll('a[href^="#"]')].filter(a=>!document.getElementById(a.getAttribute('href').slice(1))).map(a=>a.getAttribute('href')),
                    ids:[...document.querySelectorAll('[id]')].map(x=>x.id),
                    width:document.documentElement.scrollWidth
                })""")
                assert data['heading'] and not data['scripts'] and "script-src 'none'" in data['csp'],(slug,data)
                assert 'noindex' in data['robots'] and data['referrer']=='no-referrer',slug
                assert not data['broken'] and len(data['ids'])==len(set(data['ids'])),(slug,data['broken'])
                assert data['width']<=width+2,(slug,width,data['width'])
                a=page.locator('a[href^="#"]:visible').first
                if a.count():
                    destination=a.get_attribute('href');a.click()
                    assert urlsplit(page.url).fragment==destination[1:],(slug,destination,page.url)
                page.locator('#ohana-preview-return a').click()
                page.wait_for_url(route);page.locator('.w-survey-frame').wait_for()
                for tab in ('explore','insights','weekly'):
                    page.goto(base+'preview/#map/'+slug+'/'+tab)
                    page.locator('.wrap.wam.w-'+tab).wait_for()
                    assert not page.locator('.w-deep-link').count(),(slug,tab)
            print('PASS 20 direct deep surveys + embedded/standalone TOC + other tabs',width)
            assert not errors,errors
            page.close()
        browser.close()

if __name__=='__main__':
    site=Path(sys.argv[1]).resolve()
    test_only=sys.argv[2:]==['--local-test-only']
    print('Exact byte checks:',check_files(site,test_only))
    with ThreadingHTTPServer(('127.0.0.1',0),partial(Static,directory=str(site))) as server:
        Thread(target=server.serve_forever,daemon=True).start()
        check_routes('http://127.0.0.1:'+str(server.server_port)+'/')
        server.shutdown()
