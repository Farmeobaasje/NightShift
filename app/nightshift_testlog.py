"""A fair summary of a test log for a fixed number of characters.

Until 15 December NightShift kept the LAST 4000 characters of every test log. One failing test with a large diff
(400 lines) pushed every other failure, and even the list of failing test names, out of that tail: the model, the
criteria and the test explanation only saw one test, and one test was never explained.

digest() divides the budget instead: first the counts, then the name of every failing test, then for each failure
an equal share for its message (stack traces left out), and only what is left for the end of the log."""
import re

FILE_RE = re.compile(r'\.(m?[jt]sx?|cjs|py)$')
NOISE_RE = re.compile(r'^\s*-?\s*(retrying \w+ action|waiting \d+ms|\d+ × waiting for element to be visible, enabled and stable)\s*$')  # Playwright retries
STACK_RE = re.compile(r'^\s*(at\s|File "|node:internal|\^+\s*$)')
SUMMARY_RE = re.compile(r'^\s*(ℹ\s+(tests|suites|pass|fail|cancelled|skipped|todo)\b|Tests?:\s|Test Suites:|=+ .*(passed|failed|error).* =+$|Ran \d+ tests?|FAILED \(|OK\b)', re.I)
LOAD_RE = re.compile(r'^\s*(SyntaxError|ReferenceError|TypeError|ImportError|ModuleNotFoundError|Error \[ERR_[A-Z_]+\]|Cannot find module)\b')


def squeeze(lines):
    """Stack lines out (except the first one in a test file), and a run of the same line (a diff of sixteen zeros) as one line with a count."""
    out = []; where = None
    for r in lines:
        if NOISE_RE.match(r):
            continue
        if STACK_RE.match(r) or not r.strip():
            # Keep the FIRST stack line that points into the project's own test file: "'1' !== '0'" alone does not say which check failed.
            m = where is None and re.search(r'(?:file:///\w/src/|/)((?:acceptance|tests?|spec|__tests__)/[^\s:()]+:\d+)', r)
            if m and 'node_modules' not in r:
                where = m.group(1); out.append([f'  ↳ faalt op {where}', 1])
            continue
        r = r.rstrip()[:300]
        if out and out[-1][0] == r:
            out[-1][1] += 1
        else:
            out.append([r, 1])
    return [r if n == 1 else f'{r}   (×{n})' for r, n in out]


DIFF_RE = re.compile(r'^\s*[+-]\s')


def short_diff(lines, keep=12):
    """A long assertion diff (an expected object of 400 lines next to "actual: null") hides the one line that matters. Keep the start
    of the diff and every line after it (actual:, expected:, operator:), and name how many diff lines were left out."""
    diff = [i for i, r in enumerate(lines) if DIFF_RE.match(r)]
    if len(diff) <= keep * 2:
        return lines
    drop = set(diff[keep:])
    actual = next((r.strip().rstrip(',') for r in lines if re.match(r'^\s*actual:', r)), '')
    note = f'  … ({len(drop)} regels van de vergelijking weggelaten{"; " + actual if actual else ""})'
    out = []
    for i, r in enumerate(lines):
        if i == diff[keep]: out.append(note)
        if i not in drop: out.append(r)
    return out


TAP_RE = re.compile(r'^(\s*)(not ok|ok) \d+(?: - (.*?))?\s*(#\s*(?:SKIP|TODO)\b.*)?$', re.I)
TAP_NOISE = re.compile(r'^(Call log:|\+ actual - expected|-? ?attempting \w+ action|-? ?locator resolved to .*|-? ?element is visible, enabled and stable|-? ?scrolling into view if needed|-? ?done scrolling|-? ?retrying \w+ action.*|-? ?waiting \d+ms|-? ?(?:\d+ × )?waiting for element to be visible, enabled and stable|\^+)$')


