"""Optional Playwright regression against local snapshots, never an online site."""
from pathlib import Path
from shutil import which
from sys import argv
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def check(browser, base, output):
    def page_at(width, height):
        page = browser.new_page(viewport={"width": width, "height": height})
        page.set_default_timeout(5000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda r: requests.append(r.url))
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
        page.goto(base)
        return page

    errors, requests = [], []
    desktop = page_at(1536, 960)
    find = desktop.locator
    expect(find(".item.active")).to_have_count(1)
    expect(find("#count")).to_have_text("30")
    find("#date").select_option("2026-12-11")
    expect(find("article")).to_contain_text("V2")
    find("#date").select_option("2026-12-08")
    expect(find("#count")).to_have_text("30")
    find('[data-level="all"]').click()
    expect(find("#count")).to_have_text("263")
    expect(find("article")).to_contain_text("Stage 1 完整分析")
    assert sum("/reports/" in u for u in requests) == 1
    desktop.screenshot(path=output/"desktop.png")
    find('[data-source="hf"]').click()
    expect(find("#list")).to_contain_text("尚未接入")
    expect(find(".item")).to_have_count(0)
    expect(find("article")).not_to_contain_text("JAM")
    find('[data-source="arxiv"]').click()
    expect(find("#count")).to_have_text("263")
    expect(find("#topics button")).to_have_count(6)
    find('[data-topic="多模态模型"]').click()
    assert 0 < int(find("#count").inner_text()) < 263
    expect(find('[data-source="arxiv"]')).to_have_attribute("aria-pressed", "true")
    find('[data-source="all"]').click()
    expect(find('[data-topic="多模态模型"]')).to_have_attribute("aria-pressed", "true")
    find('[data-topic=""]').click()
    expect(find("#count")).to_have_text("263")
    find(".item").nth(1).click()
    expect(find("article h2")).to_contain_text("UniWAVE")
    expect(find("article")).to_contain_text("中文摘要翻译")
    desktop.screenshot(path=output/"uniwave.png")
    assert "paper=2612.11656v1" in desktop.url
    desktop.get_by_role("button", name="完整分析", exact=True).click()
    expect(find("article")).to_contain_text("中文摘要翻译")
    desktop.get_by_role("button", name="论文信息", exact=True).click()
    expect(find("article")).to_contain_text("原文摘要")
    desktop.get_by_role("button", name="L2 阅读报告", exact=True).click()
    find("summary").filter(has_text="Stage 1 完整分析").click()
    expect(find("summary").filter(has_text="中文摘要翻译")).to_be_visible()
    find("#bookmark").click()
    find("#read").click()
    find("#logoUpload").set_input_files({
        "name": "custom.png", "mimeType": "image/png", "buffer": find("#brandMark").screenshot()
    })
    expect(find("#brandMark img")).to_be_visible()
    # A reload starts a fresh in-memory cache. Before it, switching tabs must also reuse a report.
    before = [u for u in requests if "/reports/" in u]
    assert len(before) == len(set(before))
    desktop.reload()
    expect(find("#brandMark img")).to_be_visible()
    find("#removeLogo").click()
    expect(find("#brandMark img")).to_have_count(0)
    expect(find("article h2")).to_contain_text("UniWAVE")
    expect(find("#read")).to_have_text("已读")
    expect(find("#bookmark")).to_have_attribute("aria-pressed", "true")
    find('[data-view="saved"]').click()
    expect(find("#count")).to_have_text("1")
    find('[data-view="all"]').click()
    find('[data-level="l2"]').click()
    expect(find("#count")).to_have_text("30")
    find("#search").fill("temporal supervision for robot control")
    expect(find("article h2")).to_contain_text("JAM:")
    expect(find("#count")).to_have_text("1")
    find("#search").fill("UniWAVE")
    expect(find("article h2")).to_contain_text("UniWAVE")
    find("#search").fill("")
    expect(find("#count")).to_have_text("30")
    find("#tag").select_option("World Action Model")
    assert 0 < int(find("#count").inner_text()) < 30
    find("#tag").select_option("")
    find("#sort").select_option("heat")
    expect(find(".item").first).to_contain_text("JAM")
    find('[data-level="all"]').click()
    find('[data-days="7"]').click()
    expect(find("#count")).to_have_text("600")
    find("#sort").select_option("time")
    expect(find(".item time").first).to_have_attribute("datetime", "2026-12-11")
    find('[data-days="all"]').click()
    expect(find("#count")).to_have_text("600")
    find('[data-days="1"]').click()
    expect(find(".item time").first).to_have_attribute("datetime", "2026-12-11")
    find('[data-days="30"]').click()
    expect(find("#count")).to_have_text("600")
    find('[data-level="l2"]').click()
    for i in range(30):
        find(".item").nth(i).click()
        expect(find("article")).to_contain_text("Stage 1 完整分析")
        assert find("article .report > h5").count() == 12
    after = [u for u in requests if "/reports/" in u][len(before):]
    assert len(after) == len(set(after)) == 30
    mobile = page_at(394, 852)
    mobile.locator("#filter").click()
    mobile.locator("#date").select_option("2026-12-08")
    mobile.locator('[data-level="all"]').click()
    mobile.locator("#close").click()
    expect(mobile.locator("#count")).to_have_text("263")
    mobile.screenshot(path=output/"list.png")
    mobile.locator(".item").nth(1).click()
    expect(mobile.locator("article")).to_contain_text("中文摘要翻译")
    mobile.screenshot(path=output/"reader.png")
    assert mobile.evaluate("document.body.scrollWidth === innerWidth")
    mobile.locator("#back").click()
    expect(mobile.locator("#inbox")).to_be_visible()
    mobile.locator("#filter").click()
    expect(mobile.locator('#filters a[href="history.html"]')).to_be_visible()
    assert all(u.startswith(base) for u in requests), "Unexpected external request"
    assert not errors, errors
    print("OK: legacy, 30 reports, 12 sections, lazy detail, search, ranges, sort, tags, sources, topics, saved/read, link, tabs, local avatar, mobile")


