"""B02 — experiment runner and metric aggregation (no cherry-picking).

* Ledger: every planned attempt is written before it starts (status 'pending') and ends in exactly one terminal status:
  verified | failed | timeout | blocked | waived | cancelled. Nothing is ever removed; a duplicate trace (same
  attempt_id) is refused, not counted twice (B02-AC01/AC02).
* One owner: an exclusive lock file; attempts run sequentially on the local GPU (B02 task 1). The actual run is a
  callback (the existing worker via nightshift_nie.abrun, or the offline harness in tests).
* aggregate(): pass rate, verified tasks, first-pass vs eventual success, tokens/time per verified task (null when no
  task is verified, B02-AC03), duplicate reads, cost (null when unknown), regressions; median/p95, sample count,
  warm/cold split.
* compare(): paired by task; refuses mismatched fixture/oracle/budget hashes unless explicitly labelled
  'incompatible' (B02-AC04). Confidence interval only from 5 pairs up (paired bootstrap, fixed seed), else null.
* Every number points back to its attempt ids and raw run folders (B02-AC05).
"""
from __future__ import annotations

import json
import math
import os
import random
import statistics
import uuid
from pathlib import Path

from .contracts import ContractError, utc_now

TERMINAL = ('verified', 'failed', 'timeout', 'blocked', 'waived', 'cancelled')
MIN_PAIRS_FOR_CI = 5


