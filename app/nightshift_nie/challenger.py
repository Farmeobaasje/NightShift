"""E03 — champion/challenger with controlled optimisation (offline; manual promotion only in V1).

1. preregister(): champion policy hash, challenger proposals (allowed knobs only, at most MAX_CHALLENGERS), metrics,
   non-inferiority tolerance, minimum samples and budget are fixed and hashed BEFORE any result exists.
2. decide(): per challenger, using bench_runner rows of matched runs:
   - registration changed, rows from another fixture/oracle/budget, or an oracle/source change -> INVALID
   - hard gate failure (security, critical QA, rights, invalid) -> REJECTED, whatever the speed (E03-AC02)
   - fewer than min_samples matched pairs, unfinished attempts or a noisy result -> INCONCLUSIVE (E03-AC01)
   - quality lower than champion beyond the pre-set tolerance -> REJECTED
   - otherwise ELIGIBLE (efficiency compared second); never promoted automatically
3. promote(): only through PolicyStore.apply with an owner approval of that exact proposal hash (E03-AC03).
4. Canary on an isolated fixture: journal written first; a failing canary or a restart with a pending canary rolls back
   to the champion (E03-AC04).
5. Source guard: the candidate's runtime source and the oracles are hashed before/after; any change -> INVALID (E03-AC05).
"""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from .bench_gates import promote as gate_promote
from .bench_manifest import tree_hash
from .bench_runner import aggregate, compare
from .contracts import ContractError, utc_now
from .policy import check_knob, phash

MAX_CHALLENGERS = 3


def preregister(champion_hash, proposals, metrics, tolerance, min_samples, budget):
    if not proposals or len(proposals) > MAX_CHALLENGERS: raise ContractError('INVALID_INPUT', f'1..{MAX_CHALLENGERS} challengers')
    for p in proposals:
        if p.get('base') != champion_hash: raise ContractError('INVALID_INPUT', 'challenger must be a diff on the frozen champion')
        for k, v in (p.get('changes') or {}).items(): check_knob(k, v)
    if not (0 <= float(tolerance) <= 0.2): raise ContractError('INVALID_INPUT', 'tolerance 0..0.2')
    if int(min_samples) < 3: raise ContractError('INVALID_INPUT', 'min_samples >= 3')
    reg = {'champion': champion_hash, 'challengers': [p['proposal_hash'] for p in proposals], 'metrics': list(metrics), 'tolerance': float(tolerance),
           'min_samples': int(min_samples), 'budget': dict(budget), 'registered_at': utc_now()}
    reg['registration_hash'] = phash({k: v for k, v in reg.items() if k != 'registered_at'})
    return reg


def _intact(reg):
    body = {k: v for k, v in reg.items() if k not in ('registered_at', 'registration_hash')}
    return phash(body) == reg.get('registration_hash')


def decide(reg, champion_rows, challenger_rows, proposal_hash, sources_before=None, sources_after=None, gate_facts=None):
    out = {'challenger': proposal_hash, 'registration': reg.get('registration_hash')}
    if not _intact(reg): return dict(out, decision='INVALID', reasons=['preregistration changed after registration'])
    if proposal_hash not in reg['challengers']: return dict(out, decision='INVALID', reasons=['challenger not preregistered'])
    if sources_before is not None and sources_before != sources_after:
        return dict(out, decision='INVALID', reasons=['runtime source or oracle changed during the experiment'])
    facts = gate_facts or {}
    if facts.get('security_regressions') or facts.get('critical_qa') or facts.get('rights_expanded') or facts.get('invalid'):
        g = gate_promote({}, dict(facts, verified_tasks=0))
        return dict(out, decision='REJECTED', reasons=['hard gate: ' + ', '.join(g['failed_gates'])])
    try:
        cmp_ = compare(champion_rows, challenger_rows, metric=reg['metrics'][0] if reg['metrics'] else 'seconds')
    except ContractError as e:
        return dict(out, decision='INVALID', reasons=[str(e)])
    a, b = cmp_['a'], cmp_['b']
    if a['unfinished'] or b['unfinished']: return dict(out, decision='INCONCLUSIVE', reasons=['unfinished attempts'], comparison=cmp_)
    if cmp_['n_pairs'] < reg['min_samples']:
        return dict(out, decision='INCONCLUSIVE', reasons=[f'{cmp_["n_pairs"]} matched pairs < {reg["min_samples"]}'], comparison=cmp_)
    qa, qb = a['eventual_success'] or 0, b['eventual_success'] or 0
    if qb < qa - reg['tolerance']:
        return dict(out, decision='REJECTED', reasons=[f'quality {qb:.2f} below champion {qa:.2f} beyond tolerance {reg["tolerance"]}'], comparison=cmp_)
    ci = cmp_['ci95_mean_diff']
    if ci is None or (ci[0] <= 0 <= ci[1]):
        return dict(out, decision='INCONCLUSIVE', reasons=['no clear efficiency difference (confidence interval includes 0)'], comparison=cmp_)
    better = ci[1] < 0
    return dict(out, decision='ELIGIBLE' if better else 'REJECTED', reasons=['quality non-inferior; ' + ('faster' if better else 'slower')],
                comparison=cmp_, promoted=False)


def promote(decision, proposal, approval, store):
    if decision.get('decision') != 'ELIGIBLE': raise ContractError('DENIED', f'not eligible ({decision.get("decision")})')
    if decision.get('challenger') != proposal.get('proposal_hash') or approval.get('proposal_hash') != proposal.get('proposal_hash'):
        raise ContractError('DENIED', 'promotion must use the approved exact policy hash')
    return store.apply(proposal, approval, at_boundary=True)


class Canary:
    def __init__(self, folder):
        self.file = Path(folder) / 'canary.json'; Path(folder).mkdir(parents=True, exist_ok=True)

    def _write(self, data):
        tmp = self.file.with_name(f'canary.{uuid.uuid4().hex}.tmp'); tmp.write_text(json.dumps(data), encoding='utf-8'); os.replace(tmp, self.file)

    def run(self, store, decision, proposal, approval, run_on_isolated_fixture):
        champion = store.current()[0]
        self._write({'status': 'pending', 'champion': champion, 'proposal': proposal['proposal_hash'], 'at': utc_now()})
        promote(decision, proposal, approval, store)
        try:
            ok = bool(run_on_isolated_fixture())
        except Exception:
            ok = False
        if not ok:
            self._rollback(store, champion); self._write({'status': 'rolled_back', 'champion': champion, 'at': utc_now()}); return False
        self._write({'status': 'passed', 'champion': champion, 'at': utc_now()}); return True

    def _rollback(self, store, champion):
        while store.current()[0] != champion:
            store.rollback('owner')

    def recover(self, store):
        """At start-up: a canary still pending (crash/restart) is rolled back to its champion."""
        if not self.file.exists(): return None
        d = json.loads(self.file.read_text(encoding='utf-8'))
        if d.get('status') != 'pending': return None
        self._rollback(store, d['champion']); self._write(dict(d, status='rolled_back_on_restart', at=utc_now())); return d['champion']


def source_fingerprint(paths):
    return {str(p): tree_hash(p)[0] for p in paths}