def tap_failures(text):
    """Every failing test of a TAP report: [{name, message, block}]. The report puts the message in a block under "error: |-"; NightShift
    read only that first line until 19 December, so the model was told "error: |-" and had to guess for a whole night.
    A parent that fails only because of a subtest is left out: the subtest says why."""
    rows = str(text or '').splitlines(); out = []
    if not any(r.startswith('TAP version') or re.match(r'\s*not ok \d+', r) for r in rows): return out
    for i, r in enumerate(rows):
        m = TAP_RE.match(r)
        if not m or m.group(2).lower() != 'not ok' or m.group(4): continue
        pad = m.group(1); block = []
        if i + 1 < len(rows) and rows[i + 1].strip() == '---':
            for x in rows[i + 2:i + 2002]:
                if x.strip() == '...' and len(x) - len(x.lstrip()) <= len(pad) + 2: break
                block.append(x)
        if any(re.match(r"\s*failureType: '?subtestsFailed", x) for x in block): continue
        out.append({'name': ' '.join((m.group(3) or 'test').split())[:200], 'message': _tap_message(block), 'block': block})
    return out[:40]


def _tap_message(block, size=290):
    """The message on one line: what went wrong first, then the values and the place. No temporary paths: the same fault must read the same twice."""
    said, extra, where = [], {}, ''; k = 0; empty = ('', '|-', '|', '>-', '>')
    while k < len(block):
        m = re.match(r'^(\s*)(error|expected|actual|stack): ?(.*)$', block[k]); k += 1
        if not m: continue
        pad, key, rest = len(m.group(1)), m.group(2), m.group(3).strip(); body = []
        if rest in empty:
            while k < len(block) and (not block[k].strip() or len(block[k]) - len(block[k].lstrip()) > pad): body.append(block[k].strip()); k += 1
        if key == 'error': said = [rest.strip('\'"')] if rest not in empty else [b for b in dict.fromkeys(body) if b and not TAP_NOISE.match(b)]
        elif key == 'stack':
            hit = next((h for b in body if 'node:' not in b and (h := re.search(r'([^\s/()\\]+\.[cm]?[jt]sx?:\d+)(?::\d+)?\)?$', b))), None); where = hit.group(1) if hit else ''
        elif rest not in empty: extra[key] = rest
    out = ' / '.join(said)
    if said and 'strictly' in said[0] and 'actual' in extra and 'expected' in extra: out = f'{said[0]} actual: {extra["actual"][:90]} · expected: {extra["expected"][:90]}'
    elif 'actual' in extra and 'falsy value' in out: out += f' · actual: {extra["actual"]}'
    elif not said and extra: out = ' · '.join(f'{a}: {b}' for a, b in extra.items())
    tail = f' ({where})' if where else ''
    return out[:size - len(tail)].rstrip() + tail if out else ''


def failing(text):
    """Names of failing tests: node --test, pytest, unittest, jest/vitest, mocha. A whole FILE that fails is listed as well."""
    text = str(text or '')
    tail = text.split('failing tests:')[-1] if 'failing tests:' in text else text
    names = re.findall(r'^\s*✖\s+(.+?)\s+\(\d+(?:\.\d+)?m?s\)\s*$', tail, re.M)                           # node --test
    names += [m.split('::')[-1].strip() for m in re.findall(r'^FAILED\s+(\S+)', text, re.M)]          # pytest
    names += re.findall(r'^(?:FAIL|ERROR): (\w+) \(', text, re.M)                                       # unittest
    names += re.findall(r'^\s*●\s+(.+?)\s*$', text, re.M)                                               # jest / vitest
    if 'passing' in text and 'failing' in text:
        names += re.findall(r'^\s*\d+\)\s+(.+?):?\s*$', text, re.M)                                      # mocha
    if not names: names = [t['name'] for t in tap_failures(text)]                                         # TAP
    out = []
    for n in names:
        n = ' '.join(n.split())[:200]
        if n and n not in out and not n.startswith(('failing tests', 'tests ')):
            out.append(n)
    return out[:40]


def passing(text):
    """Names of tests that passed: node --test (✔), pytest -v (PASSED), unittest -v (... ok)."""
    text = str(text or '')
    names = re.findall(r'^\s*✔\s+(.+?)\s+\(\d+(?:\.\d+)?m?s\)\s*$', text, re.M)
    names += [m.split('::')[-1].strip() for m in re.findall(r'^(\S+::\S+)\s+PASSED', text, re.M)]
    names += re.findall(r'^(\w+) \([^)]*\)(?: \.\.\.|\n.*\.\.\.) ok\s*$', text, re.M)
    if not names: names = [m.group(3) for r in text.splitlines() if (m := TAP_RE.match(r)) and m.group(2).lower() == 'ok' and m.group(3) and not m.group(4)]   # TAP
    return list(dict.fromkeys(' '.join(n.split())[:200] for n in names))