def check_backfill(browser, base, output):
    """The 2026-12-11 backfill snapshot, packaged with prepare_ohana.py."""
    page = browser.new_page(viewport={"width": 1440, "height": 920})
    errors, requests = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda r: requests.append(r.url))
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
    find = page.locator
    page.goto(base)
    expect(find("#count")).to_have_text("10")
    expect(find("#levels span")).to_have_text(["10", "39", "337"])
    expect(find(".item .title-zh")).to_have_count(10)
    expect(find("article")).to_contain_text("Stage 1 完整分析")
    assert len([u for u in requests if "/reports/" in u]) == 1
    page.screenshot(path=output/"desktop.png")
    for item in find(".item").all():
        item.click()
        expect(item).to_contain_text("L2 全文")
        expect(find("article .meta .badge")).to_have_text("L2 全文")
        expect(find("article .title-zh")).to_have_text(item.locator(".title-zh").inner_text())
        expect(find("article")).to_contain_text("Stage 1 完整分析")
        expect(find("article .meta")).not_to_contain_text("局部恢复")
    find("#date").select_option("2026-12-11")
    expect(find("#levels span")).to_have_text(["10", "39", "99"])
    find("#search").fill("智能体编写的程序")
    expect(find("#count")).to_have_text("1")
    expect(find("article h2")).to_contain_text("CodeScaff")
    find("#bookmark").click()
    find("#read").click()
    url = page.url
    assert "paper=2612.16912v1" in url
    find("#search").fill("")
    expect(find("#count")).to_have_text("10")
    for view in ("saved", "read"):
        expect(find(f'[data-view="{view}"] span')).to_have_text("1")
        find(f'[data-view="{view}"]').click()
        expect(find("article h2")).to_contain_text("CodeScaff")
    page.goto(url)
    expect(find("#count")).to_have_text("39")
    expect(find("#bookmark")).to_have_attribute("aria-pressed", "true")
    expect(find("#read")).to_have_text("已读")
    expect(find(".item .title-zh")).to_have_count(39)
    assert all("L1 · A" in t or "L1 · B" in t for t in find(".item").all_text_contents())
    find('[data-level="l2"]').click()
    find("#search").fill("CodeScaff")
    expect(find("#count")).to_have_text("0")
    find(".widen").click()
    expect(find("#count")).to_have_text("1")
    find("#search").fill("")
    expect(find("#count")).to_have_text("99")
    find("#more").click()
    find(".item").filter(has_text="L1 · D").first.click()
    find("#bookmark").click()
    page.reload()
    expect(find("article .badge")).to_have_text("L1 · D")
    find("#clear").click()
    expect(find("#count")).to_have_text("10")
    find('[data-view="saved"]').click()
    expect(find("#count")).to_have_text("2")
    find("#clear").click()
    expect(find("#count")).to_have_text("10")
    find("#date").select_option("2026-12-10")
    expect(find("article")).to_contain_text("V2")
    page.goto(url.removesuffix("v1"))
    expect(find("article h2")).to_contain_text("CodeScaff")
    assert page.url == url
    page.goto(url.replace("v1", "v99"))
    expect(find("#list")).to_contain_text("该版本不在当前索引中")
    expect(find("article h2")).to_have_count(0)
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(base)
    expect(find("#count")).to_have_text("10")
    page.screenshot(path=output/"mobile.png")
    find(".item").filter(has_text="MiDiVLA").first.click()
    expect(find("article")).to_contain_text("Stage 1 完整分析")
    expect(find("article .title-zh")).to_contain_text("互联网视频")
    page.screenshot(path=output/"reader.png")
    assert page.evaluate("document.body.scrollWidth === innerWidth && document.querySelector('article').scrollWidth <= innerWidth")
    page.reload()
    expect(find("article h2")).to_contain_text("MiDiVLA")
    find("#back").click()
    find("#filter").click()
    find('[data-level="l1"]').click()
    find("#close").click()
    expect(find("#count")).to_have_text("39")
    # Exercise the two reader states not present in the backfill without changing the archive.
    def quality(route):
        response = route.fetch()
        papers = response.json()
        for paper in papers:
            if paper.get("report"):
                paper.update(status="edit_pending", stage2="pending")
                paper["core_incomplete"] = paper["id"] == "2612.16918"
        route.fulfill(response=response, json=papers)

    page.route(base + "library/days/2026-12-11.json", quality)
    page.goto(base)
    expect(find(".item").filter(has_text="L2 全文")).to_have_count(9)
    warning = find(".item").filter(has_text="L2 核心信息不全")
    expect(warning).to_have_count(1)
    warning.click()
    expect(find("article .badge")).to_have_text("L2 核心信息不全")
    assert all(u.startswith(base) for u in requests)
    assert not errors, errors
    print("OK: 10 reports, 39 related, 99 total, bilingual search, bookmarks, read, links, dates, mobile")


if __name__ == "__main__":
    base, output = argv[1:3]
    run = check_backfill if argv[3:] == ["--backfill"] else check
    assert urlsplit(base).hostname in ("localhost", "127.0.0.1") and base.endswith("/")
    Path(output).mkdir(exist_ok=True, parents=True)
    with sync_playwright() as runtime:
        run(runtime.chromium.launch(executable_path=which("chromium")), base, Path(output))
