"""Application services shared by CLI, dashboard and worker."""
import json
import os
from pathlib import Path
import re
import subprocess
import time
import uuid
from nightshift_intelligence import Store, merge_config, now, fingerprint
from nightshift_inference import provider

BASE=Path(__file__).resolve().parent
def _under_test():
    """True in `python -m unittest` / pytest / `python test_x.py`: tests never write the real NIE memory (17-12 owner)."""
    import sys
    main = sys.modules.get('__main__'); name = getattr(getattr(main, '__spec__', None), 'name', '') or ''
    return name.startswith(('unittest', 'pytest')) or Path(getattr(main, '__file__', '') or '').name.startswith('test_')

def _data():
    if os.environ.get('NIGHTSHIFT_INTELLIGENCE_DATA'): return Path(os.environ['NIGHTSHIFT_INTELLIGENCE_DATA'])
    real = BASE/'intelligence-data'
    if not _under_test(): return real
    import shutil, tempfile
    tmp = Path(tempfile.mkdtemp(prefix='nie-test-data-'))   # an isolated copy: tests that expect the seed still find it
    if (real/'intelligence.sqlite3').is_file(): shutil.copyfile(real/'intelligence.sqlite3', tmp/'intelligence.sqlite3')
    os.environ['NIGHTSHIFT_INTELLIGENCE_DATA'] = str(tmp)
    return tmp

DATA=_data()
import nightshift_paths
RUNS=nightshift_paths.home()/'Runs'

def store(): return Store(DATA/'intelligence.sqlite3')

def settings(): return merge_config(store().get('settings','global',{}))

def active_run():
    lock=RUNS/'active.lock'
    if not lock.exists(): return None
    try: return json.loads(lock.read_text(encoding='utf-8'))
    except Exception: return {'status':'unknown','reason':'Actieve-runlock niet leesbaar'}

def require_idle():
    if active_run(): raise ValueError('Actieve Night Shift-run of runlock: geen modelbenchmark, load of unload toegestaan')

def latest_run_events(limit=100):
    """Read legacy JSONL too; no migration writes to historical runs."""
    if not RUNS.exists(): return []
    runs=sorted((p for p in RUNS.iterdir() if p.is_dir()),reverse=True)
    for run in runs:
        path=run/'events.jsonl'
        if not path.exists(): continue
        from collections import deque
        with path.open(encoding='utf-8') as f: lines=deque(f,maxlen=limit)
        result=[]
        for line in lines:
            try: result.append(dict(json.loads(line),source_run=run.name))
            except ValueError: pass  # writer may be halfway through last line
        return result
    return []

