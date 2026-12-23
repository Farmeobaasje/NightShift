"""C01 — file index and symbols (Cortex). Enriches the existing heuristic code index; it does not replace it.

* Python: the standard-library `ast` parser (real spans, nested definitions, imports). No new dependency.
* JS/TS, CSS, HTML: the existing `nightshift_codeindex` regex scanner (provenance 'heuristic'), plus TS type
  declarations and import statements. Other text files are listed without symbols ('unsupported').
* Nothing is executed. Files are read only; the index lives in the NIE store (`nie_files`/`nie_symbols`/`nie_edges`).

Safety rules (C01-AC03): only files under the sandbox root; .gitignore respected (git ls-files) plus fixed excludes;
symlinks/junctions are never followed; secret-looking files, binaries and files over the size limit are skipped and
counted, never stored. A file that fails to parse gets parse_status 'error' and no symbols: an old definition is never
shown as current (C01-AC04). Unchanged files (same sha256 and parser version) are not parsed again (C01-AC02).

The index revision is content-based: 'idx-' + digest of (path, sha256) of every indexed file. Hash is the authority;
size/mtime are only a hint to skip hashing during a refresh, and every read re-hashes the file it reads (C04).
"""
from __future__ import annotations

import ast
import codecs
import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath

from .contracts import ContractError, digest
from .store import _git, revision_of

PARSER_VERSION = 'c01.1'
LIMITS = {'max_files': 20000, 'max_bytes': 1_000_000}
EXCLUDE_DIRS = {'.git', 'node_modules', '.venv', 'venv', '__pycache__', 'dist', 'build', '.nightshift', '.next', '.nuxt',
                'coverage', '.mypy_cache', '.pytest_cache', '.tox', 'intelligence-data', '.idea', '.vscode'}
SECRET_RX = re.compile(r'(^|/)(\.env(\.[\w.-]+)?|[^/]*\.(pem|key|p12|pfx|jks|keystore|kdbx)|id_(rsa|dsa|ecdsa|ed25519)[^/]*|'
                       r'[^/]*credentials?[^/]*|[^/]*secrets?(\.[\w-]+)?|[^/]*api[-_]?token[^/]*|\.npmrc|\.netrc|\.pypirc|'
                       r'[^/]*\.sqlite3?|[^/]*\.db)$', re.I)
LANGUAGES = {'.py': 'python', '.pyi': 'python', '.js': 'javascript', '.mjs': 'javascript', '.cjs': 'javascript', '.jsx': 'javascript',
             '.ts': 'typescript', '.tsx': 'typescript', '.mts': 'typescript', '.cts': 'typescript', '.css': 'css', '.scss': 'css',
             '.less': 'css', '.html': 'html', '.htm': 'html', '.vue': 'javascript', '.svelte': 'javascript', '.astro': 'javascript',
             '.json': 'json', '.md': 'markdown', '.yml': 'yaml', '.yaml': 'yaml', '.toml': 'toml', '.txt': 'text', '.sh': 'shell',
             '.ps1': 'powershell', '.bat': 'batch', '.cmd': 'batch', '.sql': 'sql', '.xml': 'xml', '.svg': 'xml'}
TS_DECL = re.compile(r'^\s*(?:export\s+)?(?:declare\s+)?(?:default\s+)?(interface|type|enum)\s+([A-Za-z_$][\w$]*)')
JS_IMPORT = re.compile(r'''(?:^|[;\n])\s*(import|export)\s+(?:type\s+)?(?:([\w$*\s{},]+?)\s+from\s+)?['"]([^'"\n]+)['"]''')
JS_REQUIRE = re.compile(r'''\brequire\(\s*['"]([^'"\n]+)['"]\s*\)''')
JS_DYNAMIC = re.compile(r'''\bimport\(\s*(?:(['"])([^'"\n]+)\1|([^)\n]{0,80}))''')
KIND = {'fn': 'function', 'class': 'class', 'method': 'method', 'def': 'function', 'media': 'media', 'rule': 'rule', 'el': 'element'}


