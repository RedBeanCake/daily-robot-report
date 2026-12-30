def exercise(page, base):
    """Exercise the WAM reader in a fresh Playwright context without opening external sources."""
    from urllib.parse import urlsplit
    failures = []
    page.on("pageerror", lambda e: failures.append(str(e)))
    page.set_default_timeout(30000)
    webkit = page.context.browser and page.context.browser.browser_type.name == "webkit"
    first = lambda selector: page.locator(selector).first
    def wait(selector):
        first(selector).wait_for(state="visible")
        assert first("#desk").evaluate("d=>d.hidden||d.scrollWidth<=d.clientWidth+1"), (page.url, selector)
    def click(selector, target):
        # Browsers that cap history mutations per 30 s need human-paced navigation
        # when exercising dozens of independent state transitions in one document.
        if webkit:
            page.wait_for_timeout(1150)
        first(selector).click()
        wait(target)
    def back(target):
        page.evaluate("history.back()")
        wait(target)
    def restore_y(y):
        page.wait_for_function("y=>Math.abs(document.querySelector('#desk').scrollTop-y)<8", arg=y)
    tab = lambda name: '.w-tabs a[href="#map/wam/' + name + '"]'
    modal = "#wamEvidence[open]"
    matrix = ".w-matrix"
    page.goto(base + "#map/wam", wait_until="domcontentloaded")
    wait(".w-chapter")
    assert urlsplit(page.url).fragment == "map/wam/survey"
    chapters = page.locator(".w-chapter").count()
    assert chapters > 1 and page.locator(".w-diagram").count()
    click(".w-preface a", ".w-reading")
    page.wait_for_function("()=>location.hash.includes('id=reading') && document.querySelector('#desk').scrollTop>500")
    page.wait_for_function("()=>history.state?.desk>500")
    y = first("#desk").evaluate("d=>d.scrollTop")
    page.reload(wait_until="domcontentloaded")
    wait(".w-reading")
    restore_y(y)
    back(".w-chapter")
    restore_y(0)
    page.evaluate("history.forward()")
    restore_y(y)
    click(tab("survey"), ".w-chapter")
    page.wait_for_function("()=>location.hash.endsWith('/survey')")
    restore_y(0)
    click(".w-chapter details summary", ".w-chapter details[open] .w-marker")
    click(".w-chapter details[open] .w-marker", modal)
    click("#wSources", modal+" .w-source a")
    assert first(modal+" .w-source a").get_attribute("href").startswith(("https://arxiv.org/html/", "https://arxiv.org/pdf/"))
    page.keyboard.press("Escape")
    first(modal).wait_for(state="hidden")
    click(".w-chapter .w-next a[href*='route=']", "#wRoute")
    assert first("#wRoute").input_value()
    click("#wReset", matrix)
    assert first("#wRoute").input_value()==""
    n = page.locator(matrix+" tbody tr").count()
    assert n>2
    import json
    from pathlib import Path
    papers=json.loads((Path(__file__).resolve().parents[1]/'preview/wam.json').read_text())['papers']
    recorded={k for p in papers for e in p['evidence'] for state in ('yes','no','nr','na') for k in e.get(state,[])}
    assert set(page.locator('#wField option').evaluate_all("opts=>opts.map(o=>o.value)"))==recorded
    summary=f"全景收录 {len({p['ax'] for p in papers})} 个论文版本（去重） · 矩阵 {len(papers)} 项方法及变体"
    assert summary in first('.w-mast').inner_text()
    click("#wJump", matrix)
    assert first(".w-scroll").bounding_box()["y"]<260
    # The label in each cell must match its own five-way evidence state.
    counts = {}
    for status, label in (("yes","已确认"),("no","明确没有"),("nr","未报告"),("na","不适用"),("unknown","待核实")):
        first("#wField").select_option("grad")
        first("#wState").select_option(status)
        selector = matrix + ' [data-field="grad"].w-'+status
        click("#wApply",selector)
        counts[status]=page.locator(selector).count()
        assert counts[status] == page.locator(matrix+" tbody tr").count()
        click(selector,modal+" .w-match")
        assert label in first(".w-match b").inner_text()
        assert bool(page.locator(".w-match .w-source a").count()) == (status!="unknown")
        click("#wClose",matrix)
        first(modal).wait_for(state="hidden")
        click("#wReset",".w-samples a")
    assert sum(counts.values())==n
    for attr in ("dual", "grad"):
        first("#wField").select_option(attr)
        first("#wState").select_option("yes")
        click("#wApply",matrix+f' [data-field="{attr}"].w-yes')
    joined=page.locator(matrix+" tbody tr").count()
    assert 0<joined<=counts["yes"]
    assert page.locator(matrix+' [data-field="dual"].w-yes').count()==joined
    click("#wReset",".w-samples a")
    click('.w-axis a[href*="axis=coupling"]',matrix+' [data-field="grad"]')
    x=first(".w-scroll").evaluate("el=>{el.scrollLeft=600;return el.scrollLeft}")
    if page.viewport_size and page.viewport_size["width"]==390:
        assert x>0
    if x:
        page.wait_for_function("()=>history.state?.wam?.scrolls?.[0]?.[0]>0")
        page.reload(wait_until="domcontentloaded")
        wait(matrix)
        page.wait_for_function("x=>Math.abs(document.querySelector('.w-scroll').scrollLeft-x)<4",arg=x)
    # Follow a real L2 entry without ever requesting a PDF; browser Back must
    # reopen the exact evidence panel and retain the table's horizontal offset.
    method=first(matrix+' .w-l2').evaluate("a=>a.closest('.w-identity').querySelector('[data-method]').dataset.method")
    click(matrix+f' .w-marker[data-method="{method}"]',modal)
    click(modal+" .w-l2",".w-paper-back")
    assert page.locator('#libraryMode.active').count()
    click(".w-paper-back",modal)
    assert page.locator('#atlas.active').count()
    assert first(modal).get_attribute("data-method")==method
    click("#wClose",matrix)
    first(modal).wait_for(state="hidden")
    for slug in ("fastwam","dreamzero"):
        item=matrix+f' [data-add="{slug}"]'
        click(item,item+'[aria-pressed="true"]')
    click("#wCompareLink",".w-compare")
    assert page.locator(".w-compare .w-identity").count()==2
    click(".w-diff summary",".w-diff[open] .w-field")
    click(".w-diff[open] .w-field",modal+" .w-match")
    click("#wClose",".w-compare")
    first("#wPick").select_option("wmh")
    wait('.w-compare [data-add="wmh"]')
    click("#wClear","#wPick")
    first(".w-compare").wait_for(state="hidden")
    click('.w-modes a[href*="evolution"]',".w-edge")
    first("#wNode").select_option(index=1)
    wait(".w-focus")
    click('.w-modes a[href*="questions"]',".w-question")
    click(".w-question a[href*='/insights']", ".w-insight")
    insights=page.locator(".w-insight").count()
    assert insights and page.locator(".w-insight .w-pair").count()==insights
    for side in ("first", "last"):
        click(f".w-insight .w-pair>div:{side}-child .w-marker",modal)
        click("#wClose",".w-insight")
        first(modal).wait_for(state="hidden")
    click(tab("weekly"),".issueLink")
    click(".issueLink[href^='#map/weekly/']", ".w9 table")
    click(".w9 a[href='#map/weekly']", ".weekly-note")
    assert page.locator(".weekly-note").count()==20
    click(".weekly-note a[href='#map/wam/weekly']", ".w-weekly")
    click(".issueLink[href^='#map/wam/']", ".wrap.prose")
    click(".wrap.prose a[href='#map/wam/weekly']",".issueLink")
    click(".w-mast a",".topicRow")
    click('.topicRow[href="#map/wam"]',".w-weekly .issueLink")
    page.goto(base+'#map/wam/explore?route=joint&axis=coupling')
    wait(".w-samples a")
    click('.w-samples a[href*="dual"]','.w-samples a[title]')
    shared=page.url
    def check_filters():
        page.wait_for_function("()=>document.querySelectorAll('.w-samples a[title]').length===2")
        assert "route=joint" in page.url and first('#wRoute').input_value()=='joint'
        assert 'axis=coupling' in page.url
        assert page.locator('.w-matrix tbody tr').count() and page.locator('.w-matrix tbody tr').count()==page.locator('.w-matrix tbody tr:has(.w-yes[data-field=dual]):has(.w-yes[data-field=grad])').count()
    check_filters()
    page.reload(wait_until='domcontentloaded')
    check_filters()
    back('.w-samples a[href*="dual"]')
    assert first('#wRoute').input_value()=='joint'
    page.goto(shared)
    check_filters()
    page.goto(base+'#map/wam/explore?filters=intervention:yes')
    wait('.w-matrix [data-method=ology]')
    page.goto(base+'#map/wam/survey?id=bridge')
    bridge='[data-chapter="bridge"]'
    wait(bridge)
    click(bridge+' a[href*="paper=planmix"]',modal)
    assert '2612.30380v1' in page.locator(modal).inner_text()
    back(bridge)
    assert 'id=bridge' in page.url
    page.goto(base+'#map/wam/explore?paper=streaming')
    wait(modal)
    click(modal+' a[href*="action/explore?paper=streaming"]',modal)
    page.wait_for_function("()=>location.hash.startsWith('#map/action')&&document.querySelector('.w-mast h1')?.textContent.includes('闭环')")
    assert page.locator('#atlas.active').count() and not page.locator('#libraryMode.active').count()
    assert '2609.28927v1' in page.locator(modal).inner_text()
    page.goto(base+'#map')
    wait('.topicRow')
    card=first('[data-atlas=wam]').inner_text()
    assert '近期索引' in card and summary in card
    enabled=page.locator('[data-atlas]').evaluate_all('a=>a.map(x=>x.dataset.atlas)')
    assert len(enabled)==20 and len(set(enabled))==20
    assert page.locator('.map-group').count()==4
    click('.entry[href$="id=mission"]','[data-chapter=mission]')
    click('.w-essay a[href*="explore?paper="]',modal+' .w-source a')
    back('[data-chapter=mission]')
    back('.topicRow')
    click('.entry[href$="id=capacity"]','[data-chapter=capacity]')
    click('.w-essay a[href*="explore?paper="]',modal+' .w-source a')
    back('[data-chapter=capacity]')
    for k in enabled:
        page.goto(base+'#map/'+k+'/survey')
        wait('.w-survey .w-diagram')
        assert urlsplit(page.url).fragment=='map/'+k+'/survey'
        click('.w-next a[href$="id=physics"]','[data-chapter="physics"]')
        assert page.locator('.w-chapter').count()==8
        click('.w-essay a[href*="explore?paper="]',modal+' .w-source a')
        back('[data-chapter="physics"]')
        back('.w-survey .w-diagram')
        click('.w-tabs a[href$="/explore"]',matrix)
        click('.w-sets summary','.w-sets[open] .w-recommend')
        click('.w-sets .w-recommend','.w-context')
        wait('.w-compare .w-identity')
        assert page.locator('.w-context .w-marker').count()>=2
        assert not first('.w-rest').evaluate('e=>e.open')
        click('.w-rest summary','.w-rest[open] .w-field')
        back(matrix)
        click('.w-samples a','.w-samples a[title]')
        assert page.locator('.w-samples a[title]').count()>=2
        wait('.w-matrix tbody tr')
        click('.w-matrix [data-method]',modal)
        assert page.locator(modal+' .w-source a').count()
        click('#wClose',matrix)
        click('.w-modes a[href*="evolution"]','.w-edge')
        click('.w-edge a[href*="view=compare"]','.w-compare')
        share=page.url
        assert 'ids=' in share
        page.reload(wait_until='domcontentloaded')
        wait('.w-compare')
        assert page.url==share and page.locator('.w-compare .w-identity').count()==2
        click('.w-tabs a[href$="/insights"]','.w-insight')
        assert page.locator('.w-insight').count()>=3
        click('.w-tabs a[href$="/weekly"]','.w-weekly #recent')
        page.goto(base+'#map/'+k)
        wait('.w-weekly #recent')
        assert urlsplit(page.url).fragment=='map/'+k+'/weekly'
        # Avoid WebKit history rate limits shared by all views in this document.
        if webkit:page.reload(wait_until='domcontentloaded')
    page.goto(base+'#daily')
    wait('.story')
    for theme in ('qin','anpu-reading'):
        page.locator(f'[data-quick-theme="{theme}"]:visible').first.click()
        page.wait_for_selector(f'body[data-active-theme="{theme}"]')
    assert not failures,failures
    return {"topics":enabled,"chapters":chapters,"methods":n,"grad":counts,"dual_grad":joined,"l2":method,"insights":insights}
