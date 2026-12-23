from scripts.external_daily import Account, prepare, Path, time, ext, TemporaryDirectory, datetime, timezone
ids = set("2612.30223 2612.30355 2612.30448 2612.30523 2612.30583 2612.30758 2612.31262 2612.31363 2611.34778 2611.39809".split())
with TemporaryDirectory() as tmp:
    site = Path(tmp)/"site"
    prepare(Path.cwd(), site)
    rows = [x for x in ext.inputs(site,Path("data/external/discovery.json")) if x["id"] in ids]
    assert len(rows)==10 and all(x["action"]=="brief_candidate" for x in rows)
    account=Account(Path(tmp)/'ledger.json',datetime.now(timezone.utc).date().isoformat(),'2',time.monotonic()+1200)
    cache={}
    def save(cache):
        out={}
        for x in rows:
            m=x["external"]["metadata"]
            r=cache.get(ext.binding(m))
            if r:
                out[x['id']]=dict(r, version=m['version'],title=m['title'])
        ext.write_json(Path('comparison.json'),dict(items=out,ledger=account.today))
    print('Verified',len(rows))
    import os
    assert os.environ["MAX_COST"]=="2" and os.environ["WORKERS"]=="1"
    status=ext.generate(rows,ids,Path(tmp),cache,save,account=account)
    save(cache)
    print(status,account.spent())
