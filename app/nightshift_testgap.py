"""Close the gap between a short goal and strict locked acceptance tests.

The owner writes "terug gaat één stand terug"; the locked test expects one exact structure. The model cannot see why its
version keeps failing and guesses cycle after cycle (15 December 2026: four cycles on the same two tests). This module
reads what the locked tests really expect and turns it into precise rules in plain words:
- at the start of a run, for all locked tests together (rules the goal does not state literally);
- during the run, for one test that keeps failing with the same name.
It only explains the tests. It never changes them, never writes code for the model and approves nothing."""
import json
import re
from pathlib import Path

LIMIT = 8
TEXT = {'type': 'string', 'maxLength': 900}
SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['items'],
          'properties': {'items': {'type': 'array', 'maxItems': LIMIT, 'items': {
              'type': 'object', 'additionalProperties': False, 'required': ['test', 'rule'],
              'properties': {'test': {'type': 'string', 'maxLength': 200}, 'rule': TEXT}}}}}
STREAK = 2          # the same test failed in this many checked cycles in a row
PER_SESSION = 3     # explanations per session at most: after that the test is not the problem
START_CHARS = 40000 # locked test text read at the start
RULES_CHARS = 4000  # rules text kept for every prompt


def failing_tests(text):
    """Failing tests that can be explained: the shared parser of nightshift_testlog, without whole files that do not load."""
    import nightshift_testlog as testlog
    return testlog.tests_only(testlog.failing(text))[:20]


def streak(state, names):
    """Count consecutive failures per test in session state; return the tests due for an explanation now."""
    old = state.get('acc_streak') or {}
    now = {n: int(old.get(n, 0)) + 1 for n in names}
    state['acc_streak'] = now
    done = state.setdefault('acc_explained', [])
    if len(done) >= PER_SESSION:
        return []
    return [n for n, k in now.items() if k >= STREAK and n not in done][:PER_SESSION - len(done)]


def test_files(root):
    root = Path(root)
    if not root.is_dir():
        return []
    return sorted(p for p in root.rglob('*') if p.is_file() and p.suffix in ('.js', '.mjs', '.cjs', '.ts', '.mts', '.py', '.jsx', '.tsx'))


def test_block(root, name, lines=45):
    """The source of the test called `name` (its first lines), or ''."""
    key = name.strip()
    for p in test_files(root):
        try:
            src = p.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError:
            continue
        for i, row in enumerate(src):
            if key in row or (key.replace(' ', '_') in row and 'def ' in row):
                end = i + 1
                while end < min(len(src), i + lines) and not re.match(r'\s*(test|it|describe)\s*\(|\s*def test', src[end]):
                    end += 1
                return f'{p.relative_to(root).as_posix()} line {i + 1}:\n' + '\n'.join(src[i:end])
    return ''


def failure_text(log, name, size=1400):
    """The assertion message for `name` in the log, without the stack trace."""
    import nightshift_testlog as testlog
    return testlog.failure(log, name, size)


INTRO = ('You help a smaller coding model that must make LOCKED acceptance tests pass. The tests are fixed; the code must follow them. '
         'The owner wrote a short goal; the tests are stricter than the goal. ')
RULE = ('For each test, write ONE rule in Dutch that states exactly what the test expects: the input and the exact result '
        '(values, order, structure, what happens at the edges). Use concrete values from the test. '
        'Do NOT write implementation code and do NOT tell how to write it; describe only the expected behaviour. '
        'Do not invent anything the test does not check. ')


def stuck_prompt(goal, blocks):
    parts = [INTRO + 'These tests keep failing in the same way; the model probably misreads what they expect. ' + RULE
             + 'A test checks many things; only one of them fails now. START the rule with the exact check that fails, taken from the failure message '
             '(what the code gives now and what the test expects), then add other checks of the test only when the model is likely to break them next. '
             'Keep each rule under 700 characters; never restate the whole test. '
             + 'test: the test name exactly as given. Return only JSON {"items":[{"test":"","rule":""}]}.',
             '', 'GOAL (data):', str(goal or '')[:6000]]
    for b in blocks:
        parts += ['', f'FAILING TEST: {b["name"]}', 'Test source (data):', b['source'] or '(not found)', 'Last failure (data):', b['failure'] or '(no message)']
    return '\n'.join(parts)


def start_prompt(goal, sources):
    return '\n'.join([INTRO + 'Read all locked tests before any work starts. List only the expectations that the goal does NOT state '
                      'literally and that a careful reader could get wrong (exact structures, orders, edge cases, error values, names). '
                      + RULE + f'At most {LIMIT}. test: the test name. Return only JSON {{"items":[{{"test":"","rule":""}}]}}; '
                      'an empty list when the goal already says everything.', '', 'GOAL (data):', str(goal or '')[:8000], '',
                      'LOCKED TESTS (data):', sources])


def usable(answer, names=None):
    rows = answer.get('items') if isinstance(answer, dict) else None
    if not isinstance(rows, list):
        return None
    out = []
    for r in rows[:LIMIT]:
        if not isinstance(r, dict):
            continue
        test, rule = ' '.join(str(r.get('test') or '').split())[:200], ' '.join(str(r.get('rule') or '').split())[:900]
        if len(rule) < 12 or (names and not any(test == n or test in n or n in test for n in names)):
            continue
        out.append({'test': test, 'rule': rule})
    return out


def ask(worker, prompt, purpose, names=None):
    """(items, by) or (None, why). Codex first when this run may use it; otherwise the run's own model, once."""
    import nightshift_goalcheck as goalcheck
    answer, why = goalcheck.by_codex(worker, prompt)
    items = usable(answer, names)
    if items is not None:
        return items, 'Codex'
    try:
        answer = worker.ask([{'role': 'user', 'content': prompt}], purpose, schema=SCHEMA, think=True, output_limit=6000)
    except Exception as e:   # a failing explanation must never stop the run
        return None, f'{why or "Codex niet gebruikt"}; lokaal model: {str(e)[:120]}'
    items = usable(answer, names)
    return (items, 'lokaal model') if items is not None else (None, why or 'geen bruikbaar antwoord')


def stuck_feedback(items):
    rows = '\n'.join(f'- Test "{r["test"]}": {r["rule"]}' for r in items)
    return ('Uitleg van NightShift: deze vergrendelde eindtest(s) faalden twee rondes achter elkaar op dezelfde manier. '
            'Zo werkt de test precies:\n' + rows + '\nPas de code hierop aan, en daarna je eigen tests in tests/. De eindtests zelf blijven ongewijzigd.')[:3900]


def start_rules(items):
    if not items:
        return ''
    return ('RULES FROM THE LOCKED ACCEPTANCE TESTS (read from the tests at the start of the run; the goal does not state them this precisely):\n'
            + '\n'.join(f'- {r["test"]}: {r["rule"]}' for r in items))[:RULES_CHARS]


def read_sources(root, limit=START_CHARS):
    out, size = [], 0
    for p in test_files(root):
        try:
            text = p.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        piece = f'===== {p.relative_to(root).as_posix()} =====\n{text}'
        if size + len(piece) > limit:
            piece = piece[:max(0, limit - size)] + '\n[... afgekapt]'
        out.append(piece); size += len(piece)
        if size >= limit:
            break
    return '\n'.join(out)
