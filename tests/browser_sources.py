"""Run against the prepared 2026-12-18 snapshot. See docs/source-audit.md."""
from pathlib import Path
from shutil import which
from sys import argv
from playwright.sync_api import sync_playwright, expect


def verify(browser, url, out):
    name = browser.browser_type.name
    page = browser.new_page(viewport={"width": 1500, "height": 980})
    page.set_default_timeout(5000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url, wait_until="networkidle")
    f = page.locator
    counts = f("#sources span")
    f("#libraryMode").click()
    expected = [("64","300"), ("46","113"), ("24","160"), ("8","48"), ("36","186"), ("9","47")]

    for day in range(14, 19):
        f("#date").select_option(f"2026-12-{day}")
        expect(f("#count")).not_to_have_text("…")
        expect(counts.last).to_have_text(["68","92","92","70","47"][day-14])
        print(day, counts.all_text_contents())
    expect(counts).to_have_text(["64","46","160","48","186","47"])
    expect(f("#count")).to_have_text("64")
    page.screenshot(path=out / f"{name}-desktop.png")
    for key, pair in zip(["all","arxiv","fresh","hf","hot","radar"], expected):
        f(f'[data-source="{key}"]').click()
        for level in ["all","l1","l2","brief","all"]:
            f(f'[data-level="{level}"]').click()
            if level in ("all","l2"):
                expect(counts).to_have_text([x[int(level=="all")] for x in expected])
            selected = f(f'[data-level="{level}"] span').inner_text()
            expect(f("#count")).to_have_text(selected)
            if level in ("all","l2"):
                assert selected == pair[int(level=="all")]
    page.screenshot(path=out / f"{name}-radar.png")
    first = f(".item").first.get_attribute("data-id")
    f("#search").fill(first.split("v")[0])
    expect(f("#count")).to_have_text("1")
    f("#bookmark").click()
    f("#read").click()
    for view in ["saved","read","all"]:
        f(f'[data-view="{view}"]').click()
        expect(f("#count")).to_have_text("1")
    link = page.url
    page.goto(link, wait_until="networkidle")
    page.reload(wait_until="networkidle")
    expect(f("#bookmark")).to_have_attribute("aria-pressed","true")
    f('[data-days="7"]').click()
    expect(f("#count")).to_have_text("47")
    f('[data-source="hot"]').click()
    expect(f("#count")).to_have_text("462")
    f('[data-source="all"]').click()
    f('[data-level="all"]').click()
    f('[data-days="all"]').click()
    expect(f("#count")).to_have_text("1547")
    for width in (1440, 1024, 390):
        page.set_viewport_size({"width":width,"height":900})
        if width==390:
            if f("#back").is_visible():
                f("#back").click()
            f("#filter").click()
        assert f("#sources button").evaluate_all("(bs)=>bs.every(b=>b.scrollWidth<=b.clientWidth+1)")
    f("#date").select_option("2026-12-18")
    expect(counts).to_have_text(expected)
    page.screenshot(path=out / f"{name}-mobile.png")
    # Isolate cutoff, null vs zero, late arrivals and repeated heat snapshots.
    synthetic = browser.new_page()
    synthetic.on("pageerror", lambda error: errors.append(str(error)))
    stamp = "2026-12-18T01:00:00+00:00"
    days = ["2026-12-"+d for d in ("18","17","15","12","11")]
    checks = {days[0]: {"hot":"success","hotAt":stamp,"radar":"success","at":stamp},
              days[1]: {"radar":"error"}}
    synthetic.route("**/library/index.json", lambda r:r.fulfill(json={
        "days":[], "external_days":days, "source_checks":checks, "latest_hot_at":stamp}))
    synthetic.route("**/data/legacy-filters.json", lambda r:r.fulfill(json={}))
    def events(route):
        day = route.request.url.split("/")[-1][:10]
        if day.startswith("text-"):
            return route.fulfill(json={})
        rows = []
        for i, source, at in {
            days[0]: [(1,"hot",stamp),(2,"hot",stamp.replace("01:","00:"))],
            days[1]: [(1,"hot",days[1]+"T00:00:00Z")],
            days[2]: [(3,"radar","2026-12-19T00:00:00Z")],
            days[3]: [(1,"radar",stamp)],
            days[4]: [(4,"radar",stamp)]}[day]:
            event = dict(day=day,source=source,position=i,at=at)
            if source=="radar":
                event.update(observations=[[at,0,1,None]])
            rows.append(dict(id=f"2612.0000{i}",version=1,title="Fixture",tags=[],externalOnly=True,
                             discovered=at,textDay=day,event=event))
        route.fulfill(json=rows)
    synthetic.route("**/library/external/*.json",events)
    synthetic.goto(url,wait_until="networkidle")
    g = synthetic.locator
    g('[data-days="1"]').click()
    g('[data-source="radar"]').click()
    expect(g("#count")).to_have_text("2")
    expect(g(".item .hot")).to_have_text(["","评分 0"])
    g('[data-source="hot"]').click()
    expect(g("#count")).to_have_text("1")
    g('[data-source="radar"]').click()
    g("#date").select_option(days[1])
    expect(g("#sourceNote")).to_contain_text("采集失败")
    expect(g("#count")).to_have_text("3")
    expect(g(".item .hot")).to_have_text(["","",""])
    expect(g("#sourceNote")).to_contain_text("补录")
    g('[data-source="fresh"]').click()
    expect(g("#count")).to_have_text("1")  # Only the Hot discovery, no Radar backfill.
    expect(g(".item")).to_have_attribute("data-id","2612.00001v1")
    assert synthetic.evaluate("""() => {
      const end='2026-12-17', at=end+'T22:00:00Z', later='2026-12-18T00:00:00Z';
      const paper={heat:2,signals:{hf_upvotes:{value:1,observed_at:at},
          radar_rating:{value:3,observed_at:later},alphaxiv_rank:{value:4}}};
      historicalSignals(paper,end);
      if(paper.heat!==null||Object.keys(paper.signals).join()!=='hf_upvotes')return false;
      for(const source of ['hf','radar','hot']){
        const row={source,day:end,at:later,rating:4,upvotes:6,version:9,position:1};
        const absent=historicalEvent(row,end);
        if(source==='hot'){
          if(absent||historicalEvent({...row,at},end).position!==1)return false;
          continue;
        }
        if(absent.at||absent.position||absent.version||absent.upvotes||absent.rating)return false;
        const e=historicalEvent({...row,observations:[[later,4,9,1],[at,0,2,null]]},end);
        if(e.at!==at||e.version!==2||e.position!=null||(e.rating??e.upvotes)!==0)return false;
      }
      return true;
    }""")
    assert not errors, errors


if __name__ == "__main__":
    folder = Path(argv[2])
    folder.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        for engine in argv[3:] or ["chromium"]:
            options = {"executable_path": which("chromium")} if engine=="chromium" else {}
            with getattr(pw, engine).launch(**options) as browser:
                verify(browser, argv[1], folder)