def language(rel):
    return LANGUAGES.get(PurePosixPath(rel).suffix.lower())


def excluded(rel):
    """Reason a relative path is never indexed, or None."""
    parts = PurePosixPath(rel).parts
    if not parts or rel.startswith('/') or '..' in parts or ':' in parts[0]: return 'outside_root'
    if any(p in EXCLUDE_DIRS for p in parts[:-1]): return 'excluded_dir'
    if SECRET_RX.search(rel): return 'secret'
    return None


def _is_link(p):
    try:
        return p.is_symlink() or (hasattr(p, 'is_junction') and p.is_junction())
    except OSError:
        return True


def walk(root):
    """(relative posix paths, skipped {reason: count}). git ls-files when root is in a work tree (honours .gitignore),
    otherwise a directory walk that never follows links."""
    root = Path(root).resolve(); skipped = {}
    out = _git(root, 'ls-files', '-co', '--exclude-standard', '-z', strip=False)
    if out is not None:
        rels = sorted({x.replace('\\', '/') for x in out.split('\0') if x})
    else:
        rels = []
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            d = Path(dirpath)
            dirnames[:] = sorted(n for n in dirnames if n not in EXCLUDE_DIRS and not _is_link(d / n))
            rels += [(d / n).relative_to(root).as_posix() for n in filenames]
        rels.sort()
    keep = []
    for rel in rels:
        why = excluded(rel)
        p = root / rel
        if why is None:
            if any(_is_link(root.joinpath(*PurePosixPath(rel).parts[:i])) for i in range(1, len(PurePosixPath(rel).parts) + 1)):
                try: inside = p.resolve().is_relative_to(root)
                except OSError: inside = False
                why = 'symlink' if inside else 'symlink_escape'
            elif not p.is_file(): why = 'not_a_file'
        if why: skipped[why] = skipped.get(why, 0) + 1; continue
        keep.append(rel)
    if len(keep) > LIMITS['max_files']:
        skipped['limit'] = len(keep) - LIMITS['max_files']; keep = keep[:LIMITS['max_files']]
    return keep, skipped


def decode(data):
    """(text, encoding) or (None, 'binary')."""
    if data.startswith(codecs.BOM_UTF8): return data[3:].decode('utf-8', errors='replace'), 'utf-8-sig'
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)): return data.decode('utf-16', errors='replace'), 'utf-16'
    if b'\0' in data[:8192]: return None, 'binary'
    try: return data.decode('utf-8'), 'utf-8'
    except UnicodeDecodeError: return data.decode('latin-1'), 'latin-1?'   # labelled: a guess, not a fact


def newline_style(text):
    crlf = text.count('\r\n'); lf = text.count('\n') - crlf
    return 'crlf' if crlf and not lf else 'lf' if lf and not crlf else 'mixed' if crlf else 'none'


# ---- parser adapters: each returns {'symbols': [...], 'imports': [...], 'status': ..., 'error': ..., 'provenance': ...}

