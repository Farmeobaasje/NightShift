"""Command, symbol and dependency resolver (owner 18-12): generic, one table per ecosystem instead of rules for one language.

- Command Resolver: which build/test tasks this project really has, and the right command for a purpose. The model does not guess.
- Symbol Resolver: where a class or function is defined, whatever the file is called.
- Dependency Awareness: a name that only a later session builds is not an error of this session.
- Failure Classifier: an invalid command, missing tool or timeout is something else than a compile error or a failing test.
Standard library only. Nothing here runs a command; nightshift.py does that.
"""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path, PurePosixPath

TEST_FILE = re.compile(r'(?:^|/)(?:src/(?:test|androidTest|commonTest|jvmTest)[A-Za-z]*|tests?|__tests__|specs?)/|(?:^|/)test_[^/]+\.py$|_test\.(?:py|go|rs|cc|cpp)$|\.(?:test|spec)\.[cm]?[jt]sx?$|[a-z0-9]Tests?\.(?:kt|java|cs)$')

# tests: compile the tests without running them, first that exists. one: run the tests of one file. compile: check changed files.
# error: lines that report a compile error. ext: source files. isolates: the runner already keeps broken files apart.
ECO = {
    'gradle': dict(ext=('.kt', '.java'), error=r'^e: |: error: '),
    'maven': dict(ext=('.java', '.kt'), tests='mvn -o -q test-compile', one="mvn -o -q test -Dtest='{stem}'", compile='mvn -o -q test-compile', error=r'^\[ERROR\] /|: error: '),
    'cargo': dict(ext=('.rs',), tests='cargo test --offline --no-run', one='cargo test --offline --test {stem}', compile='cargo check --offline --tests', error=r'^error|^ +--> '),
    'go': dict(ext=('.go',), tests="go test -run '^$' ./...", one='go test ./{dir}', compile='go vet ./{dir}', error=r'\.go:[0-9]+:[0-9]+'),
    'python': dict(ext=('.py',), tests='{python} -m pytest --collect-only -q', one='{python} -m pytest -q -x {file}', compile='{python} -m py_compile {files}', error=r'^ERROR |^E  |^  File |^SyntaxError'),
    'dotnet': dict(ext=('.cs',), tests='dotnet build --no-restore -nologo -clp:ErrorsOnly', one="dotnet test --no-restore -nologo --filter 'FullyQualifiedName~{stem}'", compile='dotnet build --no-restore -nologo -clp:ErrorsOnly', error=r': error [A-Z]+[0-9]+'),
    'node': dict(ext=('.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx'), one='node --test {file}', error=r'error TS[0-9]+|SyntaxError', isolates=True),
    'cmake': dict(ext=('.c', '.cc', '.cpp', '.cxx', '.h', '.hpp'), error=r': (?:fatal )?error: |undefined (?:symbol|reference)'),
    'make': dict(ext=('.c', '.cc', '.cpp', '.cxx', '.h', '.hpp'), error=r': (?:fatal )?error: |undefined (?:symbol|reference)'),
}
WORD = (('gradle', r'\bgradlew?\b'), ('maven', r'\bmvnw?\b'), ('cargo', r'\bcargo\b'), ('dotnet', r'\bdotnet\b'), ('go', r'\bgo (?:build|test|vet)\b'), ('python', r'\bpytest\b|\bunittest\b|\bpython3? -m\b'),
        ('node', r'\b(?:npm|pnpm|yarn|npx|node|tsc|vite)\b'), ('cmake', r'\b(?:cmake|ctest)\b'), ('make', r'\bmake\b'))


def ecosystem(profile, files=()):
    """The build system of this project: from the profile's commands, else from its manifest files."""
    p = profile or {}; cmds = [str((p.get('build') or {}).get('command') or '')] + [str(t.get('command') or '') for t in p.get('tests') or []]
    for c in cmds:
        for name, rx in WORD:
            if re.search(rx, c): return name
    have = {PurePosixPath(f).name for f in files}
    for name, marks in (('gradle', ('settings.gradle.kts', 'settings.gradle', 'build.gradle.kts', 'build.gradle')), ('cargo', ('Cargo.toml',)), ('go', ('go.mod',)), ('maven', ('pom.xml',)), ('node', ('package.json',)),
                        ('python', ('pyproject.toml', 'setup.py', 'requirements.txt')), ('cmake', ('CMakeLists.txt',)), ('make', ('Makefile',))):
        if have & set(marks): return name
    return 'dotnet' if any(f.endswith(('.csproj', '.sln')) for f in files) else ''


