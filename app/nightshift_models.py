"""Local models: which fit this PC, installing them through Ollama, and which specialist works on which task.

The table the owner asked for: 3D work goes to a 3D coder, application work to the Codex-adapted LoRA, architecture to the
main model, judging images to the vision model, and a stuck implementation to Codex. Codex chooses per cycle in its work
order; this table decides when Codex makes no (valid) choice."""
from __future__ import annotations
import ctypes, json, os, re, shutil, time, urllib.parse, urllib.request
from pathlib import Path

import nightshift_hubinfo as info
import nightshift_perf as perf
from nightshift_hub import Hub, is_projector, repo_id

GB = 1000 ** 3
RUNTIME = int(1.5 * GB)      # context (KV cache) and buffers, rough
USABLE = .90                 # Windows and the browser keep the rest of the video memory
TASKS = {
    '3d': {'label': 'Three.js, GLSL, WebGL, shaders, procedural geometry', 'target': '3D-Coder',
           'words': r'three\.?js|webgl|webgpu|glsl|(?:vertex-?|fragment-?)?shaders?|raymarch\w*|shadermaterial|meshphysicalmaterial|buffergeometry|procedur\w+ (?:geometr\w+|vorm\w*|mesh\w*|terrain)|3d-?(?:scene|scène|logo|model|visual|object|effect)\w*|orbitcontrols|gltf|glb|liquid ?chrome'},
    'app': {'label': 'Applicatieontwikkeling', 'target': 'Codex-adapted',
            'words': r'component\w*|\w*formulier\w*|forms?|api|endpoint\w*|route\w*|navigatie|pagina\w*|pages?|html|css|javascript|typescript|database|login|knop\w*|buttons?|layout|footer|header|responsive|tests?'},
    'architecture': {'label': 'Architectuur', 'target': 'Standaardmodel / Codex',
                     'words': r'architectuur|architecture|herstructurer\w*|datamodel|mappenstructuur|technisch ontwerp|migratie|migration|projectstructuur'},
}
FIXED = [{'key': 'vision', 'label': 'Visuele beoordeling', 'target': 'Vision-model'}, {'key': 'stuck', 'label': 'Vastgelopen implementatie', 'target': 'Codex-hulp'}]


def detect_task(text):
    """(task key or None, matched words). 3D words are specific, so one clear one already beats general web words."""
    low = re.sub(r'\b(?:zonder|geen|without|no)\s+(?:[\w.-]+(?:\s+of\s+|\s+or\s+|/|,\s)){0,2}[\w.-]+', ' ', str(text or '').lower())  # "zonder Three.js" is not 3D work
    hits = {k: sorted(set(re.findall(r'(?<![\w-])(?:' + t['words'] + r')(?![\w-])', low))) for k, t in TASKS.items()}
    if len(hits['3d']) >= 2 or any(re.fullmatch(r'three\.?js|webgl|webgpu|glsl|.*shaders?', x) for x in hits['3d']): return '3d', hits['3d']
    if hits['architecture'] and len(hits['architecture']) * 3 >= len(hits['app']): return 'architecture', hits['architecture']
    return ('app', hits['app']) if len(hits['app']) >= 2 else (None, [])


# ---------------------------------------------------------------- hardware
def _ram():
    try:
        class M(ctypes.Structure): _fields_ = [('n', ctypes.c_ulong), ('load', ctypes.c_ulong)] + [(x, ctypes.c_ulonglong) for x in ('total', 'avail', 'a', 'b', 'c', 'd', 'e')]
        m = M(); m.n = ctypes.sizeof(M); ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)); return int(m.total)
    except (AttributeError, OSError): return 0
