"""Provider transport with Ollama-compatible normalized stream envelopes."""
import copy
import json
import time
import urllib.request
import urllib.parse

def local_endpoint(url):
    p=urllib.parse.urlsplit(url)
    if p.scheme!='http' or p.hostname not in ('127.0.0.1','localhost','::1') or p.username or p.password or p.query or p.fragment:
        raise ValueError('Deze development-release staat alleen lokale HTTP-runtimes toe')
    if p.path not in ('','/'): raise ValueError('Endpoint moet een origin zijn, zonder pad')
    return url.rstrip('/')

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): raise ValueError('Runtime-redirect geweigerd')

class Provider:
    def __init__(self,endpoint,timeout=30,api_key=None):
        self.endpoint=local_endpoint(endpoint); self.timeout=timeout
        self.api_key=api_key
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    def open(self,path,payload=None):
        request=urllib.request.Request(self.endpoint+path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={'Content-Type':'application/json',**({'Authorization':'Bearer '+self.api_key} if self.api_key else {})})
        return self.opener.open(request,timeout=self.timeout)
    def get(self,path):
        with self.open(path) as r: return json.load(r)

class Ollama(Provider):
    def health(self): return self.get('/api/version')
    def models(self): return self.get('/api/tags')
    def loaded(self): return self.get('/api/ps')
    def stream(self,payload,stop=lambda:False):
        payload={k:v for k,v in payload.items() if k not in ('effort','think_cap') and not k.startswith('_')}  # Night Shift-only fields
        with self.open('/api/chat',dict(payload,stream=True)) as r:
            for line in r:
                if stop(): return
                if not line.strip(): continue
                item=json.loads(line)
                if item.get('error'): raise RuntimeError(item['error'])
                yield item
                if item.get('done'): return
        if not stop(): raise RuntimeError('Ollama-stream eindigde zonder done-resultaat')
    def unload(self,model):
        with self.open('/api/generate',{'model':model,'keep_alive':0,'stream':False}) as r: return json.load(r)

EFFORTS=('none','minimal','low','medium','high','xhigh','max')
def reasoning_effort(think):
    """Ollama think value -> chat-template reasoning_effort; None leaves the template default."""
    if think is False: return 'none'
    if isinstance(think,str) and think.strip().lower() in EFFORTS: return think.strip().lower()
    return None

def image_mime(data):
    import base64
    raw=base64.b64decode(str(data)[:32]);return 'image/png' if raw.startswith(b'\x89PNG') else 'image/jpeg' if raw.startswith(b'\xff\xd8') else None

def bridge_images(messages):
    """True when llama.cpp can read every image in this request (PNG/JPEG)."""
    return all(image_mime(x) for m in messages for x in m.get('images') or [])

def llama_payload(payload,adapters=()):
    options=payload.get('options') or {}
    messages=[]
    for msg in payload.get('messages',[]):
        out=copy.deepcopy(msg)
        images=out.pop('images',[])
        if images:
            # MIME sniffing avoids claiming every image is JPEG.
            import base64
            blocks=[{'type':'text','text':out.get('content','')}]
            for data in images:
                raw=base64.b64decode(data,validate=True)
                mime='image/png' if raw.startswith(b'\x89PNG') else 'image/jpeg' if raw.startswith(b'\xff\xd8') else None
                if not mime: raise ValueError('Afbeeldingsformaat niet ondersteund door bridge')
                blocks.append({'type':'image_url','image_url':{'url':f'data:{mime};base64,{data}'}})
            out['content']=blocks
        messages.append(out)
    request={'model':payload['model'],'messages':messages,'stream':True,
             'stream_options':{'include_usage':True},'temperature':options.get('temperature',0.2),
             'max_tokens':options.get('num_predict',2048),'lora':list(adapters)}
    fmt=payload.get('format')
    if isinstance(fmt,dict): request['response_format']={'type':'json_schema','json_schema':{'name':'nightshift','schema':fmt}}
    elif fmt=='json': request['response_format']={'type':'json_object'}
    if 'tools' in payload: request['tools']=payload['tools']
    # Ollama's think switch does not reach llama.cpp: pass it to the chat template, or the
    # template default (high reasoning effort) eats the whole output budget before any JSON.
    effort=reasoning_effort(payload.get('think'))
    if effort is None and payload.get('think') is not False and str(payload.get('effort') or '').lower() in EFFORTS: effort=str(payload['effort']).lower()  # per-step effort
    if effort is not None: request['chat_template_kwargs']={'reasoning_effort':effort}
    # Context is a server allocation: never pretend num_ctx changes server context.
    return request

class LlamaCpp(Provider):
    def health(self): return self.get('/health')
    def models(self): return self.get('/v1/models')
    def adapters(self): return self.get('/lora-adapters')
    def stream(self,payload,stop=lambda:False,adapters=()):
        start=time.monotonic(); usage={}; finish=None; timings={}; first=None
        with self.open('/v1/chat/completions',llama_payload(payload,adapters)) as r:
            for raw in r:
                if stop(): return
                line=raw.decode('utf-8').strip()
                if not line or line.startswith(':'): continue
                if not line.startswith('data:'): continue
                data=line[5:].strip()
                if data=='[DONE]': break
                item=json.loads(data)
                if item.get('error'): raise RuntimeError(str(item['error']))
                if item.get('usage'): usage=item['usage']
                if isinstance(item.get('timings'),dict): timings=item['timings']  # llama.cpp: prompt_ms / predicted_ms
                for choice in item.get('choices',[]):
                    delta=choice.get('delta') or {}
                    if choice.get('finish_reason'): finish=choice['finish_reason']
                    message={'content':delta.get('content') or '',
                             'thinking':delta.get('reasoning_content') or ''}
                    if delta.get('tool_calls'): message['tool_calls']=delta['tool_calls']
                    if first is None and (message['content'] or message['thinking'] or delta.get('tool_calls')): first=time.monotonic()
                    yield {'message':message,'done':False}
        if finish is None: raise RuntimeError('llama.cpp-stream eindigde zonder finish_reason')
        end=time.monotonic()
        yield {'done':True,'done_reason':finish,'message':{},
               'prompt_eval_count':usage.get('prompt_tokens'),'eval_count':usage.get('completion_tokens'),
               'total_duration':int((end-start)*1e9),**split_timings(timings,start,first,end)}

def split_timings(timings,start,first,end):
    """Prompt vs output time for a llama.cpp request, in Ollama's nanosecond fields. The server's own
    timings win; without them the first streamed token marks the end of prompt processing (measured, not guessed)."""
    try:
        p,o=float(timings.get('prompt_ms')),float(timings.get('predicted_ms'))
        if p>=0 and o>=0: return {'prompt_eval_duration':int(p*1e6),'eval_duration':int(o*1e6),'timing_source':'llama.cpp'}
    except (TypeError,ValueError): pass
    if first is None: return {}
    return {'prompt_eval_duration':int((first-start)*1e9),'eval_duration':int((end-first)*1e9),'timing_source':'eerste token'}

def provider(config,timeout=30):
    name=config.get('provider','ollama')
    if name=='ollama': return Ollama(config.get('endpoint','http://127.0.0.1:11434'),timeout)
    if name=='llamacpp': return LlamaCpp(config.get('endpoint','http://127.0.0.1:8081'),timeout)
    raise ValueError('Onbekende inference-provider')
