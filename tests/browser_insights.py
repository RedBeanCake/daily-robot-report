"""Optional Chromium acceptance on the local Task 005 snapshot, mounted under a path prefix."""
from pathlib import Path
from shutil import which
from sys import argv
from time import perf_counter
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def counts(page, width):
    f = page.locator
    for digest in (True, False):
        if not digest:
            f('#libraryMode').click()
            expect(f('#list .item').first).to_be_visible()
        if width < 900:
            f('#quickFilters' if digest else '#filter').click()
        print('source counts', width, 'digest' if digest else 'library', f('#sources span').all_text_contents())
        for level in (None, 'l2', 'brief', 'l1', 'all'):
            if level:
                f(f'[data-level="{level}"]').click()
            for button in f('#sources button').all():
                n = int(button.locator('span').text_content())
                button.click()
                if digest:
                    expect(f('#stories .story')).to_have_count(n)
                else:
                    expect(f('#count')).to_have_text(str(n))
            f('[data-source="all"]').click()
        if width < 900:
            f('#close').click()


def check(browser, url, out, width):
    mobile = width < 900
    page = browser.new_page(viewport={'width': width, 'height': 900}, has_touch=mobile,
                            permissions=['clipboard-read', 'clipboard-write'])
    errors, files = [], []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda e: errors.append(e.text) if e.type == 'error' else None)
    page.on('response', lambda r: errors.append(r.url) if r.status >= 400 else files.append(r.url))
    page.set_default_timeout(8000)
    f = page.locator

    def press(selector):
        target = f(selector).first
        target.tap() if mobile else target.click()

    def inspect(label):
        overflow = page.evaluate("""[...document.querySelectorAll(
        'html,body,header,#modes,.tools,#digest,#content,.route,.record,.line,.change,.shortcuts,.paper-row,h1'
        )].filter(e=>e.clientWidth && e.scrollWidth>e.clientWidth+1).map(e=>[e.id||e.className,e.scrollWidth,e.clientWidth])""")
        assert not overflow, (label, width, overflow)
        if out and width in (1440, 390):
            page.screenshot(path=out / f'{label}-{width}.png')

    page.goto(url)
    expect(f('#outside .story').first).to_be_attached()
    inspect('digest')
    if width in (1440, 390):
        counts(page, width)
    start = perf_counter()
    press('#research')
    expect(f('#routes')).to_be_visible()
    print(width, 'ready ms', round((perf_counter()-start)*1000), flush=True)
    assert len([u for u in files if '/insights/' in u and u.endswith('.json')]) == 1
    if not mobile:
        page.wait_for_function("document.querySelector('#digest>.peek')?.naturalWidth > 0")
    inspect('topic')
    press('.route summary')
    press('.route details .title-link')
    expect(f('#links')).to_be_attached()
    press('#back')
    expect(f('.route details[open] .paper-row').first).to_be_attached()
    page.goto(url + 'insights.html?compare=2612.32223,2612.36781&v=1,1')
    expect(f('.analysis')).to_contain_text('RoboTwin')
    expect(f('.refs a[href^="https://arxiv.org/html/"]')).to_have_count(2)
    expect(f('.heads .title-link').first).to_contain_text('Mira-Action')
    inspect('compare')
    press('.record summary')
    expect(f('blockquote').first).to_be_visible()
    press('#copy')
    page.wait_for_function("async () => await navigator.clipboard.readText() === location.href")
    f('#palette').select_option('anpu-immersive')
    page.reload()
    expect(f('body')).to_have_attribute('data-active-theme', 'anpu-immersive')
    expect(f('.analysis')).to_be_visible()
    press('.refs a')
    expect(f('article .research-link')).to_be_visible()
    press('#bookmark')
    press('#read')
    press('#share')
    page.wait_for_function("async () => (await navigator.clipboard.readText()).includes('2612.36781v1')")
    page.reload()
    expect(f('#bookmark')).to_have_attribute('aria-pressed', 'true')
    expect(f('#read span')).to_have_text('已读')
    press('article .research-link')
    expect(f('.record')).to_be_visible()
    assert '2612.36781' in page.url
    inspect('paper')
    f('#palette').select_option('off')
    expect(f('.peek')).to_have_count(0)
    f('#palette').select_option('stitch')
    if mobile:
        f('#jump').select_option(f('#jump option[value*="week"]').first.get_attribute('value'))
    else:
        press('#sections a[href*="week"]')
    press('.weekly-filters a:nth-child(2)')
    expect(f('.change').first).to_be_visible()
    inspect('week')
    press('.change summary')
    expect(f('.change details[open]')).to_have_count(1)
    f('#search').fill('A²-JEPA')
    expect(f('.paper-row .title-link').first).to_contain_text('A²-JEPA')
    press('.paper-row .compare')
    f('#search').fill('Res-JEPA')
    press('.paper-row .compare')
    expect(f('.analysis')).to_be_visible()
    assert 'compare=' in page.url
    inspect('chosen')
    page.goto(url + 'insights.html?paper=2612.36781&v=999')
    expect(f('#content .notice')).to_be_visible()
    f('#search').fill('unlikely.zzz-missing')
    expect(f('.paper-row')).to_have_count(0)
    if width == 1440:
        for key in ('2607.27955', '2603.02657', '2609.25031'):
            page.goto(url + 'insights.html?paper=' + key)
            press('.refs a')
            expect(f('article .research-link')).to_be_visible()
            assert key in page.url
    assert not errors, errors
    page.close()


if __name__ == '__main__':
    assert urlsplit(argv[1]).hostname in ('localhost', '127.0.0.1')
    output = Path(argv[2]) if len(argv) > 2 else None
    if output:
        output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=which('chromium'))
        print(browser.version)
        for w in (1440, 390, 1680, 1280, 1024, 768, 320):
            check(browser, argv[1], output, w)
        browser.close()