# ---------------------------------------------------------------- Command Resolver
def inventory_command(eco, build):
    """The command that lists what can be run, or '' when the manifest files already say it."""
    if eco == 'gradle':
        m = re.search(r'(\S*gradlew?)((?:\s+--?[\w-]+(?:=\S+)?)*)', str(build)); mod = re.search(r'\s(:[\w:-]+:)\w+', str(build))
        return (f'{m.group(1)}{m.group(2)} {mod.group(1) if mod else ""}tasks --all -q 2>/dev/null | grep -Eo "^[A-Za-z][A-Za-z0-9_-]+" | grep -E "[Cc]ompile|[Tt]est|[Aa]ssemble|[Ll]int|[Bb]uild|[Cc]lasses|[Cc]heck|[Cc]lean|[Rr]un|[Kk]tlint|[Dd]etekt" | sort -u | tr "\\n" " "') if m else ''
    return 'cmake --build build --target help' if eco == 'cmake' else ''


def parse_inventory(eco, text, read=lambda f: ''):
    """Set of task, script or target names."""
    if eco == 'gradle': return {w for w in str(text or '').split() if re.fullmatch(r'[a-z][\w-]*', w)}
    if eco == 'node':
        try: return set((json.loads(read('package.json') or '{}').get('scripts') or {}))
        except (ValueError, AttributeError): return set()
    if eco == 'make': return set(re.findall(r'(?m)^([A-Za-z][\w.-]*)\s*:(?!=)', read('Makefile') or ''))
    if eco == 'cmake': return set(re.findall(r'(?m)^\.\.\. ([\w.+-]+)', str(text or '')))
    return set()


def _gradle(build, task):
    m = re.search(r'(\S*:)?assemble([A-Z]\w*)?|(\S*:)?(?:build|classes|jar)\b', str(build))
    return build[:m.start()] + (m.group(1) or m.group(3) or '') + task + build[m.end():] if m else ''


def compile_tests(eco, build, names=None, tools=None):
    """The command that only compiles the tests of this project, chosen from the tasks that exist; '' when there is none."""
    if eco == 'gradle':
        m = re.search(r'assemble([A-Z]\w*)', str(build)); v = m.group(1) if m else ''
        options = ([f'compile{v}UnitTestSources', f'compile{v}UnitTestKotlin', f'compile{v}UnitTestJavaWithJavac'] if v else []) + ['testClasses', 'compileTestKotlin', 'compileTestJava']
        task = next((t for t in options if t in names), '') if names else options[0]
        return _gradle(build, task) if task else ''
    return _fill(ECO.get(eco, {}).get('tests') or '', [], tools)


def _fill(cmd, files, tools=None):
    if not cmd: return ''
    f = files[0] if files else ''; d = PurePosixPath(f).parent.as_posix() if f else '...'
    return cmd.format(file=f, files=' '.join(files), stem=PurePosixPath(f).stem, dir=d if d != '.' else '.', python='python' if (tools or {}).get('python') is not False else 'python3')


def test_one(eco, build, rel, tools=None):
    """The command that runs the tests of one file."""
    if eco == 'gradle':
        m = re.search(r'assemble([A-Z]\w*)', str(build)); task = f'test{m.group(1)}UnitTest' if m else 'test'
        return _gradle(build, f"{task} --tests '*{PurePosixPath(rel).stem}'")
    return _fill(ECO.get(eco, {}).get('one') or '', [rel], tools)


def compile_files(eco, files, tools=None):
    """A quick compile of what changed, for ecosystems with a checker of their own."""
    mine = [f for f in files if PurePosixPath(f).suffix.lower() in ECO.get(eco, {}).get('ext', ())]
    return _fill(ECO.get(eco, {}).get('compile') or '', mine, tools) if mine else ''


