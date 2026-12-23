"""C02 — dependency graph and impact analysis on top of the C01 index.

Edges: src is always a file; dst is a file, 'file#symbol', 'ext:<module>' (outside the project) or 'dyn:<expr>'.
Every edge carries type, resolved, confidence and provenance:
  proven     static import resolved by a real parser (Python ast) to exactly one project file/symbol
  heuristic  found by the regex scanner (JS/TS), or by naming convention (tests), or via a sibling-directory guess
  unknown    dynamic import, reflection, or a name that could not be resolved — never shown as proven (C02-AC02)
  external   resolved to something outside the project (stdlib, package)
No Serena/LSP adapter is present in this repository (A02 inventory), so none is used; that is recorded, not hidden.
The graph is rebuilt per index revision in the same transaction as files and symbols, so a deleted or renamed file can
never remain as a current definition (C02-AC01). Traversal is bounded and cycle-safe (C02-AC05). Test selection only
adds to the mandatory QA list (C02-AC04).
"""
from __future__ import annotations

import json
import re
from collections import deque
from pathlib import Path, PurePosixPath

JS_EXT = ('.ts', '.tsx', '.mts', '.cts', '.js', '.jsx', '.mjs', '.cjs', '.vue', '.svelte', '.astro')
TEST_RX = re.compile(r'(^|/)(test_[^/]+\.py|[^/]+_test\.py|[^/]+\.(test|spec)\.[cm]?[jt]sx?)$|(^|/)(tests?|__tests__)/')
DEPENDENCY_TYPES = ('imports', 'imports_symbol', 'reexport', 'require', 'dynamic_import')


def is_test(rel):
    return bool(TEST_RX.search(rel))


def _strip_json_comments(text):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'(?m)^\s*//.*$|(?<=[,{\[\s])//[^\n"]*$', '', text)


def ts_aliases(root, files):
    """compilerOptions.baseUrl/paths from tsconfig.json or jsconfig.json at the root (no extends-chain)."""
    for name in ('tsconfig.json', 'jsconfig.json'):
        if name not in files: continue
        try:
            cfg = json.loads(re.sub(r',(\s*[}\]])', r'\1', _strip_json_comments((Path(root) / name).read_text(encoding='utf-8', errors='replace'))))
        except (OSError, ValueError):
            return None, {}
        opts = cfg.get('compilerOptions') or {}
        base = str(opts.get('baseUrl') or '.').replace('\\', '/').strip('./') if isinstance(opts.get('baseUrl'), str) else None
        paths = opts.get('paths') if isinstance(opts.get('paths'), dict) else {}
        return base, {k: [t for t in v if isinstance(t, str)] for k, v in paths.items() if isinstance(v, list)}
    return None, {}


def _norm(parts):
    out = []
    for p in parts:
        if p in ('', '.'): continue
        if p == '..':
            if not out: return None   # escapes the root: not a project file
            out.pop()
        else: out.append(p)
    return '/'.join(out)


def _js_file(path, files):
    if path is None: return None
    if path in files: return path
    for ext in JS_EXT:
        if path + ext in files: return path + ext
    for ext in JS_EXT:
        if f'{path}/index{ext}' in files: return f'{path}/index{ext}'
    if path.endswith('.js'):   # TS ESM style: import './x.js' for x.ts
        for ext in ('.ts', '.tsx'):
            if path[:-3] + ext in files: return path[:-3] + ext
    return None


def _py_file(dotted, files):
    if not dotted: return None
    base = dotted.replace('.', '/')
    for cand in (base + '.py', base + '/__init__.py', base + '.pyi'):
        if cand in files: return cand
    return None


def _top_symbols(payload):
    return {s['qualname'] for s in payload.get('symbols', []) if '.' not in s['qualname']}


