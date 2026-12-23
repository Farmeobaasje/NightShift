"""Test Integrity Guard (owner 18-12, after cycle 72-88 of run 20261217-230132: one broken test file made five checks red).

1. Every check gets a status: BUILD_FAILED, TEST_COMPILE_FAILED, TEST_FAILED, INFRA_BLOCKED, NOT_RUN or PASSED.
2. Isolation: before the checks the project's own tests are compiled once. Test files that do not compile are set aside in the
   verification copy, so every check compiles and runs without them. The project itself and locked tests are never touched.
3. One root cause instead of five red checks, and a repair mode in which only the broken test files may change.
4. Green base: a check that really passed before and really fails now is damage of this cycle, also when it failed at the start of the run.
Standard library only, no side effects on the project: nightshift.py does the work.
"""
from __future__ import annotations

import json
import re
import shlex
from pathlib import Path, PurePosixPath

import nightshift_resolver as resolver

BUILD_FAILED, TEST_COMPILE_FAILED, TEST_FAILED = 'BUILD_FAILED', 'TEST_COMPILE_FAILED', 'TEST_FAILED'
INFRA_BLOCKED, NOT_RUN, PASSED = 'INFRA_BLOCKED', 'NOT_RUN', 'PASSED'
INVALID_COMMAND = 'INVALID_COMMAND'
REPAIR_CYCLES = 2              # repair cycles before the last compiling version of the test files comes back
CHECK = 'testcompile'          # name of the compile check for microtasks
TEST_TASK = re.compile(r'Task :\S*compile\w*(?:UnitTest|AndroidTest|Test)(?:Kotlin|Java\w*)\S* FAILED|Execution failed for task \S*compile\w*Test(?:Kotlin|Java)')
MAIN_TASK = re.compile(r'Task :\S*(?:compile(?!\w*Test)\w*(?:Kotlin|JavaWithJavac)|buildCMake\w*|externalNativeBuild\w*) FAILED')
INFRA = re.compile(r'command not found|: not found$|No such file or directory: \'|Could not resolve (?:all|[\w.-]+:)|No cached version|No space left on device|OutOfMemoryError|daemon (?:has )?disappeared|'
                   r'Cannot connect to the Docker|SDK location not found|Could not determine java version|Permission denied', re.I | re.M)
NO_TASK = re.compile(r'Cannot locate tasks|Task \'[^\']+\' not found|task .{0,60} is ambiguous', re.I)


# ---------------------------------------------------------------- compile the project's own tests
def compile_tests_command(build, names=None, eco='', tools=None):
    """The command that compiles the project's own tests and runs none of them, or '' (nothing to compile, or the runner keeps files apart)."""
    return resolver.compile_tests(eco or resolver.ecosystem({'build': {'command': build}}), str(build or ''), names, tools)


def own_test(rel): return bool(resolver.TEST_FILE.search(rel)) and not rel.startswith('acceptance/') and PurePosixPath(rel).name not in ('conftest.py', '__init__.py', 'mod.rs')


def has_tests(files, eco='gradle'):
    ext = resolver.ECO.get(eco, {}).get('ext', ())
    return any(own_test(f) and PurePosixPath(f).suffix.lower() in ext for f in files)


# Runs inside the verification container, after the build. $BUILD_OK comes from run.sh. The same for every ecosystem: which lines are
# compile errors and which files are source differs (resolver.ECO).
def script(eco='gradle'):
    e = resolver.ECO[eco]; ext = '|'.join(x[1:] for x in e['ext'])
    return (SHELL.replace('@ERR@', shlex.quote(e['error'])).replace('@EXT@', shlex.quote(r'[A-Za-z0-9_./+-]+\.(' + ext + r')'))
            .replace('@TEST@', shlex.quote(r'(^|/)(src/(test|androidTest|commonTest|jvmTest)[A-Za-z]*|tests?|__tests__|specs?)/|(^|/)test_[^/]+\.py$|_test\.(py|go|rs|cc|cpp)$|[a-z0-9]Tests?\.(kt|java|cs)$')))


