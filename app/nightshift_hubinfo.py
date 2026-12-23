"""What does this LoRA or model do? Readable facts from a Hugging Face card: specialism, summary, results, limits, fit.
Everything taken from a card is the maker's claim (untrusted text): it is only shown, never executed or followed."""
from __future__ import annotations
import re, threading
from concurrent.futures import ThreadPoolExecutor, wait

# key: (Dutch label, one Dutch sentence, strong words, weak words). Strong words count three times.
SPECIALISMS = {
    '3d': ('3D en shaders', 'Three.js-scènes, WebGL, GLSL-shaders en procedurele vormen bouwen.', r'three\.?js|webgl|webgpu|glsl|shaders?|3d-?(?:coder|generation|scenes?|modell?ing)|voxel|texel|procedural|blender', r'3d|mesh|geometry|scene|glb|gltf'),
    'frontend': ('Websites en UI', "Webpagina's, componenten en vormgeving in HTML, CSS en JavaScript maken.", r'frontend|front-end|web-?design|tailwind|ui-?(?:design|coder|gen)|landing-?pages?|html', r'css|react|svelte|vue|layout|responsive'),
    'code': ('Programmeren', 'Code schrijven, aanpassen en fouten oplossen.', r'coder|coding|codex|opencode|swe(?:-?bench)?|programming|code-?generation', r'code|python|javascript|typescript|rust|refactor|bug(?:s|fix)?|repository'),
    'agent': ('Agent en tools', 'Zelfstandig in stappen werken en hulpmiddelen aanroepen.', r'agentic|agents?|tool-?(?:use|calling|calls)|function-?calling|mcp|hermes|bdb', r'tools?|terminal|shell|workflow|browser'),
    'debug': ('Vastlopen voorkomen', 'Herhaling en eindeloos nadenken tegengaan, zodat het model afmaakt waar het aan begint.', r'anti-?loops?|plan-then-stop|overthink(?:ing)?|loop(?:ing|s)|repetition', r'stops?|stuck|early exit'),
    'reasoning': ('Redeneren', 'Stap voor stap nadenken over lastige vragen, wiskunde en logica.', r'reasoning|chain-of-thought|cot|math|gpqa|aime|distill(?:ed)?', r'logic|thinking|proof'),
    'security': ('Beveiliging', 'Kwetsbaarheden en veilige code beoordelen.', r'cyber-?security|pentest|vulnerabilit\w+|infosec|ctf|cve', r'security|exploit|secure'),
    'writing': ('Schrijven', 'Teksten, verhalen en marketing schrijven.', r'copywriting|writers?|humanizer|storytelling|creative-?writing|novel|role-?play|tweets?|marketing', r'writing|writer|story|style|blog|social'),
    'vision': ('Beeld begrijpen', 'Afbeeldingen en schermafbeeldingen bekijken en beoordelen.', r'vision|vlm?|ocr', r'images?|screenshots?|image-text-to-text|multimodal'),
    'language': ('Taal en vertalen', 'Beter werken in een bepaalde taal of vertalen.', r'translation|dutch|nederlands|multilingual', r'language|german|french|chinese'),
    'uncensored': ('Minder weigeringen', 'Weigert minder vaak; zegt niets over betere code.', r'uncensored|abliterated|heretic|decensored', r'refusals?'),
}

def _count(rx, text): return len(set(re.findall(r'(?<![a-z0-9])(?:' + rx + r')(?![a-z0-9])', text)))

def specialisms(name='', tags=(), datasets=(), text='', limit=3):
    """Ranked specialism keys. Name, tags and datasets weigh more than the card text."""
    head = ' '.join([re.sub(r'[/_]', ' ', str(name))] + [str(t) for t in tags if not re.match(r'(?:base_model|license|region|arxiv|dataset):', str(t))] + [re.sub(r'[/_]', ' ', str(d)) for d in datasets]).lower()
    own = re.sub(r'(?<=[a-z0-9])-(?=[a-z])', ' ', re.sub(r'[/_]', ' ', str(name)).lower()) + ' ' + str(name).lower()  # what the maker calls it says most
    head = re.sub(r'(?<=[a-z0-9])-(?=[a-z])', ' ', head) + ' ' + head; body = str(text or '').lower()[:6000]; rows = []
    for n, (key, (_l, _s, strong, weak)) in enumerate(SPECIALISMS.items()):
        score = 6 * _count(strong, own) + 6 * _count(strong, head) + 2 * _count(weak, head) + min(4, _count(strong, body)) + min(2, _count(weak, body)) * .5
        if score >= 3: rows.append((-score, n, key))
    rows.sort(); return [k for s, _n, k in rows if -s >= -rows[0][0] * .25][:limit]

