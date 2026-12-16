"""Click the actual reader tabs against a locally prepared historical site."""
import sys
from shutil import which

from playwright.sync_api import expect, sync_playwright


def check(page, url, source):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.goto(url, wait_until="networkidle")
    article = page.locator("article")
    tab = article.get_by_role("button", name="论文信息", exact=True)
    tab.click()
    expect(article).to_contain_text("来源 · ")
    expect(article).to_contain_text("论文标识 · ")
    expect(article).to_contain_text(source)
    article.locator(".tabs button").first.click()
    tab.click()
    expect(article).to_contain_text("原文摘要")
    assert not errors, errors


with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=which("chromium"))
    base = sys.argv[1]
    check(browser.new_page(), base, "arXiv")
    if len(sys.argv) > 2:
        check(browser.new_page(viewport={"width": 390, "height": 844}), base + sys.argv[2], "alphaXiv")
    browser.close()
    print("Paper information and console checks passed")
