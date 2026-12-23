"""Automatic LoRA routing for Night Shift.

Every model request is matched against the enabled LoRA adapters (by task words
in the request and the adapter's task profile). A matching adapter is served by
an owned llama-server on the GPU; otherwise the selected Ollama model answers.
Switching providers unloads the other one so both never compete for VRAM."""
import json
import os
from pathlib import Path
import re
import socket
import secrets
import subprocess
import threading
import time
import urllib.request
from nightshift_intelligence import file_hash, fingerprint, now
from nightshift_inference import LlamaCpp

# Kept for the (optional) programming benchmark module.
SUITE_VERSION='python-repair-v1'
SUITES={'python':SUITE_VERSION,'javascript':'javascript-repair-v1'}
OLLAMA='http://127.0.0.1:11434'
OLLAMA_LIB=Path(os.environ.get('LOCALAPPDATA',''))/'Programs'/'Ollama'/'lib'/'ollama'
DEFAULT_CONTEXT=65536

# Task categories: words that indicate the task in a request.
CATEGORIES={
 'code':['python','javascript','typescript','js','ts','html','css','code','coding','function','functie','bug','fix','refactor',
         'test','tests','pytest','api','class','script','implement','implementeer','error','traceback','exception','component',
         'react','node','sql','json','module','import','compile','lint','regex','backend','frontend','mjs','py','three.js','game'],
 'security':['security','beveiliging','vulnerability','kwetsbaarheid','xss','csrf','injection','auth','authentication','cve',
             'pentest','secure','password','wachtwoord','token','sanitize','encryptie','encryption'],
 'writing':['tekst','copy','copywriting','marketing','tweet','social','blog','seo','schrijf','artikel','slogan','content',
            'nieuwsbrief','headline','kop','advertentie','post','caption'],
 'agent':['tool','tools','mcp','agent','plan','plannen','stappen','shell','terminal','command','commando','workflow','browser'],
}
# Words in an adapter's name/tags that reveal what it was trained for.
ADAPTER_HINTS={'codex':'code','coder':'code','code':'code','coding':'code','swe':'code','dev':'code','python':'code',
               'javascript':'code','opencode':'code','dsh':'code','programming':'code',
               'cyber':'security','security':'security','sec':'security','pentest':'security',
               'tweet':'writing','social':'writing','writer':'writing','writing':'writing','copy':'writing','marketing':'writing',
               'pi':'agent','agent':'agent','agentic':'agent','hermes':'agent','tool':'agent','tools':'agent','omp':'agent','function-calling':'agent'}
MIN_HITS=2

def identity(config):
    keys=('executable_sha256','model_sha256','adapter_sha256','context','scale','runtime_args')
    return fingerprint({k:config.get(k) for k in keys})

def task_type(messages):
    text='\n'.join(str(m.get('content','')) for m in messages[-3:]).lower()
    if any(x in text for x in ('three.js','typescript','.html','screenshot','visueel')):return 'other'
    if any(x in text for x in ('javascript','.js','.mjs')):return 'javascript'
    return 'python' if any(x in text for x in ('.py','python','pytest')) else 'other'

def words(text):
    return set(re.findall(r'[a-z0-9][a-z0-9.+#-]*',str(text).lower()))

def adapter_profile(item):
    """Categories and extra words for one adapter. User-entered 'tasks' wins over guessing."""
    custom=[t.strip().lower() for t in re.split(r'[,;\n]',item.get('tasks') or '') if t.strip()]
    if custom:
        cats=[t for t in custom if t in CATEGORIES];extra=[t for t in custom if t not in CATEGORIES]
        return {'categories':cats,'words':set(extra),'source':'handmatig'}
    card=item.get('profile') or {}
    if card.get('keywords'):  # filed by Codex after installation (nightshift_catalog)
        key={'frontend':'code'}.get(card.get('category'),card.get('category'))
        return {'categories':[key] if key in CATEGORIES else [],'words':{w for k in card['keywords'] for w in words(k)},'source':'codex'}
    name=' '.join(str(item.get(k,'')) for k in ('repo','name'))+' '+' '.join(item.get('tags') or [])
    tokens=set(re.split(r'[^a-z0-9-]+',name.lower()))|set(re.split(r'[^a-z0-9]+',name.lower()))
    cats=sorted({ADAPTER_HINTS[t] for t in tokens if t in ADAPTER_HINTS})
    return {'categories':cats,'words':set(),'source':'naam' if cats else 'onbekend'}

