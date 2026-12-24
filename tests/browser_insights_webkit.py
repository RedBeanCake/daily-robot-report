"""Optional WebKitGTK 4.1 check on a prepared Ohana site with research data.

With PyGObject, GTK 3, WebKitGTK 2.40+ (4.1 API) and a display (Xvfb is sufficient):
    python3 tests/browser_insights_webkit.py http://127.0.0.1:9090/ [screenshots/]

This exercises the real desktop engine, including a sweep of narrow CSS
viewports. DOM clicks and input events do not emulate iOS touch events.
"""
import json
from pathlib import Path
import sys
import time
from urllib.parse import urljoin

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GLib, Gtk, WebKit2 as WebKit


def wait(condition):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        if errors:
            raise AssertionError(errors)
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError(f"Timeout at {view.get_uri()} for {description}")


def js(expression):
    result = []

    def done(web, task):
        try:
            result.append(web.evaluate_javascript_finish(task).to_string())
        except GLib.Error as error:
            errors.append(str(error))

    code = f"JSON.stringify(({expression}) ?? null)"
    view.evaluate_javascript(code, -1, None, None, None, done)
    wait(lambda: result)
    return json.loads(result[0])


def expect(expression):
    global description
    description = expression
    wait(lambda: js(f"!!({expression})"))


def click(selector):
    element = f"document.querySelector({json.dumps(selector)})"
    expect(f"{element}?.getClientRects().length")
    js(f"{element}.scrollIntoView({{block:'center'}})")
    expect(f"""[...{element}.getClientRects()].some(r =>
        {element}.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))""")
    js(f"{element}.click()")


def set_input(selector, value, event="change"):
    js(f"""(e => {{ e.value = {json.dumps(value)}; e.dispatchEvent(new Event('{event}',
            {{bubbles:true}})) }})(document.querySelector('{selector}'))""")


def snapshot(label):
    if len(sys.argv) > 2:
        output = Path(sys.argv[2])
        output.mkdir(exist_ok=True, parents=True)
        # Wait for a paint after layout changes. Capture GTK's actual display.
        js("requestAnimationFrame(() => requestAnimationFrame(() => window.painted=true))")
        expect("window.painted")
        js("window.painted=false")
        image = Gdk.pixbuf_get_from_window(window.get_window(), 0, 0,
                                           view.get_allocated_width(), view.get_allocated_height())
        image.savev(str(output / f"{label}-{view.get_allocated_width()}.png"), "png", [], [])


def layout(label):
    overflow = js("""[...document.querySelectorAll(
        'html,body,header,#modes,#digest,.tools,#content,.route,.line,.paper-row,.record,.change,h1'
    )].filter(e => e.clientWidth && e.scrollWidth > e.clientWidth + 1)
      .map(e => [e.id || e.className || e.tagName,e.clientWidth,e.scrollWidth])""")
    snapshot(label)
    assert not overflow, (label, view.get_uri(), overflow)


def sweep(label):
    for width in (1680, 1440, 1280, 1024, 768, 390, 320):
        window.resize(width, 900)
        expect(f"innerWidth === {width}")
        if width > 900:
            expect("""[...document.querySelectorAll('#digest .peek')].some(i => i.naturalWidth &&
              i.getBoundingClientRect().width > 50 && Number(getComputedStyle(i).opacity) > 0)""")
        else:
            expect("!document.querySelector('#digest .peek')")
            expect("document.querySelector('#jump').offsetWidth > 30")
        layout(label)
    print(label, "passed", flush=True)


