"""Run with Playwright Chromium + WebKit and Pillow against a prepared site."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from sys import argv
from threading import Thread

from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright


def check(browser, url, out, diagnose):
    name = browser.browser_type.name
    p = browser.new_page(viewport={"width": 1920, "height": 1000})
    p.goto(url, wait_until="networkidle")
    p.wait_for_selector("article h2")
    p.evaluate("document.fonts.ready")
    clip = dict(x=1410, y=215, width=500, height=680)

    def snap(label):
        return Image.open(BytesIO(p.screenshot(clip=clip, path=out/f"{name}-{label}.png"))).convert("RGB")

    def changed(a, b):
        return sum(ImageChops.difference(a, b).convert("L").histogram()[5:])

    print(name, browser.version, p.eval_on_selector(".peek", """i=>[i.naturalWidth,
        i.offsetWidth,i.offsetHeight,getComputedStyle(i).maskImage]"""))
    p.screenshot(path=out/f"{name}.png")
    on = snap("on")
    # The mirrored ear extends beyond the former portrait crop.
    ear = dict(x=1180, y=700, width=180, height=170)
    def ear_pixels():
        return Image.open(BytesIO(p.screenshot(clip=ear))).convert("RGB")
    ear_on = ear_pixels()
    p.click("#wall")
    off = snap("off")
    visible_ear = changed(ear_on, ear_pixels())
    print(name, "ear", visible_ear)
    if not diagnose:
        assert visible_ear > 4000
    pixels = changed(on, off)
    print(name, "changed", pixels, flush=True)
    p.click("#wall")
    p.wait_for_function("document.querySelector('.peek')?.naturalWidth > 0")
    if diagnose:
        for label, css in {
            "layer": "#reader>.peek{z-index:0}article{position:relative;z-index:1}",
            "content": "#reader>.peek{content:normal}",
            "mask": "#reader>.peek{-webkit-mask-image:none;mask-image:none}",
            "size": "#reader>.peek{width:532px;transform:none;aspect-ratio:auto}",
        }.items():
            style = p.add_style_tag(content=css)
            print(name, label, changed(snap(label), off), flush=True)
            style.evaluate("s=>s.remove()")
    else:
        assert pixels > 50000 and changed(snap("restored"), on) < 500
    p.set_viewport_size({"width": 390, "height": 800})
    p.wait_for_selector(".peek", state="detached")
    p.close()


if __name__ == "__main__":
    output = Path(argv[2])
    output.mkdir(exist_ok=True)
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=argv[1])) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        with sync_playwright() as pw:
            for engine in (pw.chromium, pw.webkit):
                browser = engine.launch()
                check(browser, f"http://127.0.0.1:{server.server_port}/", output, "--diagnose" in argv)
                browser.close()
