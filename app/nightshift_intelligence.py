"""Local, evidence-based intelligence storage. No model weights are trained here."""
import copy
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import uuid
from contextlib import contextmanager

CAPABILITIES = ('tools','streaming','vision','reasoning','structured_output','lora',
                'multi_lora','request_lora','context','kv_quantization','prompt_cache',
                'gpu','cancellation','usage')
STATES = {'supported','unsupported','untested','degraded','failed'}
DEFAULTS = {'provider':'ollama','endpoint':'http://127.0.0.1:11434',
            'mode':'manual','adapter':None,'scale':1.0,'recovery_cycles':8}

def now(): return dt.datetime.now(dt.timezone.utc).isoformat()

def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

def file_hash(path):
    h = hashlib.sha256()
    with open(path,'rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()

def merge_config(*layers):
    """Pass global, project, agent, run, request (lowest to highest)."""
    result = copy.deepcopy(DEFAULTS)
    for layer in layers:
        if layer:
            if not isinstance(layer,dict): raise ValueError('Configuratie moet een object zijn')
            result.update(copy.deepcopy(layer))
    if result['provider'] not in ('ollama','llamacpp'): raise ValueError('Onbekende provider')
    if result['mode'] not in ('manual','automatic','benchmark','experimental','performance','balanced','low_memory'):
        raise ValueError('Onbekende selectiemodus')
    if not isinstance(result['scale'],(float,int)) or not math.isfinite(result['scale']) or not 0 <= result['scale'] <= 1.5:
        raise ValueError('Adaptersterkte moet 0 tot 1.5 zijn')
    if not isinstance(result['recovery_cycles'],int) or not 2 <= result['recovery_cycles'] <= 50:
        raise ValueError('Herstelbudget moet 2 tot 50 rondes zijn')
    return result

class Store:
    """One connection per operation; SQLite transactions, versioned schema, no legacy DB touched."""
    def __init__(self,path):
        self.path=Path(path); self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            version=db.execute('PRAGMA user_version').fetchone()[0]
            if version>1: raise ValueError('Database is nieuwer dan deze applicatie')
            db.executescript('''
              CREATE TABLE IF NOT EXISTS records(kind TEXT, id TEXT, body TEXT NOT NULL, updated TEXT, PRIMARY KEY(kind,id));
              CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT UNIQUE,run TEXT,kind TEXT,body TEXT);
              PRAGMA user_version=1;
            ''')
    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=10)
        try:
            db.execute('PRAGMA journal_mode=WAL')
            with db: yield db
        finally: db.close()
    def put(self,kind,key,value):
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO records VALUES (?,?,?,?)',(kind,key,json.dumps(value,ensure_ascii=False),now()))
    def get(self,kind,key,default=None):
        with self.connect() as db: row=db.execute('SELECT body FROM records WHERE kind=? AND id=?',(kind,key)).fetchone()
        return json.loads(row[0]) if row else default
    def list(self,kind):
        with self.connect() as db: rows=db.execute('SELECT id,body FROM records WHERE kind=? ORDER BY updated DESC',(kind,)).fetchall()
        return [dict(json.loads(body),id=key) for key,body in rows]
    def emit(self,kind,run='',correlation=None,**metadata):
        item={'id':str(uuid.uuid4()),'timestamp':now(),'kind':kind,'run_id':run,
              'correlation_id':correlation or str(uuid.uuid4()),'metadata':metadata}
        with self.connect() as db:
            db.execute('INSERT INTO events(id,run,kind,body) VALUES(?,?,?,?)',(item['id'],run,kind,json.dumps(item)))
        return item
    def replay(self,after=0,limit=200):
        with self.connect() as db: rows=db.execute('SELECT seq,body FROM events WHERE seq>? ORDER BY seq LIMIT ?',(int(after),min(1000,max(1,int(limit))))).fetchall()
        return [dict(json.loads(body),sequence=seq) for seq,body in rows]
    def capability(self,runtime,model,name,status='untested',basis='none',evidence=None):
        if name not in CAPABILITIES or status not in STATES: raise ValueError('Ongeldige capability')
        if status=='supported' and (basis not in ('documented','local_test') or not evidence):
            raise ValueError('Supported vereist een bron of lokaal testbewijs')
        item={'runtime':runtime,'model':model,'capability':name,'status':status,'basis':basis,'evidence':evidence,'at':now()}
        self.put('capability',fingerprint([runtime,model,name]),item); return item