def parse_python(text):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
        line = getattr(e, 'lineno', None)
        return {'symbols': [], 'imports': [], 'status': 'error', 'provenance': 'python-ast',
                'error': f'{type(e).__name__}' + (f' line {line}' if line else '') + f': {str(getattr(e, "msg", e))[:160]}'}
    symbols, imports = [], []

    def visit(node, stack, scope_kind):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if isinstance(child, ast.ClassDef):
                    kind = 'class'
                    bases = ', '.join(ast.unparse(b) for b in child.bases)
                    sig = f'class {child.name}' + (f'({bases})' if bases else '')
                else:
                    kind = {'class': 'method', 'function': 'nested_function'}.get(scope_kind, 'function')
                    sig = ('async def ' if isinstance(child, ast.AsyncFunctionDef) else 'def ') + f'{child.name}({ast.unparse(child.args)})'
                symbols.append({'name': child.name, 'qualname': '.'.join(stack + [child.name]), 'kind': kind, 'line': child.lineno,
                                'end_line': child.end_lineno, 'signature': sig[:200]})
                visit(child, stack + [child.name], 'class' if kind == 'class' else 'function')
                continue
            if isinstance(child, ast.Import):
                for a in child.names: imports.append({'module': a.name, 'names': [], 'level': 0, 'line': child.lineno, 'kind': 'import'})
            elif isinstance(child, ast.ImportFrom):
                imports.append({'module': child.module or '', 'names': [a.name for a in child.names], 'level': child.level,
                                'line': child.lineno, 'kind': 'from'})
            elif isinstance(child, (ast.Assign, ast.AnnAssign)) and isinstance(node, ast.Module):
                targets = child.targets if isinstance(child, ast.Assign) else [child.target]
                for t in targets:
                    if isinstance(t, ast.Name):
                        symbols.append({'name': t.id, 'qualname': t.id, 'kind': 'variable', 'line': child.lineno,
                                        'end_line': child.end_lineno, 'signature': None})
            elif isinstance(child, ast.Call):
                f = child.func
                name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ''
                if name in ('import_module', '__import__'):
                    arg = child.args[0] if child.args else None
                    lit = arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None
                    imports.append({'module': lit or '', 'names': [], 'level': 0, 'line': child.lineno, 'kind': 'dynamic'})
            visit(child, stack, scope_kind)

    try:
        visit(tree, [], 'module')
    except RecursionError:
        return {'symbols': [], 'imports': [], 'status': 'error', 'provenance': 'python-ast', 'error': 'RecursionError: nesting too deep'}
    return {'symbols': symbols, 'imports': imports, 'status': 'ok', 'error': None, 'provenance': 'python-ast'}


def _js_names(clause):
    if not clause: return []
    m = re.search(r'\{([^}]*)\}', clause); names = []
    if m:
        for part in m.group(1).split(','):
            part = part.strip().split(' as ')[0].strip().removeprefix('type ').strip()
            if part: names.append(part)
    head = clause.split('{')[0].strip().rstrip(',').strip()
    if head and not head.startswith('*'): names.insert(0, 'default')
    if '*' in clause: names.append('*')
    return names


def parse_js(text, rel):
    import nightshift_codeindex as ci
    raw = ci.symbols(text, rel)
    symbols = []; classes = []
    for line, kind, name, end in raw:
        if kind == 'on': continue
        k = KIND.get(kind, kind)
        if k == 'class': classes.append((line, end or line, name))
        owner = next((c[2] for c in classes if k == 'method' and c[0] < line <= c[1]), None)
        symbols.append({'name': name, 'qualname': f'{owner}.{name}' if owner else name, 'kind': k, 'line': line, 'end_line': end, 'signature': None})
    lines = text.splitlines()
    for n, s in enumerate(lines, 1):
        m = TS_DECL.match(s)
        if m: symbols.append({'name': m.group(2), 'qualname': m.group(2), 'kind': m.group(1), 'line': n, 'end_line': None, 'signature': s.strip()[:200]})
    symbols.sort(key=lambda x: x['line'])
    line_of = lambda pos: text.count('\n', 0, pos) + 1
    imports = []
    for m in JS_IMPORT.finditer(text):
        imports.append({'module': m.group(3), 'names': _js_names(m.group(2)), 'level': 0, 'line': line_of(m.start(3)),
                        'kind': 'reexport' if m.group(1) == 'export' else 'import'})
    for m in JS_REQUIRE.finditer(text):
        imports.append({'module': m.group(1), 'names': [], 'level': 0, 'line': line_of(m.start()), 'kind': 'require'})
    for m in JS_DYNAMIC.finditer(text):
        imports.append({'module': m.group(2) or '', 'names': [], 'level': 0, 'line': line_of(m.start()), 'kind': 'dynamic'})
    imports.sort(key=lambda x: x['line'])
    return {'symbols': symbols, 'imports': imports, 'status': 'heuristic', 'error': None, 'provenance': 'codeindex-regex'}