def describe(item):
    p=adapter_profile(item)
    parts=list(p['categories'])+sorted(p['words'])
    return ', '.join(parts) if parts else 'onbekend — vul taken in'

def enabled_adapters(store,config=None):
    """Enabled, existing GGUF adapters in a stable order (their llama-server id)."""
    config=config if config is not None else (store.get('settings','adaptive',{}) or {})
    out=[];seen=set()
    items=store.list('adapter')
    flagged=any('enabled' in a for a in items)
    for a in items:
        sha=a.get('sha256');path=Path(a.get('path',''))
        on=a.get('enabled') if flagged else sha==config.get('adapter_sha256')
        if not on or not sha or sha in seen or path.suffix.lower()!='.gguf' or not path.is_file():continue
        if a.get('load_check')=='failed':continue
        seen.add(sha);out.append(dict(a,label=(a.get('repo','').split('/')[-1] or path.stem)))
    return sorted(out,key=lambda a:a['sha256'])

def score(item,text_words):
    p=adapter_profile(item);hits=set()
    for c in p['categories']:hits|=text_words&set(CATEGORIES.get(c,[]))
    hits|=text_words&p['words']
    return len(hits),sorted(hits)

def choose(config,adapters,text='',has_images=False,prompt_chars=0,main_model='',runtime_running=False,task=None,vision=False,prefer=None,prefer_by='de Codex-werkorder'):
    base={'provider':'ollama','adapter':None,'adapter_id':None,'reason':'Hoofdmodel via Ollama'}
    if isinstance(adapters,list) and adapters and 'sha256' not in adapters[0]:adapters=[]  # legacy benchmark reports
    if config.get('mode')!='automatic':return dict(base,reason='LoRA-modus uit; hoofdmodel via Ollama')
    if not adapters:return dict(base,reason='Geen LoRA ingeschakeld; hoofdmodel via Ollama')
    if not config.get('model_path') or not Path(config['model_path']).is_file():return dict(base,reason='Basismodel (.gguf) voor LoRA niet gevonden')
    if has_images and not vision:return dict(base,reason='Verzoek met afbeeldingen: vision blijft bij het hoofdmodel')
    context=int(config.get('context',DEFAULT_CONTEXT))
    if prompt_chars/3.2+2048>context:return dict(base,reason=f'Prompt te groot voor LoRA-context ({context} tokens)')
    if prefer and prefer!='base':  # chosen for this cycle by the Codex work order or the owner's task table
        hit=next(((i,a) for i,a in enumerate(adapters) if a.get('label')==prefer),None)
        if hit:
            i,a=hit
            return {'provider':'llamacpp','adapter':a['label'],'adapter_id':i,'adapter_sha256':a['sha256'],'reason':f'LoRA {a["label"]} gekozen door {prefer_by}','matched':['codex' if 'Codex' in prefer_by else 'tabel']}
    tw=words(text)
    ranked=sorted(((score(a,tw),i,a) for i,a in enumerate(adapters)),key=lambda r:(-r[0][0],r[1]))
    (hits,matched),idx,best=ranked[0]
    if hits>=MIN_HITS and prefer!='base':  # 'base': Codex explicitly chose no LoRA for this cycle
        return {'provider':'llamacpp','adapter':best['label'],'adapter_id':idx,'adapter_sha256':best['sha256'],
                'reason':f'LoRA {best["label"]} past bij deze taak ({", ".join(matched[:6])})','matched':matched}
    same_base=str(config.get('base_tag','inkling')).lower() in str(main_model).lower()
    if runtime_running and same_base:
        return {'provider':'llamacpp','adapter':None,'adapter_id':None,
                'reason':('Afbeelding via de vision-projector van de al geladen LoRA-server (geen wissel)' if has_images else
                          'Geen passende LoRA; basismodel via de al geladen LoRA-server (zelfde gewichten, geen wissel)')}
    return dict(base,reason='Geen LoRA past bij deze taak; hoofdmodel via Ollama')