def chips(keys): return [{'key': k, 'label': SPECIALISMS[k][0], 'does': SPECIALISMS[k][1]} for k in keys if k in SPECIALISMS]

# Concrete things a card names: they tell two models with the same specialism apart.
SKILLS = {
    '3d': (('Three.js', r'three\.?js'), ('WebGPU', r'webgpu'), ('GLSL-shaders', r'glsl|shaders?'), ('voxels', r'voxels?'), ('GLB-export', r'glb|gltf'), ('Blender', r'blender|bpy'), ('CadQuery', r'cadquery|openscad'), ('Godot', r'godot'), ('Unity', r'unity3d|unity engine')),
    'frontend': (('HTML/CSS', r'html|css'), ('React', r'react'), ('Vue', r'vue'), ('Svelte', r'svelte'), ('Tailwind', r'tailwind(?:css)?'), ('SVG', r'svg'), ('landingspagina\'s', r'landing-?\s?pages?')),
    'code': (('Python', r'python'), ('JavaScript', r'javascript'), ('TypeScript', r'typescript'), ('Rust', r'rust'), ('C++', r'c\+\+'), ('SQL', r'sql'), ('terminal', r'terminal|shell|bash'), ('SWE-bench', r'swe-?bench')),
    'agent': (('tool-aanroepen', r'tool-?\s?(?:use|calling|calls)|function-?\s?calling'), ('MCP', r'mcp'), ('terminal', r'terminal|shell|bash'), ('browser', r'browser'), ('lange taken', r'long-?\s?horizon|multi-?\s?step')),
}
def headline(keys, row, info):
    """One distinguishing Dutch line: the specialism plus what the maker names; the general sentence when nothing is named."""
    if not keys: return None
    text = ' '.join([str(row.get('id', '')).split('/')[-1].replace('-', ' ')] + [str(t) for t in row.get('tags') or [] if not re.match(r'(?:base_model|license|region|arxiv|dataset):', str(t))] + [str(info.get(k, '')) for k in ('summary', 'does')]).lower()
    named = [n for n, rx in SKILLS.get(keys[0], ()) if _count(rx, text)][:5]
    return f"{SPECIALISMS[keys[0]][0]}: {', '.join(named)}" if named else SPECIALISMS[keys[0]][1]

def datasets_of(row):
    card = row.get('cardData') or {}; d = card.get('datasets'); d = [d] if isinstance(d, str) else d or []
    return [str(x) for x in d if isinstance(x, str)][:8]

def bases_of(row):
    card = row.get('cardData') or {}; b = card.get('base_model'); b = [b] if isinstance(b, str) else b or []
    if not b: b = [t.rsplit(':', 1)[-1] for t in row.get('tags') or [] if isinstance(t, str) and t.startswith('base_model:')]
    return list(dict.fromkeys(str(x) for x in b if isinstance(x, str)))[:4]


# ---------------------------------------------------------------- base model fit
_FILLER = {'gguf', 'i1', 'it', 'instruct', 'base', 'bf16', 'fp16', 'f16', '4bit', '8bit', 'bnb', 'unsloth', 'mlx', 'hf', 'nvfp4', 'int4', 'int8', 'awq', 'gptq', 'chat', '128k', 'latest'}
def _tokens(name):
    n = re.sub(r'(?<=[a-z])(?=\d)', '-', str(name).rsplit('/', 1)[-1].lower())
    return [t for t in re.split(r'[^a-z0-9.]+', n) if t]
def base_match(bases, mine):
    """'yes' | 'no' | 'unknown': was this LoRA trained on (a build of) the configured base model?"""
    if not bases or not mine: return 'unknown'
    want = _tokens(mine)
    for b in bases:
        t = _tokens(b)
        if t[:len(want)] == want and all(x in _FILLER for x in re.sub(r'(?<=[a-z])-(?=\d)', '', '-'.join(t[len(want):])).split('-') if x): return 'yes'
    return 'no'