def check():
    print("WebKitGTK", WebKit.get_major_version(), WebKit.get_minor_version(), flush=True)
    view.load_uri(sys.argv[1])
    expect("document.querySelector('#research:not([hidden])')")
    click("#research")
    expect("document.querySelector('.route .title-link')")
    sweep("topic")
    # Use the compact picker, then verify disclosure and scroll restoration.
    option = js("""document.querySelector('#jump option[value^="?topic="]').value""")
    set_input("#jump", option)
    expect("location.search.startsWith('?topic=')")
    click(".route summary")
    click(".route details .paper-row .title-link")
    expect("document.querySelector('#links')")
    click("#back")
    expect("""document.querySelector('.route details[open] .paper-row')
              && document.querySelector('#digest').scrollTop > 0""")
    layout("expanded")
    click(".route summary")
    js("document.querySelector('#digest').scrollTop=0")
    window.resize(1440, 900)
    expect("innerWidth === 1440")
    for theme in ["off", "anpu-reading", "anpu-immersive", "qin", "mikasa", "stitch"]:
        set_input("#palette", theme)
        expect(f"document.body.dataset.activeTheme === '{theme}'")
        if theme == "off":
            expect("!document.querySelector('.peek')")
        else:
            expect("document.querySelector('.peek')?.naturalWidth > 0")
        layout(theme)

    click('#sections a[href^="?week="]')
    expect("location.search.startsWith('?week=') && document.querySelector('h1')")
    if js("!!document.querySelector('.change details')"):
        click(".change summary")
        expect("document.querySelector('.change details[open]')")
        js("document.querySelector('#digest').scrollTop=0")
    layout("week")
    if js("!!document.querySelector('.weekly-filters a:nth-child(2)')"):
        click(".weekly-filters a:nth-child(2)")
        expect("document.querySelector('.weekly-filters a:nth-child(2)[aria-current]') && document.querySelector('.change')")
        window.resize(320, 900)
        expect("innerWidth === 320")
        layout("week-filter")
        window.resize(1440, 900)
        expect("innerWidth === 1440")
    click('#sections a[href^="?pairs="]')
    click(".pair .compare")
    expect("document.querySelector('.analysis') && document.querySelectorAll('.record').length===2")
    sweep("compare")
    click(".record summary")
    expect("document.querySelector('.record details[open]')")
    layout("evidence")
    click(".heads .title-link")
    expect("document.querySelector('#links')")
    paper = js("new URLSearchParams(location.search).get('paper')")
    layout("paper")
    click("#back")
    expect("document.querySelector('.analysis')")
    set_input("#search", "impossible.000000000", "input")
    expect("!document.querySelector('.paper-row') && document.querySelector('.notice')")
    set_input("#search", paper, "input")
    expect("document.querySelectorAll('.paper-row').length===1")
    layout("search")
    js("window.beforeReload=true")
    view.reload()
    expect("!window.beforeReload && document.querySelector('.paper-row')")
    assert js("document.querySelector('#search').value") == paper
    assert js("document.querySelector('#palette').value") == "stitch"
    click(".paper-row .title-link")
    click('.refs a[href^="./?date="]')
    expect("document.querySelector('article .research-link')")
    snapshot("reader")
    click(".research-link")
    expect("document.querySelector('#links')")
    assert js("new URLSearchParams(location.search).get('paper')") == paper
    view.load_uri(urljoin(view.get_uri(), f"?paper={paper}&v=999999"))
    expect("document.querySelector('#content .notice') && !document.querySelector('.record')")
    layout("missing-version")
    print("Week, history, search, refresh, and reading round trip passed", flush=True)
    view.load_uri(urljoin(view.get_uri(), "?compare=2612.24836,2612.20826&v=1,1"))
    expect("document.querySelector('.independent')?.innerText.includes('native KV')")
    click(".independent summary")
    expect("document.querySelector('.independent details[open] p')")
    sweep("automatic")
    view.load_uri(urljoin(view.get_uri(), "?discover="))
    expect("document.querySelectorAll('.section blockquote').length===18")
    layout("discover")
    view.load_uri(urljoin(view.get_uri(), "?calendar=2026-12-21"))
    expect("document.querySelector('.coverage')?.innerText.includes('414')")
    layout("calendar")
    print("Evidence, discovery and calendar passed", flush=True)


def finished(resource):
    response = resource.get_response()
    if response and response.get_status_code() >= 400:
        errors.append((response.get_status_code(), resource.get_uri()))


if __name__ == "__main__":
    errors, description = [], "loading"
    window = Gtk.Window()
    window.set_default_size(1440, 900)
    view = WebKit.WebView.new_with_context(WebKit.WebContext.new_ephemeral())
    view.connect("resource-load-started", lambda _, resource, __: resource.connect("finished", finished))
    view.connect("web-process-terminated", lambda _, reason: errors.append(str(reason)))
    manager = view.get_user_content_manager()
    manager.connect("script-message-received::error",
                    lambda _, msg: errors.append(msg.get_js_value().to_string()))
    manager.register_script_message_handler("error")
    manager.add_script(WebKit.UserScript.new("""
        (() => {
            const fail = m => window.webkit.messageHandlers.error.postMessage(String(m));
            window.addEventListener('error', e => fail(e.message || e.target.src), true);
            window.addEventListener('unhandledrejection', e => fail(e.reason));
            console.error = (...args) => fail(args.join(' '));
        })()
    """, WebKit.UserContentInjectedFrames.TOP_FRAME, WebKit.UserScriptInjectionTime.START, None, None))
    window.add(view)
    window.show_all()
    try:
        check()
    finally:
        window.destroy()
