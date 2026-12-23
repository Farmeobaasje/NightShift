"""Transactional Agentic Development, phase 2 (owner 17-12): a cycle's work order becomes a plan of microtasks.

    Work Order Decomposer   steps of the work order (Codex or the local architect) -> microtasks
    Dependency Graph        explicit "after" plus "same file -> in order"; cycles are refused; topological order
    Microtask Executor      one task at a time: its files, its acceptance tests, its attempts, its own checkpoint
    Micro Reviewer          the local model judges the diff of an accepted change (after the mechanical Diff Guard)
    Local Architect         the local model writes the structured work order when Codex fails or times out
    Failure Classifier      every failure gets a kind and a recovery strategy; what worked is remembered per run

NightShift validates every plan before the model may begin, and freezes it: the model cannot change a task's files or acceptance
tests, and cannot weaken a test (Diff Guard). The cycle's Quality Gate at the end is unchanged.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path, PurePosixPath

PASSED, FAILED, SKIPPED, UNVERIFIED, BLOCKED, SPLIT = 'PASSED', 'FAILED', 'SKIPPED', 'UNVERIFIED', 'BLOCKED', 'SPLIT'
WAITING = 'waits for a task that is not proven or not done'
COMPLETE = (PASSED, UNVERIFIED, BLOCKED)   # the task's work is in; only PASSED is proven, and a task that builds on unproven work never becomes PASSED
MAX_TASKS = 12
MAX_FILES, MAX_TESTS = 8, 8   # more is a problem of the plan, never cut off in silence
MAX_ATTEMPTS = 5
DEFAULT_ATTEMPTS = 3
REVIEW_MAX_LINES = 300
REVIEWS_PER_CYCLE = 12
ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,40}$')
LOCKED = ('acceptance-locked/', '.nightshift/', '.git/', 'node_modules/')

TASK_SCHEMA = {'type': 'object', 'properties': {
    'task_id': {'type': 'string'}, 'objective': {'type': 'string'}, 'where': {'type': 'string'},
    'allowed_files': {'type': 'array', 'items': {'type': 'string'}}, 'dependencies': {'type': 'array', 'items': {'type': 'string'}},
    'acceptance_tests': {'type': 'array', 'items': {'type': 'string'}}, 'max_attempts': {'type': 'integer'}, 'rollback_on_failure': {'type': 'boolean'}},
    'required': ['task_id', 'objective', 'allowed_files', 'dependencies', 'acceptance_tests', 'max_attempts', 'rollback_on_failure']}
ARCHITECT_SCHEMA = {'type': 'object', 'properties': {'reasoning': {'type': 'string'}, 'summary': {'type': 'string'},
                                                     'tasks': {'type': 'array', 'items': TASK_SCHEMA}}, 'required': ['reasoning', 'summary', 'tasks']}
REVIEW_SCHEMA = {'type': 'object', 'properties': {'ok': {'type': 'boolean'}, 'problems': {'type': 'array', 'items': {'type': 'string'}}},
                 'required': ['ok', 'problems']}

# Failure classifier: kind -> recovery strategy (owner table 17-12)
RECOVERY = {
    'syntax_broken': 'targeted repair: redo the change as a smaller, complete piece',
    'truncated': 'roll back the microtask; make the change in pieces of at most about 60 lines',
    'test_failed': 'revise the implementation against the first failing assertion',
    'regression': 'roll back and look at what depends on the changed code (callers, imports, earlier tasks)',
    'context_limit': 'rebuild the context: work only from the current task, its files and its test',
    'repeated': 'switch approach: a different place or method than the attempts before (they are listed)',
    'architect_timeout': 'local architect writes the work order',
    'contradiction': 'park the task and escalate: its acceptance test conflicts with an earlier task',
    'symbols_lost': 'keep existing code; change only what the task needs',
    'mass_deletion': 'change only the lines the task needs',
    'tests_weakened': 'fix the code, never the acceptance test',
    'outside_scope': 'change only the files of the current microtask',
    'no_progress': 'start from the code shown now and make the smallest change of this task, or finish with done and the exact blocker',
    'review_rejected': 'address the reviewer\'s concrete problem in a small change',
}


PROOF_KINDS = {'test_failed', 'regression', 'repeated', 'contradiction', 'no_progress', 'context_limit'}
COMPILED = ('.kt', '.kts', '.java', '.c', '.cc', '.cpp', '.cxx', '.h', '.hpp', '.cs', '.go', '.rs', '.swift')


def _rel(p):
    rel = str(p or '').strip().replace('\\', '/')
    while rel.startswith('./'): rel = rel[2:]
    if not rel or rel.startswith('/') or re.match(r'^[A-Za-z]:', rel) or '..' in PurePosixPath(rel).parts: return None
    if any(rel.startswith(x) for x in LOCKED): return None
    return rel


def is_test(rel):
    """A test file that a runner can prove on its own (helpers and fixtures in a test folder do not count)."""
    import nightshift_resolver as resolver
    name = PurePosixPath(rel).name
    return bool(resolver.TEST_FILE.search(rel)) and bool(re.search(r'(?i)(?:^test_|_test\.|[.]test\.|[.]spec\.|tests?\.(?:kt|java|cs)$)|\.rs$', name)) and name != 'mod.rs'


def from_order(order):
    """Decomposer: the raw task list of a work order. A work order with "tasks" (local architect, or Codex using the new fields)
    is used as is; the classic "steps" each become one task, with "test"/"after" when Codex gave them."""
    if not isinstance(order, dict): return []
    if isinstance(order.get('tasks'), list) and order['tasks']: return [t for t in order['tasks'] if isinstance(t, dict)]
    out = []
    for n, s in enumerate([s for s in order.get('steps') or [] if isinstance(s, dict)], 1):
        files = [x.strip() for x in str(s.get('file') or '').split(',')] + [f for f in (s.get('files') or []) if isinstance(f, str)]
        tests = s.get('test') if isinstance(s.get('test'), list) else ([s.get('test')] if s.get('test') else [])
        after = s.get('after') if isinstance(s.get('after'), list) else ([s.get('after')] if s.get('after') else [])
        import nightshift_workorder as wo
        out.append({'details': wo.details(s), 'task_id': f'S{n}', 'objective': str(s.get('change') or ''), 'where': str(s.get('where') or ''),
                    'allowed_files': [f for f in files if f], 'dependencies': [f'S{a}' if isinstance(a, int) or str(a).isdigit() else str(a) for a in after],
                    'acceptance_tests': [str(t) for t in tests], 'max_attempts': DEFAULT_ATTEMPTS, 'rollback_on_failure': True})
    return out


def validate(raw, base=None, blocked=None, checks=()):
    """(tasks in execution order, problems). Every problem is concrete; a plan with problems is not used."""
    problems, tasks, seen = [], [], set()
    if not raw: return [], ['no tasks']
    if len(raw) > MAX_TASKS: problems.append(f'{len(raw)} tasks; at most {MAX_TASKS} fit in one plan')
    for k, t in enumerate(raw[:MAX_TASKS], 1):
        tid = str(t.get('task_id') or f'T{k}').strip()
        if not ID_RE.match(tid): problems.append(f'task {k}: invalid task_id {tid!r}'); continue
        if tid in seen: problems.append(f'{tid}: duplicate task_id'); continue
        seen.add(tid)
        objective = ' '.join(str(t.get('objective') or '').split())
        if len(objective) < 8: problems.append(f'{tid}: objective missing or too vague')
        files = []
        for f in t.get('allowed_files') or []:
            r = _rel(f)
            if r is None: problems.append(f'{tid}: file not allowed: {str(f)[:80]}')
            elif blocked and blocked(r): problems.append(f'{tid}: {r} is protected by the owner')
            elif r not in files: files.append(r)
        if not files: problems.append(f'{tid}: no allowed_files')
        tests = []
        for x in t.get('acceptance_tests') or []:
            if str(x).removeprefix('check ').strip() in checks: tests.append('check ' + str(x).removeprefix('check ').strip()); continue
            r = _rel(x)
            if r is None: problems.append(f'{tid}: acceptance test not allowed: {str(x)[:80]}'); continue
            if base is not None and not (Path(base) / r).is_file() and r not in files:
                problems.append(f'{tid}: acceptance test {r} does not exist and is not one of the task files'); continue
            tests.append(r)
        if not tests: tests = [f for f in files if is_test(f)]   # 18-12: a task that writes a test is only done when that test runs
        if len(files) > MAX_FILES: problems.append(f'{tid}: {len(files)} files; at most {MAX_FILES}, split the task')
        if len(tests) > MAX_TESTS: problems.append(f'{tid}: {len(tests)} acceptance tests; at most {MAX_TESTS}, split the task')
        try: attempts = int(t.get('max_attempts') or DEFAULT_ATTEMPTS)
        except (TypeError, ValueError): attempts = DEFAULT_ATTEMPTS
        tasks.append({'task_id': tid, 'objective': objective[:1500], 'details': str(t.get('details') or '')[:2600], 'where': str(t.get('where') or '')[:200], 'allowed_files': files[:MAX_FILES],
                      'dependencies': [str(d) for d in t.get('dependencies') or []], 'acceptance_tests': tests[:MAX_TESTS],
                      'max_attempts': max(1, min(MAX_ATTEMPTS, attempts)), 'rollback_on_failure': t.get('rollback_on_failure') is not False})
    ids = {t['task_id'] for t in tasks}
    for t in tasks:
        bad = [d for d in t['dependencies'] if d not in ids or d == t['task_id']]
        if bad: problems.append(f"{t['task_id']}: unknown dependency {', '.join(bad)}")
        t['dependencies'] = [d for d in t['dependencies'] if d in ids and d != t['task_id']]
    order = ordered(tasks)
    if order is None: problems.append('dependencies form a cycle'); order = tasks
    return order, problems


def graph(tasks):
    """Dependency graph: explicit dependencies plus "an earlier task on the same file goes first"."""
    deps = {t['task_id']: set(t['dependencies']) for t in tasks}
    for k, t in enumerate(tasks):
        for prev in tasks[:k]:
            if set(prev['allowed_files']) & set(t['allowed_files']) and t['task_id'] not in deps[prev['task_id']]: deps[t['task_id']].add(prev['task_id'])
    return deps


def ordered(tasks):
    """Topological order (stable: plan order where free), or None on a cycle."""
    deps = graph(tasks); done, out, left = set(), [], list(tasks)
    while left:
        ready = [t for t in left if deps[t['task_id']] <= done]
        if not ready: return None
        t = ready[0]; out.append(t); done.add(t['task_id']); left.remove(t)
    return out


def to_order(tasks, summary):
    """A classic work order (for the prompt builder) from validated tasks."""
    return {'summary': summary, 'files': [{'path': f} for f in dict.fromkeys(f for t in tasks for f in t['allowed_files'])][:8],
            'steps': [{'file': ', '.join(t['allowed_files']), 'where': t.get('where') or t['task_id'], 'change': t['objective']} for t in tasks],
            'verify': [x for t in tasks for x in t['acceptance_tests']][:6], 'tasks': tasks}


# ---------------------------------------------------------------- local architect
def architect_prompt(session, failing, files, note=''):
    crit = '\n'.join(f'- {c}' for c in (session.get('criteria') or []))
    return ('You are the ARCHITECT of the next work cycle. Do not write code. Split the work into 2 to 6 small microtasks that a small '
            'model can do one at a time, each with its own check. Answer with ONE JSON object:\n'
            '{"reasoning":"short","summary":"what is wrong or missing and the approach",'
            '"tasks":[{"task_id":"T1","objective":"one concrete change, e.g. Implement MOV immediate in executeArm",'
            '"where":"function or line","allowed_files":["src/x.mjs"],"dependencies":[],"acceptance_tests":["tests/x.test.mjs"],'
            '"max_attempts":3,"rollback_on_failure":true}]}\n'
            'Rules: allowed_files only files that exist (listed below) or a new file the task creates; at most 3 files per task. '
            'acceptance_tests: existing test files that check this task, or a new test file the task itself writes (then list it in '
            'allowed_files too and write the test first). Never plan to weaken or delete a test. dependencies: task_ids that must be done '
            'first. Work only on the failing criteria of this session.\n\n'
            f'SESSION: {session.get("name", "")}\nGOAL:\n{str(session.get("goal") or "")[:3000]}\n\nCRITERIA:\n{crit}\n\n'
            'STILL FAILING:\n' + '\n'.join(f'- {f}' for f in failing[:12]) + (f'\n\nLAST NOTE:\n{note[:1500]}' if note else '')
            + '\n\nPROJECT FILES (path: lines):\n' + '\n'.join(files[:200]))


def project_files(base, limit=200):
    base = Path(base); out = []
    skip = {'.git', 'node_modules', 'dist', '.nightshift', 'acceptance-locked', '__pycache__', 'build', 'coverage', '.cache'}
    for p in sorted(base.rglob('*')):
        if len(out) >= limit: break
        if not p.is_file() or set(p.relative_to(base).parts) & skip or p.suffix.lower() in ('.png', '.jpg', '.gif', '.bin', '.gba', '.rom', '.zip', '.lock'): continue
        try: n = len(p.read_bytes().splitlines()) if p.stat().st_size < 2_000_000 else -1
        except OSError: continue
        out.append(f'{p.relative_to(base).as_posix()}: {n}')
    return out


def split_prompt(t, failures, code=''):
    return ('A small model failed on this microtask. Split it into 2 or 3 smaller ones, in order, each one change that a compiler or a glance can check. '
            'Same files only. Do not repeat the task in other words. Answer with ONE JSON object {"reasoning":"short","summary":"why it failed","tasks":[{"task_id":"a","objective":"one concrete change",'
            '"where":"function or line","allowed_files":["path"],"dependencies":[],"acceptance_tests":[],"max_attempts":3,"rollback_on_failure":true}]}\n\n'
            f'TASK: {t["objective"]}\nDATA:\n{t.get("details") or "-"}\nFILES: {", ".join(t["allowed_files"])}\nFAILED BECAUSE:\n' + '\n'.join(f'- {f}' for f in failures) + (f'\n\nCODE:\n{code}' if code else ''))


# ---------------------------------------------------------------- micro reviewer
def review_prompt(task, rel, diff):
    return ('You REVIEW one small change of a coding agent. Judge only this diff against the microtask. Reject only for a concrete '
            'defect you can point at in the diff: the change does something else than the objective, breaks existing behaviour, '
            'leaves a stub/TODO where the objective needs real code, hard-codes a test\'s expected value, or edits a test to pass. '
            'Style is never a reason. Answer ONE JSON object {"ok":true|false,"problems":["concrete problem with the line"]}.\n\n'
            f'MICROTASK {task["task_id"]}: {task["objective"]}\nFILE: {rel}\n\nDIFF:\n{diff}')


def unified(rel, before, after, limit=REVIEW_MAX_LINES):
    import difflib
    a = (before or b'').decode('utf-8', 'replace').splitlines(); b = (after or b'').decode('utf-8', 'replace').splitlines()
    lines = list(difflib.unified_diff(a, b, f'a/{rel}', f'b/{rel}', n=2, lineterm=''))
    return '\n'.join(lines[:limit]), len(lines)


# ---------------------------------------------------------------- strategy memory
class Strategies:
    """Which recovery strategy worked per failure kind in this run (NIE input). A strategy 'worked' when the next transaction on
    the same file after the failure was accepted."""
    def __init__(self, run_dir):
        self.path = Path(run_dir) / 'nie-strategies.json'; self.open = {}
        try: self.data = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError): self.data = {}

    def failed(self, kind, rel):
        self.open[rel] = kind
        self.data.setdefault(kind, {'strategy': RECOVERY.get(kind, ''), 'tried': 0, 'worked': 0})['tried'] += 1

    def accepted(self, rel, proven=False):
        """An accepted change solves a refused change. A failed test, or a task that went nowhere, is only solved when the test passes."""
        kind = self.open.get(rel)
        if not kind or (kind in PROOF_KINDS and not proven): return
        self.open.pop(rel); self.data[kind]['worked'] += 1

    def save(self):
        try: self.path.write_text(json.dumps(self.data, indent=1, ensure_ascii=False), encoding='utf-8')
        except OSError: pass

    def text(self):
        rows = [f'- {k}: {v["strategy"]} (worked {v["worked"]} of {v["tried"]})' for k, v in sorted(self.data.items(), key=lambda x: -x[1]['tried']) if v.get('tried')]
        return ('RECOVERY STRATEGIES IN THIS RUN (failure kind: strategy, how often it worked):\n' + '\n'.join(rows[:8])) if rows else ''


# ---------------------------------------------------------------- executor
class Microtasks:
    """The frozen plan of one cycle and its execution state. All file restore goes through `restore(snap)` of the caller's base."""
    def __init__(self, base, tasks, summary='', source='codex', run_test=None, review=None, log=None, event=None, strategies=None, tools=None, overrides=None, compile_check=None, project_test=None, idle=8, seconds=600, finished=(), split=None):
        self.saved, self.paused, self.conflicts, self.unsaved, self.rolled, self.split_fn = {}, {}, {}, set(), [], split
        self.idle, self.seconds, self.finished, self.renew = max(3, int(idle or 8)), max(60, int(seconds or 600)), set(finished), False
        self.compile_check = compile_check; self.project_test = project_test; self.ran = {}
        self.base = Path(base); self.tasks = tasks; self.summary = summary; self.source = source
        self.tools = tools; self.overrides = overrides; self.unproven = []   # [(task, test, status, reason)]
        self.run_test = run_test; self.review_fn = review; self.log = log or (lambda *_: None); self.event = event or (lambda *_, **__: None)
        self.strategies = strategies
        self.state = {t['task_id']: {'status': 'pending', 'attempts': 0, 'tokens': 0, 'seconds': 0.0, 'failures': []} for t in tasks}
        self.idx = 0; self.checkpoint = {}; self.started = time.monotonic(); self.reviews = 0
        self.stats = {'tasks': len(tasks), 'done': 0, 'passed': 0, 'unverified': 0, 'blocked': 0, 'overrides': 0, 'parked': 0, 'first_pass': 0, 'scope_refused': 0, 'review_rejected': 0, 'reviews': 0,
                      'task_rollbacks': 0, 'tokens_done': 0, 'seconds_done': 0.0}
        self.repeat_scope = None; self.misses = {}
        self._open_task()

    # -- state
    @property
    def current(self):
        return self.tasks[self.idx] if self.idx < len(self.tasks) else None

    def _open_task(self):
        t = self.current; import nightshift_focus as focus
        while t and self.finished and focus.task_key(t) in self.finished:   # proven in an earlier cycle and the files did not change since
            self.state[t['task_id']]['status'] = PASSED; self.stats['done'] += 1; self.stats['passed'] += 1; self.stats['kept'] = self.stats.get('kept', 0) + 1
            self.event('microtask', task=t['task_id'], outcome=PASSED, why='proven in an earlier cycle'); self.idx += 1; t = self.current
        while t and not all(self.releases(d) for d in t['dependencies']):
            self.state[t['task_id']]['status'] = FAILED; self.stats['parked'] += 1
            self.state[t['task_id']]['failures'].append(WAITING)
            self.log(f'Microtaak {t["task_id"]} wacht: {", ".join(d for d in t["dependencies"] if not self.releases(d))} is nog niet bewezen of niet klaar.')
            self.event('microtask', task=t['task_id'], outcome='parked', why='dependency not done'); self.idx += 1; t = self.current
        if not t: return
        self.state[t['task_id']].update(status='active', idle=0, periods=0); self.started = time.monotonic()
        self.checkpoint = self.saved.setdefault(t['task_id'], {})   # a task that was paused keeps its first checkpoint
        for rel in t['allowed_files'] + t['acceptance_tests']: self._save(rel)

    def _save(self, rel):
        """The bytes before this task touched the file; kept from the first time. False when they can not be read."""
        if rel in self.checkpoint: return True
        p = self.base / rel
        try: self.checkpoint[rel] = p.read_bytes() if p.is_file() else None; return True
        except OSError as e: self.unsaved.add(rel); self.log(f'Geen herstelpunt voor {rel}: {str(e)[:120]}'); return False

    def releases(self, tid):
        """May a task that names this one as its dependency begin? Not when its required test could not run or its code does not compile."""
        s = self.state[tid]; return s['status'] in (PASSED, UNVERIFIED) and not s.get('broken')

    def tick(self, effective):
        """Every action counts (18-12: only failed changes did, so reading and searching could go on for a whole cycle). A task that gets no
        accepted change in `idle` actions, or takes `seconds`, has used one attempt. Returns the text for the model or ''."""
        t = self.current
        if not t: return ''
        s = self.state[t['task_id']]; s['actions'] = s.get('actions', 0) + 1; s['idle'] = 0 if effective else s.get('idle', 0) + 1
        late = time.monotonic() - self.started > self.seconds * (s.get('periods', 0) + 1)
        if late: s['periods'] = s.get('periods', 0) + 1
        if s['idle'] < self.idle and not (late and not effective): return ''
        why = f'{s["idle"]} actions without an accepted change' if s['idle'] >= self.idle else f'{round((time.monotonic() - self.started) / 60)} minutes on this task'
        s['idle'] = 0; self.renew = True; self.log(f'Microtaak {t["task_id"]}: {why}; telt als een poging, verder met verse context.')
        return self.fail(t, 'no_progress', [why])

    def leans(self, t): return [d for d in t['dependencies'] if self.state[d]['status'] != PASSED]

    def spend(self, tokens):
        t = self.current
        if t and tokens: self.state[t['task_id']]['tokens'] += int(tokens)

    def prompt_text(self):
        t = self.current
        if not t: return 'MICROTASKS: all tasks of this cycle are finished or parked. Check the remaining failing criteria, or finish with done.'
        n = self.idx + 1; s = self.state[t['task_id']]
        lines = [f'CURRENT MICROTASK {n}/{len(self.tasks)} [{t["task_id"]}] (attempt {s["attempts"] + 1} of {t["max_attempts"]}): {t["objective"]}',
                 f'  where: {t.get("where") or "-"}', f'  files you may change now: {", ".join(t["allowed_files"])}',
                 f'  acceptance: ' + (', '.join(t['acceptance_tests']) + ' (run by NightShift after every accepted change; they must pass)' if t['acceptance_tests'] else 'the change itself, checked by the Diff Guard and a reviewer'),
                 '  Do only this task. NightShift moves you to the next task when it is done. The plan and its tests are fixed.']
        if self.leans(t): lines.append(f'  builds on {", ".join(self.leans(t))}, which no test has proven: check that part before you rely on it')
        if t.get('details'): lines.append('  data for this task:\n' + '\n'.join('    ' + l for l in t['details'].splitlines()))
        if s['failures']: lines.append('  earlier attempts failed: ' + '; '.join(s['failures'][-3:]))
        rest = [f'{x["task_id"]}: {x["objective"][:90]}' for x in self.tasks[self.idx + 1:]]
        if rest: lines.append('  later tasks: ' + ' | '.join(rest[:5]))
        return '\n'.join(lines)

    # -- checks around one transaction
    def scope(self, files, sig):
        """'' or the refusal for files outside the current task. Sending exactly the same action again allows it (the plan can be wrong)."""
        t = self.current
        if not t: return ''
        allowed = set(t['allowed_files']) | set(t['acceptance_tests'])
        out = [f for f in files if f not in allowed]
        if not out: return ''
        # 17-12 run 20261217-230132: the model worked on S3's file while S2 was current; 24 steps of refusals. A file that belongs to a
        # later task whose dependencies are complete means the model does that task first: switch to it (no exception needed).
        # the whole action has to fit in that task, and its files may not be half changed by the task that waits
        other = next((x for x in self.tasks[self.idx + 1:] if self.state[x['task_id']]['status'] == 'pending' and set(files) <= set(x['allowed_files']) | set(x['acceptance_tests'])
                      and not set(x['allowed_files']) & set(t['allowed_files']) and all(self.releases(d) for d in x['dependencies'])), None)
        if other is not None:
            k = self.tasks.index(other); self.tasks.insert(self.idx, self.tasks.pop(k)); self.paused[t['task_id']] = True
            self.state[t['task_id']]['status'] = 'pending'; self.state[other['task_id']]['status'] = 'pending'
            self._open_task(); self.stats['switched'] = self.stats.get('switched', 0) + 1
            self.event('microtask_switch', task=other['task_id'], before=t['task_id'], files=out)
            self.log(f'Microtaak {other["task_id"]} eerst (het model werkt aan {", ".join(out)}); {t["task_id"]} komt daarna.')
            return ''
        # a file in no task at all, refused 3 times this cycle: the plan missed it. Correct the plan instead of blocking the cycle.
        for f in out: self.misses[f] = self.misses.get(f, 0) + 1
        if not all(self._save(f) for f in out): return f'NOT DONE: no checkpoint could be made of {", ".join(f for f in out if f in self.unsaved)}, so this change could not be undone.'
        if all(self.misses[f] >= 3 for f in out):
            t['allowed_files'] = t['allowed_files'] + [f for f in out if f not in t['allowed_files']]
            self.mark_override('plan_corrected'); self.stats['plan_corrected'] = self.stats.get('plan_corrected', 0) + 1
            self.log(f'Microtaak {t["task_id"]}: plan aangevuld met {", ".join(out)} (3x nodig; taak telt als UNVERIFIED).')
            return ''
        if self.repeat_scope == sig:
            self.repeat_scope = None
            if self.overrides is None or self.overrides.take('outside_scope', ', '.join(out)):
                self.mark_override('outside_scope'); return ''
            return (f'NOT DONE: {", ".join(out)} is not a file of the current microtask {t["task_id"]}, and the exceptions of this cycle are used up. '
                    f'Strategy: {RECOVERY["outside_scope"]}.')
        self.repeat_scope = sig; self.stats['scope_refused'] += 1
        if self.strategies: self.strategies.failed('outside_scope', out[0])
        self.event('microtask_scope', task=t['task_id'], files=out)
        return (f'NOT DONE: {", ".join(out)} is not a file of the current microtask {t["task_id"]} ({", ".join(t["allowed_files"])}). '
                f'Strategy: {RECOVERY["outside_scope"]}. If this file really is needed for this task, send exactly the same action again '
                f'(exceptions left this cycle: {self.overrides.left() if self.overrides else "unlimited"}; the task then counts as UNVERIFIED).')

    def mark_override(self, kind):
        t = self.current
        if not t: return
        self.state[t['task_id']].setdefault('overridden', []).append(kind); self.stats['overrides'] += 1
        self.event('microtask_override', task=t['task_id'], what=kind)

    def _reviewable(self, t, rel):
        ext = PurePosixPath(rel).suffix.lower()
        return ext in ('.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx', '.py', '.html', '.css') or (ext in COMPILED and not t['acceptance_tests'])   # a compiler and a test judge better than a model

    def review(self, snaps):
        """Micro reviewer on an accepted change: [(rel, problem)] or []. Skipped for big diffs (the Diff Guard covers those)."""
        t = self.current
        if not t or not self.review_fn or self.reviews >= REVIEWS_PER_CYCLE: return []
        out = []
        for rel, before in snaps.items():
            if not self._reviewable(t, rel): continue
            p = self.base / rel
            try: after = p.read_bytes() if p.is_file() else None
            except OSError: continue
            diff, n = unified(rel, before, after)
            if not diff or n > REVIEW_MAX_LINES: continue
            self.reviews += 1; self.stats['reviews'] += 1
            why = ''
            try: v = self.review_fn(review_prompt(t, rel, diff))
            except Exception as e: v, why = None, str(e)[:160] or type(e).__name__
            v = v if isinstance(v, dict) else {}
            probs = [str(x)[:300] for x in (v.get('problems') or []) if str(x).strip()] if v.get('ok') is False else []
            verdict = 'approved' if v.get('ok') is True else 'rejected' if probs else 'unavailable'   # no answer, or "no" without a reason, is no approval
            if verdict == 'unavailable': self.stats['reviews_unavailable'] = self.stats.get('reviews_unavailable', 0) + 1
            self.event('micro_review', task=t['task_id'], path=rel, ok={'approved': True, 'rejected': False}.get(verdict), verdict=verdict, reason=why, problems=probs[:4])
            if probs: out.append((rel, '; '.join(probs[:3])))
        if out: self.stats['review_rejected'] += 1
        return out

    def after_change(self, files):
        """After an accepted transaction: run the task's acceptance tests. Returns the text for the model."""
        t = self.current; self.ran = {}; self.rolled = []   # every command at most once per change
        if not t: return ''
        if self.strategies:
            for f in files: self.strategies.accepted(f)
        s = self.state[t['task_id']]
        if not t['acceptance_tests']:
            if not set(files) & set(t['allowed_files']): return ''
            errors = self.compile_check(files) if self.compile_check else None   # None: no compiler for these files
            if errors:
                own = [e for e in errors if any(f in e for f in files)]; s['compiles'] = s.get('compiles', 0) + 1
                self.event('microtask_compile', task=t['task_id'], ok=False, errors=errors[:4], own=bool(own))
                text = 'COMPILE CHECK after this microtask fails:\n' + '\n'.join('- ' + e for e in errors[:4])
                if own and s['compiles'] <= 2: return text + f'\nThe errors are in the file you just changed. Microtask {t["task_id"]} stays open: fix exactly these lines first.'
                s['broken'] = True; return self._done(t, 'change accepted; does not compile yet', UNVERIFIED) + '\n' + text
            return self._done(t, 'change accepted' + ('; compiles' if errors == [] else '; documentation, no test needed' if all(f.endswith(('.md', '.txt')) for f in t['allowed_files']) else '; no acceptance test'), UNVERIFIED)
        fails, missing, skipped = [], [], []
        for test in t['acceptance_tests']:
            status, detail = self.test_status(test)
            if status == FAILED and self.tested_later(test): status, detail = SKIPPED, 'not met yet; a later task with the same test decides'
            s.setdefault('tests', {})[test] = status
            self.event('microtask_test', task=t['task_id'], test=test, status=status, ok=status == PASSED, detail=detail[:300])
            if status == FAILED: fails.append(f'{test}: {detail}')
            elif status == BLOCKED: missing.append((test, status, detail))
            elif status == SKIPPED: skipped.append(test)
        if fails: return self.fail(t, 'test_failed', fails)
        broken = self.earlier_broken(t)
        if broken:   # this task's tests pass but an earlier task's test no longer does: the requirements conflict
            rolled = self.rollback_task(); s['status'] = FAILED; s['attempts'] += 1; self.stats['parked'] += 1; self.stats['contradictions'] = self.stats.get('contradictions', 0) + 1
            s['failures'].append('contradiction: ' + broken[0][:160])
            if self.strategies: self.strategies.failed('contradiction', t['allowed_files'][0])
            self.log(f'Microtaak {t["task_id"]} geparkeerd en geëscaleerd: tegenstrijdig met een eerdere taak ({broken[0][:160]})')
            self.event('microtask', task=t['task_id'], outcome='parked', failure='contradiction', details=broken[:4], rolled_back=rolled, escalate=True)
            self.idx += 1; self._open_task()
            return (f'MICROTASK {t["task_id"]} PARKED and escalated: its tests pass, but then an earlier task\'s test fails ({"; ".join(broken[:2])}). '
                    'The requirements conflict; its change was undone.\n' + self.prompt_text())
        if missing:
            for test, status, detail in missing: self.unproven.append((t['task_id'], test, status, detail))
            return self._done(t, 'acceptance test not run: ' + '; '.join(f'{x} {st} ({d[:80]})' for x, st, d in missing), BLOCKED)
        # 18-12 run 20261217-230132: Kotlin/C++ acceptance tests have no runner of their own here; the project's build+tests step
        # (Gradle) runs them and the Quality Gate judges that. A SKIPPED test makes the task UNVERIFIED, it never blocks the session.
        if skipped: return self._done(t, 'acceptance test runs in the project build, not per change: ' + ', '.join(skipped), UNVERIFIED)
        if set(t['acceptance_tests']) == {'check testcompile'}: return self._done(t, 'compiles again; proven only when the verification has executed it', UNVERIFIED)   # 19-12: cycle 108 took compiling for proof
        return self._done(t, 'acceptance tests pass', UNVERIFIED if self.state[t['task_id']].get('overridden') else PASSED)

    def _bytes(self, rel):
        try: return (self.base / rel).read_bytes() if (self.base / rel).is_file() else None
        except OSError: return None

    def _source(self, rel):
        try: return (self.base / rel.removeprefix('work/').removeprefix('w/src/')).read_text(encoding='utf-8', errors='replace')
        except (OSError, ValueError): return ''

    def proven(self):
        """Every task of the plan is done and proven by its test."""
        passed = {x for s in self.state.values() for x, st in (s.get('tests') or {}).items() if st == PASSED}   # several tasks may share one check
        return bool(self.tasks) and all(self.state[t['task_id']]['status'] == PASSED or (self.state[t['task_id']]['status'] == UNVERIFIED and t['acceptance_tests'] and set(t['acceptance_tests']) <= passed) for t in self.tasks)

    def tested_later(self, test):
        """A project check shared with a later task can only pass when that task is done: it must not roll this one back."""
        cmd = self.project_test(test) if self.project_test else ''
        return bool(cmd) and any(self.project_test(x) == cmd for t in self.tasks[self.idx + 1:] for x in t['acceptance_tests'])

    def test_status(self, test):
        """(PASSED | FAILED | SKIPPED | BLOCKED, detail). SKIPPED: no known way to run this file. BLOCKED: the sandbox cannot run it."""
        runner = runner_for(test)
        # 18-12 run 20261217-230132: 108 microtasks, none proven, because only node and pytest were known here. The project's own checks and
        # Gradle tests prove Kotlin and C++; locked acceptance files always go through them.
        if self.project_test and self.run_test and (not runner or str(test).startswith('acceptance/')) and (cmd := self.project_test(test)):
            if cmd not in self.ran:
                try: obs = str(self.run_test(cmd, 900))
                except Exception as e: obs = f'exit ? {e}'
                import nightshift_integrity, nightshift_stability as stab
                if obs.startswith('exit 0'): self.ran[cmd] = (PASSED, '')
                elif not re.match(r'exit 1\b', obs): self.ran[cmd] = (BLOCKED, 'the project check did not finish (time limit, missing tool or sandbox): ' + obs[:160])   # says nothing about the code, and nobody else has run it
                else: self.ran[cmd] = (FAILED, (' | '.join(nightshift_integrity.with_code(stab.compile_errors(obs, 3), self._source) or [l.strip() for l in obs.splitlines() if re.search(r'assert|FAILED|Error|expected', l)][:3]) or obs[:200])[:900])
            return self.ran[cmd]
        if not runner: return SKIPPED, 'no test runner known for this file type'
        if not self.run_test: return BLOCKED, 'commands are switched off, so no test can run'
        if self.tools is not None and not self.tools.get(runner): return BLOCKED, f'{runner} is not available in the sandbox (preflight)'
        try: obs = str(self.run_test(command(test, self.tools), 120))
        except Exception as e: obs = f'exit ? {e}'
        if no_runner(obs): return BLOCKED, 'the test runner could not start: ' + obs[:160]
        if obs.startswith('exit 0'): return PASSED, ''
        hits = [l.strip() for l in obs.splitlines() if re.search(r'not ok|Error|assert|FAIL|expected|actual', l, re.I)][:3]
        return FAILED, (' | '.join(hits) or obs[:200])[:400]

    def earlier_broken(self, t):
        out = []
        for prev in self.tasks[:self.idx]:
            if self.state[prev['task_id']]['status'] not in COMPLETE or not set(prev['allowed_files']) & set(t['allowed_files']): continue
            for test in prev['acceptance_tests']:
                if test in t['acceptance_tests'] or (self.state[prev['task_id']].get('tests') or {}).get(test) != PASSED: continue
                if self.test_status(test)[0] == FAILED: out.append(f'{prev["task_id"]} {test}')
        return out

    def fail(self, t, kind, details):
        s = self.state[t['task_id']]; s['attempts'] += 1; s['failures'].append(f'{kind}: {details[0][:160]}')
        if self.strategies:
            named = [f for f in t['allowed_files'] if any(PurePosixPath(f).name in str(d) for d in details)]   # the file the failure names, else the first
            for f in (named or t['allowed_files'])[:1]: self.strategies.failed(kind, f)
        # the same failure twice in a row -> switch approach (owner 18-12; was three times)
        if len(s['failures']) >= 2 and len(set(s['failures'][-2:])) == 1: kind_text = RECOVERY['repeated']
        else: kind_text = RECOVERY.get(kind, '')
        self.event('microtask', task=t['task_id'], outcome='failed', failure=kind, attempt=s['attempts'], details=details[:4])
        if s['attempts'] < t['max_attempts']:
            return (f'MICROTASK {t["task_id"]} NOT DONE YET ({kind}, attempt {s["attempts"]} of {t["max_attempts"]}):\n' + '\n'.join(f'- {d}' for d in details[:4])
                    + f'\nStrategy: {kind_text}.')
        rolled = self.rollback_task() if t['rollback_on_failure'] else []
        smaller = self._split(t, s)
        if smaller:
            return (f'MICROTASK {t["task_id"]} WAS TOO LARGE ({kind}, {s["attempts"]} attempts).' + (f' Its changes were undone ({", ".join(rolled)}).' if rolled else '')
                    + f' The controller split it into {", ".join(x["task_id"] for x in smaller)}.\n' + self.prompt_text())
        s['status'] = FAILED; self.stats['parked'] += 1
        self.log(f'Microtaak {t["task_id"]} geparkeerd na {s["attempts"]} pogingen ({kind})' + (f'; {len(rolled)} bestand(en) terug naar het begin van de taak' if rolled else ''))
        self.event('microtask', task=t['task_id'], outcome='parked', failure=kind, rolled_back=rolled)
        self.idx += 1; self._open_task()
        return (f'MICROTASK {t["task_id"]} PARKED after {s["attempts"]} attempts ({kind}).' + (f' Its changes were undone ({", ".join(rolled)}).' if rolled else '')
                + '\n' + self.prompt_text())

    def _split(self, t, s):
        """The model can not do this task: make it smaller, once. The last part keeps the tests; tasks that waited for this one wait for that part."""
        if not self.split_fn or t.get('part_of') or len(self.tasks) >= MAX_TASKS: return []
        try: raw = self.split_fn(t, s['failures'][-3:]) or []
        except Exception as e: self.log(f'Microtaak {t["task_id"]} opsplitsen lukte niet: {str(e)[:120]}'); return []
        parts = [dict(x, task_id=f'{t["task_id"]}{chr(97 + n)}', allowed_files=[f for f in x.get('allowed_files') or [] if f in t['allowed_files']] or t['allowed_files'], dependencies=[f'{t["task_id"]}{chr(96 + n)}'] if n else list(t['dependencies']), acceptance_tests=[], max_attempts=3, rollback_on_failure=t['rollback_on_failure']) for n, x in enumerate(raw[:3]) if isinstance(x, dict)]
        good, problems = validate(parts, self.base)
        if problems or len(good) < 2: self.log(f'Microtaak {t["task_id"]} niet opgesplitst: {"; ".join(problems[:2])[:200] or "geen kleinere delen"}'); return []
        for x in good: x['part_of'] = t['task_id']; x['acceptance_tests'] = []
        good[-1]['acceptance_tests'] = list(t['acceptance_tests'])
        for x in self.tasks: x['dependencies'] = [good[-1]['task_id'] if d == t['task_id'] else d for d in x['dependencies']]
        self.state.update({x['task_id']: {'status': 'pending', 'attempts': 0, 'tokens': 0, 'seconds': 0.0, 'failures': []} for x in good})
        s['status'] = SPLIT; self.tasks[self.idx:self.idx + 1] = good; self.stats['tasks'] += len(good) - 1; self.stats['split'] = self.stats.get('split', 0) + 1; self.renew = True
        self.event('microtask_split', task=t['task_id'], into=good, failures=s['failures'][-3:]); self.log(f'Microtaak {t["task_id"]} was te groot en is opgesplitst in {len(good)} kleinere: ' + ' → '.join(x['objective'][:60] for x in good))
        self._open_task(); return good

    def rollback_task(self):
        rolled = []; left = []
        for rel, data in self.checkpoint.items():
            if rel in self.conflicts.get((self.current or {}).get('task_id'), ()): left.append(rel); continue   # another task changed it since
            p = self.base / rel
            try:
                now = p.read_bytes() if p.is_file() else None
                if now == data: continue
                if data is None: p.unlink()
                else: p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data)
                if (p.read_bytes() if p.is_file() else None) != data: raise OSError('inhoud klopt niet na terugzetten')
                rolled.append(rel)
            except OSError as e: left.append(rel); self.log(f'Terugzetten van {rel} lukte niet: {str(e)[:120]}')
        if left: self.event('microtask_rollback_incomplete', task=(self.current or {}).get('task_id'), files=left); self.log(f'Niet alles is teruggezet: {", ".join(left)}.')
        if rolled: self.stats['task_rollbacks'] += 1
        self.rolled = list(dict.fromkeys([*self.rolled, *rolled])); return rolled

    def _done(self, t, why, status=PASSED):
        if status == PASSED and self.leans(t): status, why = UNVERIFIED, why + f'; builds on unproven {", ".join(self.leans(t))}'
        if self.strategies and status == PASSED:
            for f in t['allowed_files']: self.strategies.accepted(f, proven=True)
        for tid in self.paused:   # this task changed a file that a waiting task also holds: that file can not simply go back any more
            for rel, data in self.saved.get(tid, {}).items():
                if tid != t['task_id'] and rel in self.checkpoint and self.state[tid]['status'] == 'pending' and self._bytes(rel) != self.checkpoint[rel]: self.conflicts.setdefault(tid, set()).add(rel)
        s = self.state[t['task_id']]; s['status'] = status; s['seconds'] = round(time.monotonic() - self.started, 1)
        self.stats['done'] += 1; self.stats[status.lower()] += 1; self.stats['tokens_done'] += s['tokens']; self.stats['seconds_done'] += s['seconds']
        if s['attempts'] == 0 and status == PASSED: self.stats['first_pass'] += 1
        self.log(f'Microtaak {t["task_id"]} {status} ({why}; {s["attempts"] + 1} poging(en), {s["seconds"]:.0f} s)')
        self.event('microtask', task=t['task_id'], outcome=status, why=why, attempts=s['attempts'] + 1, seconds=s['seconds'], tokens=s['tokens'], overridden=s.get('overridden'))
        self.idx += 1; self._open_task()
        tail = {PASSED: '', UNVERIFIED: ' It is not proven by a test.', BLOCKED: ' Its acceptance test could not run, so the session cannot be fully approved until it does.'}[status]
        return f'MICROTASK {t["task_id"]} {status} ({why}).{tail}\n' + self.prompt_text()


