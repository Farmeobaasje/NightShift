"""Real generated source tested in a no-network, read-only Docker container."""
import json
from pathlib import Path
import subprocess
import time
import uuid
from nightshift_intelligence import now
from nightshift_adaptive import Runtime,identity,SUITE_VERSION,SUITES

TASKS=[
 ('boundary_repair','Implement clamp(value, lower, upper) in solution.py. Clamp inclusively; raise ValueError if lower > upper. Support floats and negative numbers.',
  "from solution import clamp\nassert clamp(3,0,2)==2\nassert clamp(-2,0,2)==0\nassert clamp(.5,-1,1)==.5\nassert clamp(2,2,2)==2\ntry: clamp(0,2,1)\nexcept ValueError: pass\nelse: raise AssertionError('inverted bounds accepted')"),
 ('validation_repair','Implement valid_name(value) in solution.py returning bool. Only strings with trimmed length between 2 and 40 inclusive are valid. Non-string inputs and whitespace-only inputs return False.',
  "from solution import valid_name\nassert valid_name(' Jo ' ) is True\nassert valid_name('x') is False\nassert valid_name(' '*4) is False\nassert valid_name(None) is False\nassert valid_name(123) is False\nassert valid_name('x'*40) is True\nassert valid_name('x'*41) is False"),
 ('state_regression','Implement step(position, velocity, dt) in solution.py. Return a NEW dict with x,y from position plus corresponding velocity times dt. Do not mutate inputs. Reject negative dt with ValueError. Keys x,y always exist.',
  "from solution import step\np={'x':2,'y':-1};v={'x':3,'y':4}\nr=step(p,v,.5)\nassert r=={'x':3.5,'y':1}\nassert p=={'x':2,'y':-1} and v=={'x':3,'y':4}\nassert step(p,v,0)==p and step(p,v,0) is not p\ntry: step(p,v,-1)\nexcept ValueError: pass\nelse: raise AssertionError('negative dt accepted')")
]
JS_TASKS=[
 ('keyboard_state','In solution.mjs export function nextInput(state, key, pressed). Return a NEW object preserving other state fields. Set left for ArrowLeft or a; right for ArrowRight or d; jump for Space or a single space. Use Boolean(pressed). Unknown keys leave values unchanged. Never mutate state.',
  "import {nextInput} from './solution.mjs';import assert from 'node:assert/strict';let s={left:false,right:false,jump:false,score:7};let a=nextInput(s,'ArrowRight',true);assert.equal(a.right,true);assert.equal(s.right,false);assert.equal(a.score,7);assert.equal(nextInput(a,'ArrowRight',false).right,false);assert.equal(nextInput(s,'a',true).left,true);assert.equal(nextInput(s,' ',true).jump,true);assert.deepEqual(nextInput(s,'Escape',true),s);assert.notEqual(nextInput(s,'Escape',true),s);"),
 ('message_validation','In solution.mjs export function validMessage(value). Return boolean. Accept only strings whose trimmed length is 10 through 1500 inclusive; reject every other value. Do not coerce objects or numbers.',
  "import {validMessage} from './solution.mjs';import assert from 'node:assert/strict';assert.equal(validMessage('x'.repeat(10)),true);assert.equal(validMessage('x'.repeat(1500)),true);assert.equal(validMessage('x'.repeat(1501)),false);assert.equal(validMessage('  short  '),false);assert.equal(validMessage(null),false);assert.equal(validMessage(1234567890),false);assert.equal(validMessage('  '+'x'.repeat(10)+'  '),true);"),
 ('frame_update','In solution.mjs export function advance(state, dt). Return NEW state preserving all fields, with x increased by vx*dt and y by vy*dt. Reject non-finite or negative dt using RangeError. Never mutate state.',
  "import {advance} from './solution.mjs';import assert from 'node:assert/strict';let s={x:2,y:3,vx:-4,vy:2,coins:5};assert.deepEqual(advance(s,.5),{x:0,y:4,vx:-4,vy:2,coins:5});assert.equal(s.x,2);assert.notEqual(advance(s,0),s);for(let n of [-1,NaN,Infinity])assert.throws(()=>advance(s,n),RangeError);")
]

