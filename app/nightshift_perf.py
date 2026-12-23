"""Night Shift V1.0 performance engine: GPU/VRAM facts, KV-cache estimates, context recommendation,
Ollama server settings, model benchmarks and per-model statistics from earlier runs. No tkinter."""
from __future__ import annotations
import json, os, re, shutil, subprocess, time, urllib.request
from pathlib import Path

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
CACHE_BYTES = {'f16': 2.0, 'q8_0': 34 / 32, 'q4_0': 18 / 32}
OVERHEAD = 900 * 1024 ** 2          # CUDA context, graph buffers, fragmentation (rough)
BENCH_FILE = 'benchmarks.json'

def ollama_url():
    u = os.environ.get('NIGHTSHIFT_OLLAMA_URL', '').strip().rstrip('/')
    return u if re.fullmatch(r'http://(127\.0\.0\.1|localhost):[0-9]{2,5}', u or '') else 'http://127.0.0.1:11434'
def ollama(path, payload=None, timeout=10):
    req = urllib.request.Request(ollama_url() + path, data=json.dumps(payload).encode() if payload is not None else None, headers={'Content-Type': 'application/json'})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as r: return json.loads(r.read(16 * 1024 * 1024))

def gpu_info():
    """{'name','total','used','free'} in bytes via nvidia-smi, or {} when unavailable."""
    exe = shutil.which('nvidia-smi')
    if not exe: return {}
    try:
        r = subprocess.run([exe, '--query-gpu=name,memory.total,memory.used,memory.free', '--format=csv,noheader,nounits'], capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW)
        name, total, used, free = [x.strip() for x in r.stdout.strip().splitlines()[0].split(',')]
        mib = 1024 ** 2
        return {'name': name, 'total': int(float(total)) * mib, 'used': int(float(used)) * mib, 'free': int(float(free)) * mib}
    except Exception: return {}

def _arch_value(info, suffix):
    for k, v in (info or {}).items():
        if k.endswith('.' + suffix): return v
    return None
def kv_bytes_per_token(model_info, cache_type='f16'):
    """Estimate of KV-cache bytes per context token from /api/show model_info. None when the architecture is unknown.
    Hybrid models (only every n-th layer uses attention) and per-layer KV-head lists are taken into account."""
    info = model_info or {}
    layers = _arch_value(info, 'block_count')
    heads = _arch_value(info, 'attention.head_count')
    kv = _arch_value(info, 'attention.head_count_kv')
    emb = _arch_value(info, 'embedding_length')
    klen = _arch_value(info, 'attention.key_length'); vlen = _arch_value(info, 'attention.value_length')
    if not isinstance(layers, int) or not layers: return None
    if isinstance(kv, list): kv_layers = [x for x in kv if isinstance(x, int) and x > 0]; kv_total = sum(kv_layers)
    else:
        kvh = kv if isinstance(kv, int) and kv > 0 else (heads if isinstance(heads, int) else None)
        if not kvh: return None
        interval = _arch_value(info, 'full_attention_interval')
        attn_layers = layers // interval if isinstance(interval, int) and interval > 1 else layers
        kv_total = kvh * attn_layers
    if not klen:
        if not (isinstance(emb, int) and isinstance(heads, int) and heads): return None
        klen = emb // heads
    vlen = vlen or klen
    return kv_total * (klen + vlen) * CACHE_BYTES.get(cache_type, 2.0)

def estimate(model_size, model_info, ctx, cache_type='f16', vram_total=None, vram_other=0):
    """Rough VRAM need: weights + KV cache + overhead. fits None when the GPU is unknown."""
    per = kv_bytes_per_token(model_info, cache_type)
    kv = per * ctx if per else None
    total = (model_size or 0) + (kv or 0) + OVERHEAD
    out = {'weights': model_size or 0, 'kv': kv, 'kv_per_token': per, 'overhead': OVERHEAD, 'total': total if kv is not None else None, 'cache_type': cache_type}
    if vram_total and kv is not None: out['fits'] = total <= vram_total - (vram_other or 0); out['vram_total'] = vram_total
    else: out['fits'] = None
    return out

def recommend_ctx(model_info, size_hint, vram_total, current_ctx, choices, cache_type=None, vram_other=0, size_vram=None):
    """Largest context from choices (<= current) that should fit the GPU. size_hint: the loaded size from /api/ps
    (weights + cache at current_ctx) or the model file size. With size_vram (measured: the part Ollama put on the GPU)
    the measured shortfall decides, because estimates of compute buffers are rough."""
    cache_type = cache_type or ollama_settings().get('OLLAMA_KV_CACHE_TYPE') or 'f16'
    per = kv_bytes_per_token(model_info, cache_type)
    if not per: return None
    if size_vram is not None and size_hint and size_hint > size_vram:
        target = current_ctx - (size_hint - size_vram + 256 * 1024 ** 2) / per
        fits = [c for c in choices if c <= target]
        return max(fits) if fits else None
    if not vram_total: return None
    weights = max(0, (size_hint or 0) - per * current_ctx - OVERHEAD) if size_hint and size_hint > per * current_ctx else (size_hint or 0)
    for c in sorted((x for x in choices if x <= current_ctx), reverse=True):
        if weights + per * c + OVERHEAD <= vram_total - (vram_other or 0): return c
    return None

