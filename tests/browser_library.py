"""Optional Playwright regression against the local H2 + C14 replay, never an online site."""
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
    expect(find("article")).to_contain_text("V2")
    find("#date").select_option("2026-12-08")
    expect(find("#count")).to_have_text("263")
    expect(find("article")).to_contain_text("Stage 1 完整分析")
    assert sum("/reports/" in u for u in requests) == 1
    desktop.screenshot(path=output/"desktop.png")
    find(".item").nth(1).click()
    expect(find("article h2")).to_contain_text("UniWAVE")
    expect(find("article")).to_contain_text("中文摘要翻译")
    find("summary").filter(has_text="Stage 1 完整分析").click()
    expect(find("summary").filter(has_text="中文摘要翻译")).to_be_visible()
    find("#bookmark").click()
    find("#read").click()
    desktop.reload()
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
    expect(find(".item").first).to_contain_text("2026-12-11")
    find('[data-days="30"]').click()
    expect(find("#count")).to_have_text("600")
    find('[data-level="l2"]').click()
    for i in range(30):
        find(".item").nth(i).click()
        expect(find("article")).to_contain_text("Stage 1 完整分析")
        assert find("article .report > h5").count() == 12
    assert sum("/reports/" in u for u in requests) <= 32
    mobile = page_at(394, 852)
    mobile.locator("#filter").click()
    mobile.locator("#date").select_option("2026-12-08")
    mobile.locator("#close").click()
    expect(mobile.locator("#count")).to_have_text("263")
    mobile.screenshot(path=output/"list.png")
    mobile.locator(".item").nth(1).click()
    expect(mobile.locator("article")).to_contain_text("中文摘要翻译")
    mobile.screenshot(path=output/"reader.png")
    assert mobile.evaluate("document.body.scrollWidth === innerWidth")
    mobile.locator("#back").click()
    expect(mobile.locator("#inbox")).to_be_visible()
    expect(mobile.locator('a[href="history.html"]')).to_be_visible()
    assert not errors, errors
    print("OK: legacy, 30 reports, 12 sections, lazy detail, search, ranges, sort, tags, saved/read, link, mobile")


if __name__ == "__main__":
    base, output = argv[1:]
    assert urlsplit(base).hostname in ("localhost", "127.0.0.1") and base.endswith("/")
    Path(output).mkdir(exist_ok=True, parents=True)
    with sync_playwright() as runtime:
        check(runtime.chromium.launch(executable_path=which("chromium")), base, Path(output))