def no_runner(obs):
    """The test could not run at all (no node/pytest in the sandbox): that says nothing about the change."""
    return bool(re.match(r'exit (127|\?)', obs) or re.search(r'No module named pytest|node: not found|command not found', obs[:600]))


def runner_for(rel):
    ext = PurePosixPath(rel).suffix.lower()
    return 'pytest' if ext == '.py' else ('node' if ext in ('.js', '.mjs', '.cjs') else None)


def command(rel, tools=None):
    ext = PurePosixPath(rel).suffix.lower()
    if ext == '.py': return f'{"python3" if (tools or {}).get("python3") and not (tools or {}).get("python") else "python"} -m pytest -q -x {rel}'
    if ext in ('.js', '.mjs', '.cjs'): return f'node --test {rel}'
    return ''


PREFLIGHT_TOOLS = ('node', 'npm', 'npx', 'python', 'python3', 'tsc', 'deno', 'bun', 'go', 'cargo', 'java', 'gcc', 'make', 'git')
PREFLIGHT = ('for x in ' + ' '.join(PREFLIGHT_TOOLS) + '; do if command -v $x >/dev/null 2>&1; then echo "tool $x yes"; else echo "tool $x no"; fi; done; '
             '(python3 -c "import pytest" 2>/dev/null || python -c "import pytest" 2>/dev/null) && echo "tool pytest yes" || echo "tool pytest no"; '
             'node --version 2>/dev/null | sed "s/^/version node /"; python3 --version 2>/dev/null | sed "s/^/version python /"')


def parse_preflight(obs):
    """{tool: bool} plus '_versions', or None when the probe itself did not run."""
    tools = {m.group(1): m.group(2) == 'yes' for m in re.finditer(r'(?m)^tool (\S+) (yes|no)\s*$', str(obs))}
    if not tools: return None
    tools['_versions'] = {m.group(1): m.group(2).strip() for m in re.finditer(r'(?m)^version (\S+) (.+)$', str(obs))}
    return tools