# ---------- Ollama server settings (environment variables of the Ollama server) ----------
SETTING_KEYS = ('OLLAMA_FLASH_ATTENTION', 'OLLAMA_KV_CACHE_TYPE', 'OLLAMA_MAX_LOADED_MODELS', 'OLLAMA_NUM_PARALLEL', 'OLLAMA_KEEP_ALIVE', 'OLLAMA_CONTEXT_LENGTH')
RECOMMENDED = {'OLLAMA_FLASH_ATTENTION': '1', 'OLLAMA_KV_CACHE_TYPE': 'q8_0', 'OLLAMA_MAX_LOADED_MODELS': '1', 'OLLAMA_NUM_PARALLEL': '1'}
def ollama_settings():
    """Current user-level values (Windows: HKCU\\Environment, which Ollama inherits after a restart; elsewhere os.environ)."""
    out = {}
    if os.name == 'nt':
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as k:
                for key in SETTING_KEYS:
                    try: out[key] = str(winreg.QueryValueEx(k, key)[0])
                    except OSError: pass
        except OSError: pass
    for key in SETTING_KEYS:
        if key not in out and os.environ.get(key): out[key] = os.environ[key]
    return out
def apply_recommended(values=None):
    """Set the recommended values as user environment variables (Windows: setx). Ollama must be restarted from the tray."""
    values = values or RECOMMENDED
    if os.name != 'nt': raise OSError('Alleen op Windows automatisch; zet de variabelen in de service-omgeving van Ollama.')
    done = []
    for k, v in values.items():
        if k not in SETTING_KEYS or not re.fullmatch(r'[A-Za-z0-9_.]{1,20}', str(v)): continue
        r = subprocess.run(['setx', k, str(v)], capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
        if r.returncode: raise OSError(f'setx {k} mislukt: {r.stderr or r.stdout}')
        done.append(f'{k}={v}')
    return done
def settings_advice(settings, gpu, models_loaded=None):
    tips = []
    fa = settings.get('OLLAMA_FLASH_ATTENTION'); kv = settings.get('OLLAMA_KV_CACHE_TYPE') or 'f16'
    if kv == 'f16': tips.append('KV-cache staat op f16 (standaard). q8_0 halveert het cachegeheugen bij vrijwel gelijke kwaliteit; daardoor past een grotere context in het VRAM.')
    if kv != 'f16' and fa == '0': tips.append('KV-cache-kwantisatie werkt alleen met flash attention; OLLAMA_FLASH_ATTENTION staat uit.')
    if settings.get('OLLAMA_NUM_PARALLEL', '1') not in ('1', ''): tips.append('OLLAMA_NUM_PARALLEL > 1 vermenigvuldigt de KV-cache; voor één Night Shift is 1 het zuinigst.')
    if gpu and gpu.get('total') and gpu['total'] <= 16 * 1024 ** 3: tips.append('Met ≤16 GB VRAM past er maar één model tegelijk: een aparte reviewer of vision-model kost bij elke wissel laadtijd. Zet die rollen alleen als ze echt beter zijn.')
    return tips

# ---------- benchmark ----------
def benchmark(model, num_ctx=8192, schema_runs=3, progress=None):
    """Quick, comparable measurement: load time, prompt/generation speed, time to first token, JSON-schema reliability."""
    from nightshift import ACTION_SCHEMA
    out = {'model': model, 'num_ctx': num_ctx, 'when': time.strftime('%Y-%m-%dT%H:%M:%S'), 'schema_ok': 0, 'schema_runs': schema_runs}
    say = progress or (lambda *_: None)
    filler = ' '.join(f'regel {i}: de functie verwerkt invoer en schrijft een resultaat.' for i in range(260))
    def chat(messages, fmt=None, predict=256, stream=False):
        payload = {'model': model, 'messages': messages, 'stream': stream, 'keep_alive': '10m', 'options': {'num_ctx': num_ctx, 'num_predict': predict, 'temperature': 0.2}}
        if fmt is not None: payload['format'] = fmt
        req = urllib.request.Request(ollama_url() + '/api/chat', data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json'})
        t0 = time.monotonic(); first = None; final = {}; content = []
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=900) as r:
            if not stream: final = json.loads(r.read()); content.append((final.get('message') or {}).get('content') or '')
            else:
                for line in r:
                    if not line.strip(): continue
                    d = json.loads(line)
                    if first is None and ((d.get('message') or {}).get('content') or (d.get('message') or {}).get('thinking')): first = time.monotonic() - t0
                    content.append((d.get('message') or {}).get('content') or '')
                    if d.get('done'): final = d
        return final, first, ''.join(content), time.monotonic() - t0
    say('model laden en lange prompt verwerken')
    final, first, _, wall = chat([{'role': 'user', 'content': 'Vat in één zin samen:\n' + filler}], predict=64, stream=True)
    out['load_seconds'] = round((final.get('load_duration') or 0) / 1e9, 2)
    out['prompt_tokens'] = final.get('prompt_eval_count')
    out['prompt_tps'] = round(final['prompt_eval_count'] / (final['prompt_eval_duration'] / 1e9), 1) if final.get('prompt_eval_count') and final.get('prompt_eval_duration') else None
    out['first_token_seconds'] = round(first, 2) if first is not None else None
    say('generatiesnelheid meten')
    final, _, _, _ = chat([{'role': 'user', 'content': 'Schrijf een korte Python-functie die een lijst sorteert, met uitleg.'}], predict=320)
    out['gen_tps'] = round(final['eval_count'] / (final['eval_duration'] / 1e9), 1) if final.get('eval_count') and final.get('eval_duration') else None
    for n in range(schema_runs):
        say(f'JSON-betrouwbaarheid {n + 1}/{schema_runs}')
        final, _, text, _ = chat([{'role': 'system', 'content': 'You are a coding agent. Reply with exactly one JSON action object.'},
                                  {'role': 'user', 'content': 'Task: create the file src/hello.py that prints hello. Choose the next action. Start with "reasoning".'}], fmt=ACTION_SCHEMA, predict=600)
        try:
            v = json.loads(text); out['schema_ok'] += int(isinstance(v, dict) and v.get('action') in ACTION_SCHEMA['properties']['action']['enum'] and bool(v.get('reasoning')))
        except ValueError: pass
    try:
        ps = ollama('/api/ps').get('models', [])
        rt = next((x for x in ps if x.get('name') == model or x.get('model') == model), {})
        if rt.get('size'): out['size'] = rt['size']; out['size_vram'] = rt.get('size_vram'); out['gpu_pct'] = round(100 * (rt.get('size_vram') or 0) / rt['size'], 1)
    except Exception: pass
    return out
def save_benchmark(folder, result):
    p = Path(folder) / BENCH_FILE
    try: data = json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError): data = {'results': []}
    data['results'] = [r for r in data.get('results', []) if not (r.get('model') == result.get('model') and r.get('num_ctx') == result.get('num_ctx'))] + [result]
    p.parent.mkdir(parents=True, exist_ok=True); tmp = p.with_suffix('.tmp'); tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8'); tmp.replace(p)
    return data
