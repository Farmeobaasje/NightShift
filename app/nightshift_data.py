"""Read-only views on a Night Shift run directory for the UI. No tkinter here, so it is unit-testable."""
from __future__ import annotations
import datetime as dt, json, re
from pathlib import Path
from nightshift import human_size, json_read

def fmt_int(n):
    try: return f'{int(n):,}'.replace(',', '.')
    except (TypeError, ValueError): return '—'
def fmt_seconds(s):
    try: s = int(round(float(s)))
    except (TypeError, ValueError): return '—'
    if s < 60: return f'{s}s'
    if s < 3600: return f'{s // 60}m {s % 60:02d}s'
    return f'{s // 3600}u {(s % 3600) // 60:02d}m'
def parse_time(text):
    try: return dt.datetime.fromisoformat(text)
    except (TypeError, ValueError): return None
def safe_json(path):
    try: return json_read(path)
    except (OSError, ValueError): return None

def read_events(path, offset):
    """Return complete JSON lines appended after offset, plus the new offset. A half-written last line is left for later."""
    try:
        with Path(path).open('rb') as f:
            f.seek(offset); data = f.read(4 * 1024 * 1024)
    except OSError:
        return [], offset
    end = data.rfind(b'\n')
    if end < 0: return [], offset
    events = []
    for line in data[:end].splitlines():
        if not line.strip(): continue
        try: events.append(json.loads(line))
        except ValueError: continue
    return events, offset + end + 1

def cycle_files(run):
    return sorted(Path(run).glob('cycle-[0-9][0-9][0-9].json'))
def latest_qa(run):
    run = Path(run)
    for p in reversed(cycle_files(run)):
        d = safe_json(p)
        if d and isinstance(d.get('qa'), dict): return f'Cyclus {d.get("cycle", p.stem[-3:])}', d['qa']
    d = safe_json(run / 'baseline-qa.json')
    return ('Baseline', d) if d else (None, None)
def latest_review(run):
    run = Path(run)
    for p in reversed(cycle_files(run)):
        d = safe_json(p)
        if d and isinstance(d.get('review'), dict) and d['review'].get('status') != 'pending': return dict(d['review'], _label=f'Cyclus {d.get("cycle")}')
    d = safe_json(run / 'baseline-review.json')
    return dict(d, _label='Baseline') if isinstance(d, dict) else None

def progress_evidence(run):
    """A concise, user-facing summary for the main project overview."""
    cycles = []
    for p in cycle_files(run):
        d = safe_json(p)
        if isinstance(d, dict) and isinstance(d.get('qa'), dict): cycles.append(d)
    if not cycles:
        return 'De eerste controle verschijnt hier zodra een werksessie is afgerond.'

    last = cycles[-1]; sn = last.get('session') or {}; qa = last.get('qa') or {}
    criteria = [c for c in (last.get('criteria') or []) if isinstance(c, dict)]
    passed = sum(1 for c in criteria if c.get('ok') is True)
    total = len(criteria)
    changed = next((d for d in reversed(cycles) if d.get('changed')), None)
    diff = (changed or {}).get('diff') or {}
    work = f'Er is gewerkt aan {diff.get("files", 0)} onderdelen van de website.' if changed else 'Deze run heeft bestaand werk gecontroleerd; er is nog niets aangepast.'
    if qa.get('mode') == 'none' and not qa.get('checks'):
        check = 'Browsercontrole en automatische tests zijn niet uitgevoerd.'
    elif qa.get('ok') and qa.get('routes'):
        check = 'De ingestelde controles en browsercontrole zijn geslaagd.'
    elif qa.get('ok'):
        check = 'De ingestelde controles zijn geslaagd; er zijn geen pagina’s met de browser gecontroleerd.'
    else:
        check = f'De laatste controle vond {len(qa.get("errors") or [])} punten om op te lossen.'
    session = f'Mijlpaal {sn.get("number", "?")}: {passed} van {total} doelen gehaald.' if total else ''
    lines = [work, check + (f' {session}' if session else '')]

    visual = None
    for d in reversed(cycles):
        for c in reversed([c for c in (d.get('criteria') or []) if isinstance(c, dict)]):
            kind = str(c.get('kind') or c.get('type') or '').lower()
            text = str(c.get('text') or c.get('criterion') or '')
            if c.get('ok') is True and (kind in ('vision', 'look') or text.lstrip().lower().startswith('look ')):
                visual = str(c.get('evidence') or text)
                break
        if visual: break
    if visual:
        visual = ' '.join(visual.split())
        if len(visual) > 150: visual = visual[:147].rstrip() + '…'
        lines.append(f'In de voorbeeldweergave is ook visueel bevestigd: {visual}')
    return '\n'.join(lines)

