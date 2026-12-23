"""Transactional changes: every file action of the model is one small transaction (owner 17-12, "Transactional Agentic
Development"):

    CHECKPOINT -> IMPLEMENT -> INSPECT DIFF (deterministic Diff Guard) -> TARGETED TEST -> ACCEPT / ROLLBACK

Before, NightShift checked only at the end of a cycle and then rolled back everything. In run 20261217-140658 one edit cut
the tail off src/engine/bus.mjs; the quick check reported the syntax error, the broken file stayed, and the model spent the
rest of the cycle (30+ minutes) on it. Now the broken edit is undone at once and the file is as it was before that edit.

The Diff Guard is mechanical (no model): syntax that parsed before and no longer does, top-level functions/classes/exports that
disappeared, a large part of the file removed, tests removed or weakened. A finding that can be intended (symbols, mass
removal, tests) is allowed when the model sends exactly the same action again; a syntax break never is.

The targeted test runs the test files that import the changed source file (node --test / pytest) when commands are allowed.
A test file that passed before this change and fails after it is a regression: the change is rolled back.
The cycle's Quality Gate at the end is unchanged.
"""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
from pathlib import Path, PurePosixPath

MUTATING = ('write', 'replace', 'edit', 'multiedit', 'patch')
CODE_EXT = ('.js', '.mjs', '.cjs', '.jsx', '.ts', '.tsx', '.mts', '.cts', '.py')
TEST_RE = re.compile(r'(^|/)(__tests__|tests?|specs?)(/|$)|(^|[/.])test_|[._-](test|spec)\.', re.I)
MASS_MIN_LINES, MASS_SHARE = 40, 0.6
HARD = ('syntax_broken', 'tests_weakened', 'tests_hollowed')   # never overridable by repeating
TEST_TIMEOUT = 90

# failure kind -> (what happened, recovery strategy the model gets)
STRATEGY = {
    'syntax_broken': ('the change left the file unparsable', 'targeted repair: make the same change again in a smaller, complete piece (whole function or block, balanced brackets)'),
    'symbols_lost': ('top-level functions/classes/exports disappeared', 'keep existing code: add or change only what the task needs; if removing them is really intended, send exactly the same action once more'),
    'mass_deletion': ('a large part of the file was removed', 'change only the lines you mean; if the removal is intended, send exactly the same action once more'),
    'tests_weakened': ('tests or assertions were removed from a test file', 'never weaken acceptance: fix the code, not the test. This block cannot be overridden'),
    'tests_hollowed': ('the test still looks like a test but proves less than before', 'keep every original assertion with its input and expected value. Fix the code, or only the line that does not compile. A test that compiles but checks nothing is no repair. This block cannot be overridden'),
    'regression': ('a test that passed before this change fails after it', 'revise the implementation; look at the first failing assertion and what this change touched. '
                   'A change that needs several files at once (a renamed function and its callers) goes in ONE multiedit action'),
}


def targets(action):
    """Project-relative files one mutating action writes."""
    if action.get('action') not in MUTATING: return []
    out = []
    for e in (action.get('edits') or action.get('ops') or [action]):
        if isinstance(e, dict):
            p = e.get('path') or action.get('path')
            if isinstance(p, str) and p and p not in out: out.append(p)
    return out


def symbols(rel, text):
    """Top-level names a file defines or exports (regex, per language)."""
    ext = PurePosixPath(rel).suffix.lower(); names = set()
    if ext == '.py':
        names |= {a or b for a, b in re.findall(r'(?m)^(?:async\s+)?def\s+([A-Za-z_]\w*)|^class\s+([A-Za-z_]\w*)', text)}
    elif ext in CODE_EXT:
        names |= set(re.findall(r'(?m)^\s*export\s+(?:default\s+)?(?:async\s+)?(?:function\*?|class|const|let|var)\s+([A-Za-z_$][\w$]*)', text))
        names |= {a or b for a, b in re.findall(r'(?m)^(?:async\s+)?function\*?\s+([A-Za-z_$][\w$]*)|^class\s+([A-Za-z_$][\w$]*)', text)}
        for block in re.findall(r'(?m)^\s*export\s*\{([^}]*)\}', text):
            names |= {p.split(' as ')[-1].strip() for p in block.split(',') if p.strip()}
    return {n for n in names if n}


def test_weight(text):
    """How much a test file checks: test cases plus assertions."""
    return len(re.findall(r'\b(?:test|it|describe)\s*\(|\bdef\s+test_\w+|@(?:Parameterized)?Test\b', text)), len(re.findall(r'\bassert\w*\b|\bexpect\s*\(|\.(?:toBe|toEqual|strictEqual|deepEqual|ok)\s*\(', text))