# ---------------------------------------------------------------- card text
_SECTIONS = {'results': r'results?|benchmark|eval|performance|comparison|scores?', 'limits': r'limitation|caveat|known issues?|risks?|not for|out.of.scope|warning',
             'usage': r'usage|how to|quick ?start|system prompt|recommended|settings|inference|running', 'training': r'training|fine-?tun|dataset|\bdata\b|recipe|hyperparam',
             'does': r'what (?:it|this)|features?|highlights?|capabilit|intended use|use cases?|when to use|best for|improv|overview|about|description|purpose'}

def plain(md):
    """Markdown/HTML to plain text. The result is only ever shown as text."""
    s = re.sub(r'(?s)```.*?(?:```|\Z)', '\n', md); s = re.sub(r'(?s)<!--.*?-->', '', s); s = re.sub(r'(?is)<(style|script)\b.*?</\1>', '', s)
    s = re.sub(r'\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)', '', s); s = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', s)
    s = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', s); s = re.sub(r'<[^>\n]{1,400}>', '', s); s = re.sub(r'https?://\S+', '', s); rows = []
    for l in s.splitlines():
        l = l.strip()
        if l.startswith('|'):
            if re.fullmatch(r'[|:\-\s]+', l): continue
            l = ' · '.join(c.strip() for c in l.strip('|').split('|') if c.strip())
        l = re.sub(r'^(?:>\s*)+', '', l); l = re.sub(r'^[-*+]\s+', '• ', l); l = re.sub(r'(\*\*|__|`)', '', l); l = re.sub(r'(?<!\w)\*(\S[^*]*)\*', r'\1', l)
        rows.append(l.replace('&nbsp;', ' ').replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>').strip())
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(rows)).strip()

def _cut(text, n):
    text = text.strip()
    if len(text) <= n: return text
    t = text[:n]; k = max(t.rfind('. '), t.rfind('\n')); return (t[:k + 1] if k > n * .5 else t.rsplit(' ', 1)[0]).rstrip() + ' …'

_NOISE = r'(?i)(?:quantized|static quants|weighted/imatrix|this (?:is|model is) a (?:quant|gguf)|for a convenient overview|note:|license|if you are unsure|this model was generated using|this is a vision model|the model weights were last|quantization made by|here (?:is|are) (?:a|some|the) |\(?sorted by size|see .{0,60}benchmarks|quick ?start|click here|get the weights|download|see (?:the )?(?:original|base)|join (?:us|our)|support (?:me|us)|if you find)'
def _tidy(q):
    """Heading numbers glued to the text and loose link labels are not part of a description."""
    q = re.sub(r'\[!\w+\]\s*(?:#+\s*)?', '', q); q = re.sub(r'^\d{1,2}[.)]?\s*(?=[A-Z][a-z])', '', q); q = re.sub(r'^(?:Summary|Overview|Introduction|Description)[:\s]+(?=[A-Z])', '', q)
    return re.sub(r'(?<=[.!?])\s+(?:Base model|Paper|Demo|GitHub|Dataset|Website|Blog|Technical report)\s*$', '', q).strip()
def readme_info(md):
    """{'summary', 'does', 'results', 'limits', 'training', 'usage'} as short plain texts (missing parts are left out)."""
    md = re.sub(r'(?s)\A﻿?\s*---\n.*?\n---\s*\n', '', str(md or '').replace('\r\n', '\n')); out = {}
    md = re.sub(r'(?s)```.*?(?:```|\Z)', '\n', md); parts = re.split(r'(?m)^#{1,5}\s+(.+?)\s*#*\s*$', md); blocks = [('', parts[0])] + list(zip(parts[1::2], parts[2::2]))
    for title, body in blocks:
        text = plain(body)
        if 'summary' not in out:
            for p in re.split(r'\n\s*\n', text):
                q = _tidy(' '.join(p.splitlines()).strip())
                if 'More Information Needed' in q: continue
                if len(q) >= 60 and ' · ' not in q and re.search(r'[a-z]{3,} [a-z]{2,} ', q) and not re.match(_NOISE, q): out['summary'] = _cut(q, 340); break
        if len(text) <= 30: continue
        for key, rx in _SECTIONS.items():
            if not re.search(rx, plain(title), re.I): continue
            if key == 'results' and key in out and len(re.findall(r'\d', text)) > 2 * len(re.findall(r'\d', out[key])): out[key] = _cut(text, 900)  # prefer the section with the numbers
            if key not in out: out[key] = _cut(text, 900)
            break
    if out.get('does', '').replace('\n', ' ') == out.get('summary', '-'): out.pop('does')
    return out

