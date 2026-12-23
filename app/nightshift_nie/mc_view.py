"""U01 - Mission Control intelligence view: a read-only snapshot for the GUI.

Rules (U01-AC01..AC05):
- Read only. The store is opened with ``mode=ro`` and ``PRAGMA query_only``; nothing here writes.
- The backend stays the only owner of run state: this module never reads or changes run state.
- Unknown is ``None`` with a reason, never a made-up 0. A missing table or file says so.
- Bounded: every list is paginated (max 200) and every string is redacted and cut.
- No new controls: U01 has no actions; the service exposes GET only.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .contracts import utc_now
from .handover import _clean

MAX_LIMIT = 200
STALE_HOURS = 24


def _flags(nie_cfg):
    """Same parser as the worker (flags.parse), so the screen never shows a flag the run would read differently.
    An invalid setting shows everything off plus the parser's message: a typo never switches something on."""
    from .flags import FLAGS, parse
    try:
        f = parse({'intelligence': {'nie': nie_cfg}} if nie_cfg is not None else {})
        return f.as_dict(), None, list(f.unknown)
    except ValueError as e:
        return dict({k: False for k in FLAGS}, network=False), str(e), []


def _open(path):
    p = Path(path)
    if not p.is_file(): return None
    db = sqlite3.connect(f'file:{p.as_posix()}?mode=ro', uri=True, timeout=2)
    db.execute('PRAGMA query_only=ON')
    return db


def _tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'nie_%'")}


def _json(text):
    try: return json.loads(text) if text else None
    except (TypeError, ValueError): return None


def _age_hours(stamp, now):
    try:
        t = datetime.fromisoformat(str(stamp).replace('Z', '+00:00'))
        if t.tzinfo is None: t = t.replace(tzinfo=timezone.utc)
        return round((now - t).total_seconds() / 3600, 1)
    except (TypeError, ValueError):
        return None


def _missing(reason):
    return {'available': False, 'reason': reason}


def _cortex(db, have, now):
    if not {'nie_projects', 'nie_index_state'} <= have: return _missing('geen Cortex-index in de opslag')
    rows = []
    for pid, root, rev, built, stats in db.execute(
            'SELECT p.project_id, p.root, s.revision, s.built, s.stats FROM nie_index_state s JOIN nie_projects p USING(project_id) ORDER BY s.built DESC LIMIT 50'):
        latest = None
        if 'nie_revisions' in have:
            r = db.execute('SELECT revision FROM nie_revisions WHERE project_id=? ORDER BY generation DESC LIMIT 1', (pid,)).fetchone()
            latest = r[0] if r else None
        age = _age_hours(built, now)
        if latest is not None and latest != rev: state = 'stale'
        elif age is None: state = 'unknown'
        else: state = 'stale' if age > STALE_HOURS else 'live'
        st = _json(stats) or {}
        def count(table):
            if table not in have: return None
            return db.execute(f'SELECT COUNT(*) FROM {table} WHERE project_id=? AND revision=?', (pid, rev)).fetchone()[0]
        rows.append({'project_id': pid, 'root': _clean(root), 'revision': rev, 'built': built, 'age_hours': age, 'state': state,
                     'files': count('nie_files'), 'symbols': count('nie_symbols'), 'edges': count('nie_edges'),
                     'stats': _clean({k: v for k, v in st.items() if isinstance(v, (int, float, str, bool))})})
    return {'available': True, 'projects': rows}


def _memory(db, have):
    if 'nie_memory' not in have: return _missing('geen geheugen in de opslag')
    by = {}
    for typ, status, n in db.execute('SELECT type, status, COUNT(*) FROM nie_memory GROUP BY type, status'):
        by.setdefault(status, {})[typ] = n
    total = sum(sum(v.values()) for v in by.values())
    audit = db.execute('SELECT COUNT(*) FROM nie_memory_audit').fetchone()[0] if 'nie_memory_audit' in have else None
    return {'available': True, 'total': total, 'by_status': by, 'audit_entries': audit}


