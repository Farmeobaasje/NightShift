"""Model qualification ("modelkeuring"): measure what an installed Ollama model really does before a run relies on it.

15 December (MiMo-V2.6-Distill-Qwen-9B, bartowski Q6_K): Ollama imported the stop word "<think>" with the download. With
thinking on, every answer stopped at its first token; NightShift only found out when a run failed its preflight. Being
downloadable, installable and selectable says nothing about the chat template, stop words, JSON, thinking, tools or vision.

qualify() runs short, real requests and returns a compatibility profile. A capability counts as working only when it was
measured here: declared but failing is False, not tested is None. repair() makes a variant with corrected stop words; the
original model and its weights stay untouched (Ollama reuses the same blobs)."""
from __future__ import annotations
import base64, json, re, struct, time, urllib.error, zlib

import nightshift_anchors as anchors
import nightshift_perf as perf

VERSION = 1
CTX = 8192
THINK_STOP = re.compile(r'</?\s*(?:think|thinking|reasoning|thought)\b|<\|(?:begin_of_)?(?:think|thought)', re.I)
ACTION = {'type': 'object', 'properties': {'reasoning': {'type': 'string'}, 'action': {'type': 'string', 'enum': ['read', 'replace', 'done']},
                                            'path': {'type': 'string'}}, 'required': ['reasoning', 'action', 'path'], 'additionalProperties': False}
ANCHOR_EDIT = {'type': 'object', 'properties': {'from': {'type': 'string'}, 'to': {'type': 'string'}, 'content': {'type': 'string'}}, 'required': ['from', 'to', 'content'], 'additionalProperties': False}
EDIT = {'type': 'object', 'properties': {'old': {'type': 'string'}, 'new': {'type': 'string'}}, 'required': ['old', 'new'], 'additionalProperties': False}
READY = {'type': 'object', 'properties': {'ready': {'type': 'boolean'}}, 'required': ['ready'], 'additionalProperties': False}
TOOL = [{'type': 'function', 'function': {'name': 'read_file', 'description': 'Read a text file of the project.',
                                          'parameters': {'type': 'object', 'properties': {'path': {'type': 'string'}}, 'required': ['path']}}}]
# The edit probe repeats what failed most in run 20261215-220229 (45 misses): copy one line exactly from a numbered file
# that contains look-alike lines.
SOURCE = ['export function add(a, b) {', '  return a - b;', '}', '', 'export function sub(a, b) {', '  return a - b;  // verschil', '}', '',
          'export function mul(a, b) {', '  return a * b;', '}']
EDIT_TASKS = [('In functie add staat een fout: hij trekt af in plaats van op te tellen. Herstel alleen die regel.', 1, '  return a + b;'),
              ('In functie mul moet het resultaat afgerond worden met Math.round. Wijzig alleen die regel.', 9, '  return Math.round(a * b);')]


def red_png(size=32):
    """A plain red square as PNG (no image library needed) for the vision probe."""
    row = b'\x00' + b'\xdc\x14\x14' * size
    def chunk(kind, data): return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', size, size, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(row * size)) + chunk(b'IEND', b'')


def stop_words(parameters):
    """Stop words from the Modelfile parameters text of /api/show."""
    return [m.group(1).strip().strip('"') for m in re.finditer(r'(?m)^\s*stop\s+(.+?)\s*$', parameters or '')]


def harmful_stops(stops):
    """Stop words that end an answer as soon as the model starts or ends its reasoning block."""
    return [s for s in stops if THINK_STOP.search(s)]


def _err(e):
    body = ''
    try: body = e.read(400).decode('utf-8', 'replace')
    except Exception: pass
    try: body = json.loads(body).get('error') or body
    except (ValueError, AttributeError): pass
    return (body or str(e))[:240]