def models_dir(tags=None):
    """Where Ollama keeps its models: read from an existing model, because OLLAMA_MODELS can differ between processes."""
    for t in (tags or [])[:3]:
        try:
            m = re.search(r'(?m)^FROM\s+(.+?[\\/]blobs)[\\/]sha256-', perf.ollama('/api/show', {'model': t['name']}, 8).get('modelfile') or '')
            if m and Path(m.group(1)).is_dir(): return Path(m.group(1)).parent
        except (OSError, ValueError): continue
    p = Path(os.environ.get('OLLAMA_MODELS') or Path.home() / '.ollama' / 'models'); return p if p.is_dir() else Path.home()
def hardware(tags=None):
    g = perf.gpu_info(); folder = models_dir(tags)
    return {'gpu': g.get('name'), 'vram': g.get('total') or 0, 'ram': _ram(), 'disk_free': shutil.disk_usage(folder).free, 'models_dir': str(folder)}
def fit(size, hw):
    """Estimate, not a measurement: does a model file of this size run on this PC?"""
    size = int(size or 0); vram = int(hw.get('vram') or 0) * USABLE; need = size + RUNTIME
    if not size: return {'level': 'unknown', 'text': 'grootte onbekend'}
    if vram and need <= vram: return {'level': 'gpu', 'text': 'past op je videokaart'}
    pct = max(1, round(100 * (1 - vram / need))) if vram else 100
    if need <= vram + int(hw.get('ram') or 0) * .35: return {'level': 'partial', 'pct': pct, 'text': f'past deels: ±{pct}% in het werkgeheugen, dus trager'}
    return {'level': 'no', 'text': 'te groot voor deze pc'}


# ---------------------------------------------------------------- GGUF files
_QUANT = re.compile(r'(?i)(?<![a-z0-9])((?:UD-)?(?:IQ\d(?:_[A-Z0-9]+)*|Q\d(?:_[A-Z0-9]+)*|MXFP4|BF16|FP?16|F32))(?![a-z0-9])')
_BITS = {'1': 2.6, '2': 3.2, '3': 4.1, '4': 5.2, '5': 6.0, '6': 7.2, '8': 8.6}  # bits per weight including the parts that stay larger
def quant(name): m = _QUANT.findall(Path(str(name)).stem); return m[-1].upper() if m else None
def _bits(q): return 16.2 if 'F16' in q or 'FP16' in q else 32.5 if 'F32' in q else 4.5 if 'MXFP4' in q else _BITS.get((re.search(r'\d', q) or ['5'])[0], 5)
def _rank(q): return float((re.search(r'\d+', q or '') or ['0'])[0]) + (.5 if 'K_M' in (q or '') or 'K_XL' in (q or '') else .3 if 'K_L' in (q or '') else 0)
def gguf_files(meta, hw=None):
    """Complete model files. A model in parts cannot be pulled by Ollama; a vision projector is not a model."""
    out = []
    for x in meta.get('siblings') or []:
        n = x.get('rfilename') or ''; q = quant(n)
        if not n.lower().endswith('.gguf') or is_projector(n) or re.search(r'(?i)-\d{5}-of-\d{5}|imatrix|lora|adapter', n) or not q: continue
        size = x.get('size') or (x.get('lfs') or {}).get('size') or 0; row = {'name': n, 'quant': q, 'size': size}
        if not size and (meta.get('gguf') or {}).get('total'): row['size'] = int(meta['gguf']['total'] * _bits(q) / 8); row['estimated'] = True
        if hw: row['fit'] = fit(row['size'], hw)
        out.append(row)
    return sorted(out, key=lambda r: r['size'])
def recommend(files):
    """Best quality that still fits completely on the GPU; below 3 bits quality drops too far to recommend."""
    ok = [f for f in files if f.get('fit', {}).get('level') == 'gpu' and 3 <= _rank(f['quant']) <= 9]
    if ok:
        top = max(ok, key=lambda f: f['size']); near = [f for f in ok if f['size'] >= top['size'] * .93]
        return dict(max(near, key=lambda f: _rank(f['quant'])), why='beste kwaliteit die volledig op je videokaart past')
    part = [f for f in files if f.get('fit', {}).get('level') == 'partial' and _rank(f['quant']) >= 3]
    return dict(part[0], why='past niet volledig op je videokaart; dit is de kleinste bruikbare versie') if part else None