def detect_projector(model_path):
    """Vision projector (mmproj) that Ollama stores next to this base model: found via the manifests, no API call."""
    try:
        blob=Path(model_path);blobs=blob.parent;digest=blob.name.replace('sha256-','sha256:',1)
        for man in (m for d in ('manifests','manifests-v2') for m in (blobs.parent/d).rglob('*')):
            if not man.is_file() or man.stat().st_size>65536:continue
            try:layers=json.loads(man.read_text(encoding='utf-8')).get('layers') or []
            except (OSError,ValueError):continue
            if not any(l.get('digest')==digest for l in layers):continue
            for l in layers:
                if str(l.get('mediaType','')).endswith('.projector'):
                    p=blobs/str(l.get('digest','')).replace(':','-',1)
                    if p.is_file():return str(p)
    except OSError:pass
    return ''

def vision_ready(config):
    """True when the LoRA server can be given a projector (setting not switched off, file present)."""
    return config.get('vision',True) is not False and bool(config.get('mmproj')) and Path(config['mmproj']).is_file()

def default_runtime():
    exe=OLLAMA_LIB/'llama-server.exe'
    return str(exe) if exe.is_file() else ''

def validate_files(config):
    for key in ('executable','model_path'):
        if not Path(config.get(key,'')).is_file():raise ValueError(f'{key}: bestand niet gevonden')
    if not 2048<=int(config.get('context',DEFAULT_CONTEXT))<=131072:raise ValueError('Context buiten bereik (2048–131072)')

def ollama_loaded():
    try:
        with urllib.request.urlopen(OLLAMA+'/api/ps',timeout=5) as r:return [m['name'] for m in json.load(r).get('models',[])]
    except Exception:return []

def unload_ollama():
    """Free VRAM held by Ollama models before the LoRA server loads."""
    names=ollama_loaded()
    for name in names:
        try:
            req=urllib.request.Request(OLLAMA+'/api/generate',json.dumps({'model':name,'keep_alive':0}).encode(),{'Content-Type':'application/json'})
            urllib.request.urlopen(req,timeout=60).read()
        except Exception:pass
    deadline=time.monotonic()+30
    while ollama_loaded() and time.monotonic()<deadline:time.sleep(.5)
    return names

