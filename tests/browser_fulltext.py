"""Offline Playwright regression. Pass the prepared three-day site directory."""
import json
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from shutil import which
from threading import Thread

from playwright.sync_api import expect, sync_playwright


def order(row):
    rt = row["fulltext_rt"]
    r, t = rt["r"], rt["t"]
    group = 2 if rt["excluded"] else int(min(r, t) < 4)
    return group, -r, -t, -(row.get("heat") or 0), -bool(row.get("code"))


def check(browser, root, base):
    rows = [row for day in sorted((root / "library/days").glob("*.json"), reverse=True)
            for row in json.loads(day.read_text()) if row.get("report")]
    assert len(rows) == 145
    expected = [f"{p['id']}v{p['version']}" for p in sorted(rows, key=order)]
    errors, fetched = [], []
    page = browser.new_page(viewport={"width": 1536, "height": 960})
    page.set_default_timeout(5000)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
    page.on("request", lambda r: fetched.append(r.url))
    page.goto(base)
    find = page.locator
    expect(find("#count")).to_have_text("145")
    expect(find("article")).to_contain_text("复评 R")
    assert sum("/reports/" in url for url in fetched) == 1
    while find("#more").count():
        find("#more").click()
    assert find(".item").evaluate_all("nodes=>nodes.map(n=>n.dataset.id)") == expected
    assert page.evaluate("""() => {
      const row=(r,t,extra={})=>({report:'x',fulltext_rt:{r,t,excluded:false,uncertain:false},...extra});
      return [row(5,3),row(4,5),row(4,4),row(5,4),row(5,5),row(6,5,{r:5,t:5})]
        .sort(rank).map(p=>fullRating(p)?.r*10+fullRating(p)?.t||null);
    }""") == [55, 54, 45, 44, 53, None]
    find(".tabs button").last.click()
    expect(find("article")).to_contain_text("L1 初筛")
    find("#date").select_option("2026-12-11")
    expect(find("#count")).to_have_text("40")
    for mode in ("tr", "rt", "heat", "time"):
        find("#sort").select_option(mode)
        assert page.evaluate("filtered.every((p,i)=>!i||rank(filtered[i-1],p)<=0)")
    find("#reset").click()
    expect(find("#sort")).to_have_value("priority")
    find("#search").fill("StateWAM")
    expect(find(".item.active")).to_contain_text("StateWAM")
    find("#bookmark").click()
    url = page.url
    page.reload()
    expect(find("#bookmark")).to_have_attribute("aria-pressed", "true")
    for width, height in ((1536, 960), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        for row in rows:
            if row.get("protocol") != "ohana-v61":
                continue
            page.goto(f"{base}?date={row['date']}&paper={row['id']}v{row['version']}")
            expect(find("article .report h4")).to_have_count(6)
            expect(find("article .report details[open]")).to_have_count(0)
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.goto(url)
        expect(find("article")).to_contain_text("StateWAM")
        if len(sys.argv) > 2:
            page.screenshot(path=Path(sys.argv[2]) / f"reader-{width}.png")
    assert not errors, errors
    print("OK: 145 reports, ranking, filters, links, bookmarks, desktop/mobile.",
          "V6.1 reports:", sum(p.get("protocol") == "ohana-v61" for p in rows))


if __name__ == "__main__":
    site = Path(sys.argv[1])
    handler = partial(SimpleHTTPRequestHandler, directory=str(site))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        check(pw.chromium.launch(executable_path=which("chromium")), site,
              f"http://127.0.0.1:{server.server_port}/")