def compatible(adapter,model,runtime):
    """Metadata checks are necessary, never sufficient to promote an adapter."""
    issues=[]
    for key in ('base_sha256','architecture','tokenizer_sha256','template_sha256'):
        if not adapter.get(key) or not model.get(key): issues.append(key+': onbekend')
        elif adapter[key]!=model[key]: issues.append(key+': mismatch')
    if adapter.get('format')!='gguf': issues.append('Losse adapter is geen GGUF; conversie niet bewezen')
    if runtime.get('request_lora')!='supported': issues.append('Requestisolatie niet lokaal gevalideerd')
    if runtime.get('basis')!='local_test': issues.append('Runtimebewijs ontbreekt')
    if not adapter.get('tensor_validation'): issues.append('Tensor/target-modulevalidatie ontbreekt')
    return {'status':'unverified' if issues else 'compatible','issues':issues}

def authorize_adapter(adapter,model,runtime,scale):
    result=compatible(adapter,model,runtime)
    if result['issues']: raise ValueError('; '.join(result['issues']))
    if adapter.get('status')!='verified': raise ValueError('Adapter is niet lokaal geverifieerd')
    if scale not in adapter.get('validated_scales',[]): raise ValueError('Deze sterkte is niet gevalideerd')
    path=Path(adapter.get('path',''))
    if not path.is_file() or file_hash(path)!=adapter.get('sha256'): raise ValueError('Adapter ontbreekt of hash wijkt af')
    return {'id':adapter['runtime_id'],'scale':scale}

def rank_candidates(candidates,required=()):
    valid=[c for c in candidates if c.get('validated') is True and
           all(c.get('capabilities',{}).get(k)=='supported' for k in required) and
           c.get('trials',0)>0 and c.get('harness')=='nightshift']
    # Lexicographic: correctness and task completion always outrank speed.
    return sorted(valid,key=lambda c:(c.get('correctness',0),c.get('pass_rate',0),
                 c.get('tool_success',0),-c.get('latency',float('inf'))),reverse=True)

def recovery_decision(history,budget=8,diagnostic=False):
    """Different file hashes do not erase lack of verified progress."""
    if len(history)<3: return {'status':'continue','reason':'Nog onvoldoende waarnemingen'}
    best=-1; stalled=0
    for item in history:
        passed=item.get('passed',0)
        if passed>best or (diagnostic and item.get('new_evidence') is True): best=max(best,passed); stalled=0
        else: stalled+=1
    recent=history[-3:]
    same_errors=len({fingerprint(h.get('errors',[])) for h in recent})==1 and bool(recent[-1].get('errors'))
    no_files=not any(h.get('files',0) for h in recent)
    status='blocked' if stalled>=budget and (same_errors or no_files) else 'recover' if stalled>=3 else 'continue'
    return {'status':status,'stalled':stalled,'signals':{'same_errors':same_errors,'no_files':no_files},
            'reason':'Geen verbetering in geverifieerde criteria; bestandswijzigingen alleen zijn geen voortgang'}

def context_preflight(requested,model_limit,free_bytes,measured_bytes_per_token=None,reserve=1024**3):
    if not measured_bytes_per_token:
        return {'status':'unverified','configured':requested,'model_limit':model_limit,'recommended':None,
                'reason':'Geen gemeten KV/cache-kosten; geen fictieve VRAM-fit'}
    if measured_bytes_per_token<=0: raise ValueError('Ongeldige meting')
    fit=max(0,int((free_bytes-reserve)/measured_bytes_per_token))
    return {'status':'estimate','configured':requested,'recommended':min(requested,model_limit,fit),
            'reason':'Schatting uit gemeten bytes/token; runtime-overhead en gelijktijdige belasting blijven relevant'}