def chat(model, messages, fmt=None, think=None, tools=None, predict=768, keep='5m', timeout=600):
    import nightshift_lang as lang
    say = lang.Outgoing()
    messages = [dict(m, content=say.text(m['content'])) if isinstance(m.get('content'), str) and m.get('role') != 'assistant' else m for m in messages]   # 19-12: test the model in the language a run uses
    payload = {'model': model, 'messages': messages, 'stream': False, 'keep_alive': keep, 'options': {'num_ctx': CTX, 'num_predict': predict, 'temperature': 0}}
    if fmt is not None: payload['format'] = fmt
    if think is not None: payload['think'] = think
    if tools: payload['tools'] = tools
    t = time.monotonic(); r = perf.ollama('/api/chat', payload, timeout); r['_seconds'] = round(time.monotonic() - t, 1)
    return r


def _msg(r): return r.get('message') or {}
def _content(r): return str(_msg(r).get('content') or '').strip()
def _tps(r):
    n, d = r.get('eval_count') or 0, (r.get('eval_duration') or 0) / 1e9
    return round(n / d, 1) if d and n >= 10 else None
def _json(text):
    try: v = json.loads(text)
    except ValueError: return None
    return v if isinstance(v, dict) else None


class Probe:
    """Runs the steps and keeps their results; a failing request is a failed step, never an exception."""
    def __init__(self, model, progress=lambda *a: None, stop=lambda: False):
        self.model = model; self.progress = progress; self.stop = stop; self.steps = []; self.perf = {}; self.issues = []
    def step(self, key, label, fn):
        if self.stop(): raise InterruptedError('Keuring gestopt.')
        self.progress(f'{label}…'); t = time.monotonic()
        try: ok, detail = fn()
        except urllib.error.HTTPError as e: ok, detail = False, _err(e)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e: ok, detail = False, f'{type(e).__name__}: {str(e)[:200]}'
        self.steps.append({'key': key, 'label': label, 'ok': ok, 'detail': detail, 'seconds': round(time.monotonic() - t, 1)})
        self.progress(f'{label}: ' + ('geslaagd' if ok else 'niet getest' if ok is None else 'mislukt') + (f' — {detail}' if detail else ''), True)
        return ok
    def result(self, key): return next((s['ok'] for s in self.steps if s['key'] == key), None)


