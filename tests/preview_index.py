"""Run against a built Preview alongside a local Pages export, without network access."""
from hashlib import sha256
import json
from pathlib import Path
import re
from shutil import which
import subprocess
import sys
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

SOURCE = Path(__file__).resolve().parents[1] / "preview"


def verify_versions(site, index, pack):
    """Independent full-index oracle. Compare IDs and membership, not just totals."""
    topics = json.loads((SOURCE / "topics.json").read_bytes())["topics"]
    groups = {}
    for key, *_ in topics:
        papers = json.loads((SOURCE / (key + ".json")).read_bytes())["papers"]
        groups[key] = [p["ax"] for p in papers if p["role"] == "核心"]
    rows = {d["date"]: json.loads((site / f"library/days/{d['date']}.json").read_bytes())
            for d in index["days"]}
    js = (SOURCE / "membership.js").read_text() + r"""
const {rows,pack,topics,groups}=JSON.parse(require('fs').readFileSync(0,'utf8'));
const pid=p=>p.id+'v'+p.version;
const dates=Object.keys(rows).sort().reverse();
const reference=new Map();
for(const d of dates)for(const p of rows[d]){
  const release=p.archive||p.date;
  if(p.checkVersion||!Number.isSafeInteger(p.version)||p.version<=0||!/^\d{4}\.\d{4,5}$/.test(p.id)||
     p.date!==d||!dates.includes(release)||release<d||(!p.archive&&p.version>1))continue;
  const ax=pid(p),prior=reference.get(ax);
  const l2=typeof p.report==='string'&&p.report.startsWith(ax+'-')&&/^[a-f0-9]{16}\.md$/.test(p.report.slice(ax.length+1));
  if(prior&&(!l2||prior.l2))continue;
  const tags=[p.title,p.title_zh,p.topic,...(p.tags||[])].join(' ');
  const mask=topics.reduce((m,[key,,,,rx],i)=>groups[key].includes(ax)||new RegExp(rx,'i').test(tags)?m|(1<<i):m,0);
  reference.set(ax,{date:d,release,l2,mask});
}
const actual=combineDays(dates,new Map(dates.map(d=>[d,unpackDay(d,pack.pages[d].rows)]))).records;
const ordered=[...reference].sort((a,b)=>b[1].release.localeCompare(a[1].release));
const assert=require('node:assert/strict');
assert.deepEqual([...actual].map(([ax,p])=>[ax,p.date,announced(p),!!p.report,p.mask]),
                 ordered.map(([ax,p])=>[ax,p.date,p.release,p.l2,p.mask]));
const counts=topics.map((_,i)=>ordered.filter(([,p])=>p.mask&(1<<i)).length);
console.log(JSON.stringify({size:actual.size,l2:ordered.filter(([,p])=>p.l2).length,counts}));
"""
    data = dict(rows=rows, pack=pack, topics=topics, groups=groups)
    result = subprocess.run(["node", "-e", js], input=json.dumps(data).encode(),
                            check=True, stdout=subprocess.PIPE)
    print("Exact versions, date, L2, order and every topic bit", result.stdout.decode().strip())
    return json.loads(result.stdout)["counts"]


def simulate(browser, site, scenario):
    index = json.loads((site / "library/index.json").read_bytes())
    release = json.loads((site / "release.json").read_bytes())
    seen, issues, stamps = [], [], []
    page = browser.new_page()
    page.on("pageerror", lambda exc: issues.append(str(exc)))
    day = index["days"][-1]["date"]
    overrides = {}
    for entry in index["days"]:
        key = 'library/days/'+entry['date']+'.json'
        raw = (site / key).read_bytes()
        if entry["date"] == day and scenario in ("increment", "increment-full", "switch", "mismatch"):
            # Keep row count unchanged. A keyword edit must still invalidate this day.
            rows = json.loads(raw)
            for row in rows:
                row["title"] = "World Action Model WAM"
            raw = json.dumps(rows).encode()
            overrides[key] = raw
        if scenario in ("legacy", "stale"):
            entry.pop("day_sha256", None)
        else:
            entry["day_sha256"] = sha256(raw).hexdigest()
    if scenario == "mismatch":
        index["days"][-1]["day_sha256"] = 'f'*64

    def serve(route):
        url = urlsplit(route.request.url)
        path = url.path.lstrip("/")
        if url.hostname != "reader.invalid" or '..' in path:
            issues.append(path)
            return route.abort()
        if path.startswith("library/days/"):
            seen.append(path)
        if path == "release.json":
            switched = scenario == "switch" and bool(stamps)
            stamps.append(switched)
            return route.fulfill(json={"sha256": "e"*64} if switched or scenario=="stale" else release)
        if path == "library/index.json":
            if scenario == "switch" and len(stamps)<2:
                return route.fulfill(path=site / path)
            return route.fulfill(json=index)
        if path in overrides:
            return route.fulfill(body=overrides[path], content_type="application/json")
        if path == "preview/map-index.json":
            if scenario in ("missing","increment-full"):
                return route.fulfill(status=404)
            if scenario == "network":
                return route.abort()
            if scenario == "corrupt":
                return route.fulfill(json={"pages":{}, "patterns":[]})
        return route.fulfill(path=site / (path+"index.html" if path.endswith("/") else path))

    page.route("**/*", serve)
    page.goto("https://reader.invalid/preview/#map")
    page.locator('.topicRow').first.wait_for()
    if scenario == 'mismatch':
        page.get_by_text("近期索引暂不可用", exact=False).wait_for()
        assert not page.locator(".topicRow em").first.inner_text()
        assert page.locator('.topicRow').count()==20
        page.close()
        return
    page.locator('#recentPicks a').first.wait_for(timeout=8000)
    counts = [int(re.search(r'\d+', s)[0]) for s in page.locator('.topicRow em').all_inner_texts()]
    links = page.locator('#recentPicks a').evaluate_all("as=>as.map(a=>a.hash)")
    assert len(links)==5 and len(counts)==20 and not issues, (scenario, issues)
    total = len(index['days'])
    if scenario in ("normal","legacy","increment"):
        assert len(set(seen)) < total, (scenario, seen)
    else:
        assert len(set(seen))==total, (scenario, seen)
    print(scenario, len(set(seen)), "distinct day files")
    page.close()
    return counts, links


if __name__ == "__main__":
    site = Path(sys.argv[1]).resolve()
    expected = verify_versions(site, json.loads((site/"library/index.json").read_bytes()),
                               json.loads((site/"preview/map-index.json").read_bytes()))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=which("chromium") or which("google-chrome"))
        normal = simulate(browser,site,"normal")
        assert normal[0] == expected
        for scenario in ("legacy", "missing", "stale", "corrupt", "network"):
            assert simulate(browser,site,scenario)==normal, scenario
        changed = simulate(browser,site,"increment")
        assert changed != normal
        assert simulate(browser,site,"increment-full")==changed
        assert simulate(browser,site,"switch")==changed
        simulate(browser,site,"mismatch")
        browser.close()
