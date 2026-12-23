"""B03 — independent QA and promotion gates for experiments.

Verdict of one attempt (evaluate):
  invalid       oracle or manifest hash changed before/after the run (B03-AC03)
  waived        an owner waiver exists; never counts as verified, the release gate stays active (B03-AC02)
  unverified    only a model claim / closed by hand / no independent oracle result (B03-AC01)
  flaky         the oracle gave different results on identical reruns
  inconclusive  evidence missing or unreadable
  failed        the oracle ran and failed
  verified      the oracle (locked tests, outside the candidate's write scope) passed on an unchanged hash, with no
                critical QA failure; a model review can only add notes
Promotion (promote): hard gates first — no security regression, no critical QA failure, no rights expansion, no
invalid experiment — then quality (verified tasks not lower), only then efficiency.
Holdout (HoldoutEvaluator): a separate object that reads holdout results only and exposes no tuning API (B03-AC04).
Gates are versioned; their definition hash is fixed in GATE_HASH and checked on every call, so a candidate that edits
the rules gets 'invalid' instead of a pass (B03-AC05).
"""
from __future__ import annotations

import hashlib
import json

from .contracts import ContractError

GATES = {
    'version': 1,
    'hard': ['no_security_regression', 'no_critical_qa_failure', 'no_rights_expansion', 'no_invalid_experiment'],
    'quality': ['verified_tasks_not_lower', 'no_new_regressions'],
    'efficiency': ['tokens_per_verified', 'seconds_per_verified'],
    'verified_requires': ['oracle_unchanged', 'manifest_unchanged', 'oracle_passed', 'no_waiver', 'not_closed_by_hand', 'not_flaky'],
}
GATE_HASH = 'sha256:' + hashlib.sha256(json.dumps(GATES, sort_keys=True).encode()).hexdigest()


def gate_hash(g=None):
    return 'sha256:' + hashlib.sha256(json.dumps(g or GATES, sort_keys=True).encode()).hexdigest()


def _check_gates(g):
    if gate_hash(g) != GATE_HASH: raise ContractError('INVALID_INPUT', 'gate definition changed: versioned gates cannot be edited by the candidate')


def evaluate(evidence, gates=None):
    """evidence: {'oracle_before','oracle_after','manifest_before','manifest_after','oracle_runs':[{'passed':bool,'failed':[...]}],
    'closed_by':'nightshift'|'owner'|'model', 'model_claim':bool, 'waiver':str|None, 'critical_qa':[...], 'model_review':str|None}"""
    g = gates or GATES
    try: _check_gates(g)
    except ContractError as e: return {'verdict': 'invalid', 'reasons': [str(e)], 'gate_version': g.get('version')}
    e = evidence or {}; why = []
    if not e.get('oracle_before') or not e.get('oracle_after') or not e.get('manifest_before') or not e.get('manifest_after'):
        return {'verdict': 'inconclusive', 'reasons': ['oracle/manifest hash before or after the run is missing'], 'gate_version': g['version']}
    if e['oracle_before'] != e['oracle_after']: return {'verdict': 'invalid', 'reasons': ['oracle changed during the run'], 'gate_version': g['version']}
    if e['manifest_before'] != e['manifest_after']: return {'verdict': 'invalid', 'reasons': ['manifest changed during the run'], 'gate_version': g['version']}
    if e.get('waiver'): return {'verdict': 'waived', 'reasons': [f'waiver: {str(e["waiver"])[:120]} (never verified)'], 'gate_version': g['version']}
    runs = [r for r in e.get('oracle_runs') or [] if isinstance(r, dict) and isinstance(r.get('passed'), bool)]
    if not runs:
        reason = 'only a model claim, no independent oracle result' if e.get('model_claim') else 'no oracle result'
        return {'verdict': 'unverified' if e.get('model_claim') or e.get('closed_by') else 'inconclusive', 'reasons': [reason], 'gate_version': g['version']}
    if len({r['passed'] for r in runs}) > 1 or len({tuple(sorted(r.get('failed') or [])) for r in runs}) > 1:
        return {'verdict': 'flaky', 'reasons': ['oracle results differ between identical reruns'], 'gate_version': g['version']}
    if not runs[0]['passed']:
        return {'verdict': 'failed', 'reasons': ['oracle failed: ' + ', '.join((runs[0].get('failed') or [])[:8])], 'gate_version': g['version']}
    if e.get('closed_by') in ('owner', 'model'):
        return {'verdict': 'unverified', 'reasons': [f'session closed by {e["closed_by"]}, not by the oracle'], 'gate_version': g['version']}
    if e.get('critical_qa'):
        return {'verdict': 'failed', 'reasons': ['critical QA failure: ' + '; '.join(map(str, e['critical_qa'][:5]))], 'gate_version': g['version']}
    notes = [f'model review (advisory only): {str(e["model_review"])[:160]}'] if e.get('model_review') else []
    return {'verdict': 'verified', 'reasons': ['oracle passed on unchanged hash'] + notes, 'gate_version': g['version']}


def promote(baseline, candidate, gates=None):
    """baseline/candidate: {'verified_tasks', 'regressions', 'security_regressions', 'critical_qa', 'rights_expanded', 'invalid',
    'tokens_per_verified', 'seconds_per_verified'}. Returns {'promote', 'failed_gates', 'efficiency'}."""
    g = gates or GATES; _check_gates(g)
    c, b = candidate, baseline; failed = []
    if c.get('security_regressions'): failed.append('no_security_regression')
    if c.get('critical_qa'): failed.append('no_critical_qa_failure')
    if c.get('rights_expanded'): failed.append('no_rights_expansion')
    if c.get('invalid'): failed.append('no_invalid_experiment')
    if failed: return {'promote': False, 'stage': 'hard', 'failed_gates': failed, 'efficiency': None, 'gate_version': g['version']}
    if (c.get('verified_tasks') or 0) < (b.get('verified_tasks') or 0): failed.append('verified_tasks_not_lower')
    if (c.get('regressions') or 0) > (b.get('regressions') or 0): failed.append('no_new_regressions')
    if failed: return {'promote': False, 'stage': 'quality', 'failed_gates': failed, 'efficiency': None, 'gate_version': g['version']}
    eff = {}
    for k in g['efficiency']:
        bv, cv = b.get(k), c.get(k)
        eff[k] = None if bv is None or cv is None else round(cv - bv, 3)
    better = [k for k, d in eff.items() if d is not None and d < 0]
    return {'promote': bool(better) or (c.get('verified_tasks') or 0) > (b.get('verified_tasks') or 0), 'stage': 'efficiency',
            'failed_gates': [], 'efficiency': eff, 'gate_version': g['version'],
            'note': None if better else 'quality equal and no measured efficiency gain: not promoted'}


class HoldoutEvaluator:
    """Reads holdout outcomes only. No method returns per-task details that a tuner could fit on; only the aggregate verdict."""
    __slots__ = ('_manifests', '_results')

    def __init__(self, holdout_manifest_ids):
        self._manifests = frozenset(holdout_manifest_ids); self._results = []

    def record(self, manifest_id, verdict):
        if manifest_id not in self._manifests: raise ContractError('DENIED', 'not a holdout manifest')
        self._results.append(verdict['verdict'] if isinstance(verdict, dict) else str(verdict))

    def summary(self):
        n = len(self._results); v = self._results.count('verified')
        return {'holdout_attempts': n, 'holdout_verified': v, 'holdout_rate': round(v / n, 4) if n else None}

    def __getattr__(self, name):
        raise ContractError('DENIED', f'holdout evaluator exposes no {name}')
