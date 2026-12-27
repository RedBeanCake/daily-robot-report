"""Loopback acceptance of the actual production bundle and fallback paths."""

from pathlib import Path
import shutil
import sys
from playwright.sync_api import sync_playwright

base, folder = sys.argv[1:]
assert base.startswith("http://127.0.0.1:")
with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path=shutil.which("chromium"))
    for width in (390, 1440):
        p = b.new_page(viewport=dict(width=width, height=840))
        p.set_default_timeout(15000)
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        requests = []
        p.on(
            "request",
            lambda r: (
                requests.append(r.url)
                if not r.url.startswith((base, "blob:" + base))
                else None
            ),
        )
        p.goto(base + "?date=2026-12-16&paper=2612.24268v1")
        fig = p.locator('figure[data-code="fig2"] img')
        assert fig.get_attribute("src") is None
        p.locator('figure[data-code="fig2"] .inline-source').click()
        assert fig.evaluate("async e=>{await e.decode();return e.naturalWidth}") > 600
        p.locator(".plate-mode").select_option("text")
        p.goto(base + "?date=2026-12-25&paper=2612.41454v1")
        p.locator("figure.plate a").first.wait_for()
        assert not p.locator(".read-source").is_visible()
        p.locator(".plate-mode").select_option("manual")
        p.locator(".source-tools input").set_input_files(
            Path(folder) / "2612.41454v1.pdf"
        )
        p.locator(".source-tools [role=status]").filter(has_text="已从原文载入").wait_for()
        assert p.locator("figure.plate img").count() == 3
        p.locator("figure.plate img").first.click()
        p.locator("dialog.plate-dialog img").wait_for()
        p.keyboard.press("Escape")
        assert not errors and not requests, (errors, requests)
        p.route("**/illustrations/**", lambda r: r.abort())
        p.goto(base + "?date=2026-12-15&paper=2612.20459v1")
        p.locator(".report p").first.wait_for()
        assert not errors and not requests, (errors, requests)
        p.close()
        print(width, "static, text, local PDF, HD and independent text fallback passed")
    b.close()