# ---------------------------------------------------------------- settings
def _store():
    from nightshift_intelligence_service import store
    return store()
def settings(st=None): return (st or _store()).get('settings', 'models', {}) or {}
def main_allowed(main, st=None):
    """May the main model build? Off means: only the other switched-on models build; the main model still checks and judges."""
    return main not in (settings(st).get('main_off') or [])
def substitute(task, models):
    """Which model works when the main model is off and nobody chose one: the specialist for the task, else the broadest and largest."""
    order = {'3d': ['3d'], 'app': ['code', 'frontend', 'agent'], 'architecture': ['code', 'reasoning', 'agent']}.get(task, []) + ['', 'code', 'frontend', 'agent']
    return min(models, key=lambda m: (order.index(m['specialism']) if m['specialism'] in order else len(order), -m['size'], m['name']))['name'] if models else 'main'

def update(name=None, enabled=None, specialism=None, route=None, st=None, main=None):
    st = st or _store(); cfg = settings(st); items = cfg.setdefault('items', {})
    if main is not None:  # {'name': main model, 'enabled': bool}
        who, on = str(main.get('name') or '')[:300], bool(main.get('enabled')); off = [x for x in cfg.get('main_off') or [] if x != who]
        if not who: raise ValueError('Geen hoofdmodel gekozen.')
        if not on and not pool(st, _tags()[0], who): raise ValueError('Zet eerst een ander model aan (Codex mag kiezen); anders is er niets om mee te bouwen.')
        cfg['main_off'] = off if on else off + [who]
    if name:
        row = items.setdefault(str(name)[:300], {})
        if enabled is not None: row['enabled'] = bool(enabled); row['enabled_by_owner'] = True
        if specialism is not None:
            if specialism and specialism not in info.SPECIALISMS: raise ValueError('Onbekend specialisme.')
            row['specialism'] = specialism
    if route is not None:
        key, target = str(route.get('task') or ''), str(route.get('target') or 'auto')
        if key not in TASKS or not re.fullmatch(r'auto|main|(?:model|lora):.{1,300}', target): raise ValueError('Onbekende taak of keuze.')
        cfg.setdefault('routes', {})[key] = target
    st.put('settings', 'models', cfg); return cfg

def _tags():
    try: return perf.ollama('/api/tags', timeout=5).get('models') or [], None
    except (OSError, ValueError) as e: return [], f'Ollama niet bereikbaar ({type(e).__name__}). Start Ollama en vernieuw.'
def _special(name, row): return row.get('specialism') or next(iter(info.specialisms(name)), '')

def pool(st, tags, main=''):
    """Models Codex and the table may choose from besides the main model: present, switched on, not failing the load test."""
    items = settings(st).get('items') or {}; out = []
    for t in tags:
        row = items.get(t.get('name')) or {}
        if t.get('name') == main or not row.get('enabled') or row.get('check') == 'failed': continue
        key = _special(t['name'], row)
        caps = ((row.get('profile') or {}).get('capabilities') or {}); seen = caps.get('vision')
        out.append({'name': t['name'], 'specialism': key, 'good_at': info.SPECIALISMS[key][1] if key in info.SPECIALISMS else 'general', 'vision': seen if seen is not None else 'vision' in (t.get('capabilities') or []), 'size': t.get('size') or 0,
                    'measured': {k: v for k, v in caps.items() if v is not None} or None})
    return out