def qualify(model, progress=lambda *a: None, stop=lambda: False):
    """Measure one Ollama model and return its compatibility profile (see module docstring)."""
    p = Probe(model, progress, stop); info = {}

    def connect():
        info.update(perf.ollama('/api/show', {'model': model}, 60))
        tag = next((t for t in perf.ollama('/api/tags', timeout=10).get('models') or [] if t.get('name') == model or t.get('model') == model), {})
        info['_digest'] = tag.get('digest'); info['_caps'] = list(info.get('capabilities') or [])
        mi = info.get('model_info') or {}; info['_ctx_max'] = next((v for k, v in mi.items() if k.endswith('.context_length')), None)
        return True, f'{(info.get("details") or {}).get("family") or "?"} · {(info.get("details") or {}).get("parameter_size") or "?"} · {(info.get("details") or {}).get("quantization_level") or "?"}' + (f' · max. context {info["_ctx_max"]}' if info['_ctx_max'] else '')
    if not p.step('connect', 'Model en metadata ophalen', connect):
        return profile(model, p, info)
    caps = info['_caps']; thinks = 'thinking' in caps; off = False if thinks else None

    def template():
        t = info.get('template') or ''
        if not t.strip(): return False, 'geen chattemplate: Ollama kan rollen en berichten niet goed doorgeven'
        jinja = '{%' in t
        if not re.search(r'\.Messages|\.Prompt|\bmessages\b', t): return False, 'chattemplate verwerkt geen berichten (geen .Messages, .Prompt of messages)'
        return True, ('Jinja-' if jinja else 'Go-') + 'chattemplate met berichten' + (', tools' if re.search(r'\.Tools|\btools\b', t) else '') + (', thinking' if 'think' in t.lower() else '')
    p.step('template', 'Chattemplate', template)

    stops = stop_words(info.get('parameters')); bad = harmful_stops(stops); info['_stops'] = stops; info['_bad_stops'] = bad
    def stopcheck():
        if bad: return False, 'stopwoord ' + ', '.join(f'"{s}"' for s in bad) + ' breekt het antwoord af zodra het model gaat redeneren'
        return True, (f'{len(stops)} stopwoord(en), geen die het redeneren afbreken' if stops else 'geen stopwoorden')
    p.step('stops', 'Stopwoorden', stopcheck)

    def text():
        r = chat(model, [{'role': 'user', 'content': 'Antwoord met precies één woord: klaar'}], think=off)
        p.perf['load_seconds'] = round((r.get('load_duration') or 0) / 1e9, 1); c = _content(r)
        if not c:
            if (r.get('eval_count') or 0) <= 3 and info.get('_stops'): info['_mute_stops'] = True
            return False, 'leeg antwoord' + (f' na {r.get("eval_count")} token(s): waarschijnlijk een stopwoord' if (r.get('eval_count') or 0) <= 3 else '')
        return 'klaar' in c.lower(), f'antwoord "{c[:40]}"'
    p.step('text', 'Gewone tekst', text)

    def plain_json():
        c = _content(chat(model, [{'role': 'user', 'content': 'Return exactly this JSON object, with no prose: {"ready":true}'}], fmt='json', think=off))
        v = _json(c); return (bool(v) and v.get('ready') is True), ('geldig' if v else f'geen JSON: "{c[:60]}"')
    p.step('json', 'JSON-uitvoer', plain_json)

    def schema():
        good = fixed = 0; tps = []
        msgs = [{'role': 'system', 'content': 'You are a coding agent. Reply with exactly one JSON action object. Start with "reasoning".'},
                {'role': 'user', 'content': 'Task: the bug is in src/app.js. Choose the next action.'}]
        for _ in range(3):
            r = chat(model, msgs, fmt=ACTION, think=off); tps.append(_tps(r)); v = _json(_content(r))
            if v and v.get('action') in ('read', 'replace', 'done') and v.get('reasoning'): good += 1; continue
            r2 = chat(model, msgs + [{'role': 'assistant', 'content': _content(r)[:2000]}, {'role': 'user', 'content': 'That was not one valid JSON object. Send only the JSON object.'}], fmt=ACTION, think=off)
            v = _json(_content(r2)); fixed += int(bool(v and v.get('action')))
        p.perf['gen_tps'] = max([x for x in tps if x] or [None], key=lambda x: x or 0)
        p.perf['schema'] = f'{good}/3'; p.perf['schema_recovered'] = fixed
        return good >= 2 or good + fixed >= 3, f'{good}/3 direct geldig' + (f', {fixed} hersteld na één herhaling' if fixed else '')
    p.step('schema', 'JSON-schema (actie zoals in een run)', schema)

    def thinking():
        if not thinks: return None, 'model meldt geen thinking'
        r = chat(model, [{'role': 'user', 'content': 'Is 17 a prime number? Return {"ready":true} when you have decided.'}], fmt=READY, think=True, predict=2048)
        thought = str(_msg(r).get('thinking') or ''); v = _json(_content(r))
        if not _content(r) and (r.get('eval_count') or 0) <= 3: return False, 'leeg antwoord met thinking aan: stopt direct (stopwoord?)'
        if not v: return False, ('denkt wel, maar geeft daarna geen geldige JSON' if thought else 'geen denktekst en geen geldige JSON') + f' ({r.get("eval_count") or 0} tokens)'
        return True, f'denktekst van {len(thought)} tekens, daarna geldige JSON' if thought else 'geldige JSON, maar geen aparte denktekst'
    p.step('thinking', 'Thinking met JSON', thinking)

    def tools():
        if 'tools' not in caps: return None, 'model meldt geen tool calling'
        r = chat(model, [{'role': 'user', 'content': 'Gebruik de tool om het bestand src/main.js te lezen.'}], tools=TOOL, think=off)
        calls = _msg(r).get('tool_calls') or []
        if not calls: return False, 'geen tool-aanroep, wel tekst: "' + _content(r)[:60] + '"'
        f = calls[0].get('function') or {}; args = f.get('arguments') or {}
        if isinstance(args, str): args = _json(args) or {}
        return f.get('name') == 'read_file' and 'main.js' in str(args.get('path')), f'{f.get("name")}({json.dumps(args)[:80]})'
    p.step('tools', 'Tool calling', tools)

    def vision():
        if 'vision' not in caps: return None, 'model meldt geen vision'
        img = base64.b64encode(red_png()).decode('ascii')
        c = _content(chat(model, [{'role': 'user', 'content': 'Welke kleur heeft dit vierkant? Antwoord met één woord.', 'images': [img]}], think=off, predict=64)).lower()
        return bool(re.search(r'rood|red', c)), f'antwoord "{c[:40]}"'
    p.step('vision', 'Vision (afbeelding bekijken)', vision)

    def edits():
        numbered = '\n'.join(f'{i + 1}: {line}' for i, line in enumerate(SOURCE)); text = '\n'.join(SOURCE); good = 0; notes = []
        for task, line, want in EDIT_TASKS:
            r = chat(model, [{'role': 'system', 'content': 'You edit files. Reply with one JSON object {"old": exact current text, "new": replacement}. Copy "old" exactly from the file, without line numbers.'},
                             {'role': 'user', 'content': f'File src/math.mjs:\n{numbered}\n\n{task}'}], fmt=EDIT, think=off)
            v = _json(_content(r)) or {}; old, new = str(v.get('old') or ''), str(v.get('new') or '')
            n = text.count(old) if old else 0; after = text.replace(old, new, 1) if n == 1 else text
            ok = n == 1 and after.split("\n")[line].strip() == want.strip() and after.count('\n') == text.count('\n')
            good += ok; notes.append('ok' if ok else 'old niet gevonden' if n == 0 else f'old {n}× gevonden' if n > 1 else 'verkeerde regel gewijzigd')
        p.perf['edits'] = f'{good}/{len(EDIT_TASKS)}'
        return good == len(EDIT_TASKS), f'{good}/{len(EDIT_TASKS)} wijzigingen exact ({", ".join(notes)})'
    p.step('edits', 'Exacte wijziging (old/new)', edits)

    def anchored():
        numbered = anchors.numbered(SOURCE, 1, True); text = '\n'.join(SOURCE); good = 0; notes = []
        for task, line, want in EDIT_TASKS:
            r = chat(model, [{'role': 'system', 'content': 'You edit files. Every line is shown as "number#tag: text". Reply with one JSON object '
                                                         '{"from": "<number>#<tag> of the first line to replace", "to": "<number>#<tag> of the last line", "content": "the new lines"}. Copy the anchors exactly.'},
                             {'role': 'user', 'content': f'File src/math.mjs:\n{numbered}\n\n{task}'}], fmt=ANCHOR_EDIT, think=off)
            v = _json(_content(r)) or {}
            try: after = anchors.replace_range(text, v.get('from'), v.get('to'), str(v.get('content') or ''))[0]
            except ValueError: notes.append('anker klopt niet'); continue
            ok = after.split('\n')[line].strip() == want.strip() and after.count('\n') == text.count('\n')
            good += ok; notes.append('ok' if ok else 'verkeerde regels')
        p.perf['anchor_edits'] = f'{good}/{len(EDIT_TASKS)}'
        return good == len(EDIT_TASKS), f'{good}/{len(EDIT_TASKS)} wijzigingen exact ({", ".join(notes)})'
    p.step('anchors', 'Wijziging met regelankers', anchored)

    try:
        ps = perf.ollama('/api/ps', timeout=5).get('models') or []
        rt = next((x for x in ps if x.get('name') == model or x.get('model') == model), {})
        if rt.get('size'): p.perf['gpu_pct'] = round(100 * (rt.get('size_vram') or 0) / rt['size'])
        perf.ollama('/api/generate', {'model': model, 'keep_alive': 0}, 30)  # free the video memory again
    except (OSError, ValueError): pass
    return profile(model, p, info)


