"""Which LoRA fits which model on this PC, and which model a LoRA needs.

Measured, not guessed: the layer names and sizes are read from both .gguf headers, the same test llama.cpp does when it loads.
  trained  the LoRA was made for this model (or another build of it)
  derived  the layers fit, but the model is a further trained version: it loads, the effect on quality is unknown
Names and cards only decide between those two, and which model to offer when none on this PC fits."""
from __future__ import annotations
import re, threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import nightshift_hubinfo as info
import nightshift_perf as perf

_lock = threading.Lock(); _profiles = {}; _facts = {}
_PLAIN = {'', 'it', 'instruct', 'chat', 'base', 'instruct-2507', 'thinking'}
_ADAPTER_WORDS = {'lora', 'qlora', 'adapter', 'adapted', 'peft'}


# ---------------------------------------------------------------- facts from the files
def facts(path):
    """{'arch', 'shapes': {tensor: sizes}} of a .gguf, from its header only (0.2 s for a 14 GB model); None when unreadable."""
    try: p = Path(path); s = p.stat(); key = (str(p), s.st_size, s.st_mtime_ns)
    except (OSError, TypeError): return None
    if key not in _facts:
        try:
            from nightshift_lora_convert import read_gguf_info
            g = read_gguf_info(p); _facts[key] = {'arch': str(g['kv'].get('general.architecture') or ''), 'shapes': {n: tuple(t[0]) for n, t in g['tensors'].items()}}
        except Exception: return None
    return _facts[key]

def shape_fit(lora, model):
    """(True | False | None, reason): do all LoRA layers exist in this model with the same sizes? None: not readable."""
    a, b = facts(lora), facts(model)
    if not a or not b: return None, 'bestand niet leesbaar'
    if a['arch'] != b['arch']: return False, f'andere bouw ({a["arch"] or "onbekend"} in plaats van {b["arch"] or "onbekend"})'
    layers = [n[:-7] for n in a['shapes'] if n.endswith('.lora_a')]
    if not layers: return None, 'geen LoRA-lagen gevonden'
    for n in layers:
        want, up, down = b['shapes'].get(n), a['shapes'][n + '.lora_a'], a['shapes'].get(n + '.lora_b')
        if not want: return False, f'laag {n} bestaat niet in dit model'
        if not down or len(want) < 2 or len(up) < 2 or len(down) < 2: return False, f'laag {n} is onvolledig'
        sizes = (down[1], up[1]) if n.startswith('token_embd') else (up[0], down[1])
        if sizes != tuple(want[:2]) or (not n.startswith('token_embd') and up[1] != down[0]): return False, f'laag {n} heeft een andere grootte'
    return True, f'alle {len(layers)} lagen passen'


# ---------------------------------------------------------------- what a model on this PC is
def identity(kv, name='', parent=''):
    """(own names, names of the model it was made from) from the GGUF fields and the tag."""
    base = str(kv.get('general.basename') or ''); size = str(kv.get('general.size_label') or ''); fine = str(kv.get('general.finetune') or ''); own = []
    if base and size and re.fullmatch(r'[\d.]+[BM]|[A-Za-z]+', size) and size.lower() not in base.lower(): base = f'{base}-{size}'
    origin = [str(kv[k]) for k in sorted(kv) if re.fullmatch(r'general\.base_model\.\d+\.(?:repo_url|name)', k) and kv[k]]
    hub = next((x[6:].split(':')[0] for x in (name, parent) if str(x).startswith('hf.co/')), '')
    if hub: own.append(re.sub(r'(?i)[-_.]?gguf$', '', hub))
    elif re.fullmatch(r'[a-z0-9.-]+:[\d.]+b', name): own.append(name.replace(':', '-'))
    changed = fine.lower() not in _PLAIN or bool(re.search(r'(?i)uncensored|abliterat|heretic|distill|merge', ' '.join([name, hub, str(kv.get('general.name') or '')])))
    if hub and base and info._tokens(hub)[:1] != info._tokens(base)[:1] or (hub and base and re.findall(r'\d+\.\d+', hub.split('/')[-1])[:1] != re.findall(r'\d+\.\d+', base)[:1]): base = ''  # the file names another model than its repository
    if base and fine.lower() in _PLAIN - {''} and _tuned(fine): base = f'{base}-{fine}'
    if base: (origin if changed else own).append(base)
    return own, origin