SHELL = r'''rm -rf /w/ns-isolated; : > /build/isolated.txt
if [ "$BUILD_OK" = 1 ]; then
  NSROUND=0
  while :; do
    (cd /w/src && timeout -k 5 900 sh /steps/testcompile.sh) > /build/testcompile.$NSROUND.out 2>&1; NSRC=$?
    if [ "$NSROUND" = 0 ]; then echo $NSRC > /build/testcompile.first; fi
    echo $NSRC > /build/testcompile.last
    if [ "$NSRC" = 0 ] || [ "$NSROUND" -ge 4 ]; then break; fi
    grep -E @ERR@ /build/testcompile.$NSROUND.out | grep -Eo @EXT@ | sed 's#^/*w/src/##; s#^\./##' | grep -E @TEST@ | grep -Ev '^acceptance/|(^|/)(conftest\.py|__init__\.py|mod\.rs)$' | sort -u > /w/ns-broken.txt
    NSMOVED=0
    while IFS= read -r NSF; do
      [ -f "/w/src/$NSF" ] || continue
      mkdir -p "/w/ns-isolated/$(dirname "$NSF")" && mv "/w/src/$NSF" "/w/ns-isolated/$NSF" && echo "$NSF" >> /build/isolated.txt && NSMOVED=1
    done < /w/ns-broken.txt
    if [ "$NSMOVED" != 1 ]; then break; fi
    NSROUND=$((NSROUND + 1))
  done
fi
'''
RESTORE = 'if [ -d /w/ns-isolated ]; then cp -R /w/ns-isolated/. /w/src/; fi'


# ---------------------------------------------------------------- reading the result
def _text(path, limit=2_000_000):
    try:
        with Path(path).open('rb') as f: return f.read(limit).decode('utf-8', 'replace')
    except OSError: return ''


SRC = r'(?:[\w.+-]*/)*[\w.+-]+\.(?:kts?|java|rs|go|py|cs|c|cc|cpp|cxx|h|hpp|[cm]?[jt]sx?)'


def error_rows(text, limit=40):
    """[(project file, message)] of the compiler errors (Kotlin, Java, Rust, Go, Python, C, C++, C#, TypeScript), in order, without duplicates."""
    out, last = [], ''
    for l in str(text or '').splitlines():
        if re.match(r'\s*error(?:\[E\d+\])?: ', l) or re.match(r'E   \w*(?:Error|Exception)', l): last = l.strip()[:200]
        m = re.match(rf'\s*e: (?:file://)?({SRC}):(.*)', l) or re.match(rf'\s*(?:\[ERROR\] )?({SRC}):(\d+(?::\d+)?: (?:fatal )?error: .*)', l) or re.match(r'\s*(?:vet: )?((?:[\w.+-]*/)*[\w.+-]+\.go):(\d+:\d+: .*)', l) \
            or re.match(rf'\s*({SRC})(\(\d+,\d+\): error .*)', l)
        if m: row = m.group(1), m.group(2).strip()[:220]
        elif m := re.match(rf'\s*--> ({SRC}):(\d+:\d+)', l): row = m.group(1), f'{m.group(2)} {last}'[:220]
        elif m := re.match(rf'ERROR (?:collecting )?({SRC})(?: - (.*))?$', l.strip('_ ')): row = m.group(1), (m.group(2) or last or 'cannot be imported')[:220]
        else: continue
        row = (re.sub(r'^(?:/+(?:w/src|work)/|\./)', '', row[0]), row[1])
        if row not in out: out.append(row)
    return out[:limit]


