"""U02 - Mission Control management: the owner manages memory, model pins and policy from the GUI.

Rules (U02-AC01..AC05):
- Server-side checks only. Writes need an interactive owner session ('session' = browser cookie + CSRF).
  Bearer calls (launcher, scripts, night tools) are refused. The UI hides nothing the server would allow.
- No night-mode auto-approval: a policy change or global write is refused while a run is active.
- One click = one action: every write carries a request_id; a repeat returns the first result, nothing runs twice.
- Stale screens are refused: every write names the version it saw (memory version, policy hash) -> STALE_REVISION.
- Destructive and promotion actions need a typed confirm equal to the target id or hash.
- Every write is appended to an audit log with actor, action, target, revision and result (no content, no secrets).
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from pathlib import Path

from .contracts import ContractError, utc_now
from .handover import _clean
from .memory import MemoryService
from .policy import KNOBS, MODES, PolicyStore
from .telemetry import redact
from .evolution_qualify import export_policy
from .store import Store

_LOCK = threading.Lock()
MAX_LIMIT = 200
HASH_RX = re.compile(r'sha256:[0-9a-f]{64}')
PIN_TASKS = ('code', 'review', 'vision', 'plan', 'default')


def _scrub(v, depth=0):
    """Like handover._clean, but keeps allowlisted policy knob names (e.g. a token budget) as keys."""
    if depth > 6: return None
    if isinstance(v, str): return redact(v)[:4000]
    if isinstance(v, dict): return {k: _scrub(x, depth + 1) for k, x in v.items() if k in KNOBS or _clean({k: 1})}
    if isinstance(v, (list, tuple)): return [_scrub(x, depth + 1) for x in list(v)[:200]]
    return v


class Admin:
    def __init__(self, data_dir):
        self.dir = Path(data_dir)
        self.store_path = self.dir / 'intelligence.sqlite3'
        self.policy_dir = self.dir / 'nie-policy'
        self.audit_file = self.dir / 'nie-audit.jsonl'
        self.requests_file = self.dir / 'nie-requests.jsonl'
        self.pins_file = self.dir / 'nie-pins.json'

    # ---------- guards ----------
    @staticmethod
    def _owner(ctx, global_write=False):
        if (ctx or {}).get('kind') != 'session':
            raise ContractError('DENIED', 'alleen de eigenaar in Mission Control mag dit (geen token- of nachtaanroep)')
        if global_write and (ctx or {}).get('run_active'):
            raise ContractError('BLOCKED', 'er loopt een run; beleid en globale instellingen wijzig je tussen runs')

    @staticmethod
    def _confirm(body, expected):
        if str(body.get('confirm') or '') != str(expected):
            raise ContractError('INVALID_INPUT', 'bevestiging ontbreekt of klopt niet')

    def _seen(self, request_id):
        if not self.requests_file.is_file(): return None
        for line in self.requests_file.read_text(encoding='utf-8').splitlines():
            try: row = json.loads(line)
            except ValueError: continue
            if row.get('request_id') == request_id: return row.get('result')
        return None

    def _audit(self, ctx, action, target, revision, request_id, result, error=None):
        kind = (ctx or {}).get('kind'); sid = (ctx or {}).get('session_id')
        row = {'at': utc_now(), 'actor': 'owner' if kind == 'session' else (kind or 'onbekend'),
               'session': hashlib.sha256(sid.encode()).hexdigest()[:8] if sid else None, 'action': action,
               'target': _clean(str(target))[:200], 'revision': revision, 'request_id': request_id,
               'result': 'ok' if error is None else 'refused', 'error': error}
        self.dir.mkdir(parents=True, exist_ok=True)
        with self.audit_file.open('a', encoding='utf-8') as f: f.write(json.dumps(row, ensure_ascii=False) + '\n')

    def _write(self, ctx, body, action, target, fn, global_write=False):
        """Guard, de-duplicate, run once, audit. Refusals are audited too."""
        rid = str((body or {}).get('request_id') or '')
        if not (8 <= len(rid) <= 80): raise ContractError('INVALID_INPUT', 'request_id ontbreekt')
        with _LOCK:
            prior = self._seen(rid)
            if prior is not None: return dict(prior, duplicate=True)
            try:
                self._owner(ctx, global_write)
                result = fn()
            except ContractError as e:
                self._audit(ctx, action, target, (body or {}).get('expected'), rid, None, f'{e.code}: {e.message}'[:300]); raise
            with self.requests_file.open('a', encoding='utf-8') as f:
                f.write(json.dumps({'request_id': rid, 'action': action, 'at': utc_now(), 'result': result}, ensure_ascii=False) + '\n')
            self._audit(ctx, action, target, (body or {}).get('expected'), rid, result)
            return result

    # ---------- read ----------
    def _ro(self):
        if not self.store_path.is_file(): return None
        db = sqlite3.connect(f'file:{self.store_path.as_posix()}?mode=ro', uri=True, timeout=2); db.execute('PRAGMA query_only=ON'); return db

    def memory_list(self, status=None, type=None, q=None, offset=0, limit=50):
        try: offset = max(0, int(offset)); limit = max(1, min(MAX_LIMIT, int(limit)))
        except (TypeError, ValueError): offset, limit = 0, 50
        db = self._ro()
        if db is None: return {'available': False, 'reason': 'nog geen NIE-opslag', 'items': [], 'total': 0}
        try:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='nie_memory'").fetchone():
                return {'available': False, 'reason': 'geen geheugen in de opslag', 'items': [], 'total': 0}
            where, args = [], []
            if status: where.append('status=?'); args.append(str(status))
            if type: where.append('type=?'); args.append(str(type))
            if q: where.append('body LIKE ?'); args.append('%' + str(q)[:80].replace('%', '') + '%')
            w = (' WHERE ' + ' AND '.join(where)) if where else ''
            total = db.execute(f'SELECT COUNT(*) FROM nie_memory{w}', args).fetchone()[0]
            items = []
            for rid, pid, typ, st, body, upd in db.execute(f'SELECT record_id, project_id, type, status, body, updated FROM nie_memory{w} ORDER BY updated DESC LIMIT ? OFFSET ?', args + [limit, offset]):
                b = json.loads(body)
                items.append({'record_id': rid, 'project_id': pid, 'type': typ, 'status': st, 'updated': upd, 'version': b.get('version', 1),
                              'title': _clean(b.get('title') or str(b.get('content') or '')[:80]), 'source': b.get('source')})
            return {'available': True, 'total': total, 'offset': offset, 'limit': limit, 'items': items}
        finally: db.close()

    def memory_detail(self, record_id):
        db = self._ro()
        if db is None: raise ContractError('NOT_FOUND', 'nog geen NIE-opslag')
        try:
            row = db.execute('SELECT project_id, body FROM nie_memory WHERE record_id=?', (str(record_id),)).fetchone()
            audit = [dict(zip(('actor', 'transition', 'reason', 'at'), r)) for r in
                     db.execute('SELECT actor, transition, reason, at FROM nie_memory_audit WHERE record_id=? ORDER BY id', (str(record_id),))]
        finally: db.close()
        if not row: raise ContractError('NOT_FOUND', 'geheugenitem bestaat niet (meer)')
        return {'project_id': row[0], 'record': _clean(json.loads(row[1])), 'audit': _clean(audit)}

    def _memory_service(self, record_id, expected_version):
        d = self.memory_detail(record_id)
        if int(d['record'].get('version') or 1) != int(expected_version or -1):
            raise ContractError('STALE_REVISION', 'dit geheugenitem is intussen veranderd; ververs het scherm')
        return MemoryService(Store(self.store_path).scope(d['project_id'])), d

    # ---------- write: memory ----------
    def memory_invalidate(self, ctx, body):
        rid = str(body.get('record_id') or '')
        def go():
            svc, _ = self._memory_service(rid, body.get('expected'))
            rec = svc.invalidate(rid, 'owner', str(body.get('reason') or 'ingetrokken in Mission Control')[:300])
            return {'record_id': rid, 'status': rec['status'], 'version': rec.get('version')}
        return self._write(ctx, body, 'memory.invalidate', rid, go)

    def memory_delete(self, ctx, body):
        rid = str(body.get('record_id') or '')
        def go():
            self._confirm(body, rid)
            svc, _ = self._memory_service(rid, body.get('expected'))
            if not svc.delete(rid, 'owner', str(body.get('reason') or 'gewist in Mission Control')[:300]):
                raise ContractError('NOT_FOUND', 'geheugenitem bestaat niet (meer)')
            return {'record_id': rid, 'deleted': True}
        return self._write(ctx, body, 'memory.delete', rid, go)

    # ---------- models ----------
    def pins(self):
        try: return json.loads(self.pins_file.read_text(encoding='utf-8'))
        except (OSError, ValueError): return {}

    def models(self):
        db = self._ro()
        if db is None: return []
        try:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='nie_models'").fetchone(): return []
            return [dict(zip(('model_config_id', 'provider', 'model', 'status', 'tested_at'), r)) for r in
                    db.execute('SELECT model_config_id, provider, model, status, tested_at FROM nie_models ORDER BY model')]
        finally: db.close()

    def explain(self, task):
        """Why a model would or would not be chosen, from the register. The router itself is still off."""
        task = task if task in PIN_TASKS else 'default'; pin = self.pins().get(task)
        rows = []
        for m in self.models():
            reasons = []
            if m['status'] not in ('ok', 'warn'): reasons.append('niet gekeurd')
            if m['status'] == 'warn': reasons.append('gekeurd met waarschuwing')
            rows.append(dict(m, eligible=m['status'] in ('ok', 'warn'), pinned=m['model_config_id'] == pin, reasons=reasons))
        return {'task': task, 'pinned': pin, 'router_active': False, 'note': 'uitleg uit het modelregister; de router stuurt nog niets aan', 'models': rows}

    def model_pin(self, ctx, body):
        task = str(body.get('task') or ''); mid = body.get('model_config_id')
        def go():
            if task not in PIN_TASKS: raise ContractError('INVALID_INPUT', 'onbekende taaksoort')
            pins = self.pins()
            if str(pins.get(task)) != str(body.get('expected')): raise ContractError('STALE_REVISION', 'de vastzetting is intussen veranderd; ververs het scherm')
            if mid is not None:
                m = next((x for x in self.models() if x['model_config_id'] == mid), None)
                if m is None: raise ContractError('NOT_FOUND', 'model staat niet in het register')
                if m['status'] not in ('ok', 'warn'): raise ContractError('BLOCKED', 'een niet-gekeurd model kun je niet vastzetten')
                pins[task] = mid
            else: pins.pop(task, None)
            tmp = self.pins_file.with_suffix('.tmp'); tmp.write_text(json.dumps(pins, indent=1), encoding='utf-8'); tmp.replace(self.pins_file)
            return {'task': task, 'pinned': mid}
        return self._write(ctx, body, 'model.pin', f'{task}={mid}', go, global_write=True)

    # ---------- policy ----------
    def _policy(self):
        return PolicyStore(self.policy_dir) if self.policy_dir.is_dir() else None

    def mode(self):
        try: m = json.loads((self.policy_dir / 'mode.json').read_text(encoding='utf-8')).get('mode')
        except (OSError, ValueError): m = None
        return m if m in MODES else 'off'

    def proposals(self):
        f = self.policy_dir / 'proposals.jsonl'
        if not f.is_file(): return []
        out = []
        for line in f.read_text(encoding='utf-8').splitlines()[-100:]:
            try: p = json.loads(line)
            except ValueError: continue
            row = _scrub({k: p.get(k) for k in ('diff', 'changes', 'rationale', 'evidence', 'risk', 'expected_effect', 'created_at')})
            for k in ('proposal_hash', 'base', 'rollback_target'):   # our own content hashes, not secrets: shown in full, but only if well-formed
                row[k] = p.get(k) if isinstance(p.get(k), str) and HASH_RX.fullmatch(p[k]) else None
            out.append(row)
        return out

    def policy_state(self):
        ps = self._policy()
        if ps is None: return {'available': False, 'reason': 'nog geen beleid vastgelegd', 'mode': self.mode(), 'proposals': []}
        h, pol, prev = ps.current()
        return {'available': True, 'current': h, 'previous': prev, 'policy': pol, 'mode': self.mode(), 'proposals': self.proposals()}

    def policy_apply(self, ctx, body, run_active):
        ph = str(body.get('proposal_hash') or '')
        def go():
            ps = self._policy()
            if ps is None: raise ContractError('NOT_FOUND', 'nog geen beleid vastgelegd')
            prop = next((p for p in self._raw_proposals() if p.get('proposal_hash') == ph), None)
            if prop is None: raise ContractError('NOT_FOUND', 'voorstel bestaat niet')
            self._confirm(body, ph[:19])
            cur, _, _ = ps.current()
            if body.get('expected') != cur: raise ContractError('STALE_REVISION', 'het beleid is intussen veranderd; ververs het scherm')
            new = ps.apply(prop, ps.approve(prop, 'owner', cur), at_boundary=not run_active)
            return {'applied': ph, 'current': new, 'rollback_target': cur}
        return self._write(ctx, body, 'policy.apply', ph, go, global_write=True)

    def _raw_proposals(self):
        f = self.policy_dir / 'proposals.jsonl'
        if not f.is_file(): return []
        out = []
        for line in f.read_text(encoding='utf-8').splitlines():
            try: out.append(json.loads(line))
            except ValueError: pass
        return out

    def policy_rollback(self, ctx, body):
        def go():
            ps = self._policy()
            if ps is None: raise ContractError('NOT_FOUND', 'nog geen beleid vastgelegd')
            cur, _, prev = ps.current()
            if body.get('expected') != cur: raise ContractError('STALE_REVISION', 'het beleid is intussen veranderd; ververs het scherm')
            self._confirm(body, (prev or '')[:19])
            return {'current': ps.rollback('owner'), 'was': cur}
        return self._write(ctx, body, 'policy.rollback', 'policy', go, global_write=True)

    def set_mode(self, ctx, body):
        m = body.get('mode')
        def go():
            if m not in MODES: raise ContractError('INVALID_INPUT', f'kies een van {", ".join(MODES)}')
            if body.get('expected') != self.mode(): raise ContractError('STALE_REVISION', 'de stand is intussen veranderd; ververs het scherm')
            self.policy_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.policy_dir / 'mode.tmp'; tmp.write_text(json.dumps({'mode': m, 'at': utc_now()}), encoding='utf-8'); tmp.replace(self.policy_dir / 'mode.json')
            return {'mode': m}
        return self._write(ctx, body, 'policy.mode', m, go, global_write=True)

    def export(self):
        ps = self._policy()
        if ps is None: raise ContractError('NOT_FOUND', 'nog geen beleid vastgelegd')
        return {'bundle': export_policy(ps.current()[1])}

    def audit(self, offset=0, limit=50):
        if not self.audit_file.is_file(): return {'total': 0, 'items': []}
        rows = [json.loads(x) for x in self.audit_file.read_text(encoding='utf-8').splitlines() if x.strip()][::-1]
        try: offset = max(0, int(offset)); limit = max(1, min(MAX_LIMIT, int(limit)))
        except (TypeError, ValueError): offset, limit = 0, 50
        return {'total': len(rows), 'items': rows[offset:offset + limit]}