def resolve(root, payloads):
    """Edges for one index revision from the per-file parse payloads."""
    files = set(payloads); edges = []
    base_url, aliases = ts_aliases(root, files)

    def add(src, dst, type_, resolved, confidence, provenance, line):
        edges.append({'src': src, 'dst': dst, 'type': type_, 'resolved': resolved, 'confidence': confidence, 'provenance': provenance, 'line': line})

    for src, payload in sorted(payloads.items()):
        prov = payload.get('provenance') or 'none'
        here = PurePosixPath(src).parent.parts
        for imp in payload.get('imports', []):
            line = imp.get('line'); module = imp.get('module') or ''
            if imp.get('kind') == 'dynamic':
                add(src, 'dyn:' + (module or '?'), 'dynamic_import', False, 'unknown', prov, line); continue
            if src.endswith(('.py', '.pyi')):
                level = imp.get('level') or 0
                if level:
                    if level - 1 > len(here): add(src, 'ext:' + '.' * level + module, 'imports', False, 'unknown', prov, line); continue
                    pkg = list(here)[:len(here) - (level - 1)]
                    dotted = '.'.join(pkg + ([module] if module else []))
                    target, conf = _py_file(dotted, files), 'proven'
                else:
                    dotted = module; target, conf = _py_file(module, files), 'proven'
                    if target is None and here:   # script-style sibling import (flat layout run from its folder)
                        target, conf = _py_file('.'.join(here) + '.' + module, files), 'heuristic'
                        if target: dotted = '.'.join(here) + '.' + module
                names = imp.get('names') or []
                if imp.get('kind') == 'from' and names:
                    for n in names:
                        if n == '*':
                            if target: add(src, target, 'imports', True, conf, prov, line)
                            else: add(src, 'ext:' + dotted, 'imports', False, 'external' if not level else 'unknown', prov, line)
                            continue
                        sub = _py_file(f'{dotted}.{n}' if dotted else n, files)
                        if sub: add(src, sub, 'imports', True, conf, prov, line)
                        elif target and n in _top_symbols(payloads[target]): add(src, f'{target}#{n}', 'imports_symbol', True, conf, prov, line)
                        elif target: add(src, f'{target}#{n}', 'imports_symbol', False, 'unknown', prov, line)
                        else: add(src, 'ext:' + dotted, 'imports', False, 'external' if not level else 'unknown', prov, line)
                elif target: add(src, target, 'imports', True, conf, prov, line)
                else: add(src, 'ext:' + dotted, 'imports', False, 'external' if not level else 'unknown', prov, line)
                continue
            # JS / TS (regex-extracted: at best 'heuristic')
            type_ = {'reexport': 'reexport', 'require': 'require'}.get(imp.get('kind'), 'imports')
            target, via = None, prov
            if module.startswith('.'):
                target = _js_file(_norm(list(here) + module.split('/')), files)
            elif module.startswith('/'):
                target = _js_file(_norm(module.split('/')), files)
            else:
                for pattern, targets in aliases.items():
                    prefix = pattern[:-1] if pattern.endswith('*') else pattern
                    if (pattern.endswith('*') and module.startswith(prefix)) or module == pattern:
                        rest = module[len(prefix):] if pattern.endswith('*') else ''
                        for t in targets:
                            t2 = (t[:-1] + rest) if t.endswith('*') else t
                            target = _js_file(_norm(((base_url or '').split('/') if base_url else []) + t2.split('/')), files)
                            if target: via = 'tsconfig-alias'; break
                    if target: break
                if target is None and base_url is not None:
                    target = _js_file(_norm(base_url.split('/') + module.split('/')), files)
                    if target: via = 'tsconfig-baseUrl'
            if target is None:
                if module.startswith(('.', '/')): add(src, 'unresolved:' + module, type_, False, 'unknown', prov, line)
                else: add(src, 'ext:' + module, type_, False, 'external', prov, line)
                continue
            names = [n for n in imp.get('names') or [] if n not in ('default', '*')]
            add(src, target, type_, True, 'heuristic', via, line)
            for n in names:
                known = n in _top_symbols(payloads.get(target, {}))
                add(src, f'{target}#{n}', 'imports_symbol', known, 'heuristic' if known else 'unknown', via, line)
    # test relations: a test file's resolved imports, plus naming convention (heuristic)
    for src in sorted(files):
        if not is_test(src): continue
        done = set()
        for e in [e for e in edges if e['src'] == src and e['resolved'] and e['type'] in DEPENDENCY_TYPES]:
            dst = e['dst'].split('#')[0]
            if not is_test(dst) and dst not in done: done.add(dst); add(src, dst, 'tests', True, e['confidence'], e['provenance'], e['line'])
        name = PurePosixPath(src).name
        stem = re.sub(r'^test_|_test(?=\.py$)|\.(test|spec)(?=\.[cm]?[jt]sx?$)', '', name)
        if stem != name:
            for cand in sorted(files):
                if PurePosixPath(cand).name == stem and not is_test(cand) and not any(x['src'] == src and x['dst'] == cand and x['type'] == 'tests' for x in edges):
                    add(src, cand, 'tests', True, 'heuristic', 'naming', None)
    return edges