class Runtime:
    """One owned llama-server with all enabled adapters loaded (not applied); per request one is applied."""
    def __init__(self,config,folder,stop=lambda:False,adapters=None,progress=None):
        self.config=dict(config);self.folder=Path(folder);self.stop_requested=stop;self.progress=progress
        if adapters is None:
            adapters=[{'path':config['adapter_path'],'sha256':config.get('adapter_sha256'),'label':Path(config['adapter_path']).stem}] if config.get('adapter_path') else []
        self.adapters=list(adapters)
        self.proc=None;self.log=None;self.client=None;self.lock=threading.Lock();self.unloaded=[]
        if not self.config.get('mmproj') and self.config.get('model_path'):self.config['mmproj']=detect_projector(self.config['model_path'])
        self.vision=False;self.vision_error=''
    def running(self):return bool(self.proc and self.proc.poll() is None)
    def start(self):
        if self.running():return self.client
        want=vision_ready(self.config) and not self.vision_error
        try:return self._start(want)
        except Exception as e:
            if not want or self.stop_requested():raise
            # Projector did not load: keep the LoRA server, images go to Ollama.
            self.vision_error=str(e)[:300]
            if self.progress:self.progress(f'Vision-projector laadt niet op de LoRA-server ({self.vision_error[:120]}); afbeeldingen gaan naar Ollama.')
            return self._start(False)
    def _start(self,vision):
        validate_files(self.config)
        if self.stop_requested():raise RuntimeError('Runtime starten geannuleerd')
        self.folder.mkdir(parents=True,exist_ok=True)
        self.unloaded=unload_ollama()
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        api_key=secrets.token_urlsafe(32)
        self.client=LlamaCpp(f'http://127.0.0.1:{port}',timeout=3,api_key=api_key)
        exe=Path(self.config['executable']);env=dict(os.environ)
        cuda=next((exe.parent/d for d in ('cuda_v13','cuda_v12') if (exe.parent/d/'ggml-cuda.dll').is_file()),None)
        if cuda:
            env['PATH']=str(cuda)+os.pathsep+str(exe.parent)+os.pathsep+env.get('PATH','')
            env['GGML_BACKEND_PATH']=str(cuda/'ggml-cuda.dll')
        # Own, large CUDA JIT cache: the shared 1 GB driver cache fills up and forces minutes of recompiling at every start.
        import nightshift_paths; cache=Path(os.environ.get('NIGHTSHIFT_CUDA_CACHE') or (nightshift_paths.home()/'cuda-cache'))
        try:cache.mkdir(parents=True,exist_ok=True);env['CUDA_CACHE_PATH']=str(cache)
        except OSError:pass
        env['CUDA_CACHE_MAXSIZE']=str(4*1024**3)
        args=[str(exe),'-m',self.config['model_path']]
        if self.adapters:args+=['--lora',','.join(a['path'] for a in self.adapters)]
        if self.adapters:args.append('--lora-init-without-apply')
        if vision:
            args+=['--mmproj',self.config['mmproj']]
            # Projector on the CPU by default: on GPU its 0.64 GB pushed ~9% of the 13.6 GB model to the CPU (16 GB card)
            # and generation fell from ~43 to ~34 tok/s on every step; images are rare, so encoding them on the CPU costs less.
            if self.config.get('mmproj_offload') is not True:args.append('--no-mmproj-offload')
        args+=['--host','127.0.0.1','--port',str(port),'-c',str(self.config.get('context',DEFAULT_CONTEXT)),
               '--parallel','1','--jinja','--api-key',api_key,'-fa','on','-ctk','q8_0','-ctv','q8_0','--fit','on',
               # No mmap: with mmap the whole 13 GB file stays resident next to the GPU copy and leaves <2 GB RAM free.
               '--load-mode','none']
        args+=[str(x) for x in self.config.get('extra_args') or []]
        self.log=(self.folder/'adaptive-runtime.log').open('a',encoding='utf-8')
        self.log.write(f'\n[{now()}] start: {len(self.adapters)} LoRA(s): {", ".join(a["label"] for a in self.adapters)}' + (' + vision-projector' if vision else '') + '\n');self.log.flush()
        self.proc=subprocess.Popen(args,stdout=self.log,stderr=subprocess.STDOUT,env=env,
                                   cwd=exe.parent,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            started=time.monotonic();deadline=started+900;last_note=started
            while time.monotonic()<deadline:
                if self.progress and time.monotonic()-last_note>=60:
                    last_note=time.monotonic();self.progress(f'LoRA-server laadt nog ({int(last_note-started)} s; eerste keer kan de GPU-code enkele minuten compileren)…')
                if self.stop_requested():raise RuntimeError('Runtime starten geannuleerd')
                if self.proc.poll() is not None:raise RuntimeError('LoRA-server stopte tijdens laden (zie adaptive-runtime.log)')
                try:
                    self.client.health()
                    if len(self.client.adapters())!=len(self.adapters):raise ValueError('Onverwacht aantal adapters')
                    self.client.timeout=300;self.vision=bool(vision)
                    return self.client
                except (OSError,ValueError):time.sleep(1)
            raise TimeoutError('LoRA-server niet gereed binnen 15 minuten')
        except BaseException:self.close();raise
    def stream(self,payload,adapter=False,adapter_id=None,stop=lambda:False):
        with self.lock:
            client=self.start()
            if adapter_id is None and adapter is True and self.adapters:adapter_id=0
            lora=[{'id':i,'scale':1.0 if i==adapter_id else 0.0} for i in range(len(self.adapters))]
            request=dict(payload,model='local')
            yield from client.stream(request,stop=stop,adapters=lora)
    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:self.proc.wait(15)
            except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait(5)
        if self.log:
            try:self.log.write(f'[{now()}] gestopt (VRAM vrijgegeven)\n');self.log.close()
            except Exception:pass
            self.log=None

def detect_base_model(name='inkling:128k-chat'):
    """Path of the main GGUF blob behind an Ollama model (largest FROM file; the projector is smaller)."""
    try:
        req=urllib.request.Request(OLLAMA+'/api/show',json.dumps({'model':name}).encode(),{'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=20) as r:text=json.load(r).get('modelfile','')
    except Exception:return ''
    paths=[Path(m.strip()) for m in re.findall(r'^FROM\s+(.+)$',text,re.M)]
    paths=[p for p in paths if p.is_file()]
    return str(max(paths,key=lambda p:p.stat().st_size)) if paths else ''

def ensure_config(store):
    """Fill in runtime defaults so LoRA use needs no manual paths."""
    cfg=dict(store.get('settings','adaptive',{}) or {})
    changed=False
    if not cfg.get('executable') or not Path(cfg['executable']).is_file():
        cfg['executable']=default_runtime();changed=True
    if not cfg.get('model_path') or not Path(cfg['model_path']).is_file():
        cfg['model_path']=detect_base_model(cfg.get('base_model_name','inkling:128k-chat'));changed=True
    if cfg.get('model_path') and (not cfg.get('mmproj') or not Path(cfg['mmproj']).is_file()):
        found=detect_projector(cfg['model_path'])
        if found!=cfg.get('mmproj',''):cfg['mmproj']=found;changed=True
    if int(cfg.get('context',0) or 0)<16384:cfg['context']=DEFAULT_CONTEXT;changed=True
    cfg.setdefault('base_tag','inkling');cfg.setdefault('mode','automatic')
    if changed:store.put('settings','adaptive',cfg)
    return cfg

def model_config(config,model_path,name):
    """The LoRA server settings for another model than the configured base model."""
    return dict(config,model_path=model_path,mmproj=detect_projector(model_path),base_tag=name,model_sha256=None)

def load_check(store,item,folder,model_path=None,name=''):
    """Start the LoRA server with only this adapter and a tiny context; records ok/failed."""
    cfg=dict(ensure_config(store),context=4096)
    if model_path:cfg=model_config(cfg,model_path,name)
    rt=Runtime(cfg,folder,adapters=[dict(item,label=item.get('repo','').split('/')[-1] or Path(item['path']).stem)])
    t=time.monotonic()
    try:
        client=rt.start()
        result={'load_check':'ok','load_seconds':round(time.monotonic()-t),'load_message':'Laadt correct op '+(name or 'het basismodel')}
        if model_path:  # another model than the LoRA was tried on before: also ask for one action, the way a run does
            text='';fmt={'type':'object','properties':{'action':{'type':'string','enum':['read','write']},'path':{'type':'string'}},'required':['action','path'],'additionalProperties':False}
            for d in rt.stream({'model':'local','format':fmt,'options':{'num_predict':1500,'temperature':0},'messages':[{'role':'user','content':'Reply with one JSON object that reads the file src/main.js: {"action":"read","path":"src/main.js"}'}]},adapter_id=0):text+=str((d.get('message') or {}).get('content') or '')
            if json.loads(text).get('action')!='read':raise ValueError('laadt wel, maar geeft niet de gevraagde actie')
    except Exception as e:
        result={'load_check':'failed','load_message':str(e)[:300]}
    finally:
        rt.close()
    return result
