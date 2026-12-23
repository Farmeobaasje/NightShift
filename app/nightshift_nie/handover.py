"""N04 — handover, thinking mode and escalation for model switches inside the existing run lifecycle.

* Handover: workorder, revision, dirty-diff refs, criteria, evidence, attempts, open failures and blockers. Strings are
  redacted and secret-looking keys dropped; workorder, criteria and open failures are never dropped (N04-AC01).
* Thinking: requested vs effective. Only an observed 'supported' thinking capability is applied; unknown/unsupported is
  logged as not applied, never as applied (N04-AC02).
* Escalation ladder: context adjust -> other strategy -> alternative local model -> existing external help -> human.
  External help only with the existing explicit permission (cfg) and budget above the reserve (N04-AC03). After external
  help QA and rollback-on-failure are always required; no policy can switch that off (N04-AC05).
* SwitchJournal: single owner (exclusive lock file), intent written atomically before a switch, the worktree revision
  checked against the safe checkpoint, attempt ids never reused; after a crash a pending switch is rolled back to the
  previous model and its attempt is marked aborted, not repeated (N04-AC04).
"""
from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path

from .contracts import ContractError, utc_now
from .telemetry import redact

SECRET_KEY = re.compile(r'token|password|passwd|secret|api[_-]?key|auth|cookie|credential|session_key', re.I)
LADDER = ('context_adjust', 'retry_strategy', 'alt_local', 'external', 'human_block')
LOOP_LIMIT = 3


def _clean(v, depth=0):
    if depth > 6: return None
    if isinstance(v, str): return redact(v)[:4000]
    if isinstance(v, dict): return {k: _clean(x, depth + 1) for k, x in v.items() if not SECRET_KEY.search(str(k))}
    if isinstance(v, (list, tuple)): return [_clean(x, depth + 1) for x in list(v)[:200]]
    return v


def build_handover(workorder, revision, criteria, open_failures, dirty_refs=(), evidence=(), attempts=(), blockers=(), from_model=None, to_model=None):
    if not workorder or not workorder.get('id'): raise ContractError('INVALID_INPUT', 'handover needs the workorder')
    if criteria is None: raise ContractError('INVALID_INPUT', 'handover needs the criteria (may be an empty list)')
    h = {'schema_version': 1, 'created_at': utc_now(), 'workorder': _clean(workorder), 'revision': revision, 'criteria': _clean(list(criteria)),
         'open_failures': _clean(list(open_failures or [])), 'dirty_refs': _clean(list(dirty_refs)), 'evidence': _clean(list(evidence)),
         'attempts': _clean(list(attempts)), 'blockers': _clean(list(blockers)), 'from_model': from_model, 'to_model': to_model}
    return h


def thinking(entry, requested):
    """{'requested','effective','applied','reason'} — effective True only when thinking was observed to work."""
    state = ((entry or {}).get('observed') or {}).get('thinking', 'unknown')
    if requested is None: return {'requested': None, 'effective': None, 'applied': False, 'reason': 'no thinking control requested'}
    if state == 'supported': return {'requested': requested, 'effective': requested, 'applied': True, 'reason': 'observed in qualification'}
    if state == 'unsupported':
        return {'requested': requested, 'effective': False, 'applied': False if requested else True, 'reason': 'model does not support thinking'}
    return {'requested': requested, 'effective': 'unknown', 'applied': False, 'reason': 'thinking capability unknown; not sent as applied'}


def escalate(state, policy):
    """Next rung. state: {'tried': [...], 'same_failure_count': int, 'external_budget_left': int|None, 'external_reserve': int,
    'alternatives': int}. policy: {'external_help': bool} = the run's existing explicit permission."""
    tried = set(state.get('tried') or [])
    loop = int(state.get('same_failure_count') or 0) >= LOOP_LIMIT
    for step in LADDER:
        if step in tried and step != 'human_block': continue
        if step == 'retry_strategy' and loop: continue                      # same failure again: do not retry the same way
        if step == 'alt_local' and not state.get('alternatives'): continue
        if step == 'external':
            left = state.get('external_budget_left'); reserve = int(state.get('external_reserve') or 0)
            if policy.get('external_help') is not True: continue
            if left is None or left <= reserve: continue
        return {'step': step, 'loop_detected': loop}
    return {'step': 'human_block', 'loop_detected': loop}


def after_external(result=None, policy=None):
    """Always: QA on the resulting revision, roll back if it fails. `policy` is accepted and deliberately ignored."""
    return {'required': ['qa', 'rollback_on_failure'], 'skippable': False}


class SwitchJournal:
    def __init__(self, folder):
        self.dir = Path(folder); self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = self.dir / 'switch.lock'; self.file = self.dir / 'switch-journal.json'; self.owner = None

    def _read(self):
        try: return json.loads(self.file.read_text(encoding='utf-8'))
        except (OSError, ValueError): return {'pending': None, 'attempts': {}, 'current': None}

    def _write(self, data):
        tmp = self.file.with_name(self.file.name + f'.{uuid.uuid4().hex}.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8'); os.replace(tmp, self.file)

    def acquire(self):
        try:
            fd = os.open(self.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise ContractError('DENIED', 'another owner holds the switch lock') from None
        self.owner = uuid.uuid4().hex
        with os.fdopen(fd, 'w') as f: f.write(self.owner)
        return self.owner

    def release(self):
        if self.owner and self.lock.exists() and self.lock.read_text() == self.owner: self.lock.unlink()
        self.owner = None

    def _mine(self):
        if not self.owner or not self.lock.exists() or self.lock.read_text() != self.owner:
            raise ContractError('DENIED', 'not the switch owner')

    def begin(self, attempt_id, frm, to, worktree_revision, checkpoint_revision, planner=None):
        self._mine(); data = self._read()
        if data['pending']: raise ContractError('BLOCKED', f'switch {data["pending"]["attempt_id"]} still pending; recover first')
        if attempt_id in data['attempts']: raise ContractError('DENIED', f'attempt {attempt_id} already used')
        if worktree_revision != checkpoint_revision:
            raise ContractError('STALE_REVISION', 'worktree differs from the safe checkpoint; checkpoint or roll back before switching')
        if planner is not None and frm: planner.release(frm)                    # free the GPU before the next model loads
        data['pending'] = {'attempt_id': attempt_id, 'from': frm, 'to': to, 'revision': checkpoint_revision, 'at': utc_now()}
        data['attempts'][attempt_id] = 'started'; self._write(data)
        return data['pending']

    def commit(self, attempt_id):
        self._mine(); data = self._read()
        if not data['pending'] or data['pending']['attempt_id'] != attempt_id: raise ContractError('INVALID_INPUT', 'no such pending switch')
        data['current'] = data['pending']['to']; data['pending'] = None; data['attempts'][attempt_id] = 'committed'; self._write(data)
        return data['current']

    def recover(self):
        """After a crash/stop: a pending switch is undone (previous model stays current) and its attempt is aborted."""
        data = self._read(); p = data['pending']
        if not p: return {'recovered': False, 'current': data['current']}
        data['attempts'][p['attempt_id']] = 'aborted'; data['current'] = p['from']; data['pending'] = None; self._write(data)
        return {'recovered': True, 'current': p['from'], 'aborted': p['attempt_id']}

    def state(self):
        return self._read()