def route(task, models, adapters, routes=None):
    """('model', name) | ('lora', label) | ('main', None) | (None, reason): the owner's choice for this task, else the table."""
    want = (routes or {}).get(task) or 'auto'; labels = [a.get('label') for a in adapters or []]
    if want == 'main' or (want == 'auto' and task == 'architecture'): return 'main', None
    if want.startswith('model:') and any(m['name'] == want[6:] for m in models): return 'model', want[6:]
    if want.startswith('lora:') and want[5:] in labels: return 'lora', want[5:]
    if task == '3d':
        hit = sorted((m for m in models if m['specialism'] == '3d'), key=lambda m: -m['size'])
        return ('model', hit[0]['name']) if hit else (None, 'geen 3D-Coder geïnstalleerd of ingeschakeld (tabblad Modellen); Night Shift gebruikt een passende LoRA of het hoofdmodel')
    if task == 'app':
        hit = next((x for x in labels if 'codex-adapted' in str(x).lower()), None)
        return ('lora', hit) if hit else ('main', None)  # that LoRA only exists for Inkling-2-Mini: with another main model, the main model does application work
    return None, ''


# ---------------------------------------------------------------- views for the interface
def state(home=None, st=None):
    from nightshift_adaptive import enabled_adapters
    st = st or _store(); tags, err = _tags(); cfg = settings(st); items = cfg.get('items') or {}; hw = hardware(tags); main = ''; stats = {}
    if home:
        try: stats = perf.run_stats(Path(home) / 'Runs')
        except OSError: pass
        try:
            import nightshift_v2ops as ops
            main = ops.draft(Path(home)).get('model') or ''
        except (OSError, ValueError): pass
    rows = []
    for t in tags:
        r = items.get(t['name']) or {}; d = t.get('details') or {}; key = _special(t['name'], r); s = stats.get(t['name']) or {}
        rows.append({'name': t['name'], 'size': t.get('size') or 0, 'family': d.get('family'), 'parameters': d.get('parameter_size'), 'quant': d.get('quantization_level'), 'capabilities': t.get('capabilities') or [],
                     'enabled': bool(r.get('enabled')), 'specialism': key, 'guessed': not r.get('specialism'), 'does': info.SPECIALISMS[key][1] if key else None, 'check': r.get('check'), 'check_text': r.get('check_text'),
                     'repo': r.get('repo'), 'profile': r.get('profile'), 'repaired_from': r.get('repaired_from'), 'fit': fit(t.get('size'), hw), 'main': t['name'] == main, 'builds': t['name'] not in (cfg.get('main_off') or []), 'used': {k: s.get(k) for k in ('runs', 'requests', 'gen_tps', 'invalid_rate')} if s.get('requests') else None})
    adapters = []; models = pool(st, tags, main); routes = []
    try:
        import nightshift_compat as compat
        if (st.get('settings', 'adaptive', {}) or {}).get('mode') == 'automatic':
            _, adapters = compat.select_for_model(enabled_adapters(st), tags, main)
        prof = compat.profiles(tags); every = [dict(a, label=(a.get('repo') or a.get('name') or a['id']).split('/')[-1]) for a in st.list('adapter') if a.get('path')]; by = {}
        for a in every:
            for f in compat.fits(a, prof): by.setdefault(f['model'], []).append({'label': a['label'], 'relation': f['relation'], 'check': f['check'], 'enabled': bool(a.get('enabled'))})
        for r in rows: r['loras'] = by.get(r['name'], [])
    except (OSError, ValueError, KeyError): pass
    import nightshift_qualify as q
    main_row = next((r for r in rows if r['main']), None)
    main_text = (f'{main} (hoofdmodel' + (', gekeurd' if (main_row or {}).get('profile') and main_row['profile'].get('verdict') != 'failed' else '') + ')') if main else 'hoofdmodel van de run'
    lora_for_main = any('codex-adapted' in str(l['label']).lower() for l in (main_row or {}).get('loras') or [])
    for k, t in TASKS.items():
        kind, name = route(k, models, adapters, cfg.get('routes'))
        if main in (cfg.get('main_off') or []) and models and kind != 'model': kind, name = 'model', substitute(k, models)
        target = t['target']; off = None
        if k == 'app' and not lora_for_main: target = 'Hoofdmodel'           # the Codex-adapted LoRA only belongs to Inkling-2-Mini
        if kind is None and k == '3d':
            idle = next((r for r in rows if r['specialism'] == '3d' and not r['main'] and not r['enabled']), None)
            if idle: name = f'{idle["name"]} staat uit: zet "Codex mag kiezen" aan op de modelkaart'; off = idle['name']
        routes.append({'key': k, 'label': t['label'], 'target': target, 'choice': (cfg.get('routes') or {}).get(k) or 'auto', 'off': off,
                       'now': name if kind in ('model', 'lora') else main_text if kind == 'main' else None, 'missing': name if kind is None else None})
    routes += [dict(FIXED[0], choice='fixed', now='het vision-model van de run, anders het hoofdmodel', missing=None), dict(FIXED[1], choice='fixed', now='Codex, als die bij de run als hulp aan staat', missing=None)]
    return {'models': sorted(rows, key=lambda r: (not r['main'], not r['enabled'], r['name'].lower())), 'error': err, 'hardware': hw, 'routes': routes, 'adapters': [a['label'] for a in adapters],
            'specialisms': [{'key': k, 'label': v[0]} for k, v in info.SPECIALISMS.items()]}