def read(build_dir):
    """What the integrity step found: None when it did not run, else {'ok', 'files', 'errors', 'isolated', 'clean', 'infra'}."""
    b = Path(build_dir); first = _text(b / 'testcompile.first').strip()
    if not first: return None
    if first == '0': return {'ok': True, 'files': [], 'errors': [], 'isolated': [], 'clean': True, 'infra': ''}
    texts = [_text(p) for p in sorted(b.glob('testcompile.*.out'))]; joined = '\n'.join(texts)
    if NO_TASK.search(joined): return None   # this project has no such task: nothing to say about its tests
    rows = [r for t in texts for r in error_rows(t) if own_test(r[0])]; rows = list(dict.fromkeys(rows))
    isolated = [x.strip() for x in _text(b / 'isolated.txt').splitlines() if x.strip()]
    infra = ''
    if not rows and (first == '5' or resolver.classify(int(first) if first.isdigit() else 1, joined) in ('INVALID_COMMAND', 'MISSING_TOOL')): return None   # the check itself could not run
    if not rows:
        hit = INFRA.search(joined); infra = hit.group(0) if hit else f'exit {first} without a compiler error'
    return {'ok': False, 'files': list(dict.fromkeys(r[0] for r in rows)), 'errors': [f'{f}:{m}' for f, m in rows][:8], 'isolated': isolated,
            'clean': _text(b / 'testcompile.last').strip() == '0', 'infra': infra}


def check_log(build_dir, sid):
    """The log of one check, with the detailed log a gate script writes next to it (owner-rom.log)."""
    b = Path(build_dir); names = [b / f'{sid}.log'] + [p for p in sorted(b.glob(f'*-{sid}.log'))]
    return '\n'.join(_text(p) for p in names)


def status_of(check, text, build_ok, found):
    """(status, reason) of one check."""
    if check.get('ok'): return PASSED, ''
    if check.get('id') == 'build': return BUILD_FAILED, ''
    if not build_ok or check.get('skipped'): return NOT_RUN, 'the build failed, so this check did not run'
    rc = check.get('rc')
    if check.get('unavailable') or rc is None or rc in (125, 126, 127, 137): return INFRA_BLOCKED, f'the check could not run here (exit {rc})'
    kind = resolver.classify(rc if isinstance(rc, int) else 1, text); rows = error_rows(text)
    if kind == 'INVALID_COMMAND': return INVALID_COMMAND, 'the command does not exist here; this says nothing about the code'
    if TEST_TASK.search(text) or (kind == 'COMPILE_FAILED' and rows and all(resolver.TEST_FILE.search(r[0]) for r in rows)):
        own = [r for r in rows if found and r[0] in found['files']]
        if found and not found['ok'] and (own or not rows): return NOT_RUN, 'another test file does not compile: ' + ', '.join(found['files'][:3])
        return TEST_COMPILE_FAILED, '; '.join(f'{f}:{m}' for f, m in rows[:2]) or 'the test of this check does not compile'
    if MAIN_TASK.search(text) or (kind == 'COMPILE_FAILED' and rows): return BUILD_FAILED, '; '.join(f'{f}:{m}' for f, m in error_rows(text)[:2])
    ran = re.search(r'\d+ tests? completed|> .* FAILED|AssertionError|assert', text)
    hit = INFRA.search(text)
    if hit and not re.search(r'\d+ tests? completed|\w+ > .* FAILED', text): return INFRA_BLOCKED, hit.group(0)[:160]
    return TEST_FAILED, '' if ran else f'exit {rc}'


def failures(text, limit=3):
    """Which test failed and on what: the two lines a model needs from a Gradle test log."""
    out = []; lines = str(text or '').splitlines()
    for k, l in enumerate(lines):
        if re.match(r'\s*\w[\w$.]* > .* FAILED\s*$', l):
            out.append((l.strip() + ' ' + (lines[k + 1].strip() if k + 1 < len(lines) else ''))[:260])
    return out[:limit]


