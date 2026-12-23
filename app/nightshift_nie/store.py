"""F02 — project-scoped, transactional storage inside the existing intelligence SQLite file.

Why not a schema-v2 migration of `nightshift_intelligence.Store`: that class refuses any user_version > 1, and the
production install shares the same database file. Bumping it would break the live NightShift. NIE therefore keeps
`PRAGMA user_version` untouched and versions its own `nie_*` tables in `nie_meta`. Old code ignores those tables.

Rules: parameterized queries only; every public read goes through `ProjectScope`, which always filters on its own
project_id; migrations run in one transaction each and roll back completely on failure; storage problems raise
ContractError('DEGRADED') so the caller can switch NIE off for the run instead of breaking the legacy flow.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path

from .contracts import ContractError, digest, new_id, utc_now, validate

NIE_SCHEMA = 4
MIGRATIONS = [
    # (version, statements) — append only; never edit an applied migration.
    (1, [
        'CREATE TABLE IF NOT EXISTS nie_projects(project_id TEXT PRIMARY KEY, root TEXT NOT NULL UNIQUE, lineage TEXT, cloned_from TEXT,'
        ' privacy TEXT NOT NULL DEFAULT "private", created TEXT NOT NULL, updated TEXT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS nie_revisions(project_id TEXT NOT NULL REFERENCES nie_projects(project_id), revision TEXT NOT NULL,'
        ' commit_id TEXT, dirty TEXT, generation INTEGER NOT NULL, created TEXT NOT NULL, PRIMARY KEY(project_id, revision))',
        'CREATE TABLE IF NOT EXISTS nie_events(event_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES nie_projects(project_id),'
        ' run_id TEXT, workorder_id TEXT, kind TEXT NOT NULL, occurred_at TEXT NOT NULL, observed_at TEXT NOT NULL, sequence INTEGER,'
        ' body TEXT NOT NULL)',
        'CREATE INDEX IF NOT EXISTS nie_events_run ON nie_events(project_id, run_id, occurred_at)',
        'CREATE INDEX IF NOT EXISTS nie_events_kind ON nie_events(project_id, kind)',
        'CREATE TABLE IF NOT EXISTS nie_memory(record_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES nie_projects(project_id),'
        ' type TEXT NOT NULL, status TEXT NOT NULL, revision TEXT, body TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS nie_memory_audit(id INTEGER PRIMARY KEY AUTOINCREMENT, record_id TEXT NOT NULL, actor TEXT NOT NULL,'
        ' transition TEXT NOT NULL, reason TEXT, at TEXT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS nie_model_samples(id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL REFERENCES nie_projects(project_id),'
        ' model_config_id TEXT NOT NULL, task TEXT NOT NULL, attempt_id TEXT, outcome TEXT NOT NULL, body TEXT NOT NULL, at TEXT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS nie_files(project_id TEXT NOT NULL REFERENCES nie_projects(project_id), revision TEXT NOT NULL, path TEXT NOT NULL,'
        ' sha256 TEXT NOT NULL, language TEXT, PRIMARY KEY(project_id, revision, path))',
        'CREATE TABLE IF NOT EXISTS nie_symbols(project_id TEXT NOT NULL REFERENCES nie_projects(project_id), revision TEXT NOT NULL, path TEXT NOT NULL,'
        ' name TEXT NOT NULL, kind TEXT NOT NULL, line INTEGER NOT NULL, end_line INTEGER, signature TEXT)',
        'CREATE INDEX IF NOT EXISTS nie_symbols_name ON nie_symbols(project_id, revision, name)',
        'CREATE TABLE IF NOT EXISTS nie_edges(project_id TEXT NOT NULL REFERENCES nie_projects(project_id), revision TEXT NOT NULL, src TEXT NOT NULL,'
        ' dst TEXT NOT NULL, type TEXT NOT NULL, resolved INTEGER NOT NULL)',
        'CREATE INDEX IF NOT EXISTS nie_edges_src ON nie_edges(project_id, revision, src)',
    ]),    # C01/C02: provenance, parse status and stable symbol identity for the Cortex index. Additive columns only.
    (2, [
        'ALTER TABLE nie_files ADD COLUMN encoding TEXT',
        'ALTER TABLE nie_files ADD COLUMN size INTEGER',
        'ALTER TABLE nie_files ADD COLUMN parse_status TEXT',
        'ALTER TABLE nie_files ADD COLUMN parse_error TEXT',
        'ALTER TABLE nie_files ADD COLUMN provenance TEXT',
        'ALTER TABLE nie_files ADD COLUMN payload TEXT',
        'ALTER TABLE nie_symbols ADD COLUMN symbol_id TEXT',
        'ALTER TABLE nie_symbols ADD COLUMN qualname TEXT',
        'ALTER TABLE nie_symbols ADD COLUMN provenance TEXT',
        'ALTER TABLE nie_edges ADD COLUMN confidence TEXT',
        'ALTER TABLE nie_edges ADD COLUMN provenance TEXT',
        'ALTER TABLE nie_edges ADD COLUMN line INTEGER',
        'CREATE INDEX IF NOT EXISTS nie_edges_dst ON nie_edges(project_id, revision, dst)',
        'CREATE INDEX IF NOT EXISTS nie_symbols_qual ON nie_symbols(project_id, revision, qualname)',
        'CREATE TABLE IF NOT EXISTS nie_index_state(project_id TEXT PRIMARY KEY REFERENCES nie_projects(project_id), revision TEXT NOT NULL,'
        ' root TEXT NOT NULL, built TEXT NOT NULL, stats TEXT NOT NULL)',
    ]),
    # M01: the audit knows its project, so a deleted record's trail stays scoped.
    (3, [
        'ALTER TABLE nie_memory_audit ADD COLUMN project_id TEXT',
        'UPDATE nie_memory_audit SET project_id=(SELECT project_id FROM nie_memory m WHERE m.record_id=nie_memory_audit.record_id)',
        'CREATE INDEX IF NOT EXISTS nie_memory_audit_project ON nie_memory_audit(project_id, record_id)',
    ]),
    # N01: machine-level model registry (models are not project data). One row per model configuration.
    (4, [
        'CREATE TABLE IF NOT EXISTS nie_models(model_config_id TEXT PRIMARY KEY, provider TEXT NOT NULL, model TEXT NOT NULL, digest TEXT,'
        ' identity TEXT NOT NULL, advertised TEXT NOT NULL, observed TEXT NOT NULL, evidence TEXT NOT NULL, status TEXT NOT NULL,'
        ' source TEXT NOT NULL, tested_at TEXT, test_version TEXT, updated TEXT NOT NULL)',
        'CREATE INDEX IF NOT EXISTS nie_models_name ON nie_models(provider, model)',
    ]),
]
DEFAULT_QUOTA = 512 * 1024 * 1024


def _git(root, *args, strip=True):
    try:
        r = subprocess.run(['git', '--no-optional-locks', '-C', str(root), *args], capture_output=True, text=True, timeout=20, encoding='utf-8', errors='replace',
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return (r.stdout.strip() if strip else r.stdout) if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def lineage(root):
    """What a project *is*, independent of where it lives: the git root commit(s). None outside git."""
    out = _git(root, 'rev-list', '--max-parents=0', 'HEAD')
    return ','.join(sorted(out.split())) if out else None


def revision_of(root):
    """commit + dirty-tree fingerprint (not only HEAD). Outside git: fingerprint of file names, sizes and mtimes."""
    root = Path(root)
    head = _git(root, 'rev-parse', 'HEAD')
    if head is not None:
        status = _git(root, 'status', '--porcelain', '-z', '--untracked-files=all', strip=False) or ''
        dirty = None
        entries = [x for x in status.split('\0') if x]
        if entries:
            parts = []
            for entry in sorted(entries):
                code, rel = entry[:2], entry[3:]; p = root / rel   # -z: no quoting; rename sources come as their own entry
                h = None
                if p.is_file() and p.stat().st_size < 4_000_000: h = hashlib.sha256(p.read_bytes()).hexdigest()
                parts.append([code, rel, h])
            dirty = digest(parts)[:16]
        return {'revision': f'rev-{head[:12]}' + (f'-dirty-{dirty}' if dirty else ''), 'commit_id': head, 'dirty': dirty}
    files = sorted([str(p.relative_to(root)), p.stat().st_size, int(p.stat().st_mtime)] for p in root.rglob('*')
                   if p.is_file() and not any(x in p.parts for x in ('.git', 'node_modules', '__pycache__')))
    return {'revision': 'rev-tree-' + digest(files)[:24], 'commit_id': None, 'dirty': None}


class Store:
    def __init__(self, path, quota_bytes=DEFAULT_QUOTA, migrations=None):
        self.path = Path(path); self.quota = int(quota_bytes); self.degraded = None
        self._migrations = migrations if migrations is not None else MIGRATIONS
        self._lock = threading.Lock()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.migrate()
        except sqlite3.DatabaseError as e:
            self.degraded = f'{type(e).__name__}: {e}'
            raise ContractError('DEGRADED', f'NIE storage unavailable ({self.degraded})') from None

    # ---- low level ----
    @contextmanager
    def tx(self, write=False):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            db.execute('PRAGMA foreign_keys=ON'); db.execute('PRAGMA busy_timeout=10000')
            if write:
                db.execute('PRAGMA journal_mode=WAL'); db.execute('BEGIN IMMEDIATE')
            try:
                yield db
                if write: db.execute('COMMIT')
            except BaseException:
                if write and db.in_transaction: db.execute('ROLLBACK')
                raise
        except sqlite3.OperationalError as e:
            if 'locked' in str(e) or 'busy' in str(e): raise ContractError('DEGRADED', f'NIE storage busy: {e}') from None
            raise
        except sqlite3.DatabaseError as e:
            self.degraded = str(e); raise ContractError('DEGRADED', f'NIE storage corrupt: {e}') from None
        finally:
            db.close()

    def schema_version(self):
        with self.tx() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='nie_meta'").fetchone(): return 0
            row = db.execute("SELECT value FROM nie_meta WHERE key='schema'").fetchone()
            return int(row[0]) if row else 0

    def migrate(self):
        """Each pending migration in its own transaction; a failure rolls that migration back and leaves older data intact.
        PRAGMA user_version (owned by nightshift_intelligence.Store) is never touched."""
        with self.tx(write=True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS nie_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        current = self.schema_version()
        newest = max((v for v, _ in self._migrations), default=0)
        if current > newest: raise ContractError('UNSUPPORTED', f'NIE schema {current} is newer than this code ({newest})')
        for version, statements in self._migrations:
            if version <= current: continue
            with self.tx(write=True) as db:
                for s in statements: db.execute(s)
                db.execute("INSERT OR REPLACE INTO nie_meta(key, value) VALUES('schema', ?)", (str(version),))
            current = version
        return current

    def _check_quota(self):
        size = sum(p.stat().st_size for p in (self.path, Path(str(self.path) + '-wal')) if p.exists())
        if size > self.quota: raise ContractError('DEGRADED', f'NIE storage over quota ({size} > {self.quota} bytes)')

    # ---- projects ----
    def project(self, root):
        """Stable identity: same path -> same id; moved (old path gone, same git lineage) -> same id, root updated;
        clone (old path still there) -> new id with cloned_from; anything else -> new id. Writes nothing in the project."""
        root_s = str(Path(root).resolve()); lin = lineage(root_s); t = utc_now()
        with self.tx(write=True) as db:
            row = db.execute('SELECT project_id FROM nie_projects WHERE root=?', (root_s,)).fetchone()
            if row: return ProjectScope(self, row[0])
            cloned_from = None
            if lin:
                for pid, old_root in db.execute('SELECT project_id, root FROM nie_projects WHERE lineage=? ORDER BY created', (lin,)).fetchall():
                    if not Path(old_root).exists():
                        db.execute('UPDATE nie_projects SET root=?, updated=? WHERE project_id=?', (root_s, t, pid))
                        return ProjectScope(self, pid)
                    cloned_from = cloned_from or pid
            pid = new_id('project')
            db.execute('INSERT INTO nie_projects(project_id, root, lineage, cloned_from, created, updated) VALUES(?,?,?,?,?,?)',
                       (pid, root_s, lin, cloned_from, t, t))
            return ProjectScope(self, pid)

    GLOBAL_ID = 'project-global'

    def global_scope(self):
        """M04: the global library is its own scope (never a real folder); nothing reaches it without the global flow."""
        t = utc_now()
        with self.tx(write=True) as db:
            db.execute('INSERT OR IGNORE INTO nie_projects(project_id, root, lineage, cloned_from, privacy, created, updated) VALUES(?,?,?,?,?,?,?)',
                       (self.GLOBAL_ID, '<nie-global>', None, None, 'global', t, t))
        return ProjectScope(self, self.GLOBAL_ID)

    def scope(self, project_id):
        with self.tx() as db:
            if not db.execute('SELECT 1 FROM nie_projects WHERE project_id=?', (project_id,)).fetchone():
                raise ContractError('NOT_FOUND', 'unknown project')
        return ProjectScope(self, project_id)

    # ---- backup / restore / retention ----
    def backup(self, dest):
        dest = Path(dest); dest.parent.mkdir(parents=True, exist_ok=True)
        src = sqlite3.connect(self.path); out = sqlite3.connect(dest)
        try: src.backup(out)
        finally: out.close(); src.close()
        return dest

    @staticmethod
    def verify_file(path):
        db = sqlite3.connect(f'file:{Path(path).as_posix()}?mode=ro', uri=True)
        try:
            ok = db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            has = db.execute("SELECT 1 FROM sqlite_master WHERE name='nie_meta'").fetchone() is not None
            return ok and has
        except sqlite3.DatabaseError:
            return False
        finally: db.close()

    def restore(self, backup_path):
        """Verify first; replace via a temp copy + atomic rename. On any failure the current database stays as it was."""
        if not self.verify_file(backup_path): raise ContractError('INVALID_INPUT', 'backup failed its integrity check; nothing restored')
        tmp = self.path.with_name(self.path.name + '.restore-tmp')
        shutil.copyfile(backup_path, tmp)
        for extra in ('-wal', '-shm'):
            p = Path(str(self.path) + extra)
            if p.exists(): p.unlink()
        os.replace(tmp, self.path)
        self.migrate()

    def export_jsonl(self, project_id, dest):
        scope = self.scope(project_id); n = 0
        with open(dest, 'w', encoding='utf-8') as f:
            for e in scope.events(limit=None): f.write(json.dumps(e, ensure_ascii=False) + '\n'); n += 1
        return n

    def retain(self, project_id, older_than_iso):
        """Explicit administrative retention: delete one project's events before a UTC timestamp. Returns the count."""
        with self.tx(write=True) as db:
            return db.execute('DELETE FROM nie_events WHERE project_id=? AND occurred_at<?', (project_id, older_than_iso)).rowcount