def _net(fn):
    from nightshift_v2lib import _net as net
    return net(fn)
def parse_repo(text):
    """owner/name from a pasted Hugging Face link or name, else None."""
    s = str(text or '').strip()
    m = re.fullmatch(r'(?:https?://)?(?:www\.)?(?:huggingface\.co|hf\.co)/([\w.-]+/[\w.-]+?)(?:[/?#].*)?', s) or re.fullmatch(r'([\w.-]+/[\w.-]+)', s)
    return repo_id(m.group(1)) if m else None
EXPAND = ('gguf', 'siblings', 'cardData', 'tags', 'downloads', 'likes', 'lastModified', 'gated', 'pipeline_tag', 'sha')
def _query(params): return '/api/models?' + urllib.parse.urlencode(params + [('expand[]', x) for x in EXPAND])

def sees_images(row):
    """A GGUF repository with a vision projector (mmproj): Ollama can then show the model images."""
    from nightshift_hub import is_projector
    return any(is_projector(x.get('rfilename') or '') and str(x.get('rfilename') or '').lower().endswith('.gguf') for x in row.get('siblings') or [])

def search(query, hub=None, hw=None, kind='model'):
    """kind 'model': language models (no LoRA repositories); 'vision': only models with a vision projector."""
    from nightshift_v2lib import _looks_like_lora
    query = str(query or '').strip(); kind = kind if kind in ('model', 'vision') else 'model'
    if not 2 <= len(query) <= 200: raise ValueError('Typ een zoekwoord van 2 tot 200 tekens.')
    hub = hub or Hub(); repo = parse_repo(query) if '/' in query else None
    rows = _net(lambda: hub.json(_query([('search', repo or query), ('filter', 'gguf'), ('limit', '40'), ('sort', 'downloads')]))); hw = hw or hardware(_tags()[0])
    rows = [r for r in rows if r.get('id') and (r['id'] == repo or (r.get('pipeline_tag') in (None, 'text-generation', 'image-text-to-text', 'any-to-any')
                                                                     and not _looks_like_lora(r) and (kind != 'vision' or sees_images(r))))]
    cards = info.readmes(hub, rows); first = info.originals(hub, rows, cards); out = []
    for r in rows:
        files = gguf_files(r, hw); best = recommend(files); g = r.get('gguf') or {}
        if not files: continue
        out.append(dict(info.describe(r, cards.get(r['id']) or {}, first.get(info.original_of(r))), parameters=g.get('total'), architecture=g.get('architecture'), context=g.get('context_length'), versions=len(files),
                        best={k: best.get(k) for k in ('quant', 'size', 'estimated', 'fit')} if best else None, fit=(best or files[0])['fit'], vision=sees_images(r)))
    return {'query': query, 'kind': kind, 'open': repo, 'results': out, 'hardware': hw}