def profile(tag, st=None):
    """{'name','path','arch','own','from'} of one Ollama model; cached on its digest."""
    key = (tag.get('name'), tag.get('digest'))
    if key in _profiles: return _profiles[key]
    d = perf.ollama('/api/show', {'model': tag['name']}, 20); kv = d.get('model_info') or {}
    files = [Path(x.strip()) for x in re.findall(r'^FROM\s+(.+)$', d.get('modelfile') or '', re.M)]; files = [p for p in files if p.is_file()]
    own, origin = identity(kv, tag['name'], str((tag.get('details') or {}).get('parent_model') or ''))
    row = {'name': tag['name'], 'path': str(max(files, key=lambda p: p.stat().st_size)) if files else '', 'arch': str(kv.get('general.architecture') or (tag.get('details') or {}).get('family') or ''), 'own': own, 'from': origin}
    with _lock: _profiles[key] = row
    return row

def profiles(tags):
    def one(t):
        try: return profile(t)
        except (OSError, ValueError, KeyError): return None
    tags = [t for t in tags if t.get('name')]
    if not tags: return []
    with ThreadPoolExecutor(6) as ex: return [p for p in ex.map(one, tags) if p]


# ---------------------------------------------------------------- LoRA <-> model
def _tuned(name):
    """'chat' | 'base' | '': an instruct model and its raw base have other weights, also when the layers are equal."""
    t = set(info._tokens(name)); return 'chat' if t & {'it', 'instruct', 'chat'} else 'base' if 'base' in t else ''

def made_for(bases, names):
    """Is one of these base models the same model as one of these names?"""
    for b in bases or []:
        for n in names or []:
            if _tuned(b) != _tuned(n): continue
            if info.base_match([b], n) == 'yes': return True
            want, t = info._tokens(n), info._tokens(b)  # a converted LoRA often names the original LoRA repository as its base
            if want and t[:len(want)] == want and _ADAPTER_WORDS & set(t[len(want):]): return True
    return False

def lora_bases(item):
    b = item.get('origin') or item.get('base_model') or []
    return [b] if isinstance(b, str) else [str(x) for x in b]

def relation(bases, p): return 'trained' if made_for(bases, p['own']) else 'derived'

def fits(item, rows):
    """Every model on this PC that this installed LoRA can really be loaded on, best first. Failed pairs stay visible as such."""
    a = facts(item.get('path')); out = []; pairs = item.get('pairs') or {}
    for p in rows:
        if not a or p['arch'] != a['arch'] or not p['path']: continue
        ok, why = shape_fit(item['path'], p['path'])
        if not ok: continue
        t = pairs.get(p['name']) or {}
        out.append({'model': p['name'], 'relation': relation(lora_bases(item), p), 'why': why, 'check': t.get('check'), 'check_text': t.get('text')})
    return sorted(out, key=lambda r: (r['check'] == 'failed', r['relation'] != 'trained', r['model']))

def automatic_fits(item, rows):
    """Automatic routing needs both a matching base and matching tensors."""
    return [f for f in fits(item, rows) if f['relation'] == 'trained' and f['check'] != 'failed']

def select_for_model(items, tags, name):
    rows = profiles([t for t in tags if t.get('name') == name]) if items and name else []
    row = next((p for p in rows if p['name'] == name and p['path'] and p['arch']), None)
    if not row: return None, []
    return row, [a for a in items if automatic_fits(a, [row])]

def by_name(bases, rows):
    """Models on this PC for a LoRA that is not downloaded yet: names only, so 'probably'."""
    out = []
    for p in rows:
        if made_for(bases, p['own']): out.append({'model': p['name'], 'relation': 'trained'})
        elif made_for(bases, p['from']): out.append({'model': p['name'], 'relation': 'derived'})
    return sorted(out, key=lambda r: (r['relation'] != 'trained', r['model']))

