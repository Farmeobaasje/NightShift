"""F03 — telemetry adapter: mirrors Worker.event records into the NIE store, sanitized.

- One hook point: Worker.event calls `mirror(rec)`. It never raises and never changes worker state, rights or status.
- Allow-list sanitizing: numbers, booleans and a short list of safe short strings survive; free text (reasoning, thinking,
  results, summaries, logs, prompts) is dropped and only its length is kept. Every kept string is redacted.
- Unknown stays null: tokens are `observed` only when the provider reported them; otherwise null + `unavailable`.
- Outcomes come from QA/checks (`qa`, `cycle.qa_ok`, `criteria` counts), never from a model verdict.
- Bounded queue with drop counters; a storage failure makes telemetry DEGRADED for the rest of the run.

CLI (read-only towards the run dir):
  python -m nightshift_nie.telemetry import-run <run_dir> --db <sqlite> [--project-root <dir>]
  python -m nightshift_nie.telemetry export --db <sqlite> --project <id> [--run <id>] --out <file.jsonl>
  python -m nightshift_nie.telemetry summary --db <sqlite> --project <id> --run <id>
  python -m nightshift_nie.telemetry compare --db <sqlite> --project <id> --run <a> --run <b>
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import re
import sys
import time
from pathlib import Path

from .contracts import ContractError, validate

SAFE_STR = {'action', 'purpose', 'status', 'verdict', 'label', 'what', 'provider', 'model', 'done_reason', 'category', 'role', 'level',
            'mode', 'by', 'task', 'decision', 'helper', 'source', 'server', 'tool', 'kind', 'how', 'version', 'preset', 'adapter',
            'context_basis', 'session', 'session_name', 'name', 'path', 'commit', 'reason', 'why', 'stopped', 'step_kind'}
TEXT_FIELDS = {'reasoning', 'thinking', 'result', 'text', 'summary', 'answer', 'tail', 'log', 'note', 'diff', 'items', 'message',
               'prompt', 'messages', 'content', 'output', 'brief', 'facts', 'next_steps', 'question', 'problem', 'attempted',
               'first_errors', 'errors', 'causes', 'problems', 'evidence', 'failing', 'remaining', 'options'}
MAX_STR = 160
MAX_QUEUE = 500
FLUSH_AT = 25
FLUSH_KINDS = {'cycle', 'run', 'handoff', 'session_parked', 'session_done', 'rollback'}

_SECRETS = [
    (re.compile(r'(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}'), 'Bearer <redacted>'),
    (re.compile(r'\b(sk|rk|pk)-[A-Za-z0-9_-]{16,}'), '<redacted-key>'),
    (re.compile(r'\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}'), '<redacted-token>'),
    (re.compile(r'\bxox[abprs]-[A-Za-z0-9-]{10,}'), '<redacted-token>'),
    (re.compile(r'\bAKIA[0-9A-Z]{16}\b'), '<redacted-key>'),
    (re.compile(r'(?i)\b(api[_-]?key|token|secret|password|passwd|pwd|authorization)\b(\s*[:=]\s*|"\s*:\s*")[^\s,;"\']{4,}'), r'\1\2<redacted>'),
    (re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b'), '<email>'),
    (re.compile(r'(?i)\b([A-Z]:[\\/]+Users[\\/]+)[^\\/\s"\']+'), r'\1<user>'),
    (re.compile(r'(/(?:home|Users)/)[^/\s"\']+'), r'\1<user>'),
    (re.compile(r'\b[A-Fa-f0-9]{40,}\b'), lambda m: m.group(0) if len(m.group(0)) == 40 else '<redacted-hex>'),  # keep git SHAs
]


def redact(s):
    s = str(s)
    for pat, rep in _SECRETS: s = pat.sub(rep, s)
    return s


def to_utc(ts):
    try:
        t = dt.datetime.fromisoformat(str(ts).replace('Z', '+00:00'))
        if t.tzinfo is None: return None
        return t.astimezone(dt.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    except ValueError:
        return None


def _safe_id(prefix, value):
    v = re.sub(r'[^A-Za-z0-9._:-]', '_', str(value))[:100]
    return f'{prefix}{v}' if v else None


def sanitize(data, depth=0, dropped=None):
    """Allow-list copy. Returns (clean, dropped_field_names)."""
    dropped = dropped if dropped is not None else []
    out = {}
    for k, v in (data or {}).items():
        k = str(k)[:60]
        if k in TEXT_FIELDS:
            if isinstance(v, (str, list, dict)): out[f'{k}_chars'] = len(v) if isinstance(v, str) else len(json.dumps(v, default=str))
            dropped.append(k); continue
        if v is None or isinstance(v, bool) or (isinstance(v, (int, float)) and v == v): out[k] = v
        elif isinstance(v, str):
            if k in SAFE_STR: out[k] = redact(v)[:MAX_STR]
            else: out[f'{k}_chars'] = len(v); dropped.append(k)
        elif isinstance(v, dict) and depth < 1:
            out[k] = sanitize(v, depth + 1, dropped)[0]
        elif isinstance(v, list) and all(isinstance(x, (int, float, bool)) for x in v) and len(v) <= 50:
            out[k] = v
        elif isinstance(v, list):
            out[f'{k}_count'] = len(v); dropped.append(k)
        else:
            dropped.append(k)
    return out, dropped


class Telemetry:
    def __init__(self, scope, run_id, run_dir=None, max_queue=MAX_QUEUE, clock=time.monotonic):
        self.scope = scope; self.run_id = str(run_id); self.run_dir = Path(run_dir) if run_dir else None
        self.queue = collections.deque(); self.max_queue = max_queue; self.clock = clock
        self.stats = collections.Counter(); self.seq = 0; self.degraded = None
        self.session = None; self.started = clock(); self._spans = {}

    # ---------- mapping ----------
    def convert(self, rec):
        kind = str(rec.get('type') or 'unknown')
        data = {k: v for k, v in rec.items() if k not in ('t', 'type', 'event_id', 'run_id', 'runtime_id', 'adapter_id', 'model_id', 'correlation_id')}
        if kind in ('cycle_start', 'session_start') and data.get('session') is not None: self.session = data['session']
        cycle = rec.get('cycle')
        payload, dropped = sanitize(data)
        # metrics: observed vs unavailable, never invented
        if kind == 'model':
            have = isinstance(rec.get('prompt_tokens'), (int, float)) and not isinstance(rec.get('prompt_tokens'), bool)
            payload['prompt_tokens'] = rec['prompt_tokens'] if have else None
            payload['output_tokens'] = rec.get('output_tokens') if have and isinstance(rec.get('output_tokens'), (int, float)) else None
            payload['token_source'] = 'observed' if have else 'unavailable'
        if isinstance(rec.get('seconds'), (int, float)) and not isinstance(rec.get('seconds'), bool) and rec['seconds'] >= 0:
            payload['duration_ms'] = int(round(rec['seconds'] * 1000))
        # outcomes only from checks
        if kind == 'qa' and isinstance(rec.get('ok'), bool): payload['outcome'] = 'verified' if rec['ok'] else 'failed'
        elif kind == 'cycle' and isinstance(rec.get('qa_ok'), bool): payload['outcome'] = 'verified' if rec['qa_ok'] else 'failed'
        elif kind in ('review', 'look'): payload['claim_source'] = 'model'   # a model verdict is a claim, not an outcome
        if kind == 'action': payload['anchored'] = str(rec.get('result') or '').startswith('OK: regels')
        if kind == 'session_owner_close':  # manual close: verified only if every criterion passed by checks, else a waiver
            full = isinstance(rec.get('passed'), int) and isinstance(rec.get('total'), int) and rec['total'] > 0 and rec['passed'] >= rec['total']
            payload['outcome'] = 'verified' if full else 'waived'
        if kind == 'qa' and self.run_dir is not None: payload['evidence_refs'] = self.artifact_refs(rec.get('artifacts'))
        if dropped: payload['dropped_fields'] = sorted(set(dropped))[:30]
        session = data.get('session', self.session)
        corr = rec.get('correlation_id')
        self.seq += 1
        return {'schema_version': 1, 'event_id': _safe_id('event-', rec.get('event_id') or f'{self.run_id}-{self.seq}'),
                'kind': _safe_id('ns.', kind.lower())[:80], 'occurred_at': to_utc(rec.get('t')) or '1970-01-01T00:00:00.000Z',
                'source': 'worker', 'run_id': _safe_id('', self.run_id), 'sequence': self.seq,
                'session_id': _safe_id(f'{self.run_id}:s', session) if session is not None else None,
                'cycle_id': _safe_id(f'{self.run_id}:c', cycle) if cycle is not None else None,
                'workorder_id': _safe_id(f'{self.run_id}:wo', cycle) if cycle is not None else None,  # one workorder per cycle
                'attempt_id': _safe_id('attempt-', corr) if corr else None,
                'model_config_id': None,  # name only; digest-based identity comes with Nexus (N01)
                'payload': dict(payload, model=redact(rec.get('model_id'))[:MAX_STR] if rec.get('model_id') else payload.get('model'))}

    def artifact_refs(self, artifacts):
        refs = []
        for a in (artifacts or [])[:20] if isinstance(artifacts, list) else []:
            try:
                p = (self.run_dir / str(a)).resolve()
                if self.run_dir.resolve() not in p.parents or not p.is_file(): continue  # root-scoped only
                refs.append(f'{p.relative_to(self.run_dir.resolve()).as_posix()}#sha256={hashlib.sha256(p.read_bytes()).hexdigest()[:16]}')
            except (OSError, ValueError):
                continue
        return refs

    # ---------- hook ----------
    def mirror(self, rec):
        """Called from Worker.event. Never raises; returns 'queued', 'dropped' or 'degraded'."""
        if self.degraded: self.stats['dropped_degraded'] += 1; return 'degraded'
        try:
            e = validate('event', self.convert(rec))
        except ContractError:
            self.stats['dropped_invalid'] += 1; return 'dropped'
        except Exception:
            self.stats['dropped_error'] += 1; return 'dropped'
        if len(self.queue) >= self.max_queue:
            self.stats['dropped_queue_full'] += 1; return 'dropped'
        self.queue.append(e)
        if len(self.queue) >= FLUSH_AT or str(rec.get('type')) in FLUSH_KINDS: self.flush()
        return 'queued'

    def flush(self):
        """One transaction per batch. Any storage failure: DEGRADED for the rest of the run, queue dropped and counted."""
        if not self.queue or self.degraded: return
        batch = list(self.queue)
        try:
            if hasattr(self.scope, 'append_events'): results = self.scope.append_events(batch)
            else: results = [self.scope.append_event(e) for e in batch]
        except ContractError as err:
            self.degraded = err.message if err.code == 'DEGRADED' else f'{err.code}: {err.message}'[:200]
            self.stats['dropped_degraded'] += len(self.queue); self.queue.clear(); return
        except Exception as err:  # storage gone: degrade, keep the run going
            self.degraded = f'{type(err).__name__}: {err}'[:200]; self.stats['dropped_degraded'] += len(self.queue); self.queue.clear(); return
        for r in results: self.stats[r if r in ('persisted', 'deduped') else f'dropped_{r}'] += 1
        self.queue.clear()

    def close(self):
        self.flush()
        if not self.degraded:
            try:
                self.scope.append_event(validate('event', {'schema_version': 1, 'event_id': _safe_id('event-', f'{self.run_id}-telemetry-{self.seq}'),
                    'kind': 'nie.telemetry_stats', 'occurred_at': to_utc(dt.datetime.now(dt.timezone.utc).isoformat()), 'source': 'nie',
                    'run_id': _safe_id('', self.run_id), 'sequence': self.seq + 1,
                    'payload': dict(self.stats, duration_ms=int((self.clock() - self.started) * 1000))}))
            except Exception as err:
                self.degraded = str(err)[:200]
        return dict(self.stats, degraded=self.degraded)


# ---------- analysis ----------
def trace(scope, run_id):
    """Per workorder: events, start/end seen, QA outcome; plus out-of-order and incomplete markers (F03-AC03)."""
    events = scope.events(run_id=run_id, limit=None)
    wos = collections.OrderedDict(); out_of_order = 0; last_seq = -1; stats = {}
    for e in sorted(events, key=lambda x: (x.get('sequence') or 0)):
        if e['kind'] == 'nie.telemetry_stats': stats = e['payload']; continue
        if (e.get('sequence') or 0) < last_seq: out_of_order += 1
        last_seq = e.get('sequence') or 0
        w = e.get('workorder_id')
        if not w: continue
        d = wos.setdefault(w, {'workorder_id': w, 'session_id': e.get('session_id'), 'events': 0, 'started': False, 'ended': False,
                               'outcome': None, 'model_claims': 0, 'prompt_tokens': 0, 'tokens_unavailable': 0})
        d['events'] += 1; d['session_id'] = d['session_id'] or e.get('session_id')
        if e['kind'] == 'ns.cycle_start': d['started'] = True
        if e['kind'] == 'ns.cycle': d['ended'] = True; d['outcome'] = e['payload'].get('outcome', d['outcome'])
        if e['kind'] == 'ns.qa' and d['outcome'] is None: d['outcome'] = e['payload'].get('outcome')
        if e['payload'].get('claim_source') == 'model': d['model_claims'] += 1
        if e['kind'] == 'ns.model':
            if e['payload'].get('prompt_tokens') is None: d['tokens_unavailable'] += 1
            else: d['prompt_tokens'] += e['payload']['prompt_tokens']
    # occurred_at order against sequence order
    times = [e['occurred_at'] for e in sorted(events, key=lambda x: (x.get('sequence') or 0)) if e['kind'] != 'nie.telemetry_stats']
    time_inversions = sum(1 for a, b in zip(times, times[1:]) if b < a)
    for d in wos.values():
        d['complete'] = d['started'] and d['ended']
        if not d['complete'] and d['outcome'] == 'verified': d['outcome'] = 'inconclusive'  # incomplete trace never counts as success
    return {'run_id': run_id, 'events': len(events), 'workorders': list(wos.values()),
            'incomplete': [w for w, d in wos.items() if not d['complete']], 'out_of_order': out_of_order,
            'time_inversions': time_inversions, 'telemetry_stats': stats}


def summary(scope, run_id):
    events = scope.events(run_id=run_id, limit=None)
    kinds = collections.Counter(e['kind'] for e in events)
    actions = [e for e in events if e['kind'] == 'ns.action']
    t = trace(scope, run_id)
    tok = [e['payload'].get('prompt_tokens') for e in events if e['kind'] == 'ns.model']
    return {'run_id': run_id, 'events': len(events), 'actions': len(actions),
            'failed_actions': sum(1 for a in actions if a['payload'].get('ok') is False),
            'reads': sum(1 for a in actions if a['payload'].get('action') == 'read'),
            'anchor_actions': sum(1 for a in actions if a['payload'].get('anchored')),
            'waived_sessions': sum(1 for e in events if e['kind'] == 'ns.session_owner_close' and e['payload'].get('outcome') == 'waived'),
            'workorders': len(t['workorders']), 'workorders_verified': sum(1 for d in t['workorders'] if d['outcome'] == 'verified'),
            'incomplete_workorders': len(t['incomplete']), 'model_calls': len(tok),
            'prompt_tokens_observed': sum(x for x in tok if x is not None) if any(x is not None for x in tok) else None,
            'model_calls_without_tokens': sum(1 for x in tok if x is None), 'top_kinds': kinds.most_common(10)}


def compare(scope, run_a, run_b):
    a, b = summary(scope, run_a), summary(scope, run_b)
    keys = [k for k in a if isinstance(a[k], (int, float)) and not isinstance(a[k], bool) and k != 'run_id']
    return {'a': run_a, 'b': run_b, 'delta': {k: (None if a[k] is None or b.get(k) is None else b[k] - a[k]) for k in keys}, 'summary_a': a, 'summary_b': b}


def import_run(store, run_dir, project_root=None):
    """Replay a finished run's events.jsonl read-only (provenance: file + sha256). Re-import is idempotent (dedupe)."""
    run_dir = Path(run_dir); src = run_dir / 'events.jsonl'
    state = json.loads((run_dir / 'state.json').read_text(encoding='utf-8')) if (run_dir / 'state.json').exists() else {}
    root = project_root or state.get('candidate')
    if not root: raise ContractError('INVALID_INPUT', 'project root unknown; pass --project-root')
    scope = store.project(root)
    tel = Telemetry(scope, run_dir.name, run_dir, max_queue=10 ** 9)
    with src.open(encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line: continue
            try: rec = json.loads(line)
            except json.JSONDecodeError: tel.stats['dropped_invalid'] += 1; continue
            tel.mirror(rec)
    result = tel.close()
    result.update(project_id=scope.project_id, source=str(src), source_sha256=hashlib.sha256(src.read_bytes()).hexdigest())
    return result


def main(argv=None):
    from .store import Store
    ap = argparse.ArgumentParser(prog='nightshift_nie.telemetry')
    ap.add_argument('command', choices=['import-run', 'export', 'summary', 'compare', 'trace'])
    ap.add_argument('target', nargs='?'); ap.add_argument('--db', required=True); ap.add_argument('--project')
    ap.add_argument('--project-root'); ap.add_argument('--run', action='append', default=[]); ap.add_argument('--out')
    a = ap.parse_args(argv); st = Store(a.db)
    if a.command == 'import-run': out = import_run(st, a.target, a.project_root)
    elif a.command == 'export':
        scope = st.scope(a.project); n = 0
        with open(a.out, 'w', encoding='utf-8') as f:
            for e in scope.events(run_id=a.run[0] if a.run else None, limit=None): f.write(json.dumps(e, ensure_ascii=False) + '\n'); n += 1
        out = {'exported': n, 'out': a.out}
    elif a.command == 'summary': out = summary(st.scope(a.project), a.run[0])
    elif a.command == 'trace': out = trace(st.scope(a.project), a.run[0])
    else: out = compare(st.scope(a.project), a.run[0], a.run[1])
    json.dump(out, sys.stdout, ensure_ascii=False, indent=1); print()


if __name__ == '__main__':
    main()