class Ledger:
    def __init__(self, folder):
        self.dir = Path(folder); self.dir.mkdir(parents=True, exist_ok=True)
        self.file = self.dir / 'attempts.jsonl'; self.lock = self.dir / 'runner.lock'; self.owner = None

    def _rows(self):
        if not self.file.exists(): return []
        out = []
        for line in self.file.read_text(encoding='utf-8').splitlines():
            try: out.append(json.loads(line))
            except ValueError: continue
        return out

    def _append(self, row):
        with self.file.open('a', encoding='utf-8') as f: f.write(json.dumps(row, ensure_ascii=False) + '\n'); f.flush(); os.fsync(f.fileno())

    def attempts(self):
        """Latest record per attempt id (append-only log; earlier records stay in the file)."""
        last = {}
        for r in self._rows(): last[r['attempt_id']] = r
        return list(last.values())

    def plan(self, experiment, arm, manifest, task, attempt_id=None, warm=None):
        aid = attempt_id or f'attempt-{uuid.uuid4().hex[:12]}'
        if any(r['attempt_id'] == aid for r in self._rows()): raise ContractError('DENIED', f'duplicate trace {aid}')
        row = {'attempt_id': aid, 'experiment': experiment, 'arm': arm, 'task': task, 'manifest': manifest['id'],
               'fixture_sha': manifest['fixture']['sha'], 'oracle_sha': manifest['oracle']['sha'], 'budgets': manifest['budgets'],
               'warm': warm, 'status': 'pending', 'planned_at': utc_now()}
        self._append(row); return row

    def finish(self, attempt_id, status, metrics=None, raw=None, note=None):
        if status not in TERMINAL: raise ContractError('INVALID_INPUT', f'status must be one of {TERMINAL}')
        cur = next((r for r in self.attempts() if r['attempt_id'] == attempt_id), None)
        if cur is None: raise ContractError('INVALID_INPUT', f'unknown attempt {attempt_id}')
        if cur['status'] != 'pending': raise ContractError('DENIED', f'{attempt_id} already {cur["status"]}')
        row = dict(cur, status=status, metrics=metrics or {}, raw=raw, note=note, finished_at=utc_now()); self._append(row); return row

    def acquire(self):
        try: fd = os.open(self.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError: raise ContractError('DENIED', 'another experiment runner owns this ledger') from None
        self.owner = uuid.uuid4().hex
        with os.fdopen(fd, 'w') as f: f.write(self.owner)

    def release(self):
        if self.owner and self.lock.exists() and self.lock.read_text() == self.owner: self.lock.unlink()
        self.owner = None

    def run(self, planned, execute):
        """Run planned attempts one by one. execute(row) -> (status, metrics, raw). An exception becomes 'failed'."""
        self.acquire()
        try:
            for row in planned:
                try:
                    status, metrics, raw = execute(row)
                except KeyboardInterrupt:
                    self.finish(row['attempt_id'], 'cancelled', note='interrupted'); raise
                except Exception as e:
                    status, metrics, raw = 'failed', {}, None; row = dict(row, note=f'{type(e).__name__}: {str(e)[:200]}')
                self.finish(row['attempt_id'], status, metrics, raw, row.get('note'))
        finally:
            self.release()


def _pct(values, q):
    v = sorted(x for x in values if x is not None)
    if not v: return None
    k = (len(v) - 1) * q; f = math.floor(k); c = math.ceil(k)
    return v[f] if f == c else v[f] + (v[c] - v[f]) * (k - f)


def aggregate(attempts):
    rows = list(attempts); n = len(rows)
    by = {s: [r for r in rows if r['status'] == s] for s in TERMINAL + ('pending',)}
    ver = by['verified']; tasks = {r['task'] for r in rows}; vtasks = {r['task'] for r in ver}
    first = {}
    for r in sorted(rows, key=lambda r: r.get('planned_at') or ''):
        first.setdefault(r['task'], r)
    m = lambda r, k: (r.get('metrics') or {}).get(k)
    tok = [m(r, 'tokens') for r in ver]; sec = [m(r, 'seconds') for r in ver]
    costs = [m(r, 'cost') for r in rows if r['status'] != 'pending']
    def per_verified(vals):
        if not ver: return None                                   # B02-AC03: no verified task -> null, never 0
        if any(v is None for v in vals): return None
        return round(sum(vals) / len(ver), 2)
    return {
        'attempts': n, 'status_counts': {s: len(v) for s, v in by.items() if v}, 'tasks': len(tasks), 'verified_tasks': len(vtasks),
        'pass_rate': round(len(ver) / (n - len(by['pending'])), 4) if n - len(by['pending']) else None,
        'first_pass_success': round(sum(1 for r in first.values() if r['status'] == 'verified') / len(first), 4) if first else None,
        'eventual_success': round(len(vtasks) / len(tasks), 4) if tasks else None,
        'tokens_per_verified': per_verified(tok), 'seconds_per_verified': per_verified(sec),
        'duplicate_reads': sum(m(r, 'duplicate_reads') or 0 for r in rows) if any(m(r, 'duplicate_reads') is not None for r in rows) else None,
        'cost': None if not costs or any(c is None for c in costs) else round(sum(costs), 4),
        'regressions': sum(m(r, 'regressions') or 0 for r in rows),
        'seconds_median': _pct([m(r, 'seconds') for r in rows], .5), 'seconds_p95': _pct([m(r, 'seconds') for r in rows], .95),
        'warm': sum(1 for r in rows if r.get('warm') is True), 'cold': sum(1 for r in rows if r.get('warm') is False),
        'unfinished': [r['attempt_id'] for r in by['pending']], 'attempt_ids': sorted(r['attempt_id'] for r in rows),
        'raw': sorted({r['raw'] for r in rows if r.get('raw')}),
    }


def compare(a_rows, b_rows, metric='seconds', label=None, seed=20261216):
    a_rows, b_rows = list(a_rows), list(b_rows)
    keys = lambda rows: {(r['fixture_sha'], r['oracle_sha'], json.dumps(r['budgets'], sort_keys=True)) for r in rows}
    compatible = keys(a_rows) == keys(b_rows) and len(keys(a_rows)) >= 1
    if not compatible and label != 'incompatible':
        raise ContractError('INVALID_INPUT', 'arms use different fixture/oracle/budget; label the comparison incompatible to report it apart')
    def by_task(rows):
        out = {}
        for r in rows:
            if r['status'] == 'pending': continue
            out.setdefault(r['task'], []).append(r)
        return out
    A, B = by_task(a_rows), by_task(b_rows); pairs = []
    for t in sorted(set(A) & set(B)):
        for ra, rb in zip(A[t], B[t]):
            va, vb = (ra.get('metrics') or {}).get(metric), (rb.get('metrics') or {}).get(metric)
            pairs.append({'task': t, 'a': ra['attempt_id'], 'b': rb['attempt_id'], 'a_status': ra['status'], 'b_status': rb['status'],
                          'a_value': va, 'b_value': vb, 'diff': (vb - va) if va is not None and vb is not None else None})
    diffs = [p['diff'] for p in pairs if p['diff'] is not None]; ci = None
    if len(diffs) >= MIN_PAIRS_FOR_CI:
        rnd = random.Random(seed); boots = sorted(statistics.mean(rnd.choice(diffs) for _ in diffs) for _ in range(2000))
        ci = [round(boots[int(.025 * len(boots))], 3), round(boots[int(.975 * len(boots)) - 1], 3)]
    return {'label': label or ('compatible' if compatible else 'incompatible'), 'metric': metric, 'pairs': pairs, 'n_pairs': len(diffs),
            'median_diff': _pct(diffs, .5), 'p95_diff': _pct(diffs, .95), 'ci95_mean_diff': ci,
            'ci_note': None if ci else f'fewer than {MIN_PAIRS_FOR_CI} complete pairs: no confidence interval',
            'a': aggregate(a_rows), 'b': aggregate(b_rows)}


def metrics_from_run(run_dir):
    """Metrics of one NightShift run folder (read-only): seconds, tokens, duplicate reads, criteria, status."""
    from .abrun import summarize
    s = summarize(run_dir); tok = s.get('tokens') or {}
    st = json.loads((Path(run_dir) / 'state.json').read_text(encoding='utf-8'))
    seconds = None
    try:
        from datetime import datetime
        seconds = round((datetime.fromisoformat(str(s['ended'])) - datetime.fromisoformat(str(s['started']))).total_seconds(), 1)
    except (TypeError, ValueError, KeyError):
        pass
    total = (tok.get('prompt') or 0) + (tok.get('output') or 0) if tok else None
    return {'seconds': seconds, 'tokens': total, 'model_seconds': tok.get('model_seconds'), 'duplicate_reads': s.get('duplicate_reads_same_cycle'),
            'reads': s.get('reads'), 'symbol_actions': s.get('symbol_actions'), 'sessions_done': s.get('sessions_done'),
            'sessions_total': s.get('sessions_total'), 'cycles': s.get('cycles'), 'cost': 0.0 if not st.get('codex_runs') else None,
            'status': s.get('status')}