def correct(cmd, eco, names):
    """(command to run, note). An unknown task or script with one clear counterpart is corrected; otherwise the command is refused with the
    names that do exist. Unknown territory is left alone."""
    if not names: return cmd, ''
    if eco == 'gradle':
        if not re.search(r'\bgradlew?\b', cmd) or re.search(r'[;&|]', cmd.split('gradle', 1)[1].split('2>')[0]): return cmd, ''
        words = re.split(r'\s+', cmd.split('gradle', 1)[1].strip()); asked = []; skip = False
        for w in words:
            if skip: skip = False; continue
            if w in ('--tests', '-p', '-x', '-b', '-c', '-I', '--exclude-task', '--init-script'): skip = True; continue
            if w.startswith(('-', "'", '"')) or not re.fullmatch(r'[:\w-]+', w) or w == 'w': continue
            asked.append(w)
    elif eco == 'node': asked = re.findall(r'\b(?:npm|pnpm|yarn) run ([\w:.-]+)', cmd)
    elif eco == 'make': asked = re.findall(r'(?:^|&&\s*|;\s*)make ([A-Za-z][\w.-]*)(?=\s|$)', cmd)
    elif eco == 'cmake': asked = re.findall(r'--target ([\w.+-]+)', cmd)
    else: return cmd, ''
    for w in asked:
        t = w.split(':')[-1] if eco == 'gradle' else w
        if t in names or (eco == 'gradle' and (len([n for n in names if _abbrev(t, n)]) == 1 or t in ('tasks', 'help', 'dependencies', 'properties', 'projects', 'clean', 'build'))): continue
        near = difflib.get_close_matches(t, sorted(names), 6, 0.72); best = [n for n in near if n.lower() == t.lower() or n.startswith(t)]
        pick = best[0] if len(best) == 1 else near[0] if len(near) == 1 else ''
        if not pick: raise ValueError(f'INVALID_COMMAND: "{w}" does not exist in this project, so nothing was run. This says nothing about the code. ' + ('Existing names that look like it: ' + ', '.join(near) if near else 'Existing: ' + ', '.join(sorted(names)[:25])) + '.')
        new = w[:len(w) - len(t)] + pick
        return re.sub(rf'(?<![\w:-]){re.escape(w)}(?![\w:-])', new, cmd, count=1), f'COMMAND CORRECTED by the controller: {w} does not exist, {new} does.'
    return cmd, ''


def _abbrev(short, name):
    parts = re.findall(r'[A-Z][a-z0-9]*|[a-z0-9]+', short); rest = re.findall(r'[A-Z][a-z0-9]*|[a-z0-9]+', name)
    return len(parts) == len(rest) and all(r.lower().startswith(p.lower()) for p, r in zip(parts, rest))


# ---------------------------------------------------------------- Failure Classifier
INVALID = re.compile(r"Cannot locate tasks|Task '[^']*' not found|Cannot find a task|Task .{0,80} is ambiguous|Missing script:|no such (?:command|subcommand)|No rule to make target|unknown target|Unknown command(?!-line option '--tests)|"
                     r"unrecognized (?:arguments|option)|Unknown command-line option|invalid choice|MSB1009|unknown flag|no such option", re.I)
MISSING = re.compile(r"(?:^|: )(?:\d+: )?([\w./+-]+): (?:command )?not found$|No module named '?([\w.]+)|Cannot find module '([^']+)'|Could not resolve ([\w.:-]+)|SDK location not found|No such file or directory: '([^']+)'", re.M)
RAN = re.compile(r'\d+ tests? completed|\w+ > .* FAILED|test result: FAILED|--- FAIL:|=+ .*\d+ failed|Failed:\s+[1-9]|# fail [1-9]|tests failed out of|AssertionError|assertion .*failed', re.I)
COMPILE = re.compile(r'^e: |: (?:fatal )?error: |^error(?:\[E\d+\])?: |error TS\d+|: error [A-Z]+\d+|SyntaxError|\[build failed\]|\[setup failed\]|errors? during collection|\.go:\d+:\d+: ', re.M)


def classify(rc, text):
    """INVALID_COMMAND, MISSING_TOOL, TIMEOUT, KILLED, TEST_FAILED, COMPILE_FAILED, or '' (unknown)."""
    t = str(text or '')
    if rc in (124,): return 'TIMEOUT'
    if rc in (137, 139): return 'KILLED'
    if RAN.search(t): return 'TEST_FAILED'
    if INVALID.search(t): return 'INVALID_COMMAND'
    if COMPILE.search(t): return 'COMPILE_FAILED'
    if rc in (126, 127) or MISSING.search(t): return 'MISSING_TOOL'
    return ''


EXPLAIN = {'INVALID_COMMAND': 'the command itself is wrong; this says nothing about the code', 'MISSING_TOOL': 'a tool or dependency is missing here; this says nothing about the code',
           'TIMEOUT': 'the command took too long and was stopped', 'KILLED': 'the process was killed (memory?); run less at once',
           'COMPILE_FAILED': 'the code does not compile, so no test ran', 'TEST_FAILED': 'the code compiles; a test that ran found a fault'}


def explain(observation):
    """One line under a failed command: what kind of failure this is."""
    m = re.match(r'exit (\d+)', str(observation))
    if not m or m.group(1) == '0': return ''
    k = classify(int(m.group(1)), observation)
    return f'\nFAILURE TYPE (controller): {k} - {EXPLAIN[k]}.' if k else ''