def inspect(rel, before, after, parse_problem):
    """Deterministic Diff Guard for one file: [(kind, detail)]. `parse_problem(rel, text)` -> '' or the syntax problem."""
    found = []
    if after is None: return found
    try: new = after.decode('utf-8')
    except UnicodeDecodeError: return found
    old = None
    if before is not None:
        try: old = before.decode('utf-8')
        except UnicodeDecodeError: old = None
    problem = parse_problem(rel, new)
    if problem and (old is None or not parse_problem(rel, old)):
        found.append(('syntax_broken', problem))
    if old is None: return found
    lost = sorted(n for n in symbols(rel, old) - symbols(rel, new) if not re.search(rf'(?<![\w$]){re.escape(n)}(?![\w$])', new))
    if lost: found.append(('symbols_lost', ', '.join(lost[:12])))
    old_lines, new_lines = old.splitlines(), new.splitlines()
    if len(old_lines) >= MASS_MIN_LINES:
        kept = len(set(old_lines) & set(new_lines)); gone = len(old_lines) - min(kept, len(old_lines))
        if gone / len(old_lines) >= MASS_SHARE and len(new_lines) < len(old_lines) * (1 - MASS_SHARE / 2):
            found.append(('mass_deletion', f'{gone} of {len(old_lines)} lines removed, {len(new_lines)} lines left'))
    if TEST_RE.search(rel):
        (c0, a0), (c1, a1) = test_weight(old), test_weight(new)
        if c1 < c0 or a1 < a0:
            found.append(('tests_weakened', f'tests {c0}->{c1}, assertions {a0}->{a1}'))
        import nightshift_testproof as tp   # 19-12: more assertions, yet nothing tested any more (cycle 106)
        had = set(tp.scan(rel, old)); worse = [f for f in tp.scan(rel, new) if f[0] in tp.AT_ONCE and f not in had]
        if worse: found.append(('tests_hollowed', '; '.join(tp.says(worse, 3))))
    return found


def related_tests(base, rel, limit=3):
    """Test files that import this source file (by its file name), newest first."""
    if TEST_RE.search(rel) or PurePosixPath(rel).suffix.lower() not in CODE_EXT: return []
    stem = PurePosixPath(rel).stem; base = Path(base); hits = []
    for folder in ('tests', 'test', '__tests__', 'spec', 'src'):
        d = base / folder
        if not d.is_dir(): continue
        for p in d.rglob('*'):
            if len(hits) >= 40: break
            if not p.is_file() or 'node_modules' in p.parts or not TEST_RE.search(p.relative_to(base).as_posix()) or p.suffix.lower() not in CODE_EXT: continue
            try: text = p.read_text(encoding='utf-8', errors='replace')[:200_000]
            except OSError: continue
            if re.search(rf'''(?:from|import|require\()\s*['"][^'"]*\b{re.escape(stem)}(?:\.\w+)?['"]''', text):
                hits.append(p)
    hits.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return [p.relative_to(base).as_posix() for p in hits[:limit]]


def test_command(rel):
    ext = PurePosixPath(rel).suffix.lower()
    if ext == '.py': return f'python -m pytest -q -x {rel}'
    if ext in ('.js', '.mjs', '.cjs'): return f'node --test {rel}'
    return ''


def parse_problem(rel, text):
    """'' or the syntax problem of `text` as file `rel` (the quick check's parsers, on a temporary copy)."""
    import nightshift_quickcheck as qc
    ext = PurePosixPath(rel).suffix.lower()
    if ext not in qc.JS + qc.NATIVE and ext not in ('.py', '.json', '.css', '.html', '.htm'): return ''
    with tempfile.TemporaryDirectory(prefix='ns-tx-') as d:
        p = Path(d) / ('x' + ext); p.write_text(text, encoding='utf-8')
        return qc.check(p, rel)


def passed(observation):
    return str(observation).startswith('exit 0')


class Overrides:
    """17-12 owner: exceptions to a block are scarce. Sending exactly the same action again may override a soft block (lost
    symbols, mass removal, other file than the task, reviewer) at most `limit` times per cycle; every override is recorded and
    the change counts as UNVERIFIED. A syntax break and weakened tests are never overridable."""
    def __init__(self, limit=2):
        self.limit = max(0, int(limit)); self.used = []
    def left(self): return self.limit - len(self.used)
    def take(self, kind, where=''):
        if self.left() <= 0: return False
        self.used.append(f'{kind}: {str(where)[:120]}'); return True


