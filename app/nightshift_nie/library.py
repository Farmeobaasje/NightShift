"""M04 — global knowledge library and management.

Flow: a verified project record (solution, fact or decision) -> redacted global *candidate* (proposed) -> owner approval
-> verified global record. Nothing becomes global automatically:
* every global write needs the owner and an approval reference (M04-AC01);
* customer-specific records, records naming the project or a person, URLs, and source code are refused as candidates;
  the owner must rewrite them as a general procedure first (M04-AC02);
* revoke bumps a generation counter; every cached read checks it, so a revoked record is gone everywhere (M04-AC03);
* export/import keeps provenance and version; an import never downgrades a newer version (M04-AC04);
* all actions go through the audited memory store (M04-AC05).
Global reading is off unless the policy says global_read is True (default OFF, read-only).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .contracts import ContractError, utc_now, validate
from .memory import MemoryService
from .telemetry import redact

PROMOTABLE = ('solution', 'fact', 'decision')
DEFAULT_POLICY = {'global_read': False, 'global_write': False}
CODE_RX = re.compile(r'^\s*(def |class |function |import |export |const |let |var |#include|public |private )|[;{}]\s*$', re.M)
URL_RX = re.compile(r'https?://\S+|\bwww\.\S+', re.I)
EMAIL_RX = re.compile(r'[\w.+-]+@[\w-]+\.[\w.]+')


class GlobalLibrary:
    def __init__(self, store):
        self.store = store; self.scope = store.global_scope(); self.mem = MemoryService(self.scope); self._cache = None

    # ---- generation (cache invalidation) ----
    def generation(self):
        with self.store.tx() as db:
            r = db.execute("SELECT value FROM nie_meta WHERE key='global_generation'").fetchone()
        return int(r[0]) if r else 0

    def _bump(self):
        with self.store.tx(write=True) as db:
            db.execute("INSERT INTO nie_meta(key, value) VALUES('global_generation', '1') ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1")

    def active(self, policy=None):
        """Verified global records for readers; cached per generation."""
        if not (policy or DEFAULT_POLICY).get('global_read') is True: return []
        gen = self.generation()
        if self._cache is None or self._cache[0] != gen:
            self._cache = (gen, [r for r in self.scope.memory('verified')])
        return list(self._cache[1])

    # ---- promotion ----
    def _refuse_reasons(self, rec, project_root):
        why = []
        if rec['type'] not in PROMOTABLE: why.append(f'type {rec["type"]} is not promotable')
        if rec['status'] != 'verified': why.append('only verified project records can be proposed')
        if rec.get('privacy') == 'customer': why.append('customer-specific record')
        text = rec['content']
        name = Path(str(project_root)).name if project_root else ''
        if name and len(name) >= 3 and name.lower() in text.lower(): why.append('names the project')
        if project_root and str(project_root).replace('\\', '/').lower() in text.replace('\\', '/').lower(): why.append('contains the project path')
        if URL_RX.search(text): why.append('contains a URL')
        if EMAIL_RX.search(text): why.append('contains an e-mail address')
        if len(CODE_RX.findall(text)) >= 3: why.append('looks like project source code')
        return why

    def propose_candidate(self, project_scope, record_id, actor, project_root=None, license='internal'):
        if actor not in ('owner', 'system'): raise ContractError('DENIED', 'only owner or system proposes global candidates')
        rec = project_scope.memory_record(record_id)
        if rec is None: raise ContractError('NOT_FOUND', 'record not found in this project')
        why = self._refuse_reasons(rec, project_root)
        if why: raise ContractError('DENIED', 'not promotable automatically: ' + '; '.join(why) + '. The owner can rewrite it as a general procedure.')
        content = redact(rec['content'])
        details = {'provenance': {'project_id': project_scope.project_id, 'record_id': record_id, 'version': rec.get('version', 1),
                                  'proposed_by': actor, 'at': utc_now()}, 'license': license,
                   'redacted': content != rec['content']}
        if rec['type'] == 'solution':
            details.update({k: [redact(str(x)) for x in rec['details'].get(k, [])] for k in ('preconditions', 'steps', 'contraindications')})
        return self.mem.propose(rec['type'], content, 'system', source='system', topic=rec.get('topic'), title=rec.get('title'),
                                evidence_refs=[f'project:{project_scope.project_id}:{record_id}'], details=details, privacy='general')

    def approve(self, candidate_id, actor, approval_ref):
        if actor != 'owner' or not approval_ref: raise ContractError('DENIED', 'a global write needs the owner and an approval reference')
        rec = self.scope.memory_record(candidate_id)
        if rec is None: raise ContractError('NOT_FOUND', 'unknown global candidate')
        rec['details']['approval'] = {'by': 'owner', 'ref': str(approval_ref)[:200], 'at': utc_now()}
        self.scope.put_memory(rec, actor='owner', reason=f'approval {approval_ref}')
        out = self.mem.verify(candidate_id, 'owner', [f'approval:{approval_ref}'], 'owner')
        self._bump(); return out

    def write(self, type, content, actor, approval_ref=None, **kw):
        """Direct global write (owner only, with approval)."""
        if actor != 'owner' or not approval_ref: raise ContractError('DENIED', 'a global write needs the owner and an approval reference')
        rec = self.mem.propose(type, redact(content), 'owner', source='owner', privacy='general',
                               details={'approval': {'by': 'owner', 'ref': str(approval_ref)[:200], 'at': utc_now()}}, **kw)
        if rec['status'] != 'verified': rec = self.mem.verify(rec['record_id'], 'owner', [f'approval:{approval_ref}'], 'owner')
        self._bump(); return rec

    # ---- management ----
    def edit(self, record_id, actor, content, reason):
        if actor != 'owner': raise ContractError('DENIED', 'only the owner edits global records')
        out = self.mem.update(record_id, 'owner', redact(content), reason); self._bump(); return out

    def revoke(self, record_id, actor, reason):
        if actor != 'owner': raise ContractError('DENIED', 'only the owner revokes global records')
        rec = self.scope.memory_record(record_id)
        if rec is None: raise ContractError('NOT_FOUND', 'unknown global record')
        rec.update(status='revoked', version=rec.get('version', 1) + 1)
        self.scope.put_memory(rec, actor='owner', reason=f'revoked: {reason}'); self._bump(); return rec

    def delete(self, record_id, actor, reason):
        out = self.mem.delete(record_id, actor, reason); self._bump(); return out

    def audit(self, record_id=None):
        return self.scope.memory_audit(record_id)

    def export_jsonl(self, dest):
        rows = self.scope.memory()
        Path(dest).write_text(''.join(json.dumps(r, ensure_ascii=False, sort_keys=True) + '\n' for r in rows), encoding='utf-8')
        return len(rows)

    def import_jsonl(self, src, actor):
        if actor != 'owner': raise ContractError('DENIED', 'only the owner imports into the global library')
        done = {'added': 0, 'updated': 0, 'skipped': 0}
        for line in Path(src).read_text(encoding='utf-8').splitlines():
            if not line.strip(): continue
            rec = validate('memory_record', dict(json.loads(line), project_id=self.scope.project_id))
            if not rec['details'].get('provenance') and not rec['details'].get('approval'):
                raise ContractError('INVALID_INPUT', f'{rec["record_id"]}: no provenance or approval; refused')
            old = self.scope.memory_record(rec['record_id'])
            if old and old.get('version', 1) >= rec.get('version', 1): done['skipped'] += 1; continue
            self.scope.put_memory(rec, actor='owner', reason=f'import v{rec.get("version", 1)}')
            done['updated' if old else 'added'] += 1
        self._bump(); return done