# ---------------------------------------------------------------- Symbol Resolver and Dependency Awareness
SOURCE = ('.kt', '.kts', '.java', '.py', '.rs', '.go', '.c', '.cc', '.cpp', '.cxx', '.h', '.hpp', '.cs', '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx', '.swift', '.vue', '.svelte', '.php', '.rb')
KEYS = r'(?:class|interface|object|enum|struct|trait|type|record|union|protocol|namespace|module|mod|fun|func|fn|def|function|val|var|const|let|static|impl|typealias|macro_rules!|#define)'
UNRESOLVED = re.compile(r"Unresolved reference[: ]+'?([A-Za-z_]\w*)|cannot find (?:type|value|function|struct|macro|trait|module)[^`]*`(\w+)`|unresolved import `(?:[\w:]+::)?(\w+)`|undefined: (\w+)|cannot import name '(\w+)'|name '(\w+)' is not defined|"
                        r"undeclared identifier '(\w+)'|unknown type name '(\w+)'|Cannot find name '(\w+)'|The (?:type or namespace )?name '(\w+)'|symbol:\s+(?:class|method|variable) (\w+)")


def definition(name):
    n = re.escape(name)
    return re.compile(rf'(?:^|[\s(;{{]){KEYS}\s+(?:class\s+)?(?:<[^>]*>\s*)?(?:\(\w[^)]*\)\s*)?(?:[\w.]+\.)?{n}\b|^\s*(?:[\w:<>*&,\[\]]+\s+)+\**(?:\w+::)?{n}\s*\([^;]*$')


def find(name, files, read, limit=8):
    """[(file, line)] where name is defined; production code first."""
    rx, word, out = definition(name), re.compile(rf'(?<!\w){re.escape(name)}(?!\w)'), []
    for f in files:
        if PurePosixPath(f).suffix.lower() not in SOURCE: continue
        t = read(f) or ''
        if not word.search(t): continue
        out += [(f, n) for n, l in enumerate(t.splitlines(), 1) if word.search(l) and not re.match(r'\s*(?:import|use|from|//|\*|#(?!define))', l) and not re.match(r'\s*return\b', l) and rx.search(l)][:2]
    return sorted(out, key=lambda x: (bool(TEST_FILE.search(x[0])), x))[:limit]


def similar(name, files, read, limit=4):
    """Defined names that look like it: the class has another name."""
    names = {}
    for f in files:
        if PurePosixPath(f).suffix.lower() in SOURCE:
            for m in re.finditer(rf'(?m)(?:^|\s){KEYS}\s+([A-Za-z_]\w{{3,}})', read(f) or ''): names.setdefault(m.group(1), f)
    return [(n, names[n]) for n in difflib.get_close_matches(name, list(names), limit, 0.75) if n != name]


def later(name, defs, current):
    """Name of the first later session that asks for this symbol while no session up to the current one mentions it; else ''."""
    defs = [d for d in defs or [] if isinstance(d, dict)]; pos = next((k for k, d in enumerate(defs) if d.get('id') == current), None)
    if pos is None or len(name) < 4: return ''
    has = lambda d: bool(re.search(rf'(?<!\w){re.escape(name)}(?!\w)', json.dumps({k: d.get(k) for k in ('goal', 'criteria', 'files', 'name')}, ensure_ascii=False)))
    return '' if any(has(d) for d in defs[:pos + 1]) else next((str(d.get('name')) for d in defs[pos + 1:] if has(d)), '')


def resolve(name, files, read, defs=(), current=None):
    """{'name', 'defined': [(file, line)], 'similar': [(name, file)], 'later': session}."""
    hits = find(name, files, read); after = '' if hits else later(name, defs, current)
    return {'name': name, 'defined': hits, 'similar': [] if hits else similar(name, files, read), 'later': after}


def describe(r):
    if r['defined']: return f'{r["name"]} is defined in ' + ', '.join(f'{f}:{n}' for f, n in r['defined'][:3])
    out = f'{r["name"]} is defined nowhere in this project (from a library? then its import is missing)'
    if r['later']: return out + f'; it belongs to the later session "{r["later"]}", so it is too early to use it now'
    return out + ('; names that look like it: ' + ', '.join(f'{n} ({f})' for n, f in r['similar']) if r['similar'] else '')


def unresolved(errors):
    """Names the compiler could not find, in order."""
    return list(dict.fromkeys(next(g for g in m.groups() if g) for e in errors or [] for m in UNRESOLVED.finditer(str(e))))


def symbol_facts(errors, files, read, defs=(), current=None, limit=5):
    return [describe(resolve(n, files, read, defs, current)) for n in unresolved(errors)[:limit]]


def too_early(errors, files, read, defs, current):
    """The session a test is waiting for: every name it misses is built by a later session. '' when there is any other reason."""
    names = unresolved(errors)
    if not names or len(list(errors)) > len([e for e in errors if UNRESOLVED.search(str(e))]): return ''
    found = [resolve(n, files, read, defs, current) for n in names]
    return found[0]['later'] if all(f['later'] for f in found) else ''
