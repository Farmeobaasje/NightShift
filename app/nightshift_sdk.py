"""Night Shift V1.0 plugin SDK.

A plugin is a .py file in the plugins folder of the data folder (<root>/NightShift/plugins) with a function register(sdk).
Plugins run as the owner's own code on the host (not in the sandbox), so only enable plugins you wrote or trust.
When a run starts with plugins enabled, the plugin files are copied into the run folder: the run always uses the
exact code it started with.

    def register(sdk):
        sdk.add_preset('flask-htmx', {...profile overrides...}, base='python-web', label='Flask + HTMX')
        sdk.add_criterion('lines', lambda rest, ctx: (ok, 'evidence'))        # session criterion: "lines src/app.py <= 400"
        sdk.add_check('todo-free', lambda ctx, verification: (ok, 'evidence')) # extra check after every verification
        sdk.add_tool('count_todos', '{"action":"count_todos","reasoning":"..."}  -> counts TODO markers', lambda ctx, action: 'text')

ctx (SimpleNamespace): candidate (Path), run_dir (Path), profile (dict), log(msg); for tools also safe_path(rel, write) and shell(cmd, timeout) when commands are allowed.
"""
from __future__ import annotations
import hashlib, importlib.util, re, shutil, sys, traceback
from pathlib import Path

import nightshift_profiles as pr

API_VERSION = 1
NAME_RE = re.compile(r'[a-z][a-z0-9_-]{1,40}')
RESERVED_ACTIONS = {'mcp_call', 'mcp_list', 'list', 'glob', 'grep', 'symbol', 'read', 'inspect', 'view', 'write', 'replace', 'edit', 'multiedit', 'patch', 'revert', 'run', 'bash', 'command', 'check', 'fetch', 'search', 'add_dependency', 'install', 'todo', 'remember', 'forget', 'done', 'invalid'}
RESERVED_WORDS = {'model', 'review', 'qa', 'build', 'route', 'file', 'contains', 'notcontains', 'canvas', 'webgl', 'dom', 'bytes', 'check', 'cmd', 'test', 'tests', 'acceptance', 'http', 'coverage'}

class SDK:
    api_version = API_VERSION
    def __init__(self):
        self.presets = {}; self.criteria = {}; self.checks = []; self.tools = {}; self.current = None
    def add_preset(self, name, overrides, base='custom', label=None, description=''):
        if not NAME_RE.fullmatch(name) or name in pr.PRESETS: raise ValueError(f'presetnaam ongeldig of bezet: {name}')
        base_p = pr.all_presets().get(base)
        if base_p is None: raise ValueError(f'basisprofiel onbekend: {base}')
        p = pr.deep_merge(base_p, overrides or {}); p['label'] = label or f'{name} (plugin {self.current})'; p['description'] = description
        self.presets[name] = p
    def add_criterion(self, word, fn):
        if not NAME_RE.fullmatch(word) or word in RESERVED_WORDS: raise ValueError(f'criteriumwoord ongeldig of gereserveerd: {word}')
        self.criteria[word] = fn
    def add_check(self, check_id, fn):
        if not pr.CHECK_ID_RE.fullmatch(check_id) or check_id in ('build', 'typecheck', 'acceptance', 'server'): raise ValueError(f'check-id ongeldig: {check_id}')
        self.checks.append({'id': check_id, 'fn': fn, 'plugin': self.current})
    def add_tool(self, name, doc, fn):
        if not NAME_RE.fullmatch(name) or name in RESERVED_ACTIONS: raise ValueError(f'actienaam ongeldig of gereserveerd: {name}')
        if not isinstance(doc, str) or f'"action":"{name}"' not in doc.replace(' ', ''): raise ValueError('doc moet een voorbeeld bevatten zoals {"action":"' + name + '","reasoning":"..."}  -> uitleg')
        self.tools[name] = {'doc': doc.strip()[:600], 'fn': fn, 'plugin': self.current}

def plugin_files(folder):
    folder = Path(folder)
    return sorted(p for p in folder.glob('*.py') if p.is_file() and not p.name.startswith('_')) if folder.is_dir() else []
def snapshot(src, dest):
    """Copy the plugins into a run folder; returns [(name, sha256)]."""
    dest = Path(dest); dest.mkdir(parents=True, exist_ok=True); out = []
    for p in plugin_files(src):
        shutil.copyfile(p, dest / p.name); out.append((p.name, hashlib.sha256(p.read_bytes()).hexdigest()))
    return out
def load_plugins(folder):
    """Import every plugin and call register(sdk). Returns (sdk, loaded names, errors). A broken plugin never stops the others."""
    sdk = SDK(); loaded = []; errors = []
    for p in plugin_files(folder):
        name = 'nightshift_plugin_' + re.sub(r'\W', '_', p.stem)
        try:
            spec = importlib.util.spec_from_file_location(name, p); mod = importlib.util.module_from_spec(spec); sys.modules[name] = mod; spec.loader.exec_module(mod)
            if not callable(getattr(mod, 'register', None)): raise ValueError('geen register(sdk)')
            sdk.current = p.stem; mod.register(sdk); loaded.append(p.stem)
        except Exception as e:
            errors.append(f'{p.name}: {type(e).__name__}: {e}'[:400] + ('\n' + traceback.format_exc(limit=2)[-400:] if not isinstance(e, ValueError) else ''))
    sdk.current = None
    pr.PLUGIN_PRESETS.update(sdk.presets)
    return sdk, loaded, errors