def _review_text(review):
    if not isinstance(review, dict): return '—'
    if review.get('status') == 'pending': return 'bezig'
    if review.get('accepted') is not True and not review.get('remaining') and not review.get('summary'): return '—'
    return 'akkoord' if review.get('accepted') is True else f'nee ({len(review.get("remaining") or [])})'
def cycle_rows(run):
    """Rows: Cyclus, Sessie, Commit, QA, Fouten, Criteria/review, Wijzigingen, Tokens, Duur, Notitie."""
    run = Path(run); rows = []
    base = safe_json(run / 'baseline-qa.json')
    if base:
        state = safe_json(run / 'state.json') or {}
        rows.append(('Baseline', '—', (state.get('baseline') or '')[:10], 'OK' if base.get('ok') else 'FAIL', str(len(base.get('errors') or [])), _review_text(safe_json(run / 'baseline-review.json')), '—', '—', '—', 'bestaand project'))
    for p in cycle_files(run):
        d = safe_json(p)
        if not d: continue
        qa = d.get('qa') or {}; diff = d.get('diff') or {}
        change = f'{diff.get("files", 0)} best. +{diff.get("insertions", 0)}/-{diff.get("deletions", 0)}' if diff else ('ja' if d.get('changed') else 'nee')
        crit = d.get('criteria'); review = (lambda r: f'{sum(1 for x in r if x.get("ok") is True)}/{len(r)} criteria' + (' ✓' if all(x.get('ok') is True for x in r) else ''))(crit) if isinstance(crit, list) and crit else _review_text(d.get('review'))
        sess = d.get('session') or {}
        rows.append((str(d.get('cycle', p.stem[-3:])), str(sess.get('number', '—')), (d.get('commit') or '')[:10], 'OK' if qa.get('ok') else 'FAIL', str(len(qa.get('errors') or [])), review, change, fmt_int(d['tokens']) if d.get('tokens') else '—', fmt_seconds(d['seconds']) if d.get('seconds') else '—', str(d.get('note') or '')[:200].replace('\n', ' ')))
    return rows

def qa_route_rows(qa):
    """Rows: Route, Viewport, HTTP, Title, H1, Overflow, Zonder alt, Tekst, Bytes, Laadtijd, 3D, Console."""
    rows = []
    for r in (qa or {}).get('routes') or []:
        three = '—'
        if 'canvas' in r or 'webgl' in r: three = f'{r.get("canvas", 0)} canvas · WebGL ' + ('ja' if r.get('webgl') else 'nee')
        rows.append((r.get('route', ''), r.get('viewport', ''), str(r.get('status') if r.get('status') is not None else '—'), (r.get('title') or '—')[:60], str(r.get('h1', '—')), f'{r["overflow"]}px' if isinstance(r.get('overflow'), (int, float)) else '—', str(r.get('missingAlt', '—')), str(r.get('textLength', '—')), human_size(r['bytes']) if isinstance(r.get('bytes'), (int, float)) else '—', f'{r["loadMs"]} ms' if isinstance(r.get('loadMs'), (int, float)) else '—', three, str(r.get('consoleErrors', '—'))))
    return rows
def screenshots(qa):
    try:
        folder = Path((qa or {}).get('artifacts') or '') / 'screenshots'
        return sorted(folder.glob('*.png')) if folder.is_dir() else []
    except (OSError, TypeError):
        return []

def legacy_actions(run):
    """Runs from V0.3 have no events.jsonl: rebuild the action list from prompts/cycle-NNN-step-KK.json."""
    out = []
    for p in sorted((Path(run) / 'prompts').glob('cycle-[0-9][0-9][0-9]-step-[0-9][0-9].json')):
        d = safe_json(p)
        if not isinstance(d, dict): continue
        a = d.get('action') if isinstance(d.get('action'), dict) else {}
        m = re.match(r'cycle-(\d+)-step-(\d+)', p.stem)
        result = str(d.get('result', ''))
        out.append({'type': 'action', 't': '', 'cycle': int(m.group(1)), 'step': int(m.group(2)), 'action': str(a.get('action', '?')), 'path': a.get('path') if isinstance(a.get('path'), str) else '', 'reasoning': str(a.get('reasoning') or a.get('note') or ''), 'ok': not result.startswith('ERROR'), 'result': result[:2500], 'thinking': str(d.get('thinking') or '')[-4000:], 'tokens': d.get('request') or {}, 'seconds': None})
    return out

PHASE_NL = {'start': 'starten', 'prepare': 'voorbereiden', 'baseline': 'nulmeting van het project', 'model': 'model werkt', 'qa': 'controle (build + browser)', 'review': 'beoordeling',
            'approval': 'wacht op jouw goedkeuring', 'finished': 'klaar', 'waiting': 'wacht op Ollama/Docker', 'paused': 'gepauzeerd (schijf vol?)'}