def record(st, item_id, model, ok, text):
    """Remember a load test (or a failure during a run) of this LoRA on this model."""
    row = st.get('adapter', item_id)
    if row: st.put('adapter', item_id, dict(row, pairs=dict(row.get('pairs') or {}, **{model: {'check': 'ok' if ok else 'failed', 'text': str(text)[:300]}})))


# ---------------------------------------------------------------- which model does a LoRA need, and can this PC run it?
def origin(meta, hub, steps=4, names=None):
    """Follow 'adapter of' and 'quantized from' to the real model, e.g. X-lora-GGUF -> X-lora -> X."""
    names = info.bases_of(meta) or list(names or []); seen = {str(meta.get('id') or '')}; row = None
    while names and steps:
        steps -= 1; name = names[0]
        if not re.fullmatch(r'[\w.-]+/[\w.-]+', name) or name in seen: break
        seen.add(name)
        try: row = hub.json('/api/models/' + name)
        except (OSError, ValueError): return {'id': name, 'found': False}
        via = [t.split(':', 2)[2] for t in row.get('tags') or [] if isinstance(t, str) and re.match(r'base_model:(?:adapter|quantized):', t)]
        if not via:  # a copy under another account (unsloth/X of org/X) is still the same model
            via = [b for b in info.bases_of(row) if _tuned(b) == _tuned(name) and [t for t in info._tokens(b) if t not in info._FILLER] == [t for t in info._tokens(name) if t not in info._FILLER]]
        if not via: break
        names = via
    return {'id': row.get('id') or names[0], 'found': True, 'gated': bool(row.get('gated')), 'parameters': (row.get('safetensors') or {}).get('total') or (row.get('gguf') or {}).get('total')} if row else ({'id': names[0], 'found': False} if names else None)

def offers(base, hub, hw, limit=5, parameters=None):
    """GGUF builds of this model that Ollama can fetch, with the version that fits this PC best."""
    import nightshift_models as nsm
    rows = []
    for params in ([('filter', 'base_model:quantized:' + base), ('filter', 'gguf'), ('limit', '15'), ('sort', 'downloads')], [('search', base), ('filter', 'gguf'), ('limit', '3')]):
        try: rows += [r for r in hub.json(nsm._query(params)) if params[0][0] == 'filter' or r.get('id') == base]
        except (OSError, ValueError): pass
    good, small = [], []
    for r in rows:
        if r.get('gated') or not r.get('id') or any(x['id'] == r['id'] for x in good): continue
        files = nsm.gguf_files(r, hw); best = nsm.recommend(files); exact = r['id'] == base or made_for([re.sub(r'(?i)[-_.]?gguf$', '', r['id'])], [base]); total = (r.get('gguf') or {}).get('total')
        if not exact and not (parameters and total and abs(total / parameters - 1) < .02): continue  # distilled or merged into another size: the LoRA cannot fit
        if best: good.append({'id': r['id'], 'file': best['name'], 'quant': best['quant'], 'size': best['size'], 'estimated': bool(best.get('estimated')), 'exact': exact, 'fit': best['fit'], 'why': best.get('why'), 'downloads': r.get('downloads') or 0})
        elif files: small.append(files[0]['size'])
    if any(x['exact'] for x in good): good = [x for x in good if x['exact']]
    if not good and not small and parameters and nsm.fit(parameters * 4.1 / 8, hw)['level'] == 'no': small = [int(parameters * 4.1 / 8)]  # only offered in parts: estimate from the parameter count
    return {'options': sorted(good, key=lambda r: (r['fit']['level'] != 'gpu', -r['downloads']))[:limit], 'too_large': min(small) if small and not good else None}

def needs(meta, hub, rows, hw, names=None):
    """For one LoRA on Hugging Face: its model, the models on this PC it fits, and what to download when there is none."""
    base = origin(meta, hub, names=names); names = list(dict.fromkeys(([base['id']] if base else []) + (info.bases_of(meta) or list(names or [])))); have = by_name(names, rows)
    out = {'base': base, 'installed': have, 'options': [], 'too_large': None}
    if base and not any(x['relation'] == 'trained' for x in have): out.update(offers(base['id'], hub, hw, parameters=base.get('parameters')))
    return out
