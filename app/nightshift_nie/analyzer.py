"""E01 — run analyzer and strategy registry (observer mode: reads finished run evidence, changes nothing).

Reads a run folder (state.json, sessions-state.json, config.json, events.jsonl) read-only and refuses an active run
(status RUNNING/STARTING or no 'finished' phase) so it never touches live work (E01-AC01). It fingerprints the files it
read before and after, and reports a changed fingerprint instead of using the data.

Outcome per session: 'success' only when NightShift itself closed it with all criteria met. A session closed or parked
by the owner, waived, parked, failed or blocked is never a success (E01-AC03).

Findings: loops (loop/read_loop events), repeated failure (same failing criterion in >= 3 cycles of one session),
redundant reads (same path read more than once in one cycle), resource pressure (perf/offload events). Each finding
carries its counts and event refs; none claims a root cause (E01-AC04).

Recommendations are grouped by task class, model and repo scale, require min_samples runs, carry supporting run ids,
Wilson interval, costs, confounders and contra-indications, and are labelled `causal: false` (E01-AC02/AC04).
The strategy registry is versioned and every change is appended to an audit log (E01-AC05).
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from .contracts import ContractError, utc_now

READ_FILES = ('state.json', 'sessions-state.json', 'config.json', 'events.jsonl')
ACTIVE = {'RUNNING', 'STARTING', 'PAUSED', 'WAITING'}
SUCCESS_STATUSES = {'done', 'completed'}

STRATEGIES_V1 = {
    'fast_patch': {'pre': ['small diff expected', 'failing criterion names one file'], 'avoid': ['unknown repo', 'many failing tests']},
    'test_first': {'pre': ['testable criterion', 'test command present'], 'avoid': ['visual-only criterion']},
    'graph_guided': {'pre': ['Cortex index available', 'change touches imported symbols'], 'avoid': ['index stale or degraded']},
    'deep_analysis': {'pre': ['repeated failure', 'thinking supported'], 'avoid': ['tight time budget']},
    'recovery': {'pre': ['rollback or regression in the session'], 'avoid': ['no checkpoint']},
    'expert_assist': {'pre': ['owner permission for helpers', 'budget above reserve'], 'avoid': ['no permission', 'budget exhausted']},
}


def _fp(folder):
    h = hashlib.sha256()
    for n in READ_FILES:
        p = Path(folder) / n
        if p.exists(): st = p.stat(); h.update(f'{n}:{st.st_size}:{st.st_mtime_ns}'.encode())
    return h.hexdigest()


def _json(p, default=None):
    try: return json.loads(Path(p).read_text(encoding='utf-8'))
    except (OSError, ValueError): return default


def _events(p):
    out = []
    try: text = Path(p).read_text(encoding='utf-8', errors='replace')
    except OSError: return out
    for line in text.splitlines():
        try: out.append(json.loads(line))
        except ValueError: continue
    return out


def session_outcome(s):
    if not isinstance(s, dict): return 'unknown'
    if s.get('closed_by_owner') or s.get('waived'): return 'owner_closed'
    st = s.get('status')
    if st in SUCCESS_STATUSES and s.get('total') and s.get('passed') == s.get('total'): return 'success'
    if st in SUCCESS_STATUSES: return 'closed_incomplete'
    return st or 'unknown'


def analyze_run(folder):
    folder = Path(folder); before = _fp(folder)
    state = _json(folder / 'state.json', {}) or {}
    if state.get('status') in ACTIVE or state.get('phase') not in ('finished', 'stopped', 'done', 'blocked'):
        raise ContractError('DENIED', f'run {folder.name} is active or unfinished ({state.get("status")}/{state.get("phase")}); observer reads finished runs only')
    cfg = _json(folder / 'config.json', {}) or {}; ss = _json(folder / 'sessions-state.json', {}) or {}
    ev = _events(folder / 'events.jsonl')
    kind = lambda e: e.get('type') or e.get('kind')
    sessions = {sid: session_outcome(s) for sid, s in (ss.get('sessions') or {}).items()}
    reads = Counter(); loops = []; pressure = []; failing = defaultdict(Counter)
    for e in ev:
        k = kind(e)
        if k == 'action' and e.get('action') == 'read' and e.get('path'): reads[(e.get('cycle'), e['path'])] += 1
        elif k in ('loop', 'read_loop'): loops.append({'type': k, 'cycle': e.get('cycle'), 'path': e.get('path'), 'event_id': e.get('event_id')})
        elif k == 'perf' and e.get('what') == 'offload': pressure.append({'cycle': e.get('cycle'), 'offload_pct': e.get('offload_pct'), 'event_id': e.get('event_id')})
        elif k == 'criteria' and e.get('session'):
            for f in e.get('failing') or []: failing[e['session']][f] += 1
    redundant = {f'{c}:{p}': n for (c, p), n in reads.items() if n > 1}
    repeated = [{'session': s, 'criterion': f, 'cycles': n} for s, c in failing.items() for f, n in c.items() if n >= 3]
    task = 'general'
    try:
        import nightshift_models as nsm
        task = nsm.detect_task(cfg.get('goal') or '')[0] or 'general'
    except Exception:
        pass
    snap = state.get('snapshot') or {}
    files = snap.get('files') if isinstance(snap, dict) else None
    scale = 'unknown' if files is None else 'small' if files < 50 else 'medium' if files < 500 else 'large'
    after = _fp(folder)
    if after != before: raise ContractError('STALE_REVISION', f'run {folder.name} changed while being read; not used')
    return {'run': folder.name, 'fingerprint': before, 'task_class': task, 'preset': cfg.get('preset'), 'model': state.get('model') or cfg.get('model'),
            'repo_scale': scale, 'nie': ((cfg.get('intelligence') or {}).get('nie') or {}), 'helpers': bool((cfg.get('codex') or {}).get('enabled')),
            'sessions': sessions, 'success_sessions': sum(1 for o in sessions.values() if o == 'success'), 'sessions_total': len(sessions),
            'run_success': bool(sessions) and all(o == 'success' for o in sessions.values()),
            'findings': {'loops': len(loops), 'loop_refs': loops[:20], 'redundant_reads': sum(n - 1 for n in redundant.values()),
                         'redundant_examples': dict(list(redundant.items())[:10]), 'repeated_failures': repeated[:20],
                         'resource_pressure': pressure[:10]},
            'cycles': state.get('cycle')}


def wilson(k, n, z=1.96):
    if n == 0: return None
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d; m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0, c - m), 3), round(min(1, c + m), 3)]


def recommend(analyses, min_samples=5):
    groups = defaultdict(list)
    for a in analyses: groups[(a['task_class'], a['model'], a['repo_scale'])].append(a)
    out = []
    for (task, model, scale), runs in sorted(groups.items(), key=lambda x: str(x[0])):
        n = len(runs); k = sum(1 for r in runs if r['run_success'])
        base = {'scope': {'task_class': task, 'model': model, 'repo_scale': scale}, 'supporting_runs': [r['run'] for r in runs], 'samples': n,
                'min_samples': min_samples, 'causal': False}
        if n < min_samples:
            out.append(dict(base, recommendation=None, status='insufficient_samples', note=f'{n} of {min_samples} runs: no recommendation')); continue
        loops = sum(r['findings']['loops'] for r in runs) / n; red = sum(r['findings']['redundant_reads'] for r in runs) / n
        rep = sum(len(r['findings']['repeated_failures']) for r in runs) / n
        strat = 'deep_analysis' if rep >= 1 else 'graph_guided' if red >= 5 else 'test_first'
        confounders = sorted({f'helpers={r["helpers"]}' for r in runs} | {f'nie={bool(r["nie"])}' for r in runs})
        out.append(dict(base, status='advice', recommendation=strat, success_rate=round(k / n, 3), interval95=wilson(k, n),
                        evidence={'avg_loops': round(loops, 2), 'avg_redundant_reads': round(red, 2), 'avg_repeated_failures': round(rep, 2)},
                        costs='unknown' if any(r['helpers'] for r in runs) else 'local only',
                        confounders=confounders if len(confounders) > 2 else [],
                        contra=STRATEGIES_V1[strat]['avoid'],
                        wording='associated with; not shown to cause the outcome'))
    return out


class StrategyRegistry:
    """Versioned strategy profiles; every change is an appended audit record. Never edited in place."""
    def __init__(self, folder):
        self.dir = Path(folder); self.dir.mkdir(parents=True, exist_ok=True); self.log = self.dir / 'strategy-audit.jsonl'
        if not self.log.exists(): self._append({'version': 1, 'strategies': STRATEGIES_V1, 'by': 'system', 'reason': 'initial'})

    def _append(self, rec):
        rec = dict(rec, at=utc_now()); rec['hash'] = 'sha256:' + hashlib.sha256(json.dumps(rec['strategies'], sort_keys=True).encode()).hexdigest()
        with self.log.open('a', encoding='utf-8') as f: f.write(json.dumps(rec, ensure_ascii=False) + '\n')

    def history(self):
        return [json.loads(x) for x in self.log.read_text(encoding='utf-8').splitlines() if x.strip()]

    def current(self):
        return self.history()[-1]

    def propose(self, strategies, by, reason):
        if by != 'owner': raise ContractError('DENIED', 'only the owner changes the strategy registry')
        if not reason: raise ContractError('INVALID_INPUT', 'a reason is required')
        for k, v in strategies.items():
            if not isinstance(v, dict) or not isinstance(v.get('pre'), list) or not isinstance(v.get('avoid'), list):
                raise ContractError('INVALID_INPUT', f'strategy {k} needs pre and avoid lists')
        cur = self.current(); self._append({'version': cur['version'] + 1, 'strategies': strategies, 'by': by, 'reason': reason[:300]})
        return self.current()