def model_now(state, cfg, live):
    """Which model works right now, and why (main model, reserve because a session was stuck, or looking at a screenshot)."""
    state = state or {}; cfg = cfg or {}; live = live or {}
    main = cfg.get('model') or ''; reserve = (cfg.get('models') or {}).get('escalation') or ''
    cur = (live.get('model') if live.get('active') and live.get('model') else None) or state.get('model') or main
    if not cur: return '—'
    if str(cur).lower() == 'codex': role = 'reserve: Codex repareert, de sessie zat vast'
    elif live.get('active') and re.search(r'look|vision|screenshot|afbeelding|bekijk', live.get('purpose') or '', re.I): role = 'bekijkt een screenshot'
    elif cur == main: role = 'hoofdmodel'
    elif reserve and cur == reserve:
        sv = state.get('session') if isinstance(state.get('session'), dict) else {}
        role = 'reserve: de sessie zat vast' + (f' ({str(sv.get("name"))[:34]})' if sv.get('name') else '')
    else: role = 'ander model (oude instelling)'
    asked = cfg.get('num_ctx'); now_ctx = state.get('num_ctx') or state.get('runtime_context') or asked; off = state.get('gpu_offload_pct') or 0
    ctx_line = (f'context {fmt_int(now_ctx)}' + (f' (verlaagd van {fmt_int(asked)})' if asked and now_ctx and now_ctx < asked else '') + (f' · {str(off).replace(".", ",")}% in RAM' if off > 2 else '')) if now_ctx else ''
    return f'{cur}\n{role}' + (f'\n{ctx_line}' if ctx_line else '')
def metrics(state, cfg, live):
    """Strings for the metric strip. Only values that the worker actually measured; unknowns are shown as —."""
    state = state or {}; cfg = cfg or {}; live = live or {}; tok = state.get('tokens') or {}; last = state.get('last_request') or {}
    started = parse_time(state.get('started')); finished = parse_time(state.get('finished')); deadline = parse_time(state.get('deadline_at'))
    nowt = dt.datetime.now().astimezone()
    elapsed = ((finished or nowt) - started).total_seconds() if started else None
    remaining = max(0, (deadline - nowt).total_seconds()) if deadline and not finished else None
    step = state.get('step') or 0; per = state.get('actions_per_cycle') or 12
    ctx = state.get('runtime_context') or state.get('num_ctx') or 131072
    used = (last.get('prompt_tokens') or 0) + (last.get('output_tokens') or 0)
    return {
        'phase': PHASE_NL.get(state.get('phase') or '', (state.get('phase') or '—')),
        'model': model_now(state, cfg, live),
        'cycle': f'{state.get("cycle", 0)}/{cfg.get("cycles") or "∞"}' + (f' · stap {step}/{per}' if step and state.get('phase') == 'model' else ''),
        'time': (fmt_seconds(elapsed) if elapsed is not None else '—') + (f' · nog {fmt_seconds(remaining)}' if remaining is not None else ''),
        'tokens': f'{fmt_int(tok.get("prompt", 0))} in · {fmt_int(tok.get("output", 0))} uit · {fmt_int(tok.get("requests", 0))} verz.' if tok.get('requests') else '—',
        'speed': (f'{last["tokens_per_second"]} tok/s' if last.get('tokens_per_second') else '—') + (f' · live {live["tps"]}' if live.get('active') and live.get('tps') else ''),
        'context': (f'{fmt_int(used)} / {fmt_int(ctx)} ({round(100 * used / ctx)}%)' if used else '—') + (f' · GPU {round(100 * state["runtime_vram"] / state["runtime_size"])}%' if state.get('runtime_size') and state.get('runtime_vram') is not None else '') + (f' · {state["compactions"]}× compact' if state.get('compactions') else ''),
        'session': (lambda x: f'{x.get("number")}/{x.get("total")} · {x.get("passed", 0)}/{x.get("criteria", "?")} crit.' + (f' · stagnatie {x["stagnant"]}' if x.get('stagnant') else '') + f'\n{str(x.get("name") or "")[:42]}')(state['session']) if isinstance(state.get('session'), dict) else ('geen (één doel)' if state else '—'),
        'last_good': (state.get('last_good') or 'geen')[:10],
    }
def live_model(live):
    """Which model handles the request in live.json: 'Model: … · LoRA … · denkstand … — reason'."""
    model = str(live.get('model') or ''); route = live.get('adaptive') if isinstance(live.get('adaptive'), dict) else {}
    if not model and not route: return ''
    if model.lower() == 'codex': text = 'Model: Codex (OpenAI, alleen lezen)'
    elif route.get('provider') == 'llamacpp':
        text = 'Model: basismodel via de LoRA-server (llama.cpp)'
        text += f' · LoRA {route["adapter"]}' if route.get('adapter') else ' · geen LoRA'
    else: text = f'Model: {model or route.get("model_id") or "?"} (Ollama)'
    if route.get('context'): text += f' · context {fmt_int(route["context"])}'
    if live.get('effort'): text += f' · denkstand {live["effort"]}'
    if route.get('reason'): text += f'\n  waarom: {route["reason"]}'
    return text
