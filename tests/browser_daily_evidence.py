"""Playwright smoke checks for a local site built from the Dec 23 library snapshot."""
import argparse
import json
from pathlib import Path
from shutil import which

from playwright.sync_api import expect, sync_playwright


def digest(page, url, width):
    page.goto(url)
    sel = page.locator("#issue")
    expect(sel.locator('option').first).to_be_attached()
    total = 0
    for day in sel.locator("option").all_text_contents():
        if sel.input_value() != day:
            if width < 900:
                page.locator('#quickFilters').click()
            sel.select_option(day)
            if width < 900 and page.locator('#close').is_visible():
                page.locator('#close').click()
        expect(page.locator('#issueDate')).to_have_text(day)
        expect(page.locator('#stories .issue-group').first).to_be_attached(timeout=10000)
        cards = page.locator('#outside .story')
        n = cards.count()
        assert not page.locator('#outside .waiting').count(), day
        bad = cards.evaluate_all("""cs=>cs.filter(c=>{
          const ps=[...c.querySelectorAll('p')].filter(p=>p.querySelector('b'));
          return ps.map(p=>p.querySelector('b').textContent).join()!=='研究问题,核心思路' ||
            ps.some(p=>!p.innerText.slice(4).trim());
        }).map(c=>c.dataset.paper)""")
        assert not bad, (day, bad)
        if day == "2026-12-23":
            assert n == 224
            expect(page.locator('#outside .badge').filter(has_text='仅据摘要')).to_have_count(9)
            cards.locator('.go').first.click()
            expect(page.locator('article .report').first).to_be_visible()
            page.locator('#quick').click()
            expect(cards).to_have_count(n)
        if day == "2026-12-22":
            assert n == 122
        total += n
    print(width, 'external pairs', total, flush=True)


def figures(page, url, site, width):
    checked = opened = 0
    root=site/'illustrations'
    ledger=json.loads((root/'index.json').read_bytes()) if (root/'index.json').exists() else {}
    for path in sorted((site/"library/days").glob('*.json')):
        for row in json.loads(path.read_text()):
            state=ledger.get(row.get("report"),{})
            if not (row.get("plates") or state.get("digest") or state.get("location")):
                continue
            pid = f"{row['id']}v{row['version']}"
            entries=[]
            for key in ('digest','location'):
                if state.get(key):
                    for plate in json.loads((root/(state[key]+'.json')).read_bytes())['plates']:
                        if len(entries)<5 and all(v['code']!=plate['code'] for v in entries):entries.append(plate)
            if not entries and row.get("plates") and not state.get("location"):
                entries=json.loads((site/"library/plates"/(row['report']+'.json')).read_bytes())['plates']
            if not entries:
                continue
            if width == 320 and row['id'] not in ('2612.29375','2612.24836','2612.14078'):
                continue
            page.goto(f'{url}?date={path.stem}&paper={pid}')
            all_figures = page.locator('figure.plate')
            expect(all_figures).to_have_count(len(entries), timeout=6000)
            for v in entries:
                fig = page.locator('figure.plate[data-code="'+v["code"]+'"]')
                assert fig.locator('a').first.get_attribute('href') == f'https://arxiv.org/pdf/{pid}#page={v["page"]}'
                fig.evaluate("e=>e.scrollIntoView({block:'center'})")
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), (pid, width)
                checked += 1
                if v["status"] != "image":
                    expect(fig.locator('img')).to_have_count(0)
                    continue
                fig.locator('img').evaluate('e=>e.decode()')
                fig.locator('.plate-image').click()
                full = page.locator('dialog[open] img')
                expect(full).to_be_visible()
                assert full.evaluate('async e=>{await e.decode();return e.naturalWidth}') == (v['box'][2]-v['box'][0])*(3 if len(v['images'])==1 else 4)
                page.locator('dialog[open] [aria-label="放大"]').click(click_count=2)
                expect(page.locator('.plate-panel.is-big')).to_have_count(1)
                assert page.locator('.plate-panel').evaluate('p=>p.scrollWidth>p.clientWidth')
                page.keyboard.press('Escape')
                expect(page.locator('dialog[open]')).to_have_count(0)
                opened += 1
    assert checked and opened
    print(width, 'placements', checked, 'zoomed', opened, flush=True)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('site', type=Path)
    cli.add_argument('url')
    cli.add_argument('--widths', nargs='+', type=int, default=[1440,390,320])
    args = cli.parse_args()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=which("chromium"))
        for width in args.widths:
            page = browser.new_page(viewport={'width':width,'height':920})
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.on('response', lambda r: errors.append(r.url) if r.status >= 400 else None)
            if width > 320:
                digest(page, args.url, width)
            figures(page, args.url, args.site, width)
            assert not errors, errors
            page.close()
        browser.close()