def profile(model, p, info):
    """The compatibility profile in the owner's format, plus what was measured and what is wrong."""
    r = p.result; caps = info.get('_caps') or []; bad = info.get('_bad_stops') or []
    if not bad and info.get('_mute_stops'): bad = list(info.get('_stops') or [])  # every answer ends at once: one of these stop words starts it
    issues = [f'{s["label"]}: {s["detail"]}' for s in p.steps if s['ok'] is False]
    core = all(r(k) for k in ('connect', 'text', 'json')) and r('schema') is not False
    verdict = 'failed' if not core else 'warn' if issues else 'ok'
    think_ok = r('thinking') is True
    score = lambda k: int(str((p.perf or {}).get(k) or '0/1').split('/')[0])
    edit_format = 'anchors' if score('anchor_edits') > 0 and score('anchor_edits') >= score('edits') else 'text'
    return {
        'version': VERSION, 'model': model, 'provider': 'ollama', 'digest': info.get('_digest'), 'when': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'verdict': verdict,
        'capabilities': {'thinking': r('thinking'), 'vision': r('vision'), 'tool_calling': r('tools'), 'json_output': r('json'), 'json_schema': r('schema'), 'exact_edits': r('edits'), 'anchor_edits': r('anchors')},
        'declared': caps,
        'preflight': {'think': False, 'format': 'json', 'num_ctx': CTX},
        'execution': {'think': think_ok, 'num_ctx': info.get('_ctx_max'), 'edit_format': edit_format},
        'recovery': {'retry_on_empty_response': True, 'retry_without_thinking': 'thinking' in caps and not think_ok, 'max_retries': 2},
        'performance': p.perf,
        'stops': info.get('_stops') or [], 'repair': {'remove_stops': bad} if bad else None,
        'issues': issues, 'steps': p.steps,
    }