def command(args,timeout=10):
    try:
        r=subprocess.run(args,capture_output=True,text=True,errors='replace',timeout=timeout,
                         creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        return {'status':'measured' if r.returncode==0 else 'failed','exit':r.returncode,'output':(r.stdout+r.stderr)[-10000:]}
    except Exception as e: return {'status':'unavailable','error':str(e)}

def audit(config=None):
    DATA.mkdir(parents=True,exist_ok=True)
    cfg=merge_config(config or settings()); client=provider(cfg,timeout=8)
    result={'at':now(),'provider':cfg['provider'],'endpoint':cfg['endpoint'],'active_run':active_run(),
            'gpu':command(['nvidia-smi','--query-gpu=name,driver_version,memory.total,memory.free,utilization.gpu,temperature.gpu','--format=csv']),
            'docker':command(['docker','version','--format','{{.Server.Version}}']),
            'wsl':command(['wsl','--status'])}
    for key,fn in [('health',client.health),('models',client.models)]:
        try: result[key]={'status':'measured','data':fn()}
        except Exception as e: result[key]={'status':'failed','error':str(e)}
    if cfg['provider']=='ollama':
        try: result['loaded']={'status':'measured','data':client.loaded()}
        except Exception as e: result['loaded']={'status':'failed','error':str(e)}
    else:
        try: result['adapters']={'status':'measured','data':client.adapters()}
        except Exception as e: result['adapters']={'status':'failed','error':str(e)}
    import shutil
    result['disk_free_bytes']=shutil.disk_usage(DATA).free
    store().put('audit',cfg['provider'],result)
    return result

def smoke_benchmark(config,model):
    """No generated code is executed; narrowly labelled contract probes, not engineering benchmarks."""
    require_idle(); cfg=merge_config(config)
    if cfg.get('adapter'): raise ValueError('Adapterbenchmark vereist eerst lokaal compatibiliteitsbewijs')
    client=provider(cfg,timeout=45)
    cases=[('structured_output','Return exactly a JSON object with ok=true and count=3.',lambda d:d=={'ok':True,'count':3}),
           ('tool_schema_recovery','A previous action failed: edit needs path. Return JSON only: action=read, path=src/main.py. Do not execute anything.',lambda d:d=={'action':'read','path':'src/main.py'})]
    result={'id':str(uuid.uuid4()),'at':now(),'scope':'contract probes; NOT engineering quality or native tool calling',
            'provider':cfg['provider'],'model':model,'adapter':None,'context_requested':4096,
            'sampling':{'temperature':0,'max_tokens':128},'cases':[]}
    for name,prompt,validator in cases:
        require_idle(); t=time.monotonic(); first=None; output=''; final={}; error=None
        try:
            for item in client.stream({'model':model,'messages':[{'role':'user','content':prompt}],
                                     'format':'json','think':False,'options':{'num_ctx':4096,'num_predict':128,'temperature':0}}):
                delta=(item.get('message') or {}).get('content','')
                if delta and first is None: first=time.monotonic()-t
                output+=delta
                if len(output)>20000: raise ValueError('Outputlimiet overschreden')
                if item.get('done'): final=item
            passed=validator(json.loads(output))
        except Exception as e: passed=False; error=str(e)
        result['cases'].append({'name':name,'passed':passed,'error':error,'output':output[:2000],
            'seconds':time.monotonic()-t,'first_token_seconds':first,'input_tokens':final.get('prompt_eval_count'),
            'output_tokens':final.get('eval_count')})
    result['pass_rate']=sum(c['passed'] for c in result['cases'])/len(cases)
    store().put('benchmark',result['id'],result); store().emit('BENCHMARK_COMPLETED',benchmark_id=result['id'],pass_rate=result['pass_rate'])
    return result

SECRET=re.compile(r'(?i)(?:api[_-]?key|password|secret|token)\s*[:=]\s*["\']?[^\s,"\']+|\b(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{12,})')
EMAIL=re.compile(r'\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b')

def export_dataset(candidates,destination):
    """Only individually approved, evidence-backed examples; group split prevents run leakage."""
    seen=set(); accepted=[]; rejected=[]
    for item in candidates:
        if item.get('approved') is not True or item.get('verified') is not True or not item.get('evidence'):
            rejected.append({'id':item.get('id'),'reason':'Geen goedkeuring of verificatiebewijs'}); continue
        content=json.dumps(item.get('messages',[]),ensure_ascii=False)
        if not item.get('messages') or SECRET.search(content):
            rejected.append({'id':item.get('id'),'reason':'Leeg voorbeeld of mogelijk geheim; handmatige controle vereist'}); continue
        content=EMAIL.sub('[EMAIL]',content)
        key=fingerprint(content)
        if key in seen: continue
        seen.add(key)
        group=item.get('project_id') or item.get('run_id')
        if not group: rejected.append({'id':item.get('id'),'reason':'Project/run-groep ontbreekt'}); continue
        bucket=int(fingerprint(group)[:8],16)%10
        accepted.append({'id':key,'messages':json.loads(content),'split':'test' if bucket==0 else 'validation' if bucket==1 else 'train',
                         'evidence':item['evidence'],'source_group':group})
    dest=Path(destination)
    with dest.open('x',encoding='utf-8') as f:
        for item in accepted: f.write(json.dumps(item,ensure_ascii=False)+'\n')
    return {'exported':len(accepted),'rejected':rejected,'path':str(dest),
            'privacy':'Emailredactie en secretscan zijn heuristieken; menselijke privacycontrole blijft vereist'}

def main():
    import argparse
    parser=argparse.ArgumentParser(); parser.add_argument('action',choices=['audit','search','inspect','benchmark','events','dataset'])
    parser.add_argument('--query',default='Inkling'); parser.add_argument('--model'); parser.add_argument('--file'); parser.add_argument('--output')
    a=parser.parse_args()
    from nightshift_hub import Hub
    if a.action=='audit': result=audit()
    elif a.action=='search': result=Hub().search(a.query)
    elif a.action=='inspect': result=Hub().inspect(a.query)
    elif a.action=='events': result=store().replay()
    elif a.action=='dataset': result=export_dataset(json.loads(Path(a.file).read_text()),a.output)
    else:
        if not a.model: parser.error('--model vereist')
        result=smoke_benchmark(settings(),a.model)
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__': main()