class ProjectScope:
    """The only public read/write surface. Every statement filters on this scope's project_id (F02-AC02)."""
    def __init__(self, store, project_id):
        self.store = store; self.project_id = project_id

    def record_revision(self, root):
        r = revision_of(root)
        with self.store.tx(write=True) as db:
            if not db.execute('SELECT 1 FROM nie_revisions WHERE project_id=? AND revision=?', (self.project_id, r['revision'])).fetchone():
                gen = db.execute('SELECT COALESCE(MAX(generation),0)+1 FROM nie_revisions WHERE project_id=?', (self.project_id,)).fetchone()[0]
                db.execute('INSERT INTO nie_revisions VALUES(?,?,?,?,?,?)', (self.project_id, r['revision'], r['commit_id'], r['dirty'], gen, utc_now()))
        return r

    def append_event(self, event):
        """Validated, deduplicated by event_id (F02-AC04). Returns 'persisted' or 'deduped'."""
        e = validate('event', event)
        if e.get('project_id') not in (None, self.project_id): raise ContractError('DENIED', 'event belongs to another project')
        e['project_id'] = self.project_id
        self.store._check_quota()
        with self.store.tx(write=True) as db:
            cur = db.execute('INSERT OR IGNORE INTO nie_events(event_id, project_id, run_id, workorder_id, kind, occurred_at, observed_at, sequence, body)'
                             ' VALUES(?,?,?,?,?,?,?,?,?)', (e['event_id'], self.project_id, e.get('run_id'), e.get('workorder_id'), e['kind'],
                                                           e['occurred_at'], utc_now(), e.get('sequence'), json.dumps(e, ensure_ascii=False)))
            if cur.rowcount: return 'persisted'
            owner = db.execute('SELECT project_id FROM nie_events WHERE event_id=?', (e['event_id'],)).fetchone()[0]
            if owner != self.project_id: raise ContractError('DENIED', 'event id already used by another project')
            return 'deduped'

    def append_events(self, events):
        """Batch form of append_event in ONE transaction (telemetry flush). Per item: 'persisted', 'deduped',
        'invalid' or 'denied' (event id of another project). Storage problems raise ContractError('DEGRADED')."""
        results, rows = [], []
        for ev in events:
            try:
                e = validate('event', ev)
                if e.get('project_id') not in (None, self.project_id): results.append('denied'); continue
                e['project_id'] = self.project_id; rows.append((len(results), e)); results.append(None)
            except ContractError:
                results.append('invalid')
        if not rows: return results
        self.store._check_quota(); t = utc_now()
        with self.store.tx(write=True) as db:
            for i, e in rows:
                cur = db.execute('INSERT OR IGNORE INTO nie_events(event_id, project_id, run_id, workorder_id, kind, occurred_at, observed_at, sequence, body)'
                                 ' VALUES(?,?,?,?,?,?,?,?,?)', (e['event_id'], self.project_id, e.get('run_id'), e.get('workorder_id'), e['kind'],
                                                               e['occurred_at'], t, e.get('sequence'), json.dumps(e, ensure_ascii=False)))
                if cur.rowcount: results[i] = 'persisted'; continue
                owner = db.execute('SELECT project_id FROM nie_events WHERE event_id=?', (e['event_id'],)).fetchone()[0]
                results[i] = 'deduped' if owner == self.project_id else 'denied'
        return results

    def events(self, run_id=None, kind=None, limit=1000):
        q = 'SELECT body FROM nie_events WHERE project_id=?'; a = [self.project_id]
        if run_id: q += ' AND run_id=?'; a.append(run_id)
        if kind: q += ' AND kind=?'; a.append(kind)
        q += ' ORDER BY occurred_at, sequence, event_id'
        if limit: q += ' LIMIT ?'; a.append(int(limit))
        with self.store.tx() as db: return [json.loads(b) for (b,) in db.execute(q, a).fetchall()]

    def put_memory(self, record, actor='nie', reason=None):
        m = validate('memory_record', dict(record, project_id=self.project_id))
        t = utc_now()
        with self.store.tx(write=True) as db:
            owner = db.execute('SELECT project_id FROM nie_memory WHERE record_id=?', (m['record_id'],)).fetchone()
            if owner and owner[0] != self.project_id: raise ContractError('DENIED', 'record belongs to another project')
            db.execute('INSERT INTO nie_memory VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(record_id) DO UPDATE SET status=excluded.status,'
                       ' body=excluded.body, revision=excluded.revision, type=excluded.type, updated=excluded.updated',
                       (m['record_id'], self.project_id, m['type'], m['status'], m.get('revision'), json.dumps(m, ensure_ascii=False), t, t))
            db.execute('INSERT INTO nie_memory_audit(record_id, actor, transition, reason, at, project_id) VALUES(?,?,?,?,?,?)',
                       (m['record_id'], actor, m['status'], (reason or '')[:500] or None, t, self.project_id))
        return m

    def memory(self, status=None):
        q = 'SELECT body FROM nie_memory WHERE project_id=?'; a = [self.project_id]
        if status: q += ' AND status=?'; a.append(status)
        with self.store.tx() as db: return [json.loads(b) for (b,) in db.execute(q + ' ORDER BY updated, record_id', a).fetchall()]

    def memory_record(self, record_id):
        with self.store.tx() as db:
            r = db.execute('SELECT body FROM nie_memory WHERE project_id=? AND record_id=?', (self.project_id, record_id)).fetchone()
        return json.loads(r[0]) if r else None

    def delete_memory(self, record_id, actor, reason):
        """Explicit deletion: the content is gone; the audit keeps who/when/why (no content)."""
        with self.store.tx(write=True) as db:
            n = db.execute('DELETE FROM nie_memory WHERE project_id=? AND record_id=?', (self.project_id, record_id)).rowcount
            if n: db.execute('INSERT INTO nie_memory_audit(record_id, actor, transition, reason, at, project_id) VALUES(?,?,?,?,?,?)',
                             (record_id, actor, 'deleted', (reason or '')[:500] or None, utc_now(), self.project_id))
        return bool(n)

    def memory_audit(self, record_id=None):
        q = 'SELECT record_id, actor, transition, reason, at FROM nie_memory_audit WHERE project_id=?'; args = [self.project_id]
        if record_id: q += ' AND record_id=?'; args.append(record_id)
        with self.store.tx() as db: rows = db.execute(q + ' ORDER BY id', args).fetchall()
        return [dict(zip(('record_id', 'actor', 'transition', 'reason', 'at'), r)) for r in rows]

    def add_model_sample(self, model_config_id, task, outcome, attempt_id=None, **body):
        with self.store.tx(write=True) as db:
            db.execute('INSERT INTO nie_model_samples(project_id, model_config_id, task, attempt_id, outcome, body, at) VALUES(?,?,?,?,?,?,?)',
                       (self.project_id, model_config_id, task, attempt_id, outcome, json.dumps(body, ensure_ascii=False), utc_now()))

    def model_samples(self, model_config_id=None):
        q = 'SELECT model_config_id, task, attempt_id, outcome, body, at FROM nie_model_samples WHERE project_id=?'; a = [self.project_id]
        if model_config_id: q += ' AND model_config_id=?'; a.append(model_config_id)
        with self.store.tx() as db:
            return [dict(json.loads(b), model_config_id=m, task=t, attempt_id=at_, outcome=o, at=w) for m, t, at_, o, b, w in db.execute(q, a).fetchall()]

    FILE_COLS = ('path', 'sha256', 'language', 'encoding', 'size', 'parse_status', 'parse_error', 'provenance', 'payload')
    SYM_COLS = ('path', 'name', 'kind', 'line', 'end_line', 'signature', 'symbol_id', 'qualname', 'provenance')
    EDGE_COLS = ('src', 'dst', 'type', 'resolved', 'confidence', 'provenance', 'line')

    def replace_graph(self, revision, files, symbols, edges, root=None, stats=None):
        """Atomically replace the current view for one revision (stale rows never mix with new ones). With root, the
        revision also becomes this project's current index (C01) and all other indexed revisions of the project are dropped."""
        fc, sc, ec = self.FILE_COLS, self.SYM_COLS, self.EDGE_COLS
        with self.store.tx(write=True) as db:
            for table in ('nie_files', 'nie_symbols', 'nie_edges'):
                if root is not None: db.execute(f'DELETE FROM {table} WHERE project_id=?', (self.project_id,))
                else: db.execute(f'DELETE FROM {table} WHERE project_id=? AND revision=?', (self.project_id, revision))
            db.executemany(f'INSERT INTO nie_files(project_id, revision, {", ".join(fc)}) VALUES({",".join("?" * (len(fc) + 2))})',
                           [(self.project_id, revision, *[f.get(c) for c in fc]) for f in files])
            db.executemany(f'INSERT INTO nie_symbols(project_id, revision, {", ".join(sc)}) VALUES({",".join("?" * (len(sc) + 2))})',
                           [(self.project_id, revision, *[s.get(c) for c in sc]) for s in symbols])
            db.executemany(f'INSERT INTO nie_edges(project_id, revision, {", ".join(ec)}) VALUES({",".join("?" * (len(ec) + 2))})',
                           [(self.project_id, revision, *[int(bool(e.get(c))) if c == 'resolved' else e.get(c) for c in ec]) for e in edges])
            if root is not None:
                db.execute('INSERT INTO nie_index_state VALUES(?,?,?,?,?) ON CONFLICT(project_id) DO UPDATE SET revision=excluded.revision,'
                           ' root=excluded.root, built=excluded.built, stats=excluded.stats',
                           (self.project_id, revision, str(root), utc_now(), json.dumps(stats or {}, ensure_ascii=False)))

    def index_state(self):
        with self.store.tx() as db:
            r = db.execute('SELECT revision, root, built, stats FROM nie_index_state WHERE project_id=?', (self.project_id,)).fetchone()
        return {'revision': r[0], 'root': r[1], 'built': r[2], 'stats': json.loads(r[3])} if r else None

    def reset_index(self):
        """C05: drop this project's index completely (corrupt or suspect index); the next build starts from scratch."""
        with self.store.tx(write=True) as db:
            for table in ('nie_files', 'nie_symbols', 'nie_edges', 'nie_index_state'):
                db.execute(f'DELETE FROM {table} WHERE project_id=?', (self.project_id,))

    def _rows(self, table, cols, revision, where='', args=()):
        with self.store.tx() as db:
            rows = db.execute(f'SELECT {", ".join(cols)} FROM {table} WHERE project_id=? AND revision=?{where}',
                              (self.project_id, revision, *args)).fetchall()
        return [dict(zip(cols, r)) for r in rows]

    def files(self, revision, path=None):
        if path is not None: return self._rows('nie_files', self.FILE_COLS, revision, ' AND path=?', (path,))
        return self._rows('nie_files', self.FILE_COLS, revision, ' ORDER BY path')

    def symbols(self, revision, name=None, path=None, qualname=None):
        where, args = '', []
        for col, val in (('name', name), ('path', path), ('qualname', qualname)):
            if val is not None: where += f' AND {col}=?'; args.append(val)
        return self._rows('nie_symbols', self.SYM_COLS, revision, where + ' ORDER BY path, line', args)

    def edges(self, revision, src=None, dst=None):
        where, args = '', []
        if src is not None: where += ' AND src=?'; args.append(src)
        if dst is not None: where += ' AND dst=?'; args.append(dst)
        out = self._rows('nie_edges', self.EDGE_COLS, revision, where + ' ORDER BY src, line, dst', args)
        for e in out: e['resolved'] = bool(e['resolved'])
        return out