def parse_other(text, rel):
    import nightshift_codeindex as ci
    if ci.family(rel) in ('css', 'html'):
        syms = [{'name': n, 'qualname': n, 'kind': KIND.get(k, k), 'line': l, 'end_line': e, 'signature': None} for l, k, n, e in ci.symbols(text, rel)]
        return {'symbols': syms, 'imports': [], 'status': 'heuristic', 'error': None, 'provenance': 'codeindex-regex'}
    return {'symbols': [], 'imports': [], 'status': 'unsupported', 'error': None, 'provenance': 'none'}


def parse(text, rel):
    lang = language(rel)
    try:
        if lang == 'python': return parse_python(text)
        if lang in ('javascript', 'typescript'): return parse_js(text, rel)
        return parse_other(text, rel)
    except Exception as e:   # an adapter bug must never crash indexing (C01-AC04, C04 fallback)
        return {'symbols': [], 'imports': [], 'status': 'error', 'error': f'adapter {type(e).__name__}: {str(e)[:120]}', 'provenance': 'adapter'}


def symbol_id(rel, qualname, kind, occurrence):
    """Stable across revisions while path, qualified name and kind stay the same; rows are bound to their revision."""
    return 'sym-' + hashlib.sha256(f'{rel}\0{qualname}\0{kind}\0{occurrence}'.encode()).hexdigest()[:20]