_cache = {}; _lock = threading.Lock()
def readme(hub, repo, sha, limit=600 * 1024):
    """Card facts of one exact revision, cached. {} when there is no readable card."""
    key = (repo, sha)
    with _lock:
        if key in _cache: return _cache[key]
    try: info = readme_info(hub.small(repo, sha, 'README.md', limit).decode('utf-8', 'replace'))
    except (OSError, ValueError, AttributeError): info = {}
    with _lock:
        if len(_cache) > 800: _cache.clear()
        _cache[key] = info
    return info

def readmes(hub, rows, seconds=9):
    """Cards for many search results at once; whatever is not in on time stays empty (and is cached for the next search)."""
    pool = ThreadPoolExecutor(10)
    jobs = {r['id']: pool.submit(readme, hub, r['id'], r['sha']) for r in rows if re.fullmatch(r'[0-9a-f]{40}', str(r.get('sha') or '')) and not r.get('gated')}
    wait(jobs.values(), timeout=seconds); pool.shutdown(wait=False, cancel_futures=True)
    return {k: (j.result() if j.done() and not j.cancelled() and not j.exception() else {}) for k, j in jobs.items()}

_REPACK = _FILLER | {'imatrix', 'quant', 'quants', 'quantized', 'mtp', 'repacked', 'q4', 'q8', 'k', 'm', 'ud'}
def _core(name): return [t for t in re.split(r'[^a-z0-9.]+', str(name).rsplit('/', 1)[-1].lower()) if t and t not in _REPACK]
def original_of(row):
    """The model this repository only repackages, else None. The names must agree: a base model is not the original of a new training."""
    rid = str(row.get('id', '')); names = bases_of(row) + [t.rsplit(':', 1)[-1] for t in row.get('tags') or [] if isinstance(t, str) and t.startswith('base_model:')]
    return next((b for b in names if re.fullmatch(r'[\w.-]+/[\w.-]+', b) and b.split('/')[0] != rid.split('/')[0] and _core(b) == _core(rid)), None)

def originals(hub, rows, cards, seconds=6):
    """Cards of the original models behind repackaged results: those say what the model does, the repackager only lists files."""
    want = list(dict.fromkeys(o for o in (original_of(r) for r in rows) if o)); have = {o: cards[o] for o in want if cards.get(o)}; rest = [o for o in want if o not in have][:20]
    if not rest: return have
    pool = ThreadPoolExecutor(10); jobs = {o: pool.submit(lambda o=o: readme(hub, o, hub.inspect(o)['sha'])) for o in rest}
    wait(jobs.values(), timeout=seconds); pool.shutdown(wait=False, cancel_futures=True)
    have.update({k: j.result() for k, j in jobs.items() if j.done() and not j.cancelled() and not j.exception() and j.result()}); return have

def describe(row, info, original=None):
    """The shared, readable part of a search result. `original`: card of the model this one repackages."""
    made_from = original_of(row)
    if made_from and (original or {}).get('summary'): info = dict(info, summary=original['summary'], does=original.get('does') or info.get('does', ''))
    data = datasets_of(row); keys = specialisms(row.get('id', ''), row.get('tags') or [], data, ' '.join(str(info.get(k, '')) for k in ('summary', 'does')))
    card = row.get('cardData') or {}; lic = card.get('license'); lic = ', '.join(map(str, lic)) if isinstance(lic, list) else lic
    if not lic: lic = next((t[8:] for t in row.get('tags') or [] if isinstance(t, str) and t.startswith('license:')), None)
    return {'id': row['id'], 'name': row['id'].split('/')[-1], 'author': row['id'].split('/')[0], 'downloads': row.get('downloads') or 0, 'likes': row.get('likes') or 0,
            'updated': str(row.get('lastModified') or '')[:10], 'gated': bool(row.get('gated')), 'specialisms': chips(keys), 'does': headline(keys, row, info),
            'summary': info.get('summary'), 'original': made_from, 'has_results': bool(info.get('results')), 'license': lic, 'datasets': data, 'base_models': bases_of(row)}
