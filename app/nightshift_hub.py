"""Metadata-only discovery, explicit revision-pinned downloads. Never execute repository code."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import urllib.parse
import urllib.request

def repo_id(value):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*',value): raise ValueError('Ongeldige repository')
    return value

def revision(value):
    if not re.fullmatch(r'[0-9a-f]{40}',value): raise ValueError('Exacte commit-SHA van 40 tekens vereist')
    return value

def safe_file(value):
    p=PurePosixPath(value)
    if not value or p.is_absolute() or any(x in ('.','..','') for x in value.split('/')) or any(x in value for x in ('\\',':','\x00')):
        raise ValueError('Onveilig bestandspad')
    reserved={'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}
    if any(x.rstrip(' .')!=x or x.split('.')[0].upper() in reserved or any(ord(c)<32 or c in '<>"|?*' for c in x) for x in p.parts):
        raise ValueError('Onveilig Windows-bestandspad')
    return str(p)

PROJECTOR_WORDS=('mmproj','projector','clip','vision-encoder','vision_encoder')
def is_projector(name):
    """Vision projectors (mmproj/clip) are .gguf files too, but loading one as --lora breaks the server start."""
    n=Path(str(name)).name.lower();return any(w in n for w in PROJECTOR_WORDS)
def classify_file(name,size):
    """Label for a repository file in the LoRA Library; only "LoRA (.gguf) bruikbaar" files are offered first."""
    if is_projector(name):return 'vision-projector (mmproj), geen LoRA'
    if size>4*1024**3:return 'volledig model, te groot'
    if re.search(r'model-\d+-of-\d+',str(name)):return 'deel van volledig model, geen adapter'
    if not str(name).endswith('.gguf'):return 'safetensors-adapter: "Omzetten naar GGUF…" controleert eerst of hij past' if size<=4*1024**3 else 'safetensors: te groot'
    if size>1024**3:return 'groot: mogelijk volledig model'
    return 'LoRA (.gguf) bruikbaar'

class Hub:
    def __init__(self,allowlist=('harness-hub','unsloth','thinkingmachines')): self.allowlist=set(allowlist)
    def json(self,path):
        with urllib.request.urlopen('https://huggingface.co'+path,timeout=25) as r:
            data=r.read(8*1024*1024+1)
            if len(data)>8*1024*1024: raise ValueError('Metadata te groot')
            return json.loads(data)
    def search(self,query):
        return self.json('/api/models?'+urllib.parse.urlencode({'search':query,'limit':30,'full':'true'}))
    def inspect(self,repo,rev='main'):
        repo_id(repo)
        if rev!='main': revision(rev)
        data=self.json('/api/models/'+repo+'/revision/'+rev+'?blobs=true')
        revision(data['sha']); return data
    def small(self,repo,rev,filename,limit=1024*1024):
        """A small text file (e.g. adapter_config.json) pinned to an exact revision."""
        repo_id(repo); revision(rev); safe_file(filename)
        url='https://huggingface.co/'+repo+'/resolve/'+rev+'/'+urllib.parse.quote(filename,safe='/')
        with urllib.request.urlopen(url,timeout=25) as r:
            data=r.read(limit+1)
        if len(data)>limit: raise ValueError(f'{filename} is groter dan {limit} bytes')
        return data
    def header(self,repo,rev,filename,limit=16*1024*1024):
        """Only the safetensors header (8-byte length + JSON) via HTTP range requests: check a file before downloading it."""
        repo_id(repo); revision(rev); safe_file(filename)
        url='https://huggingface.co/'+repo+'/resolve/'+rev+'/'+urllib.parse.quote(filename,safe='/')
        def get(a,b):
            with urllib.request.urlopen(urllib.request.Request(url,headers={'Range':f'bytes={a}-{b}'}),timeout=25) as r:
                if r.status!=206: raise ValueError('Server ondersteunt geen range-requests; header niet los op te halen')
                return r.read(b-a+1)
        first=get(0,7);n=int.from_bytes(first,'little')
        if not 2<=n<=limit: raise ValueError(f'Onwaarschijnlijke headergrootte ({n} bytes)')
        return first+get(8,7+n)
    def download(self,repo,rev,filename,root,expected_hash,size,stop=lambda:False,progress=lambda a,b:None,max_bytes=4*1024**3):
        repo_id(repo); revision(rev); safe_file(filename)
        if not re.fullmatch('[a-f0-9]{64}',expected_hash): raise ValueError('Verwachte SHA-256 vereist')
        if not isinstance(size,int) or not 0<size<=max_bytes: raise ValueError('Bestand overschrijdt expliciet downloadbudget')
        if Path(filename).suffix.lower() not in ('.gguf','.safetensors','.json','.md','.txt'): raise ValueError('Bestandstype niet toegestaan')
        base=Path(root).resolve(); target=(base/repo/rev/filename).resolve()
        if not target.is_relative_to(base): raise ValueError('Pad buiten downloadmap')
        target.parent.mkdir(parents=True,exist_ok=True)
        if shutil.disk_usage(target.parent).free<size+256*1024**2: raise ValueError('Onvoldoende schijfruimte')
        part=target.with_name(target.name+'.part')
        offset=part.stat().st_size if part.exists() else 0
        if offset>size: raise ValueError('Deeldownload groter dan manifest')
        url='https://huggingface.co/'+repo+'/resolve/'+rev+'/'+urllib.parse.quote(filename,safe='/')
        request=urllib.request.Request(url,headers={'Range':f'bytes={offset}-'} if offset else {})
        if offset<size:
            with urllib.request.urlopen(request,timeout=30) as r:
                if offset and r.status!=206: offset=0
                if offset and not r.headers.get('Content-Range','').startswith(f'bytes {offset}-'): raise ValueError('Onjuiste resume-range')
                with part.open('ab' if offset else 'wb') as f:
                    while True:
                        if stop(): return {'status':'paused','bytes':offset,'path':str(part)}
                        block=r.read(min(1024*1024,size-offset+1))
                        if not block: break
                        offset+=len(block)
                        if offset>size: raise ValueError('Download groter dan verwachte bestandsgrootte')
                        f.write(block); progress(offset,size)
        if offset!=size: raise ValueError('Download onvolledig; hervatten mogelijk')
        h=hashlib.sha256()
        with part.open('rb') as f:
            for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
        if h.hexdigest()!=expected_hash: raise ValueError('SHA-256 mismatch; bestand niet geactiveerd')
        part.replace(target)
        return {'status':'downloaded','path':str(target),'sha256':expected_hash,'size':size,'repo':repo,'revision':rev}