def apply(checks, errors, build_dir, build_ok):
    """Give every check its status and fold all consequences into one root cause. Returns (errors, root cause or None, found)."""
    found = read(build_dir) if build_ok else None; gone = set()
    for sid, c in checks.items():
        if c.get('kind') in ('server', 'plugin'): continue
        text = check_log(build_dir, sid) if not c.get('ok') and not c.get('skipped') else ''
        c['status'], c['reason'] = status_of(c, text, build_ok, found)
        if c['status'] == NOT_RUN:
            gone.add(sid); c['error_lines'] = [f'NOT_RUN: {c["reason"]}']
        elif c['status'] in (TEST_COMPILE_FAILED, INFRA_BLOCKED, BUILD_FAILED, INVALID_COMMAND) and sid != 'build' and c['reason']:
            c['error_lines'] = list(dict.fromkeys([*(c.get('error_lines') or [])[:1], f'{c["status"]}: {c["reason"]}'[:300], *(c.get('error_lines') or [])[1:]]))[:15]
        elif c['status'] == TEST_FAILED and (f := failures(text)):
            c['error_lines'] = list(dict.fromkeys([*(c.get('error_lines') or [])[:1], *f, *(c.get('error_lines') or [])[1:]]))[:15]
    rest = [e for e in errors if not any(str(e).startswith(s + ':') for s in gone)]
    root = None
    if not build_ok:
        rows = error_rows(_text(Path(build_dir) / 'build.log'))
        root = {'status': BUILD_FAILED, 'files': list(dict.fromkeys(r[0] for r in rows))[:6], 'errors': [f'{f}:{m}' for f, m in rows][:6], 'affected': sorted(gone), 'independent': []}
    elif found and not found['ok']:
        if found['files']:
            root = {'status': TEST_COMPILE_FAILED, 'files': found['files'][:6], 'errors': found['errors'], 'affected': sorted(gone), 'isolated': found['isolated'],
                    'independent': sorted(s for s, c in checks.items() if s not in gone and s != 'build' and c.get('status') in (PASSED, TEST_FAILED))}
            rest.insert(0, f'{TEST_COMPILE_FAILED}: {", ".join(root["files"])} — {root["errors"][0] if root["errors"] else ""}'[:400])
    return rest, root, found


# ---------------------------------------------------------------- texts
def text(root, origin=''):
    """The one instruction the model gets."""
    if not root: return ''
    rows = ['ROOT CAUSE (one cause, decided by the controller)', '\n'.join(root['files']) or '(see the first error)', root['status']]
    if origin: rows.append(origin)
    if root['errors']: rows += ['Compiler errors:'] + ['- ' + e for e in root['errors']]
    if root.get('affected'): rows += ['Affected checks (nothing is known to be wrong with these features):'] + [f'- {x}: {NOT_RUN}' for x in root['affected']]
    if root.get('independent'): rows.append('Checked separately, without the broken test file: ' + ', '.join(root['independent']))
    rows.append('Next action: ' + ('repair the production compile error only.' if root['status'] == BUILD_FAILED else 'repair test compilation only.'))
    return '\n'.join(rows)


def with_code(errors, read):
    """Every compiler error with the line it is about, so the model does not have to guess or read again."""
    out = []
    for e in errors or []:
        m = re.search(r'((?:[\w.-]+/)+[\w.-]+\.(?:kt|java)):(\d+)', str(e)); lines = (read(m.group(1)) or '').splitlines() if m else []
        out.append(str(e) + (f'   [line {m.group(2)} is now: {lines[int(m.group(2)) - 1].strip()[:160]}]' if m and 0 < int(m.group(2)) <= len(lines) else ''))
    return out


