"""Exercise consent, protected files, opt-out and cancellation with zero remote traffic."""
import sys
import shutil
from playwright.sync_api import sync_playwright

base=sys.argv[1]
assert base.startswith('http://127.0.0.1:')
with sync_playwright() as pw:
    b=pw.chromium.launch(executable_path=shutil.which("chromium") or shutil.which("google-chrome"))
    p=b.new_page(viewport={"width":390,"height":824})
    p.set_default_timeout(12000)
    p.add_init_script("""Object.defineProperty(navigator,'connection',{value:{downlink:15,effectiveType:'4g'}});
      window.calls=[];const orig=window.fetch.bind(window);
      window.fetch=(url,opts)=>{
        if(!String(url).startsWith('https://arxiv.org/pdf/'))return orig(url,opts);
        calls.push(url);
        return new Promise((_,fail)=>opts.signal.addEventListener('abort',()=>fail(new Error())));
      }""")
    mode=p.locator('.plate-mode')
    def visit(k,day):
        p.goto(base+'#paper/'+k+'?date=2026-12-'+day)
        mode.wait_for()
    visit('2612.20459v1','15')
    assert mode.input_value()=='manual' and not p.evaluate('calls')
    p.once('dialog',lambda d:d.dismiss())
    mode.select_option('personal')
    assert mode.input_value()=='manual' and not p.evaluate('calls')
    p.once('dialog',lambda d:d.accept())
    mode.select_option('personal')
    p.locator('.stop-source').click()
    p.locator('.source-tools [role=status]').filter(has_text='已取消读取').wait_for()
    assert len(p.evaluate('calls'))==1
    p.reload()
    mode.wait_for()
    assert mode.input_value()=='personal' and not p.evaluate('calls')
    visit('2612.40587v1','25')
    p.once('dialog',lambda d:d.dismiss())
    p.locator('.read-source').click()
    assert not p.evaluate('calls')
    mode.select_option('text')
    visit('2612.24268v1','16')
    assert mode.input_value()=='text' and p.locator('figure.plate a').first.is_visible()
    assert not p.locator('figure.plate img[src]').count()
    mode.select_option('manual')
    assert not p.locator('figure.plate img[src]').count()
    p.locator('figure[data-code="fig2"] .inline-source').click()
    assert p.locator('figure.plate img[src]').count()
    b.close()
