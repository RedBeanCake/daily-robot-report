"""Serve a clean public tree locally. No API, notification or Git credentials."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from playwright.sync_api import sync_playwright
from threading import Thread
import shutil
import os
import sys


class Static(SimpleHTTPRequestHandler):
    def log_message(self,*args):
        pass


def baseline(page,base):
    page.goto(base)
    page.wait_for_selector('.story')
    page.locator('#jump').filter(has_not_text='…').wait_for(state='attached')
    return page.evaluate("""() => [document.querySelector('#issue').value,
        Array.from(document.querySelectorAll('.story'),x=>[x.dataset.paper,x.innerText]),
        Array.from(document.querySelectorAll('#sources button'),x=>x.innerText)]""")


def check(base):
    with sync_playwright() as pw:
        browser=pw.chromium.launch(**({} if os.environ.get('PLAYWRIGHT_BROWSERS_PATH') else {'executable_path':shutil.which('google-chrome') or shutil.which('chromium')}))
        page=browser.new_page()
        page.set_default_timeout(12000)
        errors=[]
        page.on('pageerror',lambda err:errors.append(str(err)))
        page.on('response',lambda r:errors.append(r.url) if r.status>=400 else None)
        expected=baseline(page,base)
        assert baseline(page,base+'preview/')==expected
        for button,selector in [('libraryMode','.item'),('atlas','.topicRow'),('boards','#findBench'),
                                ('studio','.start'),('quick','.story')]:
            page.click('#'+button)
            page.wait_for_selector(selector)
        from exercise import exercise
        with browser.new_context(viewport={"width":390,"height":844}) as context:
            print("WAM",exercise(context.new_page(),base+"preview/"))
        assert not errors,errors
        browser.close()


if __name__=='__main__':
    root=Path(sys.argv[1]).resolve()
    from preview_surveys import check_files, check_routes
    print("Full-survey byte pins:",check_files(root))
    with ThreadingHTTPServer(('127.0.0.1',0),partial(Static,directory=str(root))) as server:
        Thread(target=server.serve_forever,daemon=True).start()
        base='http://127.0.0.1:'+str(server.server_port)+'/'
        check(base)
        check_routes(base)
        server.shutdown()