def repair_text(root, origin, session, changes='', cycle=None, facts=()):
    return ('TEST REPAIR MODE. The session work is paused until the project\'s own tests compile again.\n' + text(root, origin) +
            '\nRules for this cycle: only the files named above may change. Do not add features, do not touch production code, do not remove tests or assertions, '
            'and never change a locked owner test. Fix imports, types and calls so that the file compiles against the production code as it is now (read the real signatures). '
            'If the file uses an interface that does not exist, use the interface that does exist.'
            + (f'\nWHAT CHANGED SINCE THESE TESTS LAST COMPILED (cycle {cycle}; - is the old line that compiled, + is the line of now). The error comes from this change; '
               f'putting the wrong part back as it was is a good repair:\n{changes}' if changes else '') +
            ('\nTHE NAMES THE COMPILER COULD NOT FIND (looked up by the controller, do not guess file names):\n' + '\n'.join('- ' + f for f in facts) if facts else '') +
            f'\nPaused session: {session}. It continues by itself after this repair.')


def repair_plan(root):
    """One microtask: all broken files together, because one broken file keeps the others from compiling."""
    groups = [list(root['files'])[n:n + 6] for n in range(0, max(1, len(root['files'])), 6)]   # a plan never drops a file in silence
    return {'summary': 'Repair test compilation only', 'files': [{'path': f, 'ranges': [], 'why': 'does not compile'} for f in root['files']],
            'steps': [], 'tasks': [{'task_id': f'R{n}', 'objective': 'Make the test files compile again without removing tests or assertions.',
                                    'details': 'Compiler errors:\n' + '\n'.join('- ' + e for e in root['errors']), 'where': 'the lines in the compiler errors',
                                    'allowed_files': g, 'dependencies': [], 'acceptance_tests': ['check ' + CHECK], 'max_attempts': 5, 'rollback_on_failure': False} for n, g in enumerate(groups, 1)]}


def refusal(files, allowed):
    out = [f for f in files if f not in set(allowed)]
    return (f'NOT DONE: TEST REPAIR MODE. Only {", ".join(allowed)} may change in this cycle, not {", ".join(out)}. '
            'Repair the compiler errors first; the session continues after that.') if out else ''


def without_missing(block, exists):
    """Memory lines about files that are no longer in the project (their cycle was undone) only send the model to ghosts."""
    out, skip = [], False
    for l in str(block or '').splitlines():
        m = re.search(r'"file": "([^"]+)"', l)
        if m: skip = not exists(m.group(1))
        elif not re.match(r'\s+(?:instead|evidence)', l): skip = False
        if not skip: out.append(l)
    return '\n'.join(out)


# ---------------------------------------------------------------- edits: already applied, recovery context, other strategy
def applied_at(text, old, new):
    """(first, last) line of the wanted text when it is certain that this change was already made: the new text stands at exactly one
    place, and none of the lines it should have replaced is still next to it. Otherwise None."""
    want = str(new or '').strip('\n'); old = str(old or '')
    if len(want.strip()) < 12 or want.strip() == old.strip() or text.count(want.strip()) != 1: return None
    first = text[:text.index(want.strip())].count('\n') + 1; last = first + want.strip().count('\n'); lines = [l.strip() for l in text.splitlines()]
    keep = {l.strip() for l in want.splitlines()}; gone = [l.strip() for l in old.splitlines() if len(l.strip()) >= 4 and l.strip() not in keep]
    reach = len(old.splitlines()) + 3; near = lines[max(0, first - 1 - reach):first - 1] + lines[last:last + reach]
    return None if any(g in near for g in gone) else (first, last)


def applied_result(places):
    return 'NO CHANGE: ' + json.dumps({'status': 'NO_CHANGE', 'reason': 'ALREADY_APPLIED', 'next_action': 'VERIFY', 'places': [f'{f}:{a}-{b}' for f, (a, b) in places]}, ensure_ascii=False)


