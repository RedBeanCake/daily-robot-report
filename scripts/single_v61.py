"""Three pinned, independent full-paper requests. No editor or production writes."""
import os, sys, json
from pathlib import Path
from dataclasses import replace
from decimal import Decimal
from paper_l2_analysis import V3, PROMPTS, load_prompt
from scripts.library_daily import (hashes, acquire, private_cache, prepare, load_profiles,
    FINAL_PROFILE, MODEL, model_client, ledger, DashScopeL2Backend, analyze, sha,
    safe_to_publish, folded, atomic_json)

IDS = ['2612.12927','2612.11841','2612.13532']
from scripts.protocol61 import SYSTEM, VERSION, inspect
PROMPTS[VERSION] = SYSTEM
PINS = {'2612.12927': '814b65749d5f50a3bf2e2c1e64a064ac30b1e6f435e0eff443dc093eb928e05a', '2612.11841': '269a79ad7259831a66f01db9ade892bb05cddc4ec366a264ae92c9b5d259c41a', '2612.13532': '2b5bc4c43f74a1033b46b418056ea13e7fe855fc414e2ef6d3b0bacfc3ce9503'}
CAP = 32768


def targets():
    rows = json.loads(Path('data/arxiv/2026-12-09.json').read_bytes())['papers']
    for pid in IDS:
        p, = [p for p in rows if p['id']==pid and p['version']==1]
        yield dict(id=pid, version=1, title=p['title'], expected_abstract=p['abstract'],
                   content_hashes=hashes(p), planned_l3=False, parse_selection_reason=VERSION)


def main():
    private = private_cache(Path(os.environ['RUNNER_TEMP'])/'ohana-single')
    data = private/'fetch.json'
    batch = list(targets())
    if sys.argv[1]=='fetch':
        response = acquire(batch,cache_dir=private,require_local_body=True)
        atomic_json(data,response)
        print([(r['id'],r['status']) for r in response['results']])
        return
    if sys.argv[1]!='run':
        raise ValueError()
    out=Path('single-review')
    out.mkdir()
    region,_,profiles=load_profiles(json.loads(FINAL_PROFILE.read_bytes()),models=(MODEL,))
    profile=profiles[MODEL]
    budget=ledger({},Decimal('0.50'),3,CAP*3)
    jobs=[]
    for t,res in zip(batch,json.loads(data.read_bytes())['results'],strict=True):
        pid=t['id']
        try:
            request=replace(prepare(t,res,private),prompt_version=VERSION)
            if request.input_sha256!=PINS[pid]:
                raise ValueError("input mismatch")
            estimate=profile.request_estimate(request.messages(),CAP)
            print(pid,estimate.cost_cny,flush=True)
            jobs.append((estimate.cost_cny,pid,request))
        except Exception as exc:
            atomic_json(out/(pid+'.json'),dict(error=type(exc).__name__,fetch=res['status']))
    secret=os.environ['DASHSCOPE_API_KEY']
    with model_client(region,secret) as client:
        for fee,pid,request in sorted(jobs):
            backend=DashScopeL2Backend(client,profile,budget,CAP,retries=0)
            d=dict(id=pid,projected=str(fee),hashes=request.parse_hashes)
            try:
                reply=backend.generate(request.messages())
                result=inspect(reply.content,request)
                d["diagnostics"]=result["diagnostics"]
                source=result.get('response')
                inputs=json.loads(request.user_message)
                if source and safe_to_publish(source,folded(inputs['paper_markdown']+'\n\n'+inputs['archive_abstract'])) and secret not in json.dumps(source,ensure_ascii=False):
                    d['response']=source
                elif source:
                    d['error']='withheld'
                for k in ('paper','execution','content_status','references_valid','reassessment_valid','prompt_version','prompt_sha256'):
                    d[k]=result.get(k)
            except Exception as exc:
                d['error']=backend.failure or type(exc).__name__
            d.update(attempts=backend.attempts,budget=budget.snapshot())
            atomic_json(out/(pid+'.json'),d)
            print(pid,d.get('content_status'),budget.charged,flush=True)

if __name__=='__main__':
    main()