def tag_of(repo, filename): return f'hf.co/{repo}:{Path(filename).name}'
def detail(repo, hub=None, hw=None):
    hub = hub or Hub(); repo = parse_repo(repo)
    if not repo: raise ValueError('Ongeldige repository.')
    meta = _net(lambda: hub.inspect(repo)); tags = _tags()[0]; hw = hw or hardware(tags); files = gguf_files(meta, hw); best = recommend(files); have = {t['name'].lower() for t in tags}
    for f in files: f['tag'] = tag_of(repo, f['name']); f['installed'] = f['tag'].lower() in have or f'hf.co/{repo}:{f["quant"]}'.lower() in have
    card = info.readme(hub, repo, meta['sha']); g = meta.get('gguf') or {}; other = []
    if not best or best['fit']['level'] != 'gpu':  # the maker's own files are too large: look for smaller builds of the same model
        try:
            for r in hub.json(_query([('filter', 'base_model:quantized:' + repo), ('limit', '12'), ('sort', 'downloads')])):
                b = recommend(gguf_files(r, hw))
                if b and b['fit']['level'] == 'gpu' and not r.get('gated'): other.append({'id': r['id'], 'downloads': r.get('downloads') or 0, 'quant': b['quant'], 'size': b['size']})
        except (OSError, ValueError): pass
    first = info.originals(hub, [meta], {}).get(info.original_of(meta)) or {}
    if first: card = dict(card, **{k: v for k, v in first.items() if k in ('summary', 'does', 'results', 'limits', 'training')})
    return dict(info.describe(meta, card), revision=meta['sha'], card=card, files=files, recommended=(best or {}).get('name'), why=(best or {}).get('why'), parameters=g.get('total'), architecture=g.get('architecture'),
                context=g.get('context_length'), vision=any(is_projector(x.get('rfilename') or '') for x in meta.get('siblings') or []), other=other[:5], hardware=hw)


# ---------------------------------------------------------------- install through Ollama
def _pull(tag, progress, stop):
    req = urllib.request.Request(perf.ollama_url() + '/api/pull', data=json.dumps({'model': tag, 'stream': True}).encode(), headers={'Content-Type': 'application/json'}); last = 0.0; seen = ''; parts = {}
    words = {'verifying sha256 digest': 'SHA-256 controleren…', 'writing manifest': 'Model registreren…', 'success': 'Download voltooid.'}
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=600) as r:
        for line in r:
            if stop(): return False
            try: d = json.loads(line)
            except ValueError: continue
            if d.get('error'): raise ValueError('Ollama kan dit model niet ophalen: ' + str(d['error'])[:300])
            if d.get('total') and d.get('digest'):
                parts[d['digest']] = (d.get('completed') or 0, d['total']); done, total = (sum(x[n] for x in parts.values()) for n in (0, 1))
                if time.monotonic() - last > .5: last = time.monotonic(); progress(f'Downloaden: {done / total:.0%} van {total / GB:.1f} GB')
            elif d.get('status') in words and d['status'] != seen: seen = d['status']; progress(words[seen], True)
            if d.get('status') == 'success': return True
    raise ValueError('De download stopte voortijdig; klik opnieuw op Installeren om verder te gaan waar hij was.')

def _drop_stops(name):
    """Forget stop words that came along with a download. Weights, template and vision part stay the same (Ollama only writes a new manifest)."""
    if not (perf.ollama('/api/show', {'model': name}, 60).get('parameters') or '').count('stop '): return False
    perf.ollama('/api/create', {'model': name, 'from': name, 'parameters': {'stop': []}, 'stream': False}, 120); return True

