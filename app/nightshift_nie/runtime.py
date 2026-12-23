"""Worker glue. The Worker imports this module only when cfg['intelligence']['nie'] is present (lazy import), so with
flags off NightShift runs exactly the legacy code. Nothing here raises into the worker: problems become `degraded`.
"""
from __future__ import annotations

from pathlib import Path

from . import flags as flags_mod


def store_path(worker, nie_cfg):
    if isinstance(nie_cfg, dict) and isinstance(nie_cfg.get('store_path'), str) and nie_cfg['store_path'].strip():
        return Path(nie_cfg['store_path'])
    adaptive = getattr(worker, 'adaptive_store', None)
    if adaptive is not None and getattr(adaptive, 'path', None): return Path(adaptive.path)   # the one intelligence store
    return Path(worker.dir) / 'intelligence.sqlite3'


def project_root(worker):
    """The owner's project, not the per-run candidate clone (that would look like a new clone every run)."""
    p = (worker.cfg or {}).get('project')
    return Path(p) if p else Path(worker.candidate)


def attach(worker):
    """Returns (telemetry or None, flags, problem or None)."""
    try:
        f = flags_mod.parse(worker.cfg)
    except ValueError as e:
        return None, None, f'NIE-configuratie ongeldig, NIE uit: {e}'
    if not f.telemetry: return None, f, None
    try:
        from .store import Store
        from .telemetry import Telemetry
        st = Store(store_path(worker, (worker.cfg.get('intelligence') or {}).get('nie')))
        scope = st.project(project_root(worker))
        return Telemetry(scope, Path(worker.dir).name, worker.dir), f, None
    except Exception as e:
        return None, f, f'NIE-opslag niet beschikbaar, NIE uit voor deze run: {str(e)[:160]}'


CHANGE_KINDS = {'rollback', 'codex', 'packages', 'scaffold', 'write_repair', 'edit_repair', 'shell', 'snapshot', 'regression'}
READ_ONLY = {'read', 'grep', 'glob', 'symbol', 'inspect', 'list', 'view', 'batch', 'done', 'todo', 'remember', 'forget', 'feedback',
             'fetch', 'search', 'mcp_list'}


def attach_cortex(worker, f):
    """Returns (CortexTools or None, problem or None). Only with the `context` flag; the index is built lazily on first use.
    Root is the run's candidate tree; identity is the owner's project."""
    if f is None or not f.context: return None, None
    try:
        from .index import Index
        from .store import Store
        from .tools import CortexTools
        st = Store(store_path(worker, (worker.cfg.get('intelligence') or {}).get('nie')))
        scope = st.project(project_root(worker))
        return CortexTools(Index(scope, Path(worker.candidate)), f, capabilities=('read',)), None
    except Exception as e:
        return None, f'NIE-Cortex niet beschikbaar, legacy-gedrag voor deze run: {str(e)[:160]}'


def attach_help(worker, f, cortex):
    """Returns (CycleHelp or None, problem or None): the per-cycle context and memory block (owner 16-12)."""
    if f is None or not (f.context or f.memory): return None, None
    try:
        from .cycle_help import CycleHelp
        h = CycleHelp(worker, f, cortex)
        return (h if h.active else None), None
    except Exception as e:
        return None, f'NIE-hulp niet beschikbaar, legacy-gedrag voor deze run: {str(e)[:160]}'


def cortex_event(cortex, kind, data):
    """Invalidation hints from worker events (C04-AC03). External agent patches arrive as 'codex' events."""
    if kind in CHANGE_KINDS: cortex.invalidate(None, kind)
    elif kind == 'action' and data.get('action') not in READ_ONLY:
        path = data.get('path')
        cortex.invalidate([path] if path and data.get('action') not in ('run', 'check', 'qa', 'add_dependency') else None, 'action')