def docker_test(source,test,folder,image='python:3.12-slim',stop=lambda:False,domain='python'):
    folder=Path(folder).resolve();folder.mkdir(parents=True,exist_ok=True)
    (folder/('solution.mjs' if domain=='javascript' else 'solution.py')).write_text(source,encoding='utf-8')
    marker='NS_PASS_'+uuid.uuid4().hex
    if domain=='javascript':
        (folder/'verify.mjs').write_text(test+f'\nconsole.log({marker!r});\n',encoding='utf-8')
        command=['node','/bench/verify.mjs']
    else:
        (folder/'verify.py').write_text(test+f'\nprint({marker!r})\n',encoding='utf-8')
        command=['python','-I','-B','-c',"import sys,runpy;sys.path.insert(0,'/bench');runpy.run_path('/bench/verify.py',run_name='__main__')"]
    name='ns-benchmark-'+uuid.uuid4().hex
    args=['docker','run','--rm','--pull','never','--name',name,'--network','none','--read-only',
          '--cap-drop','ALL','--security-opt','no-new-privileges','--pids-limit','32','--memory','256m','--cpus','1',
          '--user','65534:65534','--mount',f'type=bind,source={folder},target=/bench,readonly',
          '--workdir','/bench',image]+command
    # Disk log instead of PIPE prevents untrusted stdout from exhausting host RAM.
    with (folder/'test.log').open('w',encoding='utf-8') as log:
        proc=subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            deadline=time.monotonic()+25
            while proc.poll() is None:
                if stop() or time.monotonic()>deadline or (folder/'test.log').stat().st_size>1024*1024:
                    subprocess.run(['docker','rm','-f',name],capture_output=True,timeout=10,
                                   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    proc.wait(10);return {'passed':False,'error':'Geannuleerd, tijd- of uitvoerlimiet bereikt'}
                time.sleep(.1)
        finally:
            if proc.poll() is None:proc.kill();proc.wait()
    output=(folder/'test.log').read_text(encoding='utf-8',errors='replace')[-10000:]
    return {'passed':proc.returncode==0 and marker in output,'exit':proc.returncode,'output':output}

def run(config,store,folder,stop=lambda:False,progress=lambda text:None,repeats=2,domain='python'):
    from nightshift_activity import benchmark_lease
    with benchmark_lease():
        return _run(config,store,folder,stop,progress,repeats,domain)

def _run(config,store,folder,stop,progress,repeats,domain):
    from nightshift_intelligence_service import require_idle
    require_idle()
    if domain not in SUITES:raise ValueError('Onbekende programmeersuite')
    tasks=JS_TASKS if domain=='javascript' else TASKS
    image='mcr.microsoft.com/playwright:v1.64.1-noble' if domain=='javascript' else 'python:3.12-slim'
    if repeats<2:raise ValueError('Minstens twee herhalingen vereist')
    subprocess.run(['docker','image','inspect',image],check=True,capture_output=True,timeout=15,
                   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    result={'id':uuid.uuid4().hex,'at':now(),'identity':identity(config),'suite':SUITES[domain],
            'repeats':repeats,'complete':False,'cases':[],'scores':{},'winner':None}
    folder=Path(folder)/result['id'];folder.mkdir(parents=True)
    runtime=Runtime(config,folder,stop)
    def save():
        store.put('programming_benchmark',result['id'],result)
        (folder/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    save()
    try:
        for repetition in range(repeats):
            for name,prompt,test in tasks:
                # Alternate order to reduce first-run/cache bias.
                for candidate in (('base','adapter') if repetition%2==0 else ('adapter','base')):
                    require_idle()
                    if stop():raise InterruptedError('Programmeerbenchmark gestopt')
                    progress(f'{name} · {candidate} · herhaling {repetition+1}/{repeats}')
                    output='';started=time.monotonic();case={'task':name,'candidate':candidate,'repetition':repetition,'passed':False}
                    try:
                        payload={'model':'local','messages':[{'role':'user','content':prompt+' Return only JSON {"source":"complete '+domain+' source"}. No explanation. Keep it short.'}],
                                 'format':{'type':'object','properties':{'source':{'type':'string'}},'required':['source'],'additionalProperties':False},
                                 'options':{'num_predict':768,'temperature':0}}
                        for item in runtime.stream(payload,adapter=candidate=='adapter',stop=stop):
                            output+=(item.get('message') or {}).get('content','')
                            if len(output)>20000 or time.monotonic()-started>180:raise TimeoutError('Generatiebudget bereikt')
                        source=json.loads(output)['source']
                        if not isinstance(source,str) or len(source)>16000:raise ValueError('Ongeldige broncode')
                        case.update(docker_test(source,test,folder/f'{name}-{repetition}-{candidate}',image=image,stop=stop,domain=domain))
                        case['source']=source
                    except Exception as e:case['error']=str(e)
                    case['response']=output[-5000:]
                    case['seconds']=time.monotonic()-started;result['cases'].append(case);save()
        for candidate in ('base','adapter'):
            cases=[c for c in result['cases'] if c['candidate']==candidate]
            result['scores'][candidate]={'pass_rate':sum(c['passed'] for c in cases)/len(cases),
                                         'seconds':sum(c['seconds'] for c in cases)/len(cases),'trials':len(cases)}
        a=result['scores']['adapter'];b=result['scores']['base']
        # Prefer base on quality ties: adapter overhead and tiny latency changes are not proven benefits.
        result['winner']='adapter' if a['pass_rate']==1 and a['pass_rate']>b['pass_rate'] else 'base' if b['pass_rate']==1 else None
        result['complete']=True
    finally:
        runtime.close();save()
        store.emit('PROGRAMMING_BENCHMARK_FINISHED',benchmark_id=result['id'],complete=result['complete'],winner=result['winner'])
    return result
