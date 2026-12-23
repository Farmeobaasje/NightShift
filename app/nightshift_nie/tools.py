"""C04 — Cortex tool adapter and invalidation.

Binding: the model keeps its existing action set (ACTION_SCHEMA is protected); Cortex answers inside the existing
`symbol` action and adds a current-span hint when an anchored edit is refused. The other tools (project map, symbol
source, references, impact, context pack) are reachable through this adapter for the orchestrator. Exposing them as new
model actions would change the protected action schema and needs owner approval first.

Rules:
* Tools exist only with the `context` flag on AND the tool's capability granted (C04-AC01). All tools are read-only;
  `guarded_patch` is internal, needs 'write', and is never listed for a model or an MCP bridge (C04-AC04).
* Per-tool argument schema and output size limit; paths must be relative, inside the root, not excluded/secret, and
  never pass a link (same rules as the index).
* Right before each read the current tree revision is taken (hash decides; watcher/events are only hints). A patch whose
  expected sha256 no longer matches is refused without touching the file, with the current span (C04-AC02).
* `invalidate()` is called by the worker after writes, reverts, rollbacks and external patches; it drops the
  delivered-context cache, and the next call rebuilds the index so outdated graph/context entries disappear (C04-AC03).
* Any Cortex failure falls back to the legacy behaviour (the caller keeps its grep answer).
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path, PurePosixPath

from . import graph as graph_mod
from .context import Compiler, render
from .contracts import ContractError
from .index import _is_link, excluded

TOOLS = {
    'get_project_map':   {'capability': 'read', 'args': {}, 'max_chars': 12000},
    'find_symbol':       {'capability': 'read', 'args': {'name': str}, 'max_chars': 8000},
    'get_symbol_source': {'capability': 'read', 'args': {'name': str, 'path': (str, type(None))}, 'max_chars': 16000},
    'references':        {'capability': 'read', 'args': {'name': str}, 'max_chars': 8000},
    'impact':            {'capability': 'read', 'args': {'paths': list}, 'max_chars': 8000},
    'context_pack':      {'capability': 'read', 'args': {'query': str, 'budget': int}, 'max_chars': 60000},
}
INTERNAL = {'guarded_patch': {'capability': 'write'}}


def safe_rel(root, rel):
    if not isinstance(rel, str) or not rel.strip(): raise ContractError('INVALID_INPUT', 'path must be a non-empty string')
    rel = rel.replace('\\', '/').strip()
    if rel.startswith('/') or (len(rel) > 1 and rel[1] == ':') or '..' in PurePosixPath(rel).parts:
        raise ContractError('DENIED', f'path outside the project: {rel}')
    why = excluded(rel)
    if why: raise ContractError('DENIED', f'path not available ({why}): {rel}')
    root = Path(root).resolve(); p = root
    for part in PurePosixPath(rel).parts:
        p = p / part
        if _is_link(p): raise ContractError('DENIED', f'link refused: {rel}')
    if not p.resolve().is_relative_to(root): raise ContractError('DENIED', f'path outside the project: {rel}')
    return rel, p


class CortexTools:
    def __init__(self, index, flags, capabilities=('read',), tokenizer=None):
        self.index = index; self.flags = flags; self.capabilities = set(capabilities)
        self.compiler = Compiler(index, tokenizer); self.delivered = {}; self.invalidations = 0; self.fallbacks = 0

    def enabled(self):
        return bool(getattr(self.flags, 'context', False))

    def available(self):
        if not self.enabled(): return []
        return sorted(n for n, spec in TOOLS.items() if spec['capability'] in self.capabilities)

    def _check(self, name, args):
        spec = TOOLS.get(name)
        if spec is None: raise ContractError('DENIED', f'unknown Cortex tool {name!r}')
        if name not in self.available(): raise ContractError('DENIED', f'Cortex tool {name} not available (flag or capability)')
        if not isinstance(args, dict): raise ContractError('INVALID_INPUT', 'arguments must be an object')
        unknown = set(args) - set(spec['args'])
        if unknown: raise ContractError('INVALID_INPUT', f'unknown arguments: {sorted(unknown)}')
        for k, typ in spec['args'].items():
            v = args.get(k)
            if v is None and (typ is not type(None) and not (isinstance(typ, tuple) and type(None) in typ)):
                raise ContractError('INVALID_INPUT', f'{k} is required')
            if v is not None and not isinstance(v, typ): raise ContractError('INVALID_INPUT', f'{k} has the wrong type')
        return spec

    def call(self, name, args=None):
        args = args or {}
        spec = self._check(name, args)
        out = getattr(self, '_' + name)(**args)
        return out if len(out) <= spec['max_chars'] else out[:spec['max_chars']] + '\n… (cut at the tool limit; ask for a narrower range)'

    # ---- tools ----
    def _get_project_map(self):
        return self.index.project_map()

    def _find_symbol(self, name):
        rows = self.index.find_symbol(name)
        if not rows: return f'No definition of {name} in the index (revision {self.index.revision}).'
        out = [f'{r["path"]}:{r["line"]}-{r["end_line"] or r["line"]} {r["kind"]} {r["qualname"]} [{r["provenance"]}]'
               + (f' {r["signature"]}' if r['signature'] else '') for r in rows]
        return f'Definitions of {name} (revision {self.index.revision}):\n' + '\n'.join(out)

    def _get_symbol_source(self, name, path=None):
        rows = [r for r in self.index.find_symbol(name) if path is None or r['path'] == path]
        if not rows: return f'No definition of {name}' + (f' in {path}' if path else '') + '.'
        if len(rows) > 1 and path is None:
            return 'Ambiguous; give path. ' + '; '.join(f'{r["path"]}:{r["line"]}' for r in rows)
        r = rows[0]; rel, p = safe_rel(self.index.root, r['path'])
        data = p.read_bytes()
        if hashlib.sha256(data).hexdigest() != r['sha256']:   # changed since the index: rebuild, never serve a stale span
            self.index.current(); return self._get_symbol_source(name, path)
        lines = data.decode('utf-8', errors='replace').splitlines()
        end = r['end_line'] or r['line']
        body = '\n'.join(f'{i}: {lines[i - 1]}' for i in range(r['line'], min(end, len(lines)) + 1))
        return f'{rel}:{r["line"]}-{end} (revision {self.index.revision}, sha {r["sha256"][:12]})\n{body}'

    def _references(self, name):
        rev = self.index.current()
        defs = {r['path'] for r in self.index.find_symbol(name, rev)}
        edges = [e for e in self.index.scope.edges(rev) if e['dst'].split('#')[-1] == name and '#' in e['dst']]
        rows = [f'{e["src"]}:{e["line"]} imports {e["dst"]} [{e["confidence"]}]' for e in edges]
        return (f'Defined in: {", ".join(sorted(defs)) or "nowhere in the index"}\nImported by:\n' + ('\n'.join(rows) or '  (no static imports found; '
                'dynamic use is not visible, grep to be sure)'))

    def _impact(self, paths):
        clean = [safe_rel(self.index.root, p)[0] for p in paths][:20]
        rev = self.index.current()
        r = graph_mod.Graph.load(self.index.scope, rev).impact(clean)
        return (f'Impact of {", ".join(clean)} (revision {rev}):\n direct: {", ".join(r["direct"]) or "-"}\n transitive: {", ".join(r["transitive"]) or "-"}\n'
                f' uncertain (via non-proven edges): {", ".join(r["uncertain"]) or "-"}\n tests to add (mandatory QA stays): {", ".join(r["tests"]) or "-"}'
                + (' \n TRUNCATED at budget' if r['truncated'] else '') + (f'\n not in index: {", ".join(r["missing"])}' if r['missing'] else ''))

    def _context_pack(self, query, budget):
        budget = max(512, min(int(budget), 200000))
        pack = self.compiler.compile({'objective': query}, budget, reserve_output=0, reserve_tools=0, query=query, delivered=self.delivered)
        return render(pack)

    # ---- worker integration ----
    def symbol_answer(self, name):
        """Prefix for the legacy `symbol` action: exact definitions with spans, revision and confidence."""
        return 'CORTEX ' + self.call('find_symbol', {'name': name}) + '\n\n'

    def span_hint(self, rel, ref):
        """Extra context for a refused anchor: the current span of the definition that contained that line."""
        try:
            line = int(str(ref).split('#')[0])
            rel, _ = safe_rel(self.index.root, rel)
            rev = self.index.current()
            syms = [s for s in self.index.scope.symbols(rev, path=rel) if s['end_line'] and s['line'] - 3 <= line <= s['end_line'] + 3]
            if not syms: return ''
            s = min(syms, key=lambda x: x['end_line'] - x['line'])
            return (f'Cortex: line {line} lies in or next to {s["kind"]} {s["qualname"]}, currently lines {s["line"]}-{s["end_line"]} of {rel}. '
                    f'Read that range again for fresh anchors.')
        except Exception:
            return ''

    def invalidate(self, paths=None, reason=''):
        """Hint after a change (write, revert, rollback, checkout, external patch). Hashes stay the authority."""
        self.invalidations += 1
        if paths is None: self.delivered.clear()
        else:
            for p in paths: self.delivered.pop(str(p).replace('\\', '/'), None)

    def guarded_patch(self, rel, expected_sha256, start, end, new_text):
        """Replace lines start..end only when the file still has the expected sha256 (internal; needs 'write').
        Refusal leaves the file byte-for-byte unchanged and returns the current span. Write is atomic (temp + replace)."""
        if 'write' not in self.capabilities: raise ContractError('DENIED', 'guarded_patch needs the write capability')
        rel, p = safe_rel(self.index.root, rel)
        data = p.read_bytes(); sha = hashlib.sha256(data).hexdigest()
        lines = data.decode('utf-8').splitlines(keepends=True)
        if sha != expected_sha256:
            lo, hi = max(1, start - 3), min(len(lines), end + 3)
            current = ''.join(f'{i}: {lines[i - 1]}' for i in range(lo, hi + 1))
            raise ContractError('STALE_REVISION', f'{rel} changed since it was read (sha {sha[:12]} != {expected_sha256[:12]}); nothing written. '
                                f'Current lines {lo}-{hi}:\n{current}{self.span_hint(rel, start)}')
        if not (1 <= start <= end <= len(lines)): raise ContractError('INVALID_INPUT', 'line range outside the file')
        new = new_text if new_text.endswith('\n') or end == len(lines) else new_text + '\n'
        out = ''.join(lines[:start - 1]) + new + ''.join(lines[end:])
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix='.cortex-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'wb') as f: f.write(out.encode('utf-8'))
            os.replace(tmp, p)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
        self.invalidate([rel], 'guarded_patch')
        return hashlib.sha256(out.encode('utf-8')).hexdigest()
