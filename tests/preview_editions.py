"""Offline Preview issue regression. Pass a Pages export to compare every rendered paper ID."""
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
import subprocess
import sys

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def read(browser, preview, site=None, fixtures=None):
    """Use the built reader, including issue selection, filters and pending stories."""
    with browser.new_context(service_workers="block") as context:
        errors = []
        page = context.new_page()
        page.set_default_timeout(6000)
        page.on("pageerror", lambda e: errors.append(str(e)))

        def serve(route):
            url = urlsplit(route.request.url)
            key = url.path.lstrip("/")
            if url.hostname != "reader.invalid" or ".." in Path(key).parts:
                errors.append(route.request.url)
                return route.abort()
            if route.request.resource_type == "image":
                return route.fulfill(status=204)
            if fixtures and key in fixtures:
                return route.fulfill(json=fixtures[key])
            if key.startswith("preview/") and preview:
                path = preview / (key[8:] or "index.html")
            elif site:
                path = site / (key or "index.html")
            else:
                path = None
            if path and path.is_file():
                return route.fulfill(path=path)
            errors.append(key)
            return route.abort()

        context.route("**/*", serve)
        page.goto("https://reader.invalid/" + ("preview/" if preview else ""))
        page.wait_for_selector(".issue-group", state="attached")
        dates = page.locator("#issue option").evaluate_all("xs=>xs.map(x=>x.value)")
        assert dates and len(set(dates)) == len(dates)
        results = {}
        for day in dates:
            if page.input_value("#issue") != day:
                page.select_option("#issue", day)
            page.wait_for_function("""d => document.querySelector('.issue-group small')
                ?.textContent.startsWith(d) && !document.querySelector('#jump').textContent.includes('…')""", arg=day)
            assert not errors, errors
            groups = page.evaluate("""() => ['featured','outside'].map(key =>
                Array.from(document.querySelectorAll('#'+key+' .story'),card =>
                    [card.dataset.paper,card.querySelector('.meta').textContent,
                     card.querySelector('.go').textContent]))""")
            ids = [row[0] for group in groups for row in group]
            assert len(ids) == len(set(ids)), (day, ids)
            results[day] = groups
        return results


def examples(browser, preview):
    # A correction can be stored several days before its issue. The later L2
    # belongs to its own day. A repeat in another shard is not a second story.
    storage, recent, edition, later = "2025-12-28", "2025-12-31", "2026-01-01", "2026-01-02"

    def row(label, **values):
        return dict(id=label, title=label, version=2, tags=[], discovered=storage, **values)

    def feed(source, version=2):
        return dict(source=source, day=storage, version=version)

    overlap = row("shared", issueDay=storage, issueEvents=[feed("hf"), feed("hot", 1)])
    added = row("late", issueDay=edition, libraryDay=later, firstVersion=1, issueEvents=[feed("hf")])
    index = dict(days=[dict(date=edition), dict(date=later)], external_days=[storage, recent],
                 issue_days={edition: [storage, recent], later: [recent]})
    data = {
        "library/index.json": index, "data/legacy-filters.json": {},
        f"library/days/{edition}.json": [row("shared", date=edition, report="current.md")],
        f"library/days/{later}.json": [row("late", date=later, report="new.md")],
        f"library/digest/{edition}.json": {}, f"library/digest/{later}.json": {},
        f"library/external/{storage}.json": [
            overlap, added, row("old", issueDay=storage), row("unknown", issueDay=edition, firstVersion=None)],
        f"library/external/{recent}.json": [
            dict(added, issueEvents=[feed("radar")]), row("future", issueDay=later),
            row("unassigned", event=feed("hf"))],
    }
    actual = read(browser, preview, fixtures=data)
    assert list(actual) == [later, edition]
    main, extra = actual[edition]
    assert [r[0] for r in main] == ["shared"] and "HF" in main[0][1] and "alphaXiv" not in main[0][1]
    assert [r[0] for r in extra] == ["late", "unknown"]
    assert all(k in extra[0][1] for k in ("HF", "Radar", "外部首录 v1", "当前展示 v2"))
    assert "首录版本未知" in extra[1][1] and "查看论文信息" in extra[0][2]
    assert actual[later][0][0][0] == "late" and "阅读全文分析" in actual[later][0][0][2]
    assert [r[0] for r in actual[later][1]] == ["future"]
    # An empty explicit index must not silently switch to legacy mode.
    index["issue_days"] = {}
    assert not read(browser, preview, fixtures=data)[edition][1]
    # Only old exports lacking issue_days use the previous day's HF + newly discovered rows.
    del index["issue_days"]
    data[f"library/external/{storage}.json"] = []
    data[f"library/external/{recent}.json"] = [
        row("hf", event=feed("hf")), row("repeat", event=feed("radar")),
        dict(row("fresh", discoveryOnly=True), discovered=recent), row("shared", event=feed("hf"))]
    assert [r[0] for r in read(browser, preview, fixtures=data)[edition][1]] == ["hf", "fresh"]
    # An external-only issue may be newer than every storage day.
    index.update(days=[], issue_days={later: [storage]})
    data[f"library/external/{storage}.json"] = [row("new", issueDay=later)]
    only = read(browser, preview, fixtures=data)
    assert list(only) == [later] and only[later][1][0][0] == "new"
    print("Preview issue regressions passed")


if __name__ == "__main__":
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        preview = Path(temp) / "preview"
        subprocess.run([sys.executable, ROOT / "scripts/build_preview.py", preview], check=True)
        browser = pw.chromium.launch(executable_path=which("chromium") or which("google-chrome"))
        try:
            examples(browser, preview)
            if len(sys.argv) > 1:
                site = Path(sys.argv[1]).resolve()
                expected = read(browser, None, site)
                actual = read(browser, preview, site)
                assert list(expected) == list(actual)
                for day, groups in expected.items():
                    for i, rows in enumerate(groups):
                        left, right = [row[0] for row in rows], [row[0] for row in actual[day][i]]
                        assert left == right, (day, i, set(left)-set(right), set(right)-set(left))
                    print(day, *map(len, groups))
        finally:
            browser.close()