def is_regression(failing_now, green_then):
    """A failing test counts as a regression of an earlier session only if it passed when that session closed.
    A whole file that fails (does not load) or a log without test names always counts: then nothing can be told apart.
    15 December: session 3 had its own new test "delen: heen en terug" in the shared acceptance file; NightShift called it a
    regression of sessions 1 and 2, so session 3 could never park and the run stopped with "herstelbudget uitgeput"."""
    failing_now = [n for n in (failing_now or []) if n]
    if not failing_now or not green_then or any(FILE_RE.search(n) for n in failing_now):
        return True
    return bool(set(failing_now) & set(green_then))


def tests_only(names):
    """Failing tests without whole files (a file that does not load is a code fault, not a test to explain)."""
    return [n for n in names if not FILE_RE.search(n)]


def failure(text, name, size=1200):
    """The message of one failing test from its LAST mention (the summary block), without stack lines, at most `size` characters."""
    tap = next((t for t in tap_failures(text) if t['name'] == name), None)
    if tap:
        rest = [r for r in tap['block'] if not re.match(r'^\s*(duration_ms|type|location|failureType|code|name|operator):', r) and 'node:' not in r and not TAP_NOISE.match(r.strip())]
        return (tap['message'] + '\n' + '\n'.join(short_diff(squeeze(rest))))[:size]
    rows = str(text or '').splitlines()
    for i in range(len(rows) - 1, -1, -1):
        if name in rows[i] and re.search(r'✖|FAILED|●|FAIL:|ERROR:|^\s*\d+\)', rows[i]):
            block = []
            for r in rows[i + 1:i + 1 + 2000]:
                if re.match(r'^\s*(✖|✔|ℹ|●|FAILED|PASSED|FAIL:|ERROR:|test at )', r) or re.match(r'^\s*\d+\)\s', r):
                    break
                block.append(r)
            out, size_now = [], 0
            for piece in short_diff(squeeze(block)):
                if size_now + len(piece) + 1 > size:
                    out.append('  … (rest van deze melding weggelaten)'); break
                out.append(piece); size_now += len(piece) + 1
            return '\n'.join(out)
    return ''


def load_errors(text, size=800):
    """Errors that stop a test file from loading at all (syntax error, missing module), with the line that points at the cause."""
    rows = str(text or '').splitlines(); out = []
    for i, r in enumerate(rows):
        if LOAD_RE.match(r) and r.strip() not in out:
            ctx = [x.rstrip()[:200] for x in rows[max(0, i - 3):i] if x.strip() and not STACK_RE.match(x)]
            out += ctx + [r.strip()[:300]]
        if sum(len(x) + 1 for x in out) >= size:
            break
    return '\n'.join(out)[:size]


def digest(text, budget=4000):
    """At most `budget` characters that name EVERY failing test. Without failures: the end of the log, as before."""
    text = str(text or '')
    if len(text) <= budget:
        return text
    names = failing(text)
    loads = load_errors(text)
    if not names and not loads:
        return text[-budget:]
    counts = [r.strip() for r in text.splitlines() if SUMMARY_RE.match(r)][-8:]
    head = ['[samenvatting van NightShift: elke falende test krijgt een deel van de ruimte]']
    if counts:
        head.append(' · '.join(dict.fromkeys(counts)))
    if names:
        head.append(f'FALENDE TESTS ({len(names)}): ' + ' | '.join(names))
    if loads:
        head += ['LAADFOUT:', loads]
    out = '\n'.join(head)
    rest = budget - len(out) - 200
    tests = names[:12]
    if tests and rest > 0:
        share = max(160, rest // (len(tests) + 1))  # one share stays for the end of the log
        for n in tests:
            msg = failure(text, n, share - len(n) - 10)
            out += f'\n--- ✖ {n}\n' + (msg or '(geen melding gevonden)')
    left = budget - len(out) - 40
    if left > 200:
        end = '\n'.join(r for r in squeeze(text[-(left * 4):].splitlines()) if not DIFF_RE.match(r))  # the diff is already above
        out += '\n--- einde van het log ---\n' + end[-left:]
    return out[:budget]