def load_check(name, num_ctx=8192, repaired=False, fix_stops=True):
    """Really load the model and ask for one action in JSON, the way a run does. Says nothing about quality."""
    fmt = {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['read', 'write']}, 'path': {'type': 'string'}}, 'required': ['action', 'path'], 'additionalProperties': False}; t = time.monotonic()
    try:
        r = perf.ollama('/api/chat', {'model': name, 'stream': False, 'format': fmt, 'keep_alive': 0, 'options': {'num_ctx': num_ctx, 'num_predict': 2048, 'temperature': 0},
                                      'messages': [{'role': 'user', 'content': 'Reply with one JSON object that reads the file src/main.js: {"action":"read","path":"src/main.js"}'}]}, 900)
        text = str((r.get('message') or {}).get('content') or '').strip()
        if not text and not (r.get('message') or {}).get('thinking') and (r.get('eval_count') or 0) <= 3 and not repaired and fix_stops and _drop_stops(name):
            return load_check(name, num_ctx, True)  # cut off at the first token: a stop word of the download is how this model starts every answer
        if not text: return {'check': 'failed', 'check_text': 'laadtest mislukt: het model laadt, maar geeft een leeg antwoord'}
        v = json.loads(text); ok = v.get('action') == 'read' and 'main.js' in str(v.get('path'))
        n, d = r.get('eval_count') or 0, (r.get('eval_duration') or 0) / 1e9; speed = f', {n / d:.0f} tokens/s' if d and n >= 10 else ''
        return {'check': 'ok' if ok else 'failed', 'check_text': f'laadtest geslaagd in {time.monotonic() - t:.0f} s{speed}' + (' (verkeerde stopwoorden van de download verwijderd)' if repaired else '') if ok else 'antwoordde niet met de gevraagde actie'}
    except (OSError, ValueError, AttributeError) as e:
        body = ''
        try: body = e.read(400).decode('utf-8', 'replace')
        except Exception: pass
        return {'check': 'failed', 'check_text': f'laadtest mislukt: {(body or str(e))[:200]}'}

def qualify(name, progress=lambda *a: None, stop=lambda: False):
    import nightshift_qualify as q
    return q.qualify(name, progress, stop)

def check(name, progress=lambda *a: None, st=None, stop=lambda: False, repair=True):
    """Load test, then the full model qualification (nightshift_qualify). A harmful stop word is repaired in a variant
    (repair=True) and that variant is qualified too; the original stays as it was."""
    import nightshift_intelligence_service as svc
    import nightshift_qualify as q
    svc.require_idle(); st = st or _store(); progress('Laadtest: model laden en één actie laten geven…', True)
    res = load_check(name, fix_stops=False)  # never change the model itself; a stop word is repaired in a variant below
    prof = None
    if res['check'] == 'ok' or 'leeg antwoord' in res.get('check_text', ''):
        progress('Modelkeuring: template, stopwoorden, tekst, JSON, schema, thinking, tools, vision en exacte wijzigingen meten…', True)
        prof = qualify(name, progress, stop)
        if prof['verdict'] == 'failed': res = {'check': 'failed', 'check_text': q.summary(prof)}
        else: res = {'check': 'ok', 'check_text': (res['check_text'] + ' · ' if res['check'] == 'ok' else '') + q.summary(prof)}
    cfg = settings(st); row = cfg.setdefault('items', {}).setdefault(name, {}); first = row.get('check') != 'ok' and 'enabled_by_owner' not in row; row.update(res)
    if prof: row['profile'] = prof
    if res['check'] != 'ok': row['enabled'] = False
    elif first and row.get('repo'): row['enabled'] = True
    st.put('settings', 'models', cfg); on = bool(row.get('enabled'))
    out = {'status': 'installed', 'name': name, 'enabled': on, 'profile': prof, 'message': ('Klaar: ' if res['check'] == 'ok' else 'Uitgezet: ') + res['check_text'] + ('. Codex kan dit model nu kiezen.' if on else '.')}
    if repair and prof and prof.get('repair'):
        progress('Stopwoorden repareren in een eigen variant (het origineel blijft ongewijzigd)…', True)
        try: out['variant'] = repair_model(name, progress, st, stop)
        except (OSError, ValueError) as e: out['message'] += f' Reparatie mislukt: {str(e)[:200]}'
        else: out['message'] += f' Gerepareerde variant: {out["variant"]["name"]} — {out["variant"]["message"]}'
    return out