def live_text(live):
    """Readable rendering of live.json: what the model is doing right now, its thinking and its raw output."""
    if not live: return 'Nog geen live modeldata. Start een run of selecteer een run met V0.3.1-telemetrie.'
    head = live.get('purpose') or live.get('phase') or ''
    if live.get('active'):
        status = 'wacht op eerste token (prompt wordt verwerkt)…' if live.get('waiting_for_first_token') else f'streamt · ≈{live.get("chunks", 0)} tokens · {live.get("tps") or "—"} tok/s'
        head += f'\n● ACTIEF {fmt_seconds(live.get("elapsed"))} · {status}'
    else:
        head += f'\n○ laatste verzoek afgerond ({fmt_seconds(live.get("elapsed"))})' if live.get('request_started') else '\n○ geen modelverzoek actief'
    who = live_model(live)
    if who: head += '\n' + ('▶ ' if live.get('active') else '') + who
    parts = [head]
    if live.get('thinking'): parts.append('── DENKEN (model-thinking) ──\n' + live['thinking'])
    if live.get('content'):
        raw = live['content']; parsed = None
        try: parsed = json.loads(raw)
        except ValueError: pass
        if isinstance(parsed, dict):
            lines = [f'actie: {parsed.get("action", "?")}' + (f'  ·  {parsed["path"]}' if parsed.get('path') else '')]
            if parsed.get('reasoning'): lines.append('redenering: ' + str(parsed['reasoning']))
            if parsed.get('note'): lines.append('notitie: ' + str(parsed['note']))
            if parsed.get('summary'): lines.append('samenvatting: ' + str(parsed['summary']))
            if 'accepted' in parsed: lines.append('akkoord: ' + ('ja' if parsed['accepted'] is True else 'nee'))
            for item in (parsed.get('remaining') or [])[:20]: lines.append('  • ' + str(item))
            if isinstance(parsed.get('content'), str): lines.append(f'inhoud: {len(parsed["content"])} tekens')
            parts.append('── ANTWOORD ──\n' + '\n'.join(lines))
        else:
            parts.append('── ANTWOORD (streamt) ──\n' + raw)
    return '\n\n'.join(parts)