def summary(prof):
    """One line for the model card and the run log."""
    if not prof: return 'niet gekeurd'
    c = prof.get('capabilities') or {}; pf = prof.get('performance') or {}
    word = {True: 'ja', False: 'nee', None: '–'}
    parts = [f'JSON {word[c.get("json_output")]}', f'schema {pf.get("schema", word[c.get("json_schema")])}', f'thinking {word[c.get("thinking")]}',
             f'tools {word[c.get("tool_calling")]}', f'vision {word[c.get("vision")]}', f'wijzigingen {pf.get("edits", "–")}', f'ankers {pf.get("anchor_edits", "–")}']
    if pf.get('gen_tps'): parts.append(f'{pf["gen_tps"]:g} tokens/s')
    return {'ok': 'Gekeurd', 'warn': 'Gekeurd met beperkingen', 'failed': 'Afgekeurd'}.get(prof.get('verdict'), '?') + ': ' + ', '.join(parts)


def variant_name(model):
    """Local name for a repaired copy: lowercase, only characters Ollama accepts, original tag kept."""
    base, _, tag = model.rpartition(':') if ':' in model.rsplit('/', 1)[-1] else (model, '', 'latest')
    stem = re.sub(r'[^a-z0-9._-]+', '-', base.rsplit('/', 1)[-1].lower()).strip('-.') or 'model'
    return f'{stem}-nightshift:{re.sub(r"[^a-z0-9._-]+", "-", tag.lower()) or "latest"}'


def repair(model, remove):
    """Make a variant without the given stop words. Weights and template are reused; the original is not changed."""
    show = perf.ollama('/api/show', {'model': model}, 60); stops = stop_words(show.get('parameters'))
    keep = [s for s in stops if s not in set(remove)]; name = variant_name(model)
    perf.ollama('/api/create', {'model': name, 'from': model, 'parameters': {'stop': keep}, 'stream': False}, 300)
    left = harmful_stops(stop_words(perf.ollama('/api/show', {'model': name}, 60).get('parameters')))
    if left: raise ValueError(f'Variant {name} heeft nog steeds stopwoord(en) {", ".join(left)}; Ollama nam de nieuwe parameters niet over.')
    return name
