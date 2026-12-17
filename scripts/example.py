"""Runnable tiny example. Adapt the field, policy and output projection for each job."""
import json
import tempfile
from pathlib import Path
from cleaning import cell, rows, products, check, fingerprint


def run(source, out):
    events = [cell(r, r['sample'], 'v', rule='U1', unit=r['unit'], target_unit='mg/L',
                   marks={'ND':'nd'}, scale={'mg/L':'1','µg/L':'0.001'}.get(r['unit']),
                   high='12.554',digits=2) for r in rows(source,sep=',')]
    clean, ledger, report = products(events)
    result = dict(case_id='example',status='success',cleaned_table=clean,change_log=ledger,
                  quality_report=report,inputs=fingerprint([source]))
    path=out/'result.json'
    path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    problems=check(result,required=['case_id','status','cleaned_table','quality_report','change_log'],
                   files=[path],counts=[(len(clean),report['v']['total'])],events=events)
    if problems:
        raise ValueError(problems)
    return result


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp)
        (p/'source.csv').write_text('sample,v,unit\nX,12555,µg/L\nY,ND,mg/L\nZ,0,mg/L\n',encoding='utf8')
        print(json.dumps(run(p/'source.csv',p),ensure_ascii=False))
