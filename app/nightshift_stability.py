"""Stability update (owner 18-12, after run 20261217-230132): small rules of the controller, no new architecture.

- future_checks / scope_qa: the reviewer never sees results of checks that only later sessions ask for.
- blind / source_context: a Codex login that cannot read the project gets the current source from Night Shift instead.
- blocked_steps: a work order may not plan changes to protected files.
- compile_command / compile_errors: a targeted compile after a microtask (Gradle projects).
- EditStall: edits that change nothing on the same file end the cycle early.
- CommandMemo: the same build or test command on unchanged source is answered from memory.
Standard library only, no side effects: nightshift.py does the work.
"""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

BROKEN_LIMIT = 3               # broken builds in a row before the files go back to the last working build
STALL_NOTICE, STALL_STOP = 3, 5


# ---------------------------------------------------------------- reviewer: only this session
def check_ids(criteria):
    import nightshift_sessions as sess
    return {c['id'] for c in sess.parse_criteria([x for x in criteria or [] if isinstance(x, str)]) if c.get('type') == 'check'}


def future_checks(defs, session):
    """Check ids that no session up to and including this one asks for, but a later one does."""
    defs = [d for d in defs or [] if isinstance(d, dict)]
    pos = next((k for k, d in enumerate(defs) if (session.get('id') and d.get('id') == session.get('id')) or (not session.get('id') and d.get('name') == session.get('name'))), None)
    if pos is None: return set()
    seen = check_ids(session.get('criteria')).union(*(check_ids(d.get('criteria')) for d in defs[:pos + 1]))
    return set().union(*(check_ids(d.get('criteria')) for d in defs[pos + 1:]), set()) - seen - {'build', 'acceptance'}


def scope_qa(qa, future):
    """A copy of the verification without the checks of later sessions: no result, no error line, no log line."""
    future = set(future) & set(qa.get('checks') or {})
    if not future: return qa
    gone = {str(x).strip() for f in future for x in (qa['checks'][f].get('error_lines') or []) if str(x).strip()}
    word = re.compile(r'\b(?:' + '|'.join(map(re.escape, sorted(future))) + r')\b', re.I); bad = re.compile(r'fail|error|assert|not satisfied|exit [1-9]', re.I)
    drop = lambda s: s.strip() in gone or bool(word.search(s) and bad.search(s))
    errors = [e for e in qa.get('errors') or [] if not re.match(r'(?:' + '|'.join(map(re.escape, sorted(future))) + r')\s*:', str(e))]
    checks = {k: v for k, v in qa['checks'].items() if k not in future}
    tail = '\n'.join(x for x in str(qa.get('log_tail') or '').splitlines() if not drop(x))
    return dict(qa, checks=checks, errors=errors, log_tail=tail, later_sessions=sorted(future),
                ok=bool(qa.get('build_ok')) and not errors and all(v.get('ok') or v.get('skipped') for v in checks.values()))


def later_file(rel, future):
    """A locked acceptance file that belongs to a check of a later session (FoldOwnerTest.kt for "fold")."""
    name = PurePosixPath(rel).stem.lower()
    return rel.startswith('acceptance/') and any(re.search(rf'(?<![a-z]){re.escape(f.lower())}', name) for f in future)