def failure_kind(observation):
    """Short name of why a change did not go in; '' when it is not about the change itself."""
    s = str(observation)
    if s.startswith('NO CHANGE') and 'ALREADY_APPLIED' not in s[:90]: return 'no_change'
    if 'ROLLED BACK' in s: return 'diff_guard:' + ','.join(re.findall(r'(?m)^- \S+: ([^(]{4,60})\(', s)[:2])
    # 18-12 cycle 105: old text that was not found and, two steps later, one moved anchor counted as "the same failure twice"
    if re.search(r'(?i)moet een regelanker zijn|holds a line anchor', s): return 'anchor_format'
    if re.search(r'(?i)klopt niet meer|is veranderd sinds je het las|regelanker', s) and 'komt niet voor' not in s[:400]: return 'stale_anchor'
    if 'komt niet voor' in s: return 'stale_text'
    if 'WRITE REFUSED' in s or 'NOT written' in s: return 'write_refused'
    return ''


# ---------------------------------------------------------------- information belongs to a checkpoint (owner 18-12)
NAMED = re.compile(r'[\w.-]+\.(?:kts?|java|c|cc|cpp|cxx|h|hpp|py|[cm]?jsx?|tsx?|html?|css|json|xml|md|gradle|toml|rs|go|cs|txt)\b', re.I)


def undo_entry(i, good, bad, back, paths, to=None):
    keep = [p for p in paths if not re.search(r'(^|/)(?:\.gradle|build|\.cxx|node_modules)/', p)]
    return {'cycle': i, 'good': good, 'bad': bad, 'back': back, 'to': to, 'paths': keep[:300]}


def void(undone, base, text, ancestor):
    """Why information is no longer valid, or ''. base = {'commit', 'cycle', 'during'}: the checkpoint it was made on. It lapses when that
    checkpoint was undone (or it was written during the undone cycle itself) and it is about files that were put back, or about no file in
    particular. Information about other files stays valid. ancestor(a, b): commit a is part of the history of b."""
    if not base or not base.get('commit'): return ''
    c = base['commit']; names = {n.lower() for n in NAMED.findall(str(text or ''))}
    for u in undone or []:
        if ancestor(u['back'], c): continue                                       # made after going back
        inside = not ancestor(c, u['good']) or (base.get('during') and int(base.get('cycle') or -1) == int(u['cycle']))
        if not inside: continue
        hit = sorted(p for p in u['paths'] if PurePosixPath(p).name.lower() in names)
        if hit: return f'checkpoint {c[:10]} is teruggedraaid in cyclus {u["cycle"]} en {PurePosixPath(hit[0]).name} is daarbij teruggezet'
        if not names: return f'checkpoint {c[:10]} is teruggedraaid in cyclus {u["cycle"]}'
    return ''


def diagnosis_text(d):
    return (f'\n\nNEW DIAGNOSIS REQUIRED. Two strategies failed on {d["file"]} in cycle {d["cycle"]}; there is no third attempt without a new diagnosis. '
            f'The files are at checkpoint {str(d.get("checkpoint") or "")[:10]}. Refused attempts:\n' + '\n'.join('- ' + t for t in d.get('tries') or [])
            + '\nFind out first why these failed: read the current code and the first real error, and question whether this file is the right place at all. Then plan small steps on the current code.')


# ---------------------------------------------------------------- green base
def green(qa):
    return sorted(k for k, v in ((qa or {}).get('checks') or {}).items() if isinstance(v, dict) and v.get('ok') is True and not v.get('excused'))   # excused: it fails, it only does not count here


def lost(base, qa):
    """Checks that passed in the green base and were really carried out and failed now. NOT_RUN and INFRA_BLOCKED prove nothing."""
    if not base or (qa or {}).get('build_ok') is not True: return []
    ch = qa.get('checks') or {}
    return [k for k in base.get('checks') or [] if isinstance(ch.get(k), dict) and ch[k].get('ok') is False and not ch[k].get('skipped') and not ch[k].get('unavailable')
            and ch[k].get('status') not in (NOT_RUN, INFRA_BLOCKED, INVALID_COMMAND, 'NO_PROOF')]


def better(base, qa):
    """This verification proves at least everything the base proved."""
    return (qa or {}).get('build_ok') is True and not (qa.get('root_cause')) and set((base or {}).get('checks') or []) <= set(green(qa))
