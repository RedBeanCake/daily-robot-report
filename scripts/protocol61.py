"""Six visible sections. Only schema paths and constraint names enter diagnostics."""
from copy import deepcopy
import json
from pathlib import Path
from jsonschema import Draft202012Validator
from paper_l2_content import V3_SCHEMA, V3
from paper_l2_analysis import (unique_json_object, finite_float, reject_nonfinite, canonical_json, load_prompt)
from paper_l2_stage1 import check_request
from paper_signal_history import sha

VERSION = 'ohana-v61-brief'
KEYS = ('problem','idea','methods','training','results','inspiration')
SCHEMA = deepcopy(V3_SCHEMA)
for key in ('task','difference'):
    del SCHEMA['$defs'][key]
props = SCHEMA['properties']
props['analysis'].update(required=list(KEYS),properties={
    k:dict(type='array',items={'$ref':'#/$defs/'+('result' if k=='results' else 'statement')},
           minItems=int(k in KEYS[:3])) for k in KEYS})
props['limitations'] = dict(type='array',items={'$ref':'#/$defs/limitation'})
props['missing_information']['properties'] = {k:{'$ref':'#/$defs/missing'} for k in (*KEYS[3:],'limitations')}
props['brief']={'$ref':'#/$defs/statement'}
SCHEMA['required'].append('brief')
VALIDATOR = Draft202012Validator(SCHEMA)
rubric = load_prompt(V3)[0].split('# 与 L1 共用的研究方向和评分依据')[1].split('# 全文阅读报告')[0]
SYSTEM = Path('prompts/ohana-v61.md').read_text().replace('{{L1_RUBRIC}}',rubric).replace('{{SCHEMA}}',canonical_json(SCHEMA))


def inspect(answer, request):
    check_request(request)
    record=dict(paper=request.paper,prompt_version=VERSION,prompt_sha256=sha(SYSTEM.encode()),
                execution='received',content_status='unusable',diagnostics=[],references_valid=None)
    errors=record['diagnostics']
    try:
        data=json.loads(answer,object_pairs_hook=unique_json_object,parse_constant=reject_nonfinite,parse_float=finite_float)
        canonical_json(data).encode()
    except (ValueError,RecursionError,TypeError) as exc:
        errors.append(['root',type(exc).__name__])
        return record
    allowed=set(props)|set(SCHEMA['$defs'])|set(KEYS)|{'text','basis','relevance','inspiration','score','reason','excluded','uncertain','exclusion','uncertainty','status'}
    for err in VALIDATOR.iter_errors(data):
        path='.'.join(str(k) if type(k)==int or k in allowed else '?' for k in err.absolute_path)
        missing=[k for k in err.validator_value if k not in err.instance] if err.validator=='required' else []
        errors.append([path or 'root',err.validator,missing])
    if errors:
        if not isinstance(data,dict) or set(data)-set(props) or not isinstance(data.get('analysis'),dict):
            return record
        def valid(spec,value):
            return VALIDATOR.evolve(schema=spec).is_valid(value)
        kept={}
        for k,spec in props.items():
            if k!='analysis' and k in data and valid(spec,data[k]):
                kept[k]=data[k]
        kept['analysis']={}
        for k,spec in props['analysis']['properties'].items():
            rows=data['analysis'].get(k,[])
            if isinstance(rows,dict):
                rows=[rows]
            if isinstance(rows,list):
                kept['analysis'][k]=[v for v in rows if valid(spec['items'],v)]
        if not any(kept['analysis'].values()):
            return record
        data=kept
    a=data['analysis']
    gaps=data.get('missing_information',{})
    for k in (*KEYS[3:],'limitations'):
        if bool(a.get(k,data.get(k)))==bool(gaps.get(k)):
            errors.append([k,'missing_or_conflicting_status'])
    invalid=[]
    def visit(x,path):
        if isinstance(x,list):
            for n,item in enumerate(x):
                visit(item,f'{path}.{n}')
        elif isinstance(x,dict):
            if set(x.get('block_ids',[]))-request.block_ids:
                invalid.append(path)
            for k,v in x.items():
                visit(v,path+'.'+k)
    visit(data,'root')
    record['references_valid']=not invalid
    for path in invalid:
        errors.append([path,'invalid_reference'])
    if not invalid:
        record.update(response=data,content_status='partial' if errors else 'complete',reassessment_valid='reassessment' in data)
    return record
