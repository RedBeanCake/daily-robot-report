"""Check the prepared 22 Dec snapshot using a local static server URL."""
import sys
from shutil import which
from playwright.sync_api import sync_playwright, expect

with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=which("chromium"))
    for width in (1440, 390):
        page = browser.new_page(viewport={"width": width, "height": 920})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(sys.argv[1])
        f = page.locator
        expect(f("#outside .story")).to_have_count(122)
        expect(f("#outside .waiting .story")).to_have_count(0)
        assert f("#outside .story").evaluate_all("""cards => cards.every(c =>
            Array.from(c.querySelectorAll("p b"), b=>b.textContent).join(",")==="研究问题,核心思路")""")
        expect(f("#outside .badge").filter(has_text="仅据摘要")).to_have_count(5)
        example = f('.story[data-paper="2612.31363"]')
        expect(example.locator("p b")).to_have_text(["研究问题","核心思路"])
        example.locator(".go").click()
        expect(f("article .report p b")).to_have_text(["研究问题","核心思路"])
        f("#quick").click()
        expect(f("#outside .story")).to_have_count(122)
        expect(f("#sources span")).to_have_text(["190", "68", "122", "36", "91", "0"])
        for digest in (True, False):
            if not digest:
                f("#libraryMode").click()
                expect(f("#list .item").first).to_be_visible()
            if width < 900:
                f("#quickFilters" if digest else "#filter").click()
            print(width, digest, f("#sources span").all_text_contents())
            for level in (None, "l2", "brief", "l1", "all"):
                if level:
                    f(f'[data-level="{level}"]').click()
                for button in f("#sources button").all():
                    expected = int(button.locator("span").text_content())
                    button.click()
                    if digest:
                        expect(f("#stories .story")).to_have_count(expected)
                    else:
                        expect(f("#count")).to_have_text(str(expected))
                f('[data-source="all"]').click()
            if width < 900:
                f("#close").click()
        assert not errors, errors
        page.close()
    browser.close()
