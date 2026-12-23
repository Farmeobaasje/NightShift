"""NightShift trace chain: from instruction to evidence, derived (read-only) from a run folder.

RUN -> SESSION -> CYCLE -> WORKORDER -> MODEL REQUEST -> TOOL ACTION -> (file change, diff, test result, screenshot, acceptance)

Links used (all already written by the worker):
- correlation_id ties INFERENCE_* / model / action events of one model request together;
- cycle / step on every event; session on session_start / criteria / cycle events;
- feedback receipts record the cycle and step at which a feedback item was first offered;
- the cycle event carries commit, changed files and the diff summary; qa-runs/NNN holds the screenshots of that cycle.
Older runs without correlation ids still give a chain per cycle/step.
"""
from __future__ import annotations
import collections, json
from pathlib import Path

import nightshift_health as nh

EDITS = nh.EDITS


def _json(p, default=None):
    try: return json.loads(Path(p).read_text(encoding='utf-8'))
    except (OSError, ValueError): return default


def _feedback(run):
    """id -> {label, text, cycle, step, state, closed}"""
    run = Path(run); out = {}
    for p in sorted((run / 'feedback' / 'inbox').glob('*.json')) if (run / 'feedback' / 'inbox').is_dir() else []:
        row = _json(p, {}) or {}; key = row.get('id') or p.stem
        rec = _json(run / 'feedback' / 'receipts' / (key + '.json'), {}) or {}
        out[key] = {'id': key, 'label': f'F{row.get("nr", "?")}', 'text': str(row.get('text') or '')[:400], 'cycle': rec.get('cycle'), 'step': rec.get('step'),
                    'state': rec.get('state') or 'nieuw', 'closed': (run / 'feedback' / 'closed' / (key + '.json')).is_file(), 'images': row.get('images') or []}
    return out


