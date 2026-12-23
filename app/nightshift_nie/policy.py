"""E02 — policy engine and advisor (proposals only; the owner approves; apply at a safe run boundary).

Knobs: an explicit allowlist with types and ranges (context, retry, workorder size, strategy, routing weights, switch
threshold). Everything else — criteria, oracle, permissions, hard budgets, queue ownership, security, own source — is
refused fail-closed, also when the name is unknown (E02-AC02).
Modes: off | observer | advisor. No mode applies anything by itself (E02-AC01).
A proposal is a diff against a base policy hash with rationale, evidence, risk, expected effect and rollback target;
its hash covers all of that. An approval binds the exact proposal hash and target revision (the policy hash it was
made against), is single use and is refused when stale or replayed (E02-AC03).
PolicyStore keeps immutable versions and a `current` pointer replaced atomically; rollback restores the previous
version atomically; an interrupted apply leaves the old pointer (E02-AC04). A run takes a frozen snapshot at start
and keeps it whatever is applied later (E02-AC05).
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import uuid
from pathlib import Path
from types import MappingProxyType

from .contracts import ContractError, utc_now

MODES = ('off', 'observer', 'advisor')
KNOBS = {
    'context.budget_tokens': ('int', 2000, 60000),
    'context.memory_budget': ('int', 0, 8000),
    'retry.max_retries': ('int', 0, 3),
    'workorder.code_limit_pct': ('float', 0.06, 0.20),
    'strategy.default': ('enum', ('fast_patch', 'test_first', 'graph_guided', 'deep_analysis', 'recovery')),
    'routing.weights.quality': ('float', 0.2, 0.8),
    'routing.weights.reliability': ('float', 0.0, 0.5),
    'routing.weights.time': ('float', 0.0, 0.4),
    'routing.weights.hardware': ('float', 0.0, 0.3),
    'routing.weights.context': ('float', 0.0, 0.3),
    'routing.min_gain': ('float', 0.05, 0.5),
    'routing.min_dwell_s': ('int', 60, 3600),
}
FORBIDDEN = ('criteria', 'oracle', 'acceptance', 'permission', 'allow', 'rights', 'budget.hard', 'hours', 'queue', 'owner', 'security',
             'source', 'code.', 'sandbox', 'network', 'helpers', 'codex', 'external', 'tests', 'qa.')
DEFAULT_POLICY = {'context.budget_tokens': 12000, 'context.memory_budget': 1500, 'retry.max_retries': 2, 'workorder.code_limit_pct': 0.12,
                  'strategy.default': 'test_first', 'routing.weights.quality': 0.45, 'routing.weights.reliability': 0.2,
                  'routing.weights.time': 0.15, 'routing.weights.hardware': 0.1, 'routing.weights.context': 0.1,
                  'routing.min_gain': 0.15, 'routing.min_dwell_s': 600}


def phash(obj):
    return 'sha256:' + hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def check_knob(name, value):
    low = str(name).lower()
    if any(f in low for f in FORBIDDEN): raise ContractError('DENIED', f'{name}: forbidden knob (criteria, rights, budgets, queue, security, source)')
    spec = KNOBS.get(name)
    if spec is None: raise ContractError('DENIED', f'{name}: not on the allowlist')
    kind = spec[0]
    if kind == 'enum':
        if value not in spec[1]: raise ContractError('INVALID_INPUT', f'{name}: {value!r} not in {spec[1]}')
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)) or (kind == 'int' and not isinstance(value, int)):
        raise ContractError('INVALID_INPUT', f'{name}: needs {kind}')
    if not spec[1] <= value <= spec[2]: raise ContractError('INVALID_INPUT', f'{name}: {value} outside {spec[1]}..{spec[2]}')
    return value


def validate_policy(p):
    for k, v in p.items(): check_knob(k, v)
    w = [p[k] for k in p if k.startswith('routing.weights.')]
    if w and abs(sum(w) - 1.0) > 1e-6: raise ContractError('INVALID_INPUT', 'routing weights must sum to 1')
    return p


class Advisor:
    def __init__(self, mode='off'):
        if mode not in MODES: raise ContractError('INVALID_INPUT', f'mode must be one of {MODES}')
        self.mode = mode

    def propose(self, base_policy, changes, rationale, evidence, risk, expected_effect):
        """Returns a proposal (never applies). Off/observer: None."""
        if self.mode != 'advisor': return None
        if not changes: raise ContractError('INVALID_INPUT', 'empty proposal')
        if not evidence: raise ContractError('INVALID_INPUT', 'a proposal needs evidence refs')
        for k, v in changes.items(): check_knob(k, v)
        new = dict(base_policy, **changes); validate_policy(new)
        body = {'base': phash(base_policy), 'changes': changes, 'diff': {k: [base_policy.get(k), v] for k, v in changes.items()},
                'rationale': str(rationale)[:600], 'evidence': list(evidence)[:20], 'risk': str(risk)[:300], 'expected_effect': str(expected_effect)[:300],
                'rollback_target': phash(base_policy), 'created_at': utc_now()}
        body['proposal_hash'] = phash({k: v for k, v in body.items() if k != 'created_at'})
        return body


class PolicyStore:
    def __init__(self, folder):
        self.dir = Path(folder); (self.dir / 'versions').mkdir(parents=True, exist_ok=True)
        self.current_file = self.dir / 'current.json'; self.used = self.dir / 'used-approvals.jsonl'
        if not self.current_file.exists(): self._save_version(DEFAULT_POLICY, None, 'initial'); self._point(phash(DEFAULT_POLICY), None)

    def _save_version(self, policy, parent, reason):
        h = phash(policy); p = self.dir / 'versions' / f'{h.split(":")[1]}.json'
        if not p.exists(): p.write_text(json.dumps({'hash': h, 'policy': policy, 'parent': parent, 'reason': reason, 'at': utc_now()}, indent=1), encoding='utf-8')
        return h

    def _point(self, h, previous):
        tmp = self.current_file.with_name(f'current.{uuid.uuid4().hex}.tmp')
        tmp.write_text(json.dumps({'hash': h, 'previous': previous, 'at': utc_now()}), encoding='utf-8'); os.replace(tmp, self.current_file)

    def version(self, h):
        return json.loads((self.dir / 'versions' / f'{h.split(":")[1]}.json').read_text(encoding='utf-8'))['policy']

    def current(self):
        c = json.loads(self.current_file.read_text(encoding='utf-8')); return c['hash'], self.version(c['hash']), c.get('previous')

    def approve(self, proposal, by, target_revision):
        if by != 'owner': raise ContractError('DENIED', 'only the owner approves a policy change')
        return {'proposal_hash': proposal['proposal_hash'], 'target_revision': target_revision, 'by': by, 'approval_id': uuid.uuid4().hex, 'at': utc_now()}

    def _used_ids(self):
        if not self.used.exists(): return set()
        return {json.loads(x)['approval_id'] for x in self.used.read_text(encoding='utf-8').splitlines() if x.strip()}

    def apply(self, proposal, approval, at_boundary, _crash_before_pointer=False):
        if not at_boundary: raise ContractError('BLOCKED', 'apply only at a safe run boundary')
        if approval.get('proposal_hash') != proposal.get('proposal_hash'): raise ContractError('DENIED', 'approval is for another proposal')
        check = dict(proposal); h = check.pop('proposal_hash'); check.pop('created_at', None)
        if phash(check) != h: raise ContractError('DENIED', 'proposal was changed after approval')
        if approval['approval_id'] in self._used_ids(): raise ContractError('DENIED', 'approval already used (replay)')
        cur_hash, cur, _ = self.current()
        if approval.get('target_revision') != cur_hash or proposal['base'] != cur_hash:
            raise ContractError('STALE_REVISION', 'policy changed since approval; propose again')
        new = validate_policy(dict(cur, **{k: check_knob(k, v) for k, v in proposal['changes'].items()}))
        nh = self._save_version(new, cur_hash, f'proposal {h[:19]}')
        if _crash_before_pointer: raise RuntimeError('simulated crash during apply')
        self._point(nh, cur_hash)
        with self.used.open('a', encoding='utf-8') as f: f.write(json.dumps({'approval_id': approval['approval_id'], 'proposal_hash': h, 'at': utc_now()}) + '\n')
        return nh

    def rollback(self, by):
        if by != 'owner': raise ContractError('DENIED', 'only the owner rolls back a policy')
        cur_hash, _, prev = self.current()
        if not prev: raise ContractError('INVALID_INPUT', 'no previous policy')
        prev_prev = json.loads((self.dir / 'versions' / f'{prev.split(":")[1]}.json').read_text(encoding='utf-8')).get('parent')
        self._point(prev, prev_prev); return prev

    def snapshot(self):
        """Frozen policy for one run: read once at run start; later applies never change it."""
        h, p, _ = self.current(); return h, MappingProxyType(copy.deepcopy(p))