def judge_focus(session, files, read=None):
    """The files a reviewer of this session needs, most relevant first. 18-12 run 20261217-230132: files went in by alphabet with all
    tests first, the budget ran out, and S06 (saves) was judged without SaveStore.kt, S02 and S05 without SessionController.kt."""
    from fnmatch import fnmatch
    pats = [str(p) for p in session.get('files') or []]; crit = ' '.join(map(str, session.get('criteria') or [])) + ' ' + str(session.get('name') or ''); goal = str(session.get('goal') or '')
    words = lambda s: set(re.findall(r'[a-z0-9]{3,}', re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', s).lower())); near = lambda w, pool: any(w == x or (len(w) >= 4 and len(x) >= 4 and (x.startswith(w) or w.startswith(x))) for x in pool)
    cw, gw = words(crit), words(goal); literal, prod, tests, rest = [], [], [], []
    for f in files:
        if f.startswith('acceptance/') or PurePosixPath(f).suffix.lower() not in (*NATIVE, *KOTLIN, *JAVA, '.py', '.js', '.mjs', '.ts', '.tsx', '.jsx', '.go', '.rs', '.cs', '.swift', '.vue', '.svelte', '.astro', '.md', '.kts', '.gradle', '.txt'): continue
        if f in pats: literal.append(f); continue
        if not any(('*' in p) and (fnmatch(f, p) or (p.endswith('/**') and f.startswith(p[:-2]))) for p in pats): continue
        stem = PurePosixPath(f).stem; test = bool(re.search(r'(^|/)(tests?|__tests__|spec|androidTest)/|[._](?:test|spec)\.', f)); base = re.sub(r'Test$', '', stem) if test else stem
        mention = lambda s: bool(re.search(rf'(?<![\w]){re.escape(base)}(?![\w])', s))
        toks = words(base) - {'test', 'main', 'activity', 'view', 'game'}
        score = 6 * mention(crit) + 3 * mention(goal) + 2 * sum(near(w, cw) for w in toks) + sum(near(w, gw) for w in toks)
        (tests if test else prod if score > 0 else rest).append((-score, f))
    top = [PurePosixPath(f).stem for _, f in sorted(prod)[:4]]   # who uses the code the criterion is about belongs to the evidence
    users = [x for x in rest if read and top and re.search(r'\b(?:' + '|'.join(map(re.escape, top)) + r')\b', read(x[1]) or '')]
    prod += [(0, f) for _, f in users]; rest = [x for x in rest if x not in users]
    return tuple(literal + [f for _, f in sorted(prod)] + [f for s, f in sorted(tests) if s < 0] + [f for _, f in sorted(rest)])


# ---------------------------------------------------------------- Codex: can it read the project?
BLIND_RE = re.compile(r'approval request failed|goedkeurings\w*[^\n]{0,120}?(?:blokkeer|geblokkeerd|weiger|geweigerd|faal)|(?:read|lees)\w*[^.]{0,60}(?:was|were|is|zijn|werd|werden) (?:denied|blocked|rejected|geweigerd|geblokkeerd)', re.I)


def blind(text):
    """The answer itself says that reading the local files was refused."""
    return bool(BLIND_RE.search(str(text or '')))


def source_context(base, files, text, first=(), limit=60000, per_file=16000):
    """Current source for a Codex that cannot read: the session's own files first, then files named in goal, errors and notes."""
    base = Path(base); files = list(files); low = str(text or '')
    wanted = [f for f in dict.fromkeys(first) if f in set(files)]
    wanted += [f for f in files if f not in wanted and (f in low or (len(PurePosixPath(f).name) > 5 and re.search(rf'(?<![\w.-]){re.escape(PurePosixPath(f).name)}(?![\w-])', low)))]
    out, used, left = [], 0, []
    for rel in wanted:
        try: lines = (base / rel).read_text(encoding='utf-8').splitlines()
        except (OSError, UnicodeDecodeError): continue
        room = min(per_file, limit - used)
        if room < 400: left.append(rel); continue
        body = ''; last = 0
        for n, l in enumerate(lines, 1):
            row = f'{n}: {l}\n'
            if len(body) + len(row) > room: break
            body += row; last = n
        out.append(f'--- {rel} lines 1-{last} of {len(lines)} ---\n{body}'); used += len(body)
    if not out: return ''
    return ('\n\nCURRENT SOURCE (copied from disk by Night Shift right now; your own file access does not work in this login, so do NOT try '
            'commands and do NOT report missing access: plan from this text and use its line numbers):\n' + '\n'.join(out)
            + (('\nNot included: ' + ', '.join(left[:20])) if left else '') + '\nALL PROJECT FILES:\n' + '\n'.join(files)[:6000])


# ---------------------------------------------------------------- work order preflight
def step_files(step):
    raw = [x.strip() for x in str(step.get('file') or '').split(',')] + [f for f in step.get('files') or [] if isinstance(f, str)]
    return [x.replace('\\', '/').removeprefix('./') for x in raw if x]


def blocked_steps(order, is_blocked):
    """[(step number, [protected files])] of the steps that plan to change a protected file."""
    out = []
    for n, s in enumerate((order or {}).get('steps') or [], 1):
        if isinstance(s, dict) and (hit := [f for f in step_files(s) if is_blocked(f)]): out.append((n, hit))
    return out


def without_steps(order, numbers):
    """The order without these steps; "after" references are renumbered, references to a removed step disappear."""
    keep = [(n, s) for n, s in enumerate(order.get('steps') or [], 1) if n not in set(numbers)]; new = {n: k for k, (n, _) in enumerate(keep, 1)}
    steps = []
    for _, s in keep:
        if isinstance(s, dict) and s.get('after'):
            after = s['after'] if isinstance(s['after'], list) else [s['after']]
            s = dict(s, after=[new[int(a)] for a in after if str(a).isdigit() and int(a) in new])
        steps.append(s)
    return dict(order, steps=steps)


# ---------------------------------------------------------------- targeted compile per microtask
NATIVE = ('.c', '.cc', '.cpp', '.cxx', '.h', '.hpp'); KOTLIN = ('.kt',); JAVA = ('.java',)


def compile_command(build, files, names=None, eco=None, tools=None):
    """The Gradle build narrowed to what changed (compileDebugKotlin, externalNativeBuildDebug), or ''."""
    m = re.search(r'(\S*:)assemble([A-Z]\w*)', str(build or ''))
    if not m or 'gradle' not in build:
        import nightshift_resolver as resolver
        return resolver.compile_files(resolver.ecosystem({'build': {'command': build}}, files), files) if eco is None else resolver.compile_files(eco, files, tools)
    own = [f for f in files if re.search(r'(?:^|/)src/test[A-Za-z]*/', f) and f.endswith(('.kt', '.java'))]; files = [f for f in files if f not in own]
    ext = {PurePosixPath(f).suffix.lower() for f in files}; changed = {PurePosixPath(f).name for f in files}; v = m.group(2); tasks = []   # names: the tasks this project really has
    if own: tasks.append(m.group(1) + next((x for x in (f'compile{v}UnitTestSources', f'compile{v}UnitTestKotlin', f'compile{v}UnitTestJavaWithJavac') if not names or x in names), f'compile{v}UnitTestSources'))   # 18-12: a broken test file counted as "compiles", because only the app was compiled
    if ext & set(KOTLIN): tasks.append(f'{m.group(1)}compile{v}Kotlin')
    if ext & set(JAVA): tasks.append(f'{m.group(1)}compile{v}JavaWithJavac')
    if ext & set(NATIVE) or 'CMakeLists.txt' in changed: tasks.append(f'{m.group(1)}externalNativeBuild{v}')
    return build[:m.start()] + ' '.join(tasks) + build[m.end():] if tasks else ''


def compile_errors(output, limit=6):
    """Compiler error lines (Kotlin, Java, clang, linker), without duplicates."""
    rows = [re.sub(r'^\s*(?:C/C\+\+:\s*)?', '', l).strip() for l in str(output or '').splitlines()
            if re.search(r'^\s*e: |: error: |error: undefined symbol|:\d+: error\b', l)]
    return [r[:260] for r in dict.fromkeys(rows)][:limit]


# ---------------------------------------------------------------- tests of a microtask through the project's own checks
def project_checks(test, profile, own=()):
    """Check ids of the project profile that prove this acceptance test: 'check save', SaveOwnerTest.kt -> save; another locked
    acceptance file (probe.cpp, gate.py, fixtures.py) -> the checks of the session itself. [] when the profile has none."""
    ids = [str(t.get('id')) for t in (profile or {}).get('tests') or [] if t.get('id') and t.get('command')]
    name = str(test or '').strip(); bare = name[6:].strip() if name.startswith('check ') else name
    if bare in ids: return [bare]
    if not name.startswith('acceptance/'): return []
    hit = [i for i in ids if later_file(name, [i])]
    return hit or [i for i in ids if i in set(own)]


def project_test(test, profile, own=(), names=None, eco=None, tools=None):
    """The command that proves this test in this project (Gradle/JUnit class, or build plus the profile's checks), or ''."""
    build = str(((profile or {}).get('build') or {}).get('command') or ''); p = PurePosixPath(str(test or ''))
    m = re.search(r'(\S*:)assemble([A-Z]\w*)', build)
    if str(test or '').strip() == 'check testcompile':
        import nightshift_integrity; return nightshift_integrity.compile_tests_command(build, names, eco or '', tools)
    if m and 'gradle' in build and p.suffix in ('.kt', '.java') and '/src/test/' in '/' + p.as_posix():
        return build[:m.start()] + f"{m.group(1)}test{m.group(2)}UnitTest --tests '*{p.stem}'" + build[m.end():]
    import nightshift_resolver as resolver
    kind = eco or resolver.ecosystem(profile, [p.as_posix()])
    if kind not in ('', 'gradle', 'python', 'node') and resolver.TEST_FILE.search(p.as_posix()) and not p.as_posix().startswith('acceptance/') and p.suffix.lower() in resolver.ECO[kind]['ext'] and (one := resolver.test_one(kind, build, p.as_posix(), tools)): return one
    ids = project_checks(test, profile, own)
    cmds = [str(t['command']) for t in (profile or {}).get('tests') or [] if t.get('id') in ids]
    return ' && '.join(([build] if build else []) + cmds) if cmds else ''


def still_unproven(items, checks, profile, own=()):
    """Unproven microtask tests that the project's own final checks have not proven either (18-12: fixtures.py is a generator, not a
    pytest file, and would have kept S06 open at 6/6)."""
    def proven(u):
        ids = project_checks(u.get('test'), profile, own); return bool(ids) and all(((checks or {}).get(i) or {}).get('ok') is True for i in ids)
    return [u for u in items or [] if not proven(u)]


# ---------------------------------------------------------------- repetition
class EditStall:
    """Edits that fail or change nothing on the same file, since any file last really changed."""
    def __init__(self): self.n = {}

    def observe(self, files, effective):
        """'' | 'notice' | 'stop' after one mutating action."""
        out = ''
        if effective: self.n.clear(); return out
        for f in files:
            self.n[f] = self.n.get(f, 0) + 1
            if self.n[f] >= STALL_STOP: out = 'stop'
            elif self.n[f] == STALL_NOTICE and not out: out = 'notice'
        return out


BUILDISH = re.compile(r'\b(?:gradlew?|cmake|ninja|ctest|make|msbuild|mvn|tsc)\b|\b(?:npm|pnpm|yarn) (?:run )?(?:build|test)\b|\b(?:cargo|go|dotnet) (?:build|test|check)\b|\bpytest\b|\bnode --test\b|acceptance/', re.I)


def canonical(cmd):
    from nightshift_focus import canonical as same
    return same(cmd)


class CommandMemo:
    """The last build/test command with its result. Reused only when the command, the source and the sandbox are the same and no
    other command ran in between (that could have produced new files)."""
    def __init__(self): self.key = self.result = None; self.saved = 0

    def get(self, cmd, state):
        if self.key != (canonical(cmd), state): return None   # 18-12: "--console=plain" made it look like another command
        self.saved += 1; return self.result

    def put(self, cmd, state, result):
        ok = BUILDISH.search(cmd) and re.match(r'exit [01]\b', str(result)) and state
        self.key, self.result = ((canonical(cmd), state), result) if ok else (None, None)


def source_state(snapshot, sandbox):
    """Fingerprint of the source without build output."""
    rows = sorted((k, v) for k, v in snapshot.items() if not re.search(r'(^|/)(?:\.gradle|\.cxx|build|out|target|coverage|\.nightshift)/', k))
    return (sandbox, hash(tuple(rows)))
