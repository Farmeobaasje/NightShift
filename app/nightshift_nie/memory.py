"""M01 — project memory and decisions (Mnemosyne), on top of the F02 `nie_memory` table.

Types: requirement (owner wish), decision (ADR), fact, hypothesis, failure, solution, feedback, preference.
Status: proposed -> verified -> stale | rejected | revoked; explicit deletion removes the content and keeps an audit row.

Who may do what (actors): owner > system (deterministic NightShift code, QA) > nie > model.
* Only owner/system/qa evidence verifies; a model claim never does (it stays proposed).
* An owner requirement or preference can only be changed, superseded, invalidated or deleted by the owner (M01-AC04).
* Two active decisions on the same topic that do not supersede each other are a conflict: both stay visible, marked
  CONFLICT, until the owner or system resolves it (M01-AC02).
* `active()` returns verified records as facts and proposed ones separately as unconfirmed; stale/rejected/revoked and
  deleted records never come back (M01-AC01/AC03). Records bound to code (details.code_refs) whose revision differs from
  the current one are flagged needs_revalidation.
* The owner-feedback inbox of a run is mirrored read-only as requirement/feedback records; NIE never closes feedback.
"""
from __future__ import annotations

from pathlib import Path

from .contracts import ContractError, new_id, utc_now, validate

ACTORS = ('owner', 'system', 'nie', 'model')
OWNER_TYPES = ('requirement', 'preference')
ACTIVE = ('proposed', 'verified')
INDEPENDENT = ('owner', 'system', 'qa')