def _shots(run, cycle):
    d = Path(run) / 'qa-runs' / f'{int(cycle):03d}' / 'output' / 'screenshots'  # browser-QA screenshots only, not the site's own images
    if not d.is_dir(): return []
    return sorted(str(p.relative_to(run)).replace('\\', '/') for p in d.rglob('*') if p.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'))[:40]


def build(run, events=None):
    """Trace tree of a run as plain JSON (no model involved)."""
    run = Path(run); ev = events if events is not None else nh.read_events(run)
    fb = _feedback(run)
    requests = collections.OrderedDict()  # correlation_id -> request node
    cycles = collections.OrderedDict(); sessions = collections.OrderedDict(); current_session = None

    def cyc(n):
        if n not in cycles:
            cycles[n] = {'cycle': n, 'session': current_session, 'workorder': None, 'requests': [], 'criteria': None, 'qa': None, 'commit': None,
                         'changed': [], 'diff': None, 'feedback': [], 'screenshots': _shots(run, n) if isinstance(n, int) and n > 0 else [], 'seconds': None}
        return cycles[n]

    for e in ev:
        t = e.get('type'); n = e.get('cycle')
        if t == 'session_start':
            current_session = e.get('session') or e.get('name')
            sessions.setdefault(current_session, {'id': current_session, 'name': e.get('name'), 'criteria': e.get('criteria') or [], 'cycles': []})
        if n is None: continue
        if t == 'workorder' and e.get('what') != 'start':
            cyc(n)['workorder'] = {'ok': e.get('ok'), 'seconds': e.get('seconds'), 'summary': e.get('summary'), 'steps': e.get('step_list') or [],
                                   'adapter': e.get('adapter'), 'adapter_why': e.get('adapter_why'), 'files': e.get('files') or [], 'event': nh.ref(e)}
        elif t == 'model' or t == 'action' or t in ('INFERENCE_STARTED', 'ADAPTIVE_ROUTE_SELECTED'):
            key = e.get('correlation_id') or f'c{n}-s{e.get("step")}'
            r = requests.get(key)
            if r is None:
                r = requests[key] = {'id': key, 'cycle': n, 'step': e.get('step'), 'purpose': None, 'model': None, 'adapter': None, 'route_reason': None,
                                     'prompt_tokens': None, 'output_tokens': None, 'thinking_chars': None, 'seconds': None, 'tokens_per_second': None,
                                     'action': None, 'feedback': [], 'events': []}
                cyc(n)['requests'].append(r)
            r['events'].append(nh.ref(e))
            if t == 'ADAPTIVE_ROUTE_SELECTED': r['adapter'] = e.get('adapter') or r['adapter']; r['route_reason'] = e.get('reason') or r['route_reason']
            if t == 'INFERENCE_STARTED': r['purpose'] = e.get('purpose') or r['purpose']
            if t == 'model':
                r.update(purpose=e.get('purpose') or r['purpose'], model=e.get('model'), prompt_tokens=e.get('prompt_tokens'), output_tokens=e.get('output_tokens'),
                         thinking_chars=e.get('thinking_chars'), seconds=e.get('total_seconds'), tokens_per_second=e.get('tokens_per_second'))
            if t == 'action':
                r['step'] = e.get('step') or r['step']
                r['action'] = {'kind': e.get('action'), 'path': e.get('path'), 'ok': e.get('ok'), 'reasoning': str(e.get('reasoning') or '')[:600],
                               'result': str(e.get('result') or '')[:600], 'seconds': e.get('seconds'), 'edit': e.get('action') in EDITS and bool(e.get('ok')), 'event': nh.ref(e)}
        elif t == 'feedback':
            cyc(n)['feedback'].append({'step': e.get('step'), 'message': e.get('message'), 'event': nh.ref(e)})
        elif t == 'criteria':
            cyc(n)['criteria'] = {'passed': e.get('passed'), 'total': e.get('total'), 'failing': e.get('failing') or [], 'event': nh.ref(e)}
        elif t == 'qa':
            c = cyc(n); c['qa'] = {'ok': e.get('ok'), 'errors': (e.get('first_errors') or e.get('errors') or [])[:8] if isinstance(e.get('first_errors') or e.get('errors'), list) else e.get('errors'), 'event': nh.ref(e)}
        elif t == 'cycle':
            c = cyc(n); c.update(commit=e.get('commit'), changed=e.get('changed') or [], diff=e.get('diff'), seconds=e.get('seconds'))

    # feedback -> the request that first received it
    for item in fb.values():
        if item['cycle'] is None: continue
        for r in cycles.get(item['cycle'], {}).get('requests', []):
            if r.get('step') == item['step']: r['feedback'].append(item['label']); break
    for c in cycles.values():
        if c['session'] in sessions: sessions[c['session']]['cycles'].append(c['cycle'])
        edits = [r for r in c['requests'] if (r.get('action') or {}).get('edit')]
        c['summary'] = {'requests': len(c['requests']), 'edits': len(edits), 'discarded': sum(1 for f in c['feedback'] if 'niet uitgevoerd' in str(f.get('message'))),
                        'output_tokens': sum(int(r.get('output_tokens') or 0) for r in c['requests']), 'kept': bool(c.get('commit'))}
    return {'run': run.name, 'sessions': list(sessions.values()), 'cycles': list(cycles.values()), 'feedback': list(fb.values())}


def explain_file(trace, path):
    """Answer 'why did this file change?': every request whose action touched the path, with workorder, LoRA, tokens, feedback and proof."""
    out = []
    for c in trace['cycles']:
        for r in c['requests']:
            a = r.get('action') or {}
            if a.get('path') == path or (isinstance(a.get('path'), str) and a['path'].endswith('/' + path)):
                out.append({'cycle': c['cycle'], 'step': r.get('step'), 'action': a.get('kind'), 'ok': a.get('ok'), 'why': a.get('reasoning'),
                            'workorder': (c.get('workorder') or {}).get('summary'), 'adapter': r.get('adapter') or (c.get('workorder') or {}).get('adapter'),
                            'tokens': (r.get('prompt_tokens'), r.get('output_tokens')), 'feedback': r.get('feedback'), 'kept_in_commit': c.get('commit'),
                            'criteria_after': c.get('criteria'), 'screenshots': c.get('screenshots')[:6]})
    return out


if __name__ == '__main__':
    import sys
    tr = build(sys.argv[1])
    for c in tr['cycles']:
        wo = c.get('workorder') or {}
        print(f"cyclus {c['cycle']}: {c['summary']} werkorder={'ja' if wo else 'nee'} LoRA={wo.get('adapter')} criteria={(c.get('criteria') or {}).get('passed')}/{(c.get('criteria') or {}).get('total')} commit={str(c.get('commit'))[:10]} shots={len(c['screenshots'])}")
    if len(sys.argv) > 2:
        for x in explain_file(tr, sys.argv[2]): print(' ', x['cycle'], x['step'], x['action'], x['adapter'], x['tokens'], x['feedback'], (x['why'] or '')[:100])
