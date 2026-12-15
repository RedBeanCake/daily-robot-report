"""Local 004-A replay with the historical MiroHand brief. No remote requests."""
import sys
from pathlib import Path
from shutil import which
from playwright.sync_api import sync_playwright, expect

base = "http://127.0.0.1:8654/"
output = Path(sys.argv[1])
with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=which("chromium"))
    errors = []
    page = browser.new_page(viewport={"width": 1500, "height": 990})
    page.on("pageerror", lambda ex: errors.append(str(ex)))
    page.goto(base)
    f = page.locator
    expect(f("#count")).to_have_text("175")
    expect(f('[data-level="l2"]')).to_have_attribute("aria-pressed", "true")
    for source, count in [("hf", 31), ("radar", 104), ("hot", 44)]:
        f(f'[data-source="{source}"]').click()
        expect(f("#count")).to_have_text(str(count))
        expect(f("#sort")).to_have_value("native")
    f("#search").fill("MiroHand")
    expect(f("#count")).to_have_text("1")
    expect(f("article")).to_contain_text("残差适配器")
    f("#bookmark").click()
    f("#search").fill("")
    expect(f("#count")).to_have_text("44")
    f('[data-id="2612.18207v1"]').click()
    expect(f("article")).to_contain_text("残差适配器")
    url = page.url
    assert "date=2026-12-15" in url and "source=hot" in url
    page.screenshot(path=output/"004c-desktop.png")
    page.reload()
    expect(f("#bookmark")).to_contain_text("已收藏")
    expect(f("article")).to_contain_text("残差适配器")
    f("#date").select_option("2026-12-14")
    expect(f("#count")).to_have_text("0")
    f('[data-source="arxiv"]').click()
    f("#search").fill("MiroHand")
    expect(f("article")).to_contain_text("残差适配器")
    f("#reset").click()
    f('[data-level="all"]').click()
    expect(f("#count")).to_have_text("467")
    f("#search").fill("next-action-chunk prediction")
    expect(f('[data-id="2612.07966v1"]')).to_have_count(1)
    f('[data-id="2612.07966v1"]').click()
    expect(f("article")).to_contain_text("暂无中文速览")
    expect(f("article")).not_to_contain_text("L1 初筛")
    mobile = browser.new_page(viewport={"width": 390, "height": 844})
    mobile.on("pageerror", lambda ex: errors.append(str(ex)))
    mobile.goto(url)
    expect(mobile.locator("article")).to_contain_text("残差适配器")
    mobile.screenshot(path=output/"004c-mobile.png")
    assert not errors, errors
    browser.close()
    print("Chromium desktop/mobile passed")