class Transactions:
    """One per cycle. begin() before the action, finish() after it; finish returns the text for the model ('' when accepted)."""
    def __init__(self, base, parse_problem, run_test=None, log=None, event=None, overrides=None):
        self.base = Path(base); self.parse_problem = parse_problem; self.run_test = run_test; self.overrides = overrides; self.overridden = []
        self.log = log or (lambda *_: None); self.event = event or (lambda *_, **__: None)
        self.snap = {}; self.last_refused = None; self.test_ok = {}; self.last_kinds = []; self.test_guard = None   # test_guard(rel, before, after): what was lost against the last good version
        self.stats = {'total': 0, 'accepted': 0, 'rolled_back': 0, 'first_pass': 0, 'guard': {}, 'targeted_runs': 0, 'regressions': 0}

    def begin(self, action):
        sig = self.signature(action)
        self.repeat = sig == getattr(self, 'prev_sig', None); self.prev_sig = sig   # the same action right after (any refusal)
        self.snap = {}
        for rel in targets(action):
            p = self.base / rel
            try:
                if not p.resolve().is_relative_to(self.base.resolve()): continue
                self.snap[rel] = p.read_bytes() if p.is_file() else None
            except OSError: continue
        return list(self.snap)

    def rollback(self):
        for rel, data in self.snap.items():
            p = self.base / rel
            try:
                if data is None:
                    if p.is_file(): p.unlink()
                else: p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data)
            except OSError: pass

    def signature(self, action):
        return hashlib.sha1(json.dumps({k: v for k, v in action.items() if k != 'reasoning'}, sort_keys=True, default=str).encode()).hexdigest()

    def finish(self, action, cycle=None, step=None):
        if not self.snap: return ''
        self.stats['total'] += 1; sig = self.signature(action); findings = []
        for rel, before in self.snap.items():
            p = self.base / rel
            try: after = p.read_bytes() if p.is_file() else None
            except OSError: after = None
            if after == before: continue
            findings += [(rel, kind, detail) for kind, detail in inspect(rel, before, after, self.parse_problem)]
            if self.test_guard and not any(f[0] == rel and f[1] in HARD for f in findings): findings += [(rel, 'tests_hollowed', d) for d in self.test_guard(rel, before, after)]
        # a finding that can be intended passes when the model sends exactly the same action again, within the cycle's budget
        self.overridden = []; note = ''
        hard = [f for f in findings if f[1] in HARD]
        soft = [f for f in findings if f[1] not in HARD]
        if soft and not hard and (self.last_refused == sig or getattr(self, 'repeat', False)):
            kinds = sorted({k for _, k, _ in soft})
            if self.overrides is None or self.overrides.take('+'.join(kinds), ', '.join(sorted({r for r, _, _ in soft}))):
                self.overridden = kinds; soft = []
                self.event('tx_override', cycle=cycle, step=step, kinds=kinds, left=self.overrides.left() if self.overrides else None)
            else: note = 'NO MORE EXCEPTIONS: the override budget of this cycle is used up; this block stands.'
        if hard or soft:
            return self.refuse(action, sig, hard + soft, cycle, step) + (('\n' + note) if note else '')
        regress = self.targeted(cycle, step)
        if regress: return self.refuse(action, sig, regress, cycle, step)
        self.stats['accepted'] += 1
        if self.last_refused is None: self.stats['first_pass'] += 1
        self.last_refused = None
        self.event('tx', cycle=cycle, step=step, outcome='accepted', files=list(self.snap))
        return ''

    def targeted(self, cycle, step):
        if not self.run_test: return []
        out = []
        for rel in self.snap:
            for t in related_tests(self.base, rel):
                cmd = test_command(t)
                if not cmd: continue
                self.stats['targeted_runs'] += 1
                try: obs = self.run_test(cmd, TEST_TIMEOUT)
                except Exception as e: obs = f'exit ? {e}'
                import nightshift_micro as mi
                if mi.no_runner(str(obs)): continue
                ok = passed(obs); was = self.test_ok.get(t)
                self.event('tx_test', cycle=cycle, step=step, test=t, ok=ok, before=was)
                if ok or was is not True: self.test_ok[t] = ok
                if not ok and was is True:
                    first = next((l.strip() for l in str(obs).splitlines() if re.search(r'not ok|Error|assert|FAIL', l)), str(obs)[:200])
                    out.append((t, 'regression', f'{t} passed before this change and now fails: {first[:240]}'))
        return out

    def refuse(self, action, sig, findings, cycle, step):
        self.rollback(); self.stats['rolled_back'] += 1; self.last_refused = sig
        for _, kind, _ in findings: self.stats['guard'][kind] = self.stats['guard'].get(kind, 0) + 1
        if any(k == 'regression' for _, k, _ in findings): self.stats['regressions'] += 1
        kinds = list(dict.fromkeys(k for _, k, _ in findings))
        self.last_kinds = kinds
        self.event('tx', cycle=cycle, step=step, outcome='rolled_back', kinds=kinds, findings=[f'{r}: {k}: {d[:200]}' for r, k, d in findings][:8])
        self.log(f'Cyclus {cycle} · stap {step}: wijziging teruggedraaid door de Diff Guard ({", ".join(kinds)}): '
                 + '; '.join(f'{r}: {d[:120]}' for r, _, d in findings[:3]))
        lines = [f'ROLLED BACK by NightShift (Diff Guard): this change was undone, the files are exactly as before it. Nothing else changed.']
        for rel, kind, detail in findings[:6]:
            what, strategy = STRATEGY[kind]
            if kind not in HARD and self.overrides is not None: strategy += f' (exceptions left this cycle: {self.overrides.left()})'
            lines.append(f'- {rel}: {what} ({detail[:300]}). Next: {strategy}.')
        return '\n'.join(lines)