def sha256_file(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class Index:
    """Cortex index of one sandbox root, stored in one ProjectScope."""

    def __init__(self, scope, root, limits=None):
        self.scope = scope; self.root = Path(root).resolve(); self.limits = dict(LIMITS, **(limits or {}))
        self.revision = None; self._stat = {}; self.last_stats = None

    # ---- build ----
    def _scan(self):
        rels, skipped = walk(self.root)
        files = {}
        for rel in rels:
            p = self.root / rel
            try:
                st = p.stat()
                if st.st_size > self.limits['max_bytes']: skipped['too_large'] = skipped.get('too_large', 0) + 1; continue
                hint = self._stat.get(rel)
                if hint and hint[:2] == (st.st_size, st.st_mtime_ns): files[rel] = (hint[2], None, st); continue
                data = p.read_bytes()
            except OSError:
                skipped['unreadable'] = skipped.get('unreadable', 0) + 1; continue
            if b'\0' in data[:8192] and not data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
                skipped['binary'] = skipped.get('binary', 0) + 1; continue
            files[rel] = (hashlib.sha256(data).hexdigest(), data, st)
        return files, skipped

    def tree_revision(self, files):
        return 'idx-' + digest(sorted([rel, v[0]] for rel, v in files.items()))[:24]

    def build(self, force=False):
        """Index the root. Unchanged files reuse their stored parse (same sha256 + parser version)."""
        files, skipped = self._scan()
        revision = self.tree_revision(files)
        state = self.scope.index_state()
        prev = {}
        if state and not force and state['root'] == str(self.root):
            prev = {f['path']: f for f in self.scope.files(state['revision'])}
        stats = {'files': 0, 'parsed': 0, 'reused': 0, 'parse_errors': 0, 'heuristic': 0, 'unsupported': 0, 'skipped': skipped,
                 'symbols': 0, 'parser_version': PARSER_VERSION}
        rows, payloads = [], {}
        for rel in sorted(files):
            sha, data, st = files[rel]
            old = prev.get(rel)
            payload = None
            if old and old['sha256'] == sha and old.get('payload'):
                try:
                    payload = json.loads(old['payload'])
                    if payload.get('v') != PARSER_VERSION: payload = None
                except ValueError:
                    payload = None
            if payload is not None:
                stats['reused'] += 1; enc = old.get('encoding')
            else:
                if data is None:
                    try: data = (self.root / rel).read_bytes()
                    except OSError: skipped['unreadable'] = skipped.get('unreadable', 0) + 1; continue
                    if hashlib.sha256(data).hexdigest() != sha:   # changed between stat and read: hash wins, rehash
                        sha = hashlib.sha256(data).hexdigest()
                text, enc = decode(data)
                if text is None: skipped['binary'] = skipped.get('binary', 0) + 1; continue
                result = parse(text, rel)
                payload = {'v': PARSER_VERSION, 'lines': text.count('\n') + (0 if text.endswith('\n') or not text else 1),
                           'newline': newline_style(text), **result}
                stats['parsed'] += 1
            self._stat[rel] = (st.st_size, st.st_mtime_ns, sha)
            status = payload['status']
            stats['parse_errors'] += status == 'error'; stats['heuristic'] += status == 'heuristic'; stats['unsupported'] += status == 'unsupported'
            payloads[rel] = payload
            rows.append({'path': rel, 'sha256': sha, 'language': language(rel), 'encoding': enc, 'size': st.st_size,
                         'parse_status': status, 'parse_error': payload.get('error'), 'provenance': payload.get('provenance'),
                         'payload': json.dumps(payload, ensure_ascii=False, separators=(',', ':'))})
        revision = 'idx-' + digest(sorted([r['path'], r['sha256']] for r in rows))[:24]
        symbols = []
        for rel, payload in payloads.items():
            seen = {}
            for s in payload['symbols']:
                key = (s['qualname'], s['kind']); seen[key] = seen.get(key, 0) + 1
                symbols.append(dict(s, path=rel, symbol_id=symbol_id(rel, s['qualname'], s['kind'], seen[key] - 1), provenance=payload['provenance']))
        from . import graph
        edges = graph.resolve(self.root, payloads)
        stats.update(files=len(rows), symbols=len(symbols), edges=len(edges),
                     uncertain_edges=sum(1 for e in edges if e['confidence'] != 'proven'))
        git = revision_of(self.root) if (self.root / '.git').exists() else None
        stats['commit'] = git and git.get('commit_id')
        self.scope.replace_graph(revision, rows, symbols, edges, root=self.root, stats=stats)
        self.revision = revision; self.last_stats = stats
        return stats

    def current(self):
        """The current index revision; rebuilds incrementally when any file changed (hash decides, stat is a hint)."""
        files, _ = self._scan()
        rev = self.tree_revision(files)
        state = self.scope.index_state()
        if not state or state['revision'] != rev or state['root'] != str(self.root): self.build()
        else: self.revision = rev
        return self.revision

    # ---- lookup ----
    def find_symbol(self, name, revision=None):
        rev = revision or self.current()
        rows = self.scope.symbols(rev, name=name) or self.scope.symbols(rev, qualname=name)
        shas = {}
        for r in rows:
            if r['path'] not in shas: shas[r['path']] = (self.scope.files(rev, r['path']) or [{}])[0].get('sha256')
            r['revision'] = rev; r['sha256'] = shas[r['path']]
        return rows

    def file_info(self, rel, revision=None):
        rev = revision or self.current()
        rows = self.scope.files(rev, rel)
        if not rows: return None
        f = dict(rows[0]); payload = json.loads(f.pop('payload') or '{}')
        f.update(revision=rev, lines=payload.get('lines'), newline=payload.get('newline'), imports=payload.get('imports', []))
        return f

    def project_map(self, limit=12000, revision=None):
        """Compact map: one line per file (language, lines, status) with its top-level definitions."""
        rev = revision or self.current()
        lines = []
        for f in self.scope.files(rev):
            payload = json.loads(f['payload'] or '{}')
            head = f"{f['path']} ({f['language'] or 'other'}, {payload.get('lines', '?')} lines"
            if f['parse_status'] == 'error': head += f", PARSE ERROR: {f['parse_error']}; no symbols shown"
            elif f['parse_status'] == 'heuristic': head += ', heuristic'
            head += ')'
            top = [s for s in payload.get('symbols', []) if '.' not in s['qualname'] and s['kind'] != 'variable']
            if top: head += ': ' + ', '.join(f"{s['name']}@{s['line']}" for s in top[:12]) + (' …' if len(top) > 12 else '')
            lines.append(head)
        text = '\n'.join(lines)
        return text if len(text) <= limit else text[:limit] + '\n… (map truncated; use find_symbol)'