def load_benchmarks(folder):
    try: return json.loads((Path(folder) / BENCH_FILE).read_text(encoding='utf-8')).get('results', [])
    except (OSError, ValueError): return []

def run_stats(runs_dir, limit=200):
    """Per-model statistics over earlier runs: sessions finished, cycles, generation speed, invalid JSON, verification success."""
    stats = {}
    for run in sorted(Path(runs_dir).glob('*/state.json'), reverse=True)[:limit]:
        try: s = json.loads(run.read_text(encoding='utf-8'))
        except (OSError, ValueError): continue
        for m, v in (s.get('per_model') or {}).items():
            st = stats.setdefault(m, {'runs': 0, 'requests': 0, 'output_tokens': 0, 'output_seconds': 0.0, 'invalid_json': 0, 'cycles': 0, 'verified_cycles': 0, 'sessions_done': 0})
            st['runs'] += 1; st['requests'] += v.get('requests', 0); st['output_tokens'] += v.get('output_tokens', 0); st['output_seconds'] += v.get('output_seconds', 0); st['invalid_json'] += v.get('invalid_json', 0)
        for h in s.get('history') or []:
            m = h.get('model') or s.get('model')
            if not m: continue
            st = stats.setdefault(m, {'runs': 0, 'requests': 0, 'output_tokens': 0, 'output_seconds': 0.0, 'invalid_json': 0, 'cycles': 0, 'verified_cycles': 0, 'sessions_done': 0})
            st['cycles'] += 1; st['verified_cycles'] += int(bool(h.get('qa_ok')))
        try: ss = json.loads((run.parent / 'sessions-state.json').read_text(encoding='utf-8'))
        except (OSError, ValueError): ss = {}
        for v in (ss.get('sessions') or {}).values():
            if v.get('status') == 'done':
                m = (v.get('definition') or {}).get('model') or s.get('model')
                if m: stats.setdefault(m, {'runs': 0, 'requests': 0, 'output_tokens': 0, 'output_seconds': 0.0, 'invalid_json': 0, 'cycles': 0, 'verified_cycles': 0, 'sessions_done': 0})['sessions_done'] += 1
    for st in stats.values():
        st['gen_tps'] = round(st['output_tokens'] / st['output_seconds'], 1) if st['output_seconds'] else None
        st['invalid_rate'] = round(100 * st['invalid_json'] / st['requests'], 1) if st['requests'] else None
        st['verified_rate'] = round(100 * st['verified_cycles'] / st['cycles'], 1) if st['cycles'] else None
    return stats
