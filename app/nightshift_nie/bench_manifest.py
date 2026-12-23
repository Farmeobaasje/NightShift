"""B01 — benchmark manifest and fixture registry (repeatable experiments, apart from production work).

A manifest pins everything an experiment depends on: fixture tree hash, oracle (locked tests) hash, dependencies,
budgets, hardware, provider/model configuration, seed (when the provider supports one) and the NIE policy. Validation
refuses a missing dependency, fixture drift and a changed oracle (B01-AC01/AC03).

Splits: development, validation and holdout. `HoldoutGuard` is the single check that any indexer, retriever, memory
or optimizer calls before reading a path; holdout fixtures are refused there (B01-AC02).

`export_fixture` copies a fixture into the registry and refuses live project roots, run folders and secret-looking
files (B01-AC04). `workspace` gives every run a fresh copy with network off and a bounded write scope; cleanup removes
only folders the registry created (B01-AC05: same manifest -> same inputs; provider determinism is recorded, not assumed).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path

import nightshift_paths

from .contracts import ContractError, utc_now
from .index import EXCLUDE_DIRS, SECRET_RX

SPLITS = ('development', 'validation', 'holdout')
MANIFEST_VERSION = 1
REQUIRED = ('id', 'split', 'fixture', 'oracle', 'budgets', 'model', 'policy')
LIVE_ROOTS = (str(nightshift_paths.home() / 'Runs'), str(nightshift_paths.root() / 'Launcher'))   # never benchmark inside live data


def _norm(p):
    return os.path.normcase(os.path.abspath(str(p)))


def _inside(path, root):
    p, r = _norm(path), _norm(root)
    return p == r or p.startswith(r.rstrip('\\/') + os.sep)


def tree_hash(root):
    """sha256 over (relative path, file sha) of every file, excluding EXCLUDE_DIRS; symlinks are not followed."""
    root = Path(root); h = hashlib.sha256(); n = 0
    if not root.exists(): raise ContractError('INVALID_INPUT', f'missing: {root}')
    if root.is_file():
        return 'sha256:' + hashlib.sha256(root.read_bytes()).hexdigest(), 1
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
        for f in sorted(filenames):
            p = Path(dirpath) / f
            if p.is_symlink(): continue
            rel = p.relative_to(root).as_posix()
            h.update(rel.encode() + b'\0' + hashlib.sha256(p.read_bytes()).digest()); n += 1
    return 'sha256:' + h.hexdigest(), n


class Registry:
    """Fixtures and manifests under one folder (outside every candidate's write scope)."""
    def __init__(self, folder, live_roots=LIVE_ROOTS):
        self.dir = Path(folder); self.fixtures = self.dir / 'fixtures'; self.manifests = self.dir / 'manifests'; self.work = self.dir / 'work'
        for d in (self.fixtures, self.manifests, self.work): d.mkdir(parents=True, exist_ok=True)
        self.live_roots = tuple(live_roots)

    # ---- fixtures ----
    def export_fixture(self, src, name):
        src = Path(src)
        for r in self.live_roots:
            if _inside(src, r): raise ContractError('DENIED', f'live project or run folder cannot become a fixture: {r}')
        if not name.replace('-', '').replace('_', '').isalnum(): raise ContractError('INVALID_INPUT', 'fixture name: letters, digits, - and _')
        dst = self.fixtures / name
        if dst.exists(): raise ContractError('DENIED', f'fixture {name} exists; fixtures are immutable, register a new name')
        skipped = []
        for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
            for f in filenames:
                p = Path(dirpath) / f; rel = p.relative_to(src).as_posix()
                if p.is_symlink() or SECRET_RX.search(rel): skipped.append(rel); continue
                (dst / rel).parent.mkdir(parents=True, exist_ok=True); shutil.copy2(p, dst / rel)
        dst.mkdir(parents=True, exist_ok=True)
        digest, files = tree_hash(dst)
        return {'name': name, 'path': str(dst), 'sha': digest, 'files': files, 'skipped': sorted(skipped)}

    # ---- manifests ----
    def register(self, m):
        m = dict(m, manifest_version=MANIFEST_VERSION, registered_at=utc_now())
        errs = self.validate(m, check_hashes=True)
        if errs: raise ContractError('INVALID_INPUT', '; '.join(errs))
        p = self.manifests / f'{m["id"]}.json'
        if p.exists(): raise ContractError('DENIED', f'manifest {m["id"]} exists; manifests are immutable')
        p.write_text(json.dumps(m, indent=1, ensure_ascii=False), encoding='utf-8'); return m

    def get(self, mid):
        return json.loads((self.manifests / f'{mid}.json').read_text(encoding='utf-8'))

    def all(self):
        return [json.loads(p.read_text(encoding='utf-8')) for p in sorted(self.manifests.glob('*.json'))]

    def validate(self, m, check_hashes=True):
        errs = [f'missing {k}' for k in REQUIRED if k not in m]
        if errs: return errs
        if m['split'] not in SPLITS: errs.append(f'split must be one of {SPLITS}')
        for part in ('fixture', 'oracle'):
            x = m[part]
            if not isinstance(x, dict) or not x.get('path') or not str(x.get('sha', '')).startswith('sha256:'):
                errs.append(f'{part} needs path and sha256'); continue
            if not _inside(x['path'], self.dir): errs.append(f'{part} must live in the registry (outside candidate write scope)')
            if check_hashes:
                try: now, _ = tree_hash(x['path'])
                except ContractError: errs.append(f'{part} missing: {x["path"]}'); continue
                if now != x['sha']: errs.append(('ORACLE_TAMPERED' if part == 'oracle' else 'FIXTURE_DRIFT') + f': {part} hash changed')
        for dep in m.get('dependencies') or []:
            if dep.get('path') and not Path(dep['path']).exists(): errs.append(f'missing dependency {dep.get("name") or dep["path"]}')
            if dep.get('sha') and dep.get('path') and Path(dep['path']).exists() and tree_hash(dep['path'])[0] != dep['sha']:
                errs.append(f'dependency changed: {dep.get("name") or dep["path"]}')
        b = m['budgets']
        if not isinstance(b, dict) or not any(k in b for k in ('hours', 'actions', 'tokens')): errs.append('budgets need hours, actions or tokens')
        if not (m['model'] or {}).get('name'): errs.append('model needs a name')
        return errs

    def check_before_run(self, mid):
        """BLOCKED on any drift or tamper: the experiment does not start (B01-AC03)."""
        m = self.get(mid); errs = self.validate(m, check_hashes=True)
        return {'ok': not errs, 'status': 'ready' if not errs else 'BLOCKED', 'errors': errs, 'manifest': mid}

    # ---- isolated workspace ----
    def workspace(self, mid):
        m = self.get(mid); chk = self.check_before_run(mid)
        if not chk['ok']: raise ContractError('BLOCKED', '; '.join(chk['errors']))
        w = self.work / f'{mid}-{uuid.uuid4().hex[:8]}'
        shutil.copytree(m['fixture']['path'], w / 'project'); shutil.copytree(m['oracle']['path'], w / 'oracle')   # oracle beside, outside write scope
        (w / 'WORKSPACE.json').write_text(json.dumps({'manifest': mid, 'network': False, 'write_scope': str(w / 'project'),
                                                      'created_at': utc_now(), 'owner': 'nie-benchlab'}), encoding='utf-8')
        return w

    def cleanup(self, w):
        w = Path(w); marker = w / 'WORKSPACE.json'
        if not _inside(w, self.work) or not marker.exists() or json.loads(marker.read_text(encoding='utf-8')).get('owner') != 'nie-benchlab':
            raise ContractError('DENIED', 'not a bench workspace; nothing removed')
        shutil.rmtree(w); return True

    def holdout_guard(self):
        return HoldoutGuard([m['fixture']['path'] for m in self.all() if m['split'] == 'holdout'] +
                            [m['oracle']['path'] for m in self.all() if m['split'] == 'holdout'])


class HoldoutGuard:
    def __init__(self, roots):
        self.roots = [r for r in roots if r]

    def allowed(self, path):
        return not any(_inside(path, r) for r in self.roots)

    def check(self, path, who='retrieval'):
        if not self.allowed(path): raise ContractError('DENIED', f'{who} may not read holdout data')
        return True

    def filter(self, paths):
        return [p for p in paths if self.allowed(p)]


def hardware_snapshot(measure=None):
    try:
        from .resources import measure as m
        hw = (measure or m)()
    except Exception:
        hw = {'source': 'unknown'}
    return {k: hw.get(k) for k in ('gpu', 'vram', 'ram', 'source')}