def _nexus(db, have):
    if 'nie_models' not in have: return _missing('geen modelregister in de opslag')
    rows = [{'model_config_id': i, 'provider': p, 'model': m, 'status': s, 'tested_at': t, 'source': src}
            for i, p, m, s, t, src in db.execute('SELECT model_config_id, provider, model, status, tested_at, source FROM nie_models ORDER BY updated DESC LIMIT 100')]
    # The router does not log its decisions yet (routing flag is off in production): unknown, not 0.
    return {'available': True, 'models': rows, 'decisions': None, 'decisions_reason': 'de router legt nog geen beslissingen vast'}


def _events(db, have, offset, limit):
    if 'nie_events' not in have: return _missing('geen NIE-gebeurtenissen in de opslag')
    total = db.execute('SELECT COUNT(*) FROM nie_events').fetchone()[0]
    kinds = dict(db.execute('SELECT kind, COUNT(*) FROM nie_events GROUP BY kind ORDER BY COUNT(*) DESC LIMIT 20').fetchall())
    items = [{'event_id': e, 'run_id': r, 'kind': k, 'occurred_at': t, 'body': _clean(_json(b))}
             for e, r, k, t, b in db.execute('SELECT event_id, run_id, kind, occurred_at, body FROM nie_events ORDER BY occurred_at DESC, sequence DESC LIMIT ? OFFSET ?', (limit, offset))]
    return {'available': True, 'total': total, 'kinds': kinds, 'offset': offset, 'limit': limit, 'items': items}


def _evolution(policy_dir):
    if not policy_dir: return _missing('geen beleidsmap ingesteld')
    d = Path(policy_dir); cur = d / 'current.json'
    if not cur.is_file(): return _missing('nog geen beleid vastgelegd')
    c = _json(cur.read_text(encoding='utf-8')) or {}
    versions = sorted((d / 'versions').glob('*.json')) if (d / 'versions').is_dir() else []
    proposals = d / 'proposals.jsonl'
    pending = None
    if proposals.is_file():
        pending = sum(1 for x in proposals.read_text(encoding='utf-8').splitlines() if x.strip())
    return {'available': True, 'current': c.get('hash'), 'previous': c.get('previous'), 'since': c.get('at'),
            'versions': len(versions), 'proposals': pending}


def snapshot(store_path, nie_cfg=None, policy_dir=None, offset=0, limit=50, now=None):
    """One bounded, read-only picture of NIE for the GUI. Never raises on a missing or broken store."""
    now = now or datetime.now(timezone.utc)
    try: offset = max(0, int(offset))
    except (TypeError, ValueError): offset = 0
    try: limit = max(1, min(MAX_LIMIT, int(limit)))
    except (TypeError, ValueError): limit = 50
    flags, cfg_error, unknown = _flags(nie_cfg)
    out = {'at': utc_now(), 'read_only': True, 'flags': flags, 'config_error': cfg_error, 'unknown_flags': unknown, 'evolution': _evolution(policy_dir)}
    out['enabled'] = any(v for k, v in out['flags'].items() if k != 'network')
    try:
        db = _open(store_path)
    except sqlite3.Error as e:
        db = None; out['degraded'] = f'opslag niet leesbaar: {type(e).__name__}'
    if db is None:
        for k in ('cortex', 'memory', 'nexus', 'events'): out[k] = _missing(out.get('degraded') or 'nog geen NIE-opslag')
        return out
    try:
        try: have = _tables(db)
        except sqlite3.Error as e:
            out['degraded'] = f'opslag niet leesbaar: {type(e).__name__}'
            for k in ('cortex', 'memory', 'nexus', 'events'): out[k] = _missing(out['degraded'])
            return out
        for key, fn in (('cortex', lambda: _cortex(db, have, now)), ('memory', lambda: _memory(db, have)),
                        ('nexus', lambda: _nexus(db, have)), ('events', lambda: _events(db, have, offset, limit))):
            try: out[key] = fn()
            except sqlite3.Error as e:
                out[key] = _missing(f'niet leesbaar: {type(e).__name__}'); out['degraded'] = 'een deel van de opslag is niet leesbaar'
        out['schema'] = None
        if 'nie_meta' in have:
            r = db.execute("SELECT value FROM nie_meta WHERE key='schema'").fetchone(); out['schema'] = r[0] if r else None
    finally:
        db.close()
    return out
