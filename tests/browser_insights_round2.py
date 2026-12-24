"""Task 005 second-round acceptance. Supply the local site root including a final slash."""
from pathlib import Path
from shutil import which
from sys import argv
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def check(page, base, width, output):
    errors = []
    page.on('pageerror',lambda error:errors.append(str(error)))
    page.on('response', lambda r:errors.append(r.url) if r.status>=400 else None)
    find = page.locator

    def go(query):
        page.goto(base+'insights.html?'+query)
        expect(find('h1')).to_be_visible()

    def capture(label):
        overflow = page.evaluate("""[...document.querySelectorAll('body,#content,.line,.cell,.entry,.analysis,.independent,blockquote,.tools')]
            .filter(e=>e.clientWidth && e.scrollWidth>e.clientWidth+1).map(e=>[e.className,e.scrollWidth,e.clientWidth])""")
        assert not overflow, (width,label,overflow[:8])
        if output and width in (1440,390):
            page.screenshot(path=output/f'{label}-{width}.png')
    go('compare=2612.20826,2612.24836&v=1,1')
    expect(find('.independent')).to_contain_text('native KV')
    expect(find('.independent')).to_contain_text('RMBench')
    capture('compare')
    find('.independent summary').first.click()
    expect(find('.independent details[open] p')).to_be_visible()
    expect(find('.independent details[open]')).to_contain_text('部分报告转述')
    go('paper=2612.29375&v=1')
    tech = find('.line').filter(has=page.get_by_role('heading',name='技术方法', exact=True))
    expect(tech.locator('.entry')).to_have_count(4)
    tech.locator('.entries summary').first.click()
    expect(tech.locator('.entry').last).to_be_visible()
    assert tech.locator('a[href^="https://arxiv.org/html/2612.29375v1#"]').count()
    capture('methods')
    result = find('.line').filter(has=page.get_by_role('heading',name='实验结果', exact=True))
    expect(result.locator('.entry')).to_have_count(4)
    result.locator('.entries > summary').first.click()
    result.locator('.experiment').first.locator('..').locator('summary').first.click()
    expect(result.locator('.experiment').first).to_be_visible()
    expect(result.locator('.experiment').first).to_contain_text('RoboLab-120')
    result.evaluate("(e)=>e.scrollIntoView({block:'start'})")
    capture('results')
    go('paper=2612.24836&v=1')
    expect(tech.locator('.entry')).to_have_count(5)
    expect(result.locator('.entry')).to_have_count(4)
    expect(tech.locator('.entry-ref a')).to_have_count(0)
    go('paper=2612.18383')
    expect(result.locator('.entry')).to_have_count(7)
    expect(find('.matrix')).to_contain_text('Stage 1')
    go('paper=2612.37737')
    expect(find('.record')).to_contain_text('双栏目')
    expect(find('.matrix')).to_contain_text('核心思路')
    go('paper=2612.30074')
    find('.issue summary').click()
    expect(find('.issue')).to_contain_text('仅据摘要')
    expect(find('.issue')).to_contain_text('2026-12-22')
    capture('issue')
    go('discover=')
    expect(find('.section')).to_have_count(6)
    expect(find('.section blockquote')).to_have_count(18)
    capture('discover')
    go('calendar=2026-12-21')
    expect(find('.coverage')).to_contain_text('自然周')
    find('.weekly-filters a').nth(1).click()
    assert 'calendar=' in page.url
    page.reload()
    expect(find('.coverage')).to_contain_text('414')
    capture('calendar')
    go('auto=')
    expect(find('.pair')).to_have_count(11)
    find('.pair .compare').first.click()
    expect(find('.independent')).to_be_visible()
    assert not errors, errors
    print(width,'passed',flush=True)
    page.close()


if __name__=='__main__':
    assert urlsplit(argv[1]).hostname in ('localhost','127.0.0.1')
    output = Path(argv[2]) if len(argv)>2 else None
    if output:
        output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=which('chromium'))
        for w in (1440,390,320,768,1024,1280,1680):
            check(browser.new_page(viewport=dict(width=w,height=920),has_touch=w<900),argv[1],w,output)
        browser.close()