def repair_model(name, progress=lambda *a: None, st=None, stop=lambda: False):
    """Variant without the harmful stop words of the last qualification, with the same settings, then qualified itself."""
    import nightshift_qualify as q
    st = st or _store(); cfg = settings(st); row = (cfg.get('items') or {}).get(name) or {}
    remove = ((row.get('profile') or {}).get('repair') or {}).get('remove_stops') or q.harmful_stops(q.stop_words(perf.ollama('/api/show', {'model': name}, 60).get('parameters')))
    if not remove: raise ValueError('Er is niets te repareren: geen stopwoorden die het redeneren afbreken.')
    new = q.repair(name, remove); progress(f'Variant {new} gemaakt zonder {", ".join(remove)}.', True)
    cfg = settings(st); items = cfg.setdefault('items', {})
    items[new] = {k: v for k, v in row.items() if k in ('specialism', 'repo', 'revision', 'file')} | {'repaired_from': name, 'removed_stops': remove}
    st.put('settings', 'models', cfg)
    r = check(new, progress, st, stop, repair=False)
    return {'name': new, 'enabled': r['enabled'], 'message': r['message']}

def profile_of(name, st=None, digest=None):
    """The stored qualification of a model; None when it was never qualified or the model changed since (other digest)."""
    try: prof = ((settings(st).get('items') or {}).get(name) or {}).get('profile')
    except Exception: return None
    if not prof or (digest and prof.get('digest') and prof['digest'] != digest): return None
    return prof

def install(repo, filename, progress, stop=lambda: False, hub=None, st=None, hw=None):
    """Pull one GGUF with Ollama (which checks the SHA-256), load test, and only then offer it to Codex."""
    import nightshift_intelligence_service as svc
    st = st or _store(); d = detail(repo, hub, hw); f = next((x for x in d['files'] if x['name'] == filename), None)
    if not f: raise ValueError('Dit bestand staat niet in de repository.')
    if d['gated']: raise ValueError('Deze repository is afgeschermd; Night Shift logt niet in bij Hugging Face.')
    if f['fit']['level'] == 'no': raise ValueError('Dit model is te groot voor deze pc; kies een kleinere versie.')
    free = d['hardware']['disk_free']
    if free < f['size'] + 5 * GB: raise ValueError(f'Te weinig schijfruimte: nodig {f["size"] / GB + 5:.0f} GB, vrij {free / GB:.0f} GB.')
    tag = f['tag']; progress(f'Ophalen via Ollama: {tag} ({f["size"] / GB:.1f} GB)', True)
    if not _pull(tag, progress, stop): return {'status': 'paused', 'message': 'Gepauzeerd. Klik opnieuw op Installeren om verder te gaan waar hij was.'}
    key = (d['specialisms'] or [{}])[0].get('key', ''); cfg = settings(st)
    cfg.setdefault('items', {})[tag] = {'enabled': False, 'specialism': key, 'repo': d['id'], 'revision': d['revision'], 'file': f['name']}; st.put('settings', 'models', cfg)
    if svc.active_run(): return {'status': 'installed', 'name': tag, 'enabled': False, 'message': 'Gedownload, maar nog uit: er loopt een run en die gebruikt de videokaart. Doe daarna de laadtest.'}
    progress('Laadtest: model laden en één actie laten geven…', True); return check(tag, progress, st)