# ---------- RC6: readable live view ----------
_ESC = {'"': '"', '\\': '\\', '/': '/', 'b': '\b', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t'}
_LIT = re.compile(r'-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null')
def _ws(s, i):
    while i < len(s) and s[i] in ' \t\r\n': i += 1
    return i
def _p_string(s, i):
    out = []; i += 1; n = len(s)
    while i < n:
        c = s[i]
        if c == '"': return ''.join(out), i + 1, True
        if c == '\\':
            if i + 1 >= n: break
            e = s[i + 1]
            if e == 'u':
                h = s[i + 2:i + 6]
                if len(h) < 4: break
                try: out.append(chr(int(h, 16)))
                except ValueError: pass
                i += 6; continue
            out.append(_ESC.get(e, e)); i += 2; continue
        out.append(c); i += 1
    return ''.join(out), n, False
def _p_value(s, i, track):
    i = _ws(s, i)
    if i >= len(s): return None, i, False
    c = s[i]
    if c == '"': return _p_string(s, i)
    if c == '{': return _p_object(s, i, track)
    if c == '[': return _p_array(s, i, track)
    m = _LIT.match(s, i)
    if m and m.end() < len(s): return json.loads(m.group(0)), m.end(), True
    return None, len(s), False
def _p_array(s, i, track):
    out = []; i += 1
    while True:
        i = _ws(s, i)
        if i >= len(s): return out, i, False
        if s[i] == ']': return out, i + 1, True
        if s[i] == ',': i += 1; continue
        v, i, ok = _p_value(s, i, None)
        if v is not None or ok: out.append(v)
        if not ok: return out, i, False
def _p_object(s, i, track):
    out = {}; i += 1
    while True:
        i = _ws(s, i)
        if i >= len(s): return out, i, False
        if s[i] == '}': return out, i + 1, True
        if s[i] == ',': i += 1; continue
        if s[i] != '"': return out, len(s), False
        key, i, ok = _p_string(s, i)
        if not ok: return out, i, False
        i = _ws(s, i)
        if i >= len(s) or s[i] != ':': return out, i, False
        val, i, ok = _p_value(s, i + 1, None)
        if val is not None or ok: out[key] = val
        if not ok:
            if track is not None: track.append(key)
            return out, i, False
def partial_json(text):
    """Parse a JSON object that is still streaming in. Returns (fields, key_still_streaming or None, complete)."""
    text = text or ''; i = text.find('{')
    if i < 0: return {}, None, False
    track = []
    try: out, _, done = _p_object(text, i, track)
    except (ValueError, RecursionError, IndexError): return {}, None, False
    for k, v in list(out.items()):
        if isinstance(v, str):
            try: out[k] = v.encode('utf-16', 'surrogatepass').decode('utf-16', 'replace')
            except UnicodeError: pass
    return out, (track[0] if track else None), done

def _short(x, n=110):
    x = ' '.join(str(x).split()); return x if len(x) <= n else x[:n - 1] + '…'
def describe_action(a):
    """One Dutch line for a (possibly partial) model action."""
    k = str(a.get('action') or ''); path = a.get('path') or ''
    if k == 'list': return 'Projectkaart bekijken (alle bestanden, routes en definities)'
    if k == 'glob': return f'Bestanden zoeken: {a.get("pattern", "…")}'
    if k == 'grep': return f'Zoeken in de code naar “{_short(a.get("pattern", "…"), 60)}”' + (f' in {path}' if path else '')
    if k == 'symbol': return f'Opzoeken waar {a.get("name", "…")} gedefinieerd en gebruikt wordt'
    if k == 'read':
        start = a.get('start') or 1; cnt = a.get('count')
        return f'Lezen: {path or "…"}' + (f' (regel {start}–{int(start) + int(cnt) - 1})' if isinstance(start, int) and isinstance(cnt, int) else (f' (vanaf regel {start})' if start != 1 else ''))
    if k == 'inspect': return f'Bestand inspecteren: {path or "…"}'
    if k == 'view': return f'Afbeelding bekijken: {path or "…"}'
    if k == 'write': return (f'Bestand helemaal herschrijven: {path or "…"}' if a.get('overwrite') is True else f'Nieuw bestand schrijven: {path or "…"}')
    if k == 'replace' and isinstance(a.get('start'), int) and not a.get('old'):
        rng = f'regel {a["start"]}' + (f'–{a["end"]}' if isinstance(a.get('end'), int) and a['end'] != a['start'] else '')
        return (f'{rng.capitalize()} verwijderen uit {path or "…"}' if a.get('content') == '' and 'content' in a else f'{rng.capitalize()} vervangen in {path or "…"}')
    if k == 'replace': return f'Stuk tekst vervangen in {path or "…"}' + (' (alle plekken)' if a.get('all') is True else '')
    if k in ('edit', 'multiedit', 'patch'):
        eds = [e for e in a.get('edits') or [] if isinstance(e, dict)]; files = sorted({str(e.get('path') or path) for e in eds if e.get('path') or path})
        return f'{len(eds) or "Meerdere"} wijziging(en)' + (f' in {", ".join(files[:4])}' if files else '')
    if k == 'revert': return f'Bestand terugzetten naar het begin van de cyclus: {path or "…"}'
    if k in ('run', 'bash', 'command'): return f'Commando in de sandbox: $ {_short(a.get("command", "…"), 140)}'
    if k == 'check': return 'Typecheck / diagnose draaien'
    if k in ('qa', 'verify', 'preview'): return 'Echte verificatie nu draaien: build + browser-QA + criteria (±1 min)'
    if k == 'search': return f'Op het web zoeken: {_short(a.get("query", "…"), 100)}'
    if k == 'fetch': return f'Webpagina lezen: {_short(a.get("url", "…"), 120)}'
    if k in ('add_dependency', 'install'): return f'Package toevoegen: {a.get("package", "…")}' + (' (dev)' if a.get('dev') is True else '')
    if k == 'todo': return 'Takenlijst bijwerken'
    if k == 'remember': return f'Onthouden: {_short(a.get("note", "…"), 120)}'
    if k == 'forget': return f'Notitie {a.get("index", "…")} vergeten'
    if k == 'done': return 'Klaar met deze cyclus → de controller gaat verifiëren'
    return k or 'actie wordt gekozen…'

def _code(text, streaming=False, head=12, tail=8):
    lines = text.split('\n'); w = len(str(len(lines))); out = []
    if streaming: head, tail = 4, 14  # while it is being typed the newest lines are the interesting ones
    pick = list(enumerate(lines, 1)) if len(lines) <= head + tail + 2 else list(enumerate(lines[:head], 1)) + [None] + list(enumerate(lines[-tail:], len(lines) - tail + 1))
    for x in pick:
        if x is None: out.append((f'    {"":>{w}}   … {len(lines) - head - tail} regels …\n', 'muted')); continue
        n, l = x; out += [(f'    {n:>{w}} │ ', 'muted'), ((l if len(l) <= 200 else l[:199] + '…') + '\n', None)]
    return out

PURPOSE_NL = [(r'volgende actie kiezen', 'kiest de volgende actie'), (r'auto-compact', 'vat het gesprek samen (context bijna vol)'), (r'review', 'beoordeelt het resultaat (review)'),
              (r'oordeel|judge|criteri', 'beoordeelt een criterium'), (r'look|vision|screenshot', 'bekijkt een screenshot'), (r'samenvatting|summary', 'maakt een samenvatting')]
def _purpose_nl(p):
    for pat, nl in PURPOSE_NL:
        if re.search(pat, p or '', re.I): return nl
    return p or 'werkt'

def live_view(live, sessions=None, cycle_events=None, model=None, last_qa=None):
    """Structured, readable live view: session + criteria, what happens now, the steps of this cycle, and the action
    the model is writing (parsed while it streams, code shown as code). Returns [(text, tag)]."""
    live = live or {}; out = []
    act = next((v for v in sessions or [] if v.get('status') in ('active', 'awaiting_approval')), None)
    if act:
        res = {r.get('index'): r for r in act.get('results') or []}; crit = act.get('criteria') or []
        passed = sum(1 for r in res.values() if r.get('ok') is True)
        out.append((f'SESSIE {act["number"]}/{len(sessions)} · {act["name"]}', 'h'))
        out.append((f'   ·  criteria {passed}/{len(crit)} gehaald' + (' (nog niet gecontroleerd)' if not res else '') + (f'  ·  {act.get("cycles") or 0} cycli' if act.get('cycles') else '') + '\n', 'muted'))
        for n, c in enumerate(crit[:12], 1):
            r = res.get(n); mark, tag = ('✓', 'ok') if r and r.get('ok') is True else (('✗', 'err') if r else ('·', 'muted'))
            out += [(f'   {mark} ', tag), (_short(c, 100) + (f'   — {_short(r.get("evidence"), 70)}' if r and r.get('ok') is not True and r.get('evidence') else '') + '\n', None if r else 'muted')]
        if act.get('status') == 'awaiting_approval': out.append(('   ⏸ Alle criteria gehaald: wacht op jouw goedkeuring (tab Sessies).\n', 'warn'))
        out.append(('\n', None))
    purpose = live.get('purpose') or live.get('phase') or ''
    m = re.search(r'Cyclus (\d+)\s*·\s*stap (\d+)/(\d+)', purpose)
    where = f'Cyclus {m.group(1)} · stap {m.group(2)} van {m.group(3)}' if m else (re.match(r'(Cyclus \d+)', purpose).group(1) if re.match(r'Cyclus \d+', purpose) else '')
    who = f'Model {live.get("model") or model or ""}'.replace('Model  ', 'Model ').strip()
    if live.get('active'):
        if live.get('waiting_for_first_token'): now_txt, extra = f'{who} leest de opdracht (prompt verwerken)', ''
        elif not live.get('content') and live.get('thinking'): now_txt, extra = f'{who} denkt na en {_purpose_nl(purpose)}', ''
        else: now_txt, extra = f'{who} {_purpose_nl(purpose)}', ''
        stats = f'{fmt_seconds(live.get("elapsed"))}' + (f' · {fmt_int(live.get("chunks"))} tokens · {live.get("tps")} tok/s' if live.get('chunks') and live.get('tps') else '')
        out += [('NU  ', 'h'), (f'● {now_txt}', 'ok'), (f'   {where + " · " if where else ""}{stats}\n', 'muted')]
    else:
        busy = purpose and not re.search(r'volgende actie kiezen', purpose)
        out += [('NU  ', 'h'), (f'○ De controller is bezig: {purpose}' if busy else '○ Geen modelverzoek actief', 'warn' if busy else 'muted'), (f'   {where}\n' if where and not busy else '\n', 'muted')]
    if last_qa and last_qa.get('causes') is not None:
        cs = last_qa.get('causes') or []
        out.append((f'\nLAATSTE CONTROLE (cyclus {last_qa.get("qa_cycle")}): ' + ('geen fouten' if not cs else f'{last_qa.get("errors", 0)} fouten = {len(cs)} oorza{"ken" if len(cs) != 1 else "ak"}') + '\n', 'h'))
        for c in cs[:6]: out.append((f'   • {str(c.get("cause"))[:150]} ({c.get("count")}×)\n', 'err'))
    diag = [x for e in cycle_events or [] if e.get('type') == 'diagnosis' for x in e.get('items') or []]
    if diag:
        out.append(('\nDIAGNOSE — wat de controller het model deze cyclus vertelt\n', 'h'))
        for x in diag[:6]: out.append((f'   → {x.get("nl")}\n', 'warn'))
    steps = [e for e in cycle_events or [] if e.get('type') in ('action', 'loop', 'compact', 'model_repetition')]
    if steps:
        out.append(('\nDEZE CYCLUS TOT NU TOE\n', 'h'))
        if len(steps) > 14: out.append((f'   … {len(steps) - 14} eerdere stappen (zie Tijdlijn)\n', 'muted')); steps = steps[-14:]
        for e in steps:
            if e['type'] == 'loop': out.append((f'   ⚠ lus: {e.get("action")} {e.get("path", "")} ×{e.get("repeats")}' + (' → cyclus gestopt' if e.get('stopped') else ' → waarschuwing gegeven') + '\n', 'err' if e.get('stopped') else 'warn')); continue
            if e['type'] == 'model_repetition': out.append((f'   ✂ het model herhaalde steeds dezelfde gedachte; antwoord na {e.get("seconds")} s afgebroken en om een kort antwoord gevraagd\n', 'warn')); continue
            if e['type'] == 'compact': out.append((f'   ⟳ gesprek samengevat (context was ≈{fmt_int(e.get("tokens_before"))} tokens)\n', 'muted')); continue
            ok = e.get('ok', True); res = str(e.get('result') or '').strip(); first = res.split('\n', 1)[0]
            if e.get('action') == 'done': first = ''
            info = (first[7:] if first.startswith('ERROR: ') else first) if not ok else ('' if e.get('action') in ('read', 'list', 'glob', 'grep', 'symbol') else first)
            if ok and e.get('action') in ('write', 'replace', 'edit'):
                mm = re.search(r'on disk now: (\d+) chars, (\d+) lines', res); info = f'{fmt_int(int(mm.group(1)))} tekens, {mm.group(2)} regels op schijf' if mm else info
            a2 = {'action': e.get('action'), 'path': e.get('path'), 'overwrite': str(e.get('result') or '').startswith('OK (overschreven)')}
            if str(e.get('path') or '').startswith('$ '): a2['command'] = e['path'][2:]
            if e.get('action') in ('glob', 'grep'): a2 = {'action': e.get('action'), 'pattern': e.get('path')}
            label = 'Klaar met deze cyclus' if e.get('action') == 'done' else describe_action(a2)
            out += [(f'   {"✓" if ok else "✗"} {e.get("step", "")}'.ljust(9), 'ok' if ok else 'err'), (label, None), ((f'  — {_short(info, 120)}' if info else '') + '\n', 'err' if not ok else 'muted')]
    if live.get('thinking'):
        th = live['thinking'].strip(); cut = len(th) > 1800
        out += [('\nDENKT NA' + (' (laatste deel)' if cut else '') + '\n', 'h'), (('…' + th[-1800:]) if cut else th, 'muted'), ('\n', None)]
    content = live.get('content') or ''
    if str(live.get('model') or '').lower() == 'codex' and live.get('codex_steps') is not None:
        out.append(('\n▶ CODEX WERKT (reserve) — wat het doet:\n', 'h'))
        out += [(f'   {x}\n', None) for x in (live.get('codex_steps') or [])[-25:]] or [('   (wacht op de eerste stap van Codex)\n', 'muted')]
        return out
    if content.strip():
        fields, streaming, complete = partial_json(content)
        if fields.get('action'):
            k = fields['action']
            shown = {k2: v2 for k2, v2 in fields.items() if k2 != streaming}  # a field that is still streaming must not decide the description (e.g. "content": "" ≠ delete)
            out.append(('\n' + ('▶ GAAT DOEN: ' if not complete else '▶ GEKOZEN: ') + describe_action(shown) + '\n', 'h'))
            if fields.get('reasoning'): out += [('   Waarom: ', 'muted'), (str(fields['reasoning']) + ('▌' if streaming == 'reasoning' else '') + '\n', None)]
            blocks = [('old', 'Oude tekst (wordt vervangen)'), ('content', 'Nieuwe tekst' if k == 'replace' else 'Inhoud')]
            for key, label in blocks:
                v = fields.get(key)
                if isinstance(v, str) and (v or streaming == key):
                    n = v.count('\n') + 1 if v else 0
                    out.append((f'\n   {label} · {n} regel{"s" if n != 1 else ""}, {fmt_int(len(v))} tekens' + (' · komt nog binnen…' if streaming == key else '') + '\n', 'warn' if streaming == key else 'muted'))
                    if v: out += _code(v, streaming == key)
            for n, e in enumerate([e for e in fields.get('edits') or [] if isinstance(e, dict)], 1):
                out.append((f'\n   Wijziging {n} in {e.get("path") or fields.get("path") or "?"}\n', 'muted'))
                for key, label in (('old', 'oud'), ('new', 'nieuw')):
                    if isinstance(e.get(key), str): out += [(f'   {label}:\n', 'muted')] + _code(e[key], head=4, tail=3)
            if k == 'todo':
                for it in fields.get('items') or []:
                    if isinstance(it, dict): out.append((f'   {"✓" if it.get("status") == "done" else "▶" if it.get("status") == "in_progress" else "○"} {it.get("text", "")}\n', None))
            if fields.get('note') and k in ('done', 'remember'): out += [('   Notitie: ', 'muted'), (str(fields['note']) + '\n', None)]
        elif fields:
            out.append(('\n▶ ANTWOORD\n', 'h'))
            for key, label in (('summary', 'Samenvatting'), ('reasoning', 'Redenering'), ('verdict', 'Oordeel'), ('answer', 'Antwoord')):
                if fields.get(key): out += [(f'   {label}: ', 'muted'), (str(fields[key]) + '\n', None)]
            if 'accepted' in fields: out.append((f'   Akkoord: {"ja" if fields["accepted"] is True else "nee"}\n', 'ok' if fields['accepted'] is True else 'err'))
            if 'met' in fields: out.append((f'   Criterium gehaald: {"ja" if fields["met"] is True else "nee"}\n', 'ok' if fields['met'] is True else 'err'))
            for it in (fields.get('remaining') or fields.get('facts') or [])[:15]: out.append((f'   • {it}\n', None))
        else:
            out += [('\n▶ ANTWOORD (ruw)\n', 'h'), (content[-3000:] + '\n', None)]
    elif live.get('active') and not live.get('thinking'): out.append(('\n(nog geen uitvoer van het model)\n', 'muted'))
    return out

def session_view(run):
    """Sessions of a run: definitions (sessions.json, UI-owned) merged with worker state (sessions-state.json)."""
    run = Path(run); defs = safe_json(run / 'sessions.json'); st = safe_json(run / 'sessions-state.json') or {}
    if not isinstance(defs, list): defs = []
    states = st.get('sessions') or {}; out = []
    for n, d in enumerate(defs, 1):
        if not isinstance(d, dict): continue
        v = states.get(d.get('id')) or {}
        asked = next((k for k in ('park', 'accept') if (run / 'approvals' / f'{d.get("id")}.{k}.json').is_file()), None) if v.get('status') in ('active', 'awaiting_approval') else None
        out.append({'number': n, 'id': d.get('id'), 'asked': asked, 'side': bool(d.get('side')), 'by_owner': bool(v.get('parked_by_owner')), 'model': d.get('model'), 'approval': bool(d.get('approval') or d.get('acceptance')), 'acceptance': bool(d.get('acceptance')), 'name': d.get('name', ''), 'goal': d.get('goal', ''), 'criteria': d.get('criteria') or [], 'status': v.get('status', 'pending'), 'passed': v.get('passed'), 'total': v.get('total') or len(d.get('criteria') or []), 'cycles': v.get('cycles', 0), 'stagnant': v.get('stagnant', 0), 'started': v.get('started'), 'finished': v.get('finished'), 'results': v.get('results') or [], 'done_commit': v.get('done_commit')})
    return out
STATUS_NL = {'pending': 'wachtend', 'active': 'ACTIEF', 'done': 'afgerond ✓', 'parked': 'geparkeerd, komt terug', 'awaiting_approval': 'WACHT OP GOEDKEURING'}
def session_rows(view):
    """Rows: #, Sessie, Status, Criteria, Cycli, Stagnatie, Gestart, Afgerond."""
    return [(str(v['number']), v['name'], STATUS_NL.get(v['status'], v['status']), f'{v["passed"]}/{v["total"]}' if v['passed'] is not None else f'—/{v["total"]}', str(v['cycles'] or 0), str(v['stagnant'] or 0) if v['status'] == 'active' else '', (v['started'] or '')[11:16], (v['finished'] or '')[11:16]) for v in view]

def check_rows(qa):
    """Rows: Controle, Soort, Resultaat, Exit, Duur, Dekking (independent verification of one cycle)."""
    rows = []
    for cid, c in ((qa or {}).get('checks') or {}).items():
        res = 'overgeslagen' if c.get('skipped') else ('n.v.t.' if c.get('unavailable') else ('OK' if c.get('ok') else 'FAIL'))
        rows.append((cid, c.get('kind') or '', res, '—' if c.get('rc') is None else str(c.get('rc')), fmt_seconds(c.get('seconds')) if c.get('seconds') is not None else '—', f'{c["coverage"]:g}%' if c.get('coverage') is not None else ''))
    return rows
def http_rows(qa):
    return [(f'{h.get("method", "GET")} {h.get("path", "")}', str(h.get('status') if h.get('status') is not None else '—'), str(h.get('expected', '')), ('OK' if h.get('ok') else 'FAIL') if 'ok' in h else '', h.get('error') or (h.get('body') or '')[:160].replace('\n', ' ')) for h in (qa or {}).get('http') or []]