class MemoryService:
    def __init__(self, scope):
        self.scope = scope

    # ---- helpers ----
    def _get(self, record_id):
        r = self.scope.memory_record(record_id)
        if r is None: raise ContractError('NOT_FOUND', f'memory record {record_id} not found in this project')
        return r

    @staticmethod
    def _actor(actor):
        if actor not in ACTORS: raise ContractError('DENIED', f'unknown actor {actor!r}')
        return actor

    def _guard_owner_record(self, rec, actor, what):
        if rec['type'] in OWNER_TYPES and rec['source'] == 'owner' and actor != 'owner':
            raise ContractError('DENIED', f'{what}: an owner {rec["type"]} can only be changed by the owner')

    def _save(self, rec, actor, reason):
        rec = dict(rec, version=int(rec.get('version') or 1))
        return self.scope.put_memory(rec, actor=actor, reason=reason)

    # ---- create / change ----
    def propose(self, type, content, actor, source=None, evidence_refs=(), revision=None, topic=None, title=None,
                supersedes=None, source_refs=(), details=None, privacy='project', record_id=None):
        actor = self._actor(actor)
        source = source or {'owner': 'owner', 'system': 'system', 'nie': 'system', 'model': 'model'}[actor]
        if actor == 'model' and source != 'model': raise ContractError('DENIED', 'a model cannot speak as owner, system or QA')
        if supersedes:
            self._guard_owner_record(self._get(supersedes), actor, 'supersede')
        status = 'proposed'
        if source == 'owner' and actor == 'owner' and type in OWNER_TYPES + ('decision', 'feedback'): status = 'verified'
        if source == 'qa' and actor == 'system' and type == 'failure' and evidence_refs: status = 'verified'   # an observed failure is a fact
        t = utc_now()
        rec = {'schema_version': 1, 'record_id': record_id or new_id('record'), 'type': type, 'content': content, 'status': status,
               'evidence_refs': list(evidence_refs), 'revision': revision, 'source': source, 'topic': topic, 'title': title,
               'valid_from': t, 'created_at': t, 'last_verified': t if status == 'verified' else None, 'supersedes': supersedes,
               'source_refs': list(source_refs), 'details': dict(details or {}), 'privacy': privacy, 'version': 1}
        rec = self._save(rec, actor, 'created')
        if status == 'verified' and supersedes: self._retire(supersedes, actor, f'superseded by {rec["record_id"]}')
        return rec

    def verify(self, record_id, actor, evidence_refs=(), evidence_source=None, revision=None):
        actor = self._actor(actor); rec = self._get(record_id)
        if actor == 'model': raise ContractError('DENIED', 'a model claim cannot verify memory')
        if rec['status'] not in ACTIVE: raise ContractError('INVALID_INPUT', f'{rec["status"]} record cannot be verified; propose a new one')
        self._guard_owner_record(rec, actor, 'verify')
        if rec['type'] in ('fact', 'solution', 'hypothesis') and actor != 'owner':
            if not evidence_refs or evidence_source not in INDEPENDENT:
                raise ContractError('DENIED', 'verification needs evidence refs from an independent source (owner, system or qa)')
        rec.update(status='verified', last_verified=utc_now(), evidence_refs=sorted(set(rec['evidence_refs']) | set(evidence_refs)),
                   version=rec.get('version', 1) + 1)
        if revision: rec['revision'] = revision
        rec = self._save(rec, actor, 'verified')
        if rec.get('supersedes'): self._retire(rec['supersedes'], actor, f'superseded by {record_id}')
        return rec

    def update(self, record_id, actor, content, reason):
        actor = self._actor(actor); rec = self._get(record_id)
        self._guard_owner_record(rec, actor, 'update')
        if actor == 'model': raise ContractError('DENIED', 'a model proposes a new record instead of editing one')
        rec.update(content=content, version=rec.get('version', 1) + 1)
        if rec['status'] == 'verified' and actor != 'owner':   # changed content needs fresh verification
            rec['status'] = 'proposed'
        return self._save(rec, actor, f'updated: {reason}')

    def _retire(self, record_id, actor, reason):
        old = self._get(record_id)
        self._guard_owner_record(old, actor, 'supersede')
        if old['status'] in ACTIVE:
            old.update(status='stale', version=old.get('version', 1) + 1); self._save(old, actor, reason)

    def invalidate(self, record_id, actor, reason):
        """Soft invalidation: the record stays for audit but leaves active retrieval."""
        actor = self._actor(actor); rec = self._get(record_id)
        self._guard_owner_record(rec, actor, 'invalidate')
        if actor == 'model': raise ContractError('DENIED', 'a model cannot invalidate memory')
        rec.update(status='stale', version=rec.get('version', 1) + 1)
        return self._save(rec, actor, f'stale: {reason}')

    def reject(self, record_id, actor, reason):
        actor = self._actor(actor); rec = self._get(record_id)
        if actor not in ('owner', 'system'): raise ContractError('DENIED', 'only owner or system rejects')
        self._guard_owner_record(rec, actor, 'reject')
        rec.update(status='rejected', version=rec.get('version', 1) + 1)
        return self._save(rec, actor, f'rejected: {reason}')

    def delete(self, record_id, actor, reason):
        actor = self._actor(actor); rec = self._get(record_id)
        if actor != 'owner': raise ContractError('DENIED', 'explicit deletion is an owner action')
        return self.scope.delete_memory(record_id, actor, reason)

    def retention(self, older_than_iso, actor='system'):
        """Delete stale/rejected/revoked records last changed before the cut-off (owner requirements are kept)."""
        gone = []
        for rec in self.scope.memory():
            if rec['status'] in ('stale', 'rejected', 'revoked') and not (rec['type'] in OWNER_TYPES and rec['source'] == 'owner'):
                changed = rec.get('last_verified') or rec.get('created_at') or ''
                if changed < older_than_iso and self.scope.delete_memory(rec['record_id'], actor, f'retention < {older_than_iso}'):
                    gone.append(rec['record_id'])
        return gone

    # ---- decisions ----
    def conflicts(self):
        groups = {}
        for rec in self.scope.memory():
            if rec['type'] == 'decision' and rec['status'] in ACTIVE and rec.get('topic'):
                groups.setdefault(rec['topic'], []).append(rec)
        out = {}
        for topic, recs in groups.items():
            superseded = {r.get('supersedes') for r in recs}
            live = [r for r in recs if r['record_id'] not in superseded]
            if len(live) > 1: out[topic] = sorted(r['record_id'] for r in live)
        return out

    def resolve(self, topic, keep_id, actor, reason):
        actor = self._actor(actor)
        if actor not in ('owner', 'system'): raise ContractError('DENIED', 'only owner or system resolves a conflict')
        ids = self.conflicts().get(topic)
        if not ids or keep_id not in ids: raise ContractError('INVALID_INPUT', f'no conflict on {topic!r} containing {keep_id}')
        for rid in ids:
            if rid != keep_id: self.reject(rid, actor, f'conflict {topic} resolved for {keep_id}: {reason}')
        return keep_id

    # ---- retrieval view ----
    def active(self, current_revision=None, types=None):
        conflict_ids = {rid for ids in self.conflicts().values() for rid in ids}
        facts, unconfirmed, conflicting = [], [], []
        for rec in self.scope.memory():
            if rec['status'] not in ACTIVE or (types and rec['type'] not in types): continue
            rec = dict(rec)
            rec['needs_revalidation'] = bool(current_revision and rec.get('details', {}).get('code_refs') and rec.get('revision')
                                             and rec['revision'] != current_revision)
            if rec['record_id'] in conflict_ids: conflicting.append(rec)
            elif rec['status'] == 'verified': facts.append(rec)
            else: unconfirmed.append(rec)
        return {'facts': facts, 'unconfirmed': unconfirmed, 'conflicts': conflicting}

    # ---- owner feedback (read-only mirror) ----
    def import_feedback(self, run_dir):
        """Each owner feedback item becomes an owner requirement (verified: the owner said it). Closure by the model is
        recorded as a claim in details, never as resolution; NIE writes nothing in the run folder."""
        import nightshift_feedback as fb
        out = []
        for d in fb.items(Path(run_dir)):
            rid = 'record-fb-' + ''.join(ch for ch in str(d['id']) if ch.isalnum() or ch in '-_')[:60]
            closed = (fb.read(Path(run_dir) / 'feedback' / 'closed' / (d['id'] + '.json'), {}) or {}) if d.get('closed') else {}
            details = {'feedback_id': d['id'], 'label': fb.label(d), 'state': fb.status_of(d), 'closed_by': closed.get('confirmed_by')}
            if closed.get('confirmed_by') == 'model': details['model_claims_done'] = True   # a claim, not a resolution
            existing = self.scope.memory_record(rid)
            if existing:
                existing['details'] = dict(existing.get('details') or {}, **details); out.append(self._save(existing, 'system', 'feedback sync')); continue
            t = utc_now()
            by_owner = not d.get('by')   # 'by' marks a message NightShift itself wrote into the inbox
            rec = {'schema_version': 1, 'record_id': rid, 'type': 'requirement' if by_owner else 'feedback',
                   'content': str(d.get('text') or '')[:8000] or '(empty)', 'status': 'verified', 'evidence_refs': [],
                   'source': 'owner' if by_owner else 'system', 'source_refs': [f'feedback:{d["id"]}'],
                   'valid_from': t, 'created_at': t, 'last_verified': t, 'details': details, 'privacy': 'project'}
            out.append(self._save(rec, 'system', 'imported from owner feedback'))
        return out