class Graph:
    """In-memory view of one index revision for bounded queries."""

    def __init__(self, edges, files):
        self.files = set(files); self.edges = edges
        self.rev = {}
        for e in edges:
            if e['type'] in DEPENDENCY_TYPES and e['resolved']:
                self.rev.setdefault(e['dst'].split('#')[0], []).append(e)
        self.tests_of = {}
        for e in edges:
            if e['type'] == 'tests': self.tests_of.setdefault(e['dst'], []).append(e)

    @classmethod
    def load(cls, scope, revision):
        return cls(scope.edges(revision), [f['path'] for f in scope.files(revision)])

    def dependencies(self, rel):
        return [e for e in self.edges if e['src'] == rel and e['type'] in DEPENDENCY_TYPES]

    def dependents(self, rel):
        return list(self.rev.get(rel, []))

    def impact(self, targets, max_depth=8, max_nodes=400, allowed=None):
        """Direct and transitive dependents of the targets within budget. Paths through a non-proven edge are listed as
        uncertain. Nodes outside `allowed` (path patterns) are neither reported nor traversed."""
        import nightshift_codeindex as ci
        targets = [t.split('#')[0] for t in targets]
        missing = [t for t in targets if t not in self.files]
        ok = lambda p: allowed is None or ci.matches(p, allowed)
        seen = {t: (0, True) for t in targets if t in self.files}
        q = deque((t, 0, True) for t in seen)
        direct, transitive, uncertain = [], [], []
        outside, truncated = set(), False
        while q:
            node, depth, sure = q.popleft()
            if depth >= max_depth:
                if self.rev.get(node): truncated = True
                continue
            for e in sorted(self.rev.get(node, []), key=lambda x: (x['src'], x['line'] or 0)):
                src = e['src']
                if not ok(src): outside.add(src); continue
                path_sure = sure and e['confidence'] == 'proven'
                if src in seen:
                    if path_sure and not seen[src][1]: seen[src] = (seen[src][0], True)
                    continue
                if len(seen) >= max_nodes: truncated = True; break
                seen[src] = (depth + 1, path_sure); q.append((src, depth + 1, path_sure))
        for node, (depth, sure) in sorted(seen.items(), key=lambda x: (x[1][0], x[0])):
            if depth == 0: continue
            (direct if depth == 1 else transitive).append(node)
            if not sure: uncertain.append(node)
        affected = set(seen)
        tests = sorted({n for n in affected if is_test(n)} | {e['src'] for n in affected for e in self.tests_of.get(n, []) if ok(e['src'])})
        return {'targets': targets, 'missing': missing, 'direct': direct, 'transitive': transitive, 'uncertain': uncertain,
                'tests': tests, 'truncated': truncated, 'outside_scope': len(outside),
                'budget': {'max_depth': max_depth, 'max_nodes': max_nodes, 'visited': len(seen)}}


def select_tests(mandatory, report):
    """Mandatory QA first and complete; impact-derived tests are only added (C02-AC04)."""
    mandatory = list(mandatory or [])
    extra = [t for t in (report or {}).get('tests', []) if t not in mandatory]
    return {'tests': mandatory + extra, 'mandatory': mandatory, 'added': extra, 'mandatory_preserved': True}
