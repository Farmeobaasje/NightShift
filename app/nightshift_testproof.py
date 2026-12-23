"""Proof that tests really ran, and that they still test something (owner 19-12, after cycles 106-108 of run 20261217-230132).

A session closed with 6/6 while a changed test was hollowed out and never executed: the locked gates do not run the project's own tests and
"it compiles again" was taken for proof. Three independent parts, the same for every language (one table per language, no project rules):

1. Integrity of a test file: scan() finds checks that can not fail, compare() finds what a new version lost against the last good version.
2. Execution proof: reports and logs of the test runners, read per test. Exit code 0 alone proves nothing.
3. The verdict per file. Only PROVEN counts. Every doubt leaves the requirement unproven, and no model can overrule it.
Standard library only. This module runs nothing and changes no project file; nightshift.py does that."""
from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path, PurePosixPath

PROVEN, FAILED, SKIPPED, NOT_RUN, NOT_COMPILED, DOUBT, REMOVED = 'PROVEN', 'FAILED', 'SKIPPED', 'NOT_RUN', 'NOT_COMPILED', 'DOUBT', 'REMOVED'
NL = {PROVEN: 'uitgevoerd en geslaagd', FAILED: 'uitgevoerd, maar faalt', SKIPPED: 'overgeslagen', NOT_RUN: 'geen bewijs van uitvoering', NOT_COMPILED: 'compileert niet', DOUBT: 'de test is verzwakt of controleert niets', REMOVED: 'de test is verwijderd'}
# a change that brings one of these in is refused at once; the others are judged when the cycle is verified (a test may be written in steps)
AT_ONCE = ('self_compare', 'always_true', 'disabled', 'swallowed', 'ignored_parameter')
WHAT = {
    'self_compare': 'an assertion compares something with itself',
    'always_true': 'an assertion can not fail',
    'reproduces_expected': 'the expected value comes from the same call as the actual value',
    'ignored_parameter': 'a test helper gets a value and ignores it',
    'disabled': 'a test is switched off or skipped',
    'swallowed': 'a failing assertion is caught and hidden',
    'unreachable': 'the assertions come after a return',
    'no_assertion': 'a test checks nothing',
    'copies_production': 'the test file holds its own copy of production code',
    'test_removed': 'a test of the last good version is gone',
    'assertion_lost': 'an assertion of the last good version is gone or changed',
    'input_changed': 'a value that an assertion uses was changed',
}
LANG = {'.kt': 'kt', '.kts': 'kt', '.java': 'java', '.cs': 'cs', '.go': 'go', '.rs': 'rs', '.py': 'py', '.js': 'js', '.mjs': 'js', '.cjs': 'js', '.jsx': 'js', '.ts': 'js', '.tsx': 'js', '.mts': 'js',
        '.c': 'cpp', '.cc': 'cpp', '.cpp': 'cpp', '.cxx': 'cpp', '.h': 'cpp', '.hpp': 'cpp'}


def sha(data): return hashlib.sha256(data if isinstance(data, bytes) else str(data or '').encode('utf-8', 'replace')).hexdigest()
def language(rel): return LANG.get(PurePosixPath(rel).suffix.lower(), '')
def squeeze(s): return re.sub(r'''("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')|\s+''', lambda m: m.group(1) or '', s)   # layout out, text in strings stays


# ---------------------------------------------------------------- reading source: comments out, strings masked, same length
def lex(text, lang):
    """(code without comments, the same with the content of strings masked). Both keep every position."""
    code, mask = list(text), list(text); i, n = 0, len(text); quotes = {'py': '"\'', 'js': '"\'`', 'go': '"`\''}.get(lang, '"\'')
    def blank(a, b, *lists):
        for lst in lists:
            for k in range(a, min(b, n)):
                if lst[k] != '\n': lst[k] = ' '
    while i < n:
        c = text[i]; two = text[i:i + 2]
        if (lang == 'py' and c == '#') or (lang != 'py' and two == '//'):
            e = text.find('\n', i); e = n if e < 0 else e; blank(i, e, code, mask); i = e; continue
        if lang != 'py' and two == '/*':
            e = text.find('*/', i + 2); e = n if e < 0 else e + 2; blank(i, e, code, mask); i = e; continue
        if c in quotes:
            if c == "'" and lang not in ('py', 'js') and not re.match(r"'(?:\\.[^']{0,8}|[^'\\\n]{1,2})'", text[i:i + 14]): i += 1; continue   # a lifetime, not a character
            q = c * 3 if text.startswith(c * 3, i) and lang in ('py', 'kt', 'java', 'cs') else c; e = i + len(q)
            while e < n and not text.startswith(q, e):
                if text[e] == '\\' and not (lang == 'go' and c == '`'): e += 1
                elif text[e] == '\n' and len(q) == 1 and c != '`': break
                e += 1
            for k in range(i + len(q), min(e, n)):
                if mask[k] != '\n': mask[k] = '_'
            i = min(e + len(q), n); continue
        i += 1
    return ''.join(code), ''.join(mask)


def close(mask, i):
    """Position just after the bracket that closes the one at i."""
    pair = {'(': ')', '[': ']', '{': '}'}; want = []
    for k in range(i, len(mask)):
        c = mask[k]
        if c in pair: want.append(pair[c])
        elif c in ')]}':
            if not want or want.pop() != c: return k
            if not want: return k + 1
    return len(mask)


def split_args(code, mask):
    """Top-level commas of an argument list."""
    out, depth, last = [], 0, 0
    for k, c in enumerate(mask):
        if c in '([{': depth += 1
        elif c in ')]}': depth -= 1
        elif c == ',' and depth == 0: out.append(code[last:k]); last = k + 1
    out.append(code[last:]); return [a.strip() for a in out if a.strip()]


WORDS = {'if', 'for', 'while', 'switch', 'catch', 'try', 'synchronized', 'return', 'new', 'when', 'do', 'else', 'using', 'lock', 'foreach', 'function', 'match', 'loop', 'sizeof', 'with', 'super', 'this', 'await', 'typeof'}
DEF = {
    'kt': r'\bfun\s+(?:<[^>]*>\s*)?(?:[\w.<>?]+\.)?(`[^`\n]+`|\w+)\s*(\()', 'rs': r'\bfn\s+(\w+)\s*(?:<[^>{]*>)?\s*(\()', 'go': r'\bfunc\s+(?:\([^)]*\)\s*)?(\w+)\s*(\()',
    'java': r'(?<![\w.])(?:[\w<>\[\],.?]+\s+)+(\w+)\s*(\()', 'cs': r'(?<![\w.])(?:[\w<>\[\],.?]+\s+)+(\w+)\s*(\()', 'cpp': r'(?<![\w.>])((?:\w+::)*\w+)\s*(\()',
    'js': r'\bfunction\s*\*?\s+(\w+)\s*(\()|\b(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:function\s*\w*\s*)?(\()',
}


def functions(code, mask, lang):
    """[{name, head, params, body, start, end, at}] of every named function; head holds the annotations and modifiers."""
    out = []
    if lang == 'py':
        lines = mask.split('\n'); pos = [0]
        for l in lines: pos.append(pos[-1] + len(l) + 1)
        for k, l in enumerate(lines):
            m = re.match(r'(\s*)(?:async\s+)?def\s+(\w+)\s*\(', l)
            if not m: continue
            a = pos[k] + m.end() - 1; b = close(mask, a); colon = mask.find(':', b); ind = len(m.group(1)); e = mask.count('\n', 0, colon) + 1
            end = e
            while end < len(lines) and (not lines[end].strip() or len(lines[end]) - len(lines[end].lstrip()) > ind): end += 1
            h = k
            while h and (lines[h - 1].strip().startswith('@') or (lines[h - 1].strip() and h - 1 and not re.match(r'\s*(?:def|class|return|\w+\s*=)', lines[h - 1]) and lines[h - 1].strip()[0] in ')]}')): h -= 1
            stop = min(pos[end], len(code)) if end < len(pos) else len(code)
            out.append(dict(name=m.group(2), head=code[pos[h]:pos[k]], params=code[a + 1:b - 1], body=(colon + 1, stop), start=pos[h], end=stop, depth=ind))
        return out
    for m in re.finditer(DEF.get(lang) or r'(?!)', mask):
        name = m.group(1) or (m.group(3) if m.lastindex and m.lastindex >= 3 else None); a = m.end() - 1
        if not name or name in WORDS: continue
        b = close(mask, a); rest = mask[b:b + 400]
        if lang == 'js': t = re.match(r'\s*(?::[^={]+)?(?:=>)?\s*', rest)
        elif lang == 'kt': t = re.match(r'\s*(?::\s*[\w.<>?, ()*-]+?)?\s*(?=[{=])', rest)
        elif lang == 'rs': t = re.match(r'\s*(?:->\s*[^{;]+)?\s*(?=\{)', rest)
        elif lang == 'go': t = re.match(r'\s*(?:\([^)]*\)|[\w.*\[\]]+)?\s*(?=\{)', rest)
        elif lang == 'java': t = re.match(r'\s*(?:throws\s+[\w.,\s]+)?(?=\{)', rest)
        else: t = re.match(r'\s*(?:const|noexcept|override|\s)*(?=\{)', rest)
        if not t: continue
        s = b + t.end()
        if s >= len(mask): continue
        if mask[s] == '{': e = close(mask, s); body = (s + 1, e - 1)
        elif lang == 'kt' and mask[s] == '=':
            e = s + 1
            while e < len(mask):
                if mask[e] in '([{': e = close(mask, e); continue
                if mask[e] == '\n' and not re.match(r'\s*(?:[.?:+*/&|-]|=)', mask[e + 1:e + 80]) and mask[s + 1:e].strip(): break
                if mask[e] in ')}': break
                e += 1
            body = (s + 1, e)
        elif lang == 'js' and '=>' in rest[:t.end()]:
            e = mask.find('\n', s); e = len(mask) if e < 0 else e; body = (s, e)
        else: continue
        cut = mask.rfind('\n', 0, m.start()) + 1; cut = max(cut, max(mask.rfind(x, cut, m.start()) for x in '{};') + 1)   # modifiers on this line, annotations above it
        while cut and mask[cut - 1] == '\n':
            up = mask.rfind('\n', 0, cut - 1) + 1; l = mask[up:cut - 1].strip()
            if not (re.match(r'[@\[]|#\[', l) or (l and re.fullmatch(r'[\w<>\[\], .]+|[^;{}]*[)\]]', l) and not re.search(r'[=;{}]', l) and re.match(r'(?:public|private|internal|static|suspend|async|override|protected|final|template|pub)\b', l))): break
            cut = up
        out.append(dict(name=name.strip('`'), head=code[cut:m.start()] + m.group(0)[:m.group(0).find(name)], params=code[a + 1:b - 1], body=body, start=cut, end=max(e, body[1]), depth=mask.count('{', 0, m.start()) - mask.count('}', 0, m.start())))
    return out


TEST_HEAD = {'kt': r'@(?:\w+\.)*(?:\w*Test|Theory|Property)\b', 'java': r'@(?:\w+\.)*(?:\w*Test|Theory|Property)\b', 'cs': r'\[[^\]]*\b(?:Fact|Theory|Test|TestCase\w*|TestMethod|DataTestMethod)\b', 'rs': r'#\[(?:\w+::)*(?:test|rstest|test_case)\b'}
OFF = {'kt': r'@(?:\w+\.)*(?:Ignore|Disabled)\w*', 'java': r'@(?:\w+\.)*(?:Ignore|Disabled)\w*', 'cs': r'\bSkip\s*=|\[\s*Ignore|\bExplicit\b', 'rs': r'#\[ignore', 'py': r'@(?:pytest\.mark\.(?:skip\b|xfail\b)|(?:unittest\.)?(?:skip\b|expectedFailure))'}
SKIP_CALL = re.compile(r'\b(?:pytest\.(?:skip|xfail)|self\.skipTest|t\.Skip(?:f|Now)?|Assert\.(?:Ignore|Inconclusive|Skip)|GTEST_SKIP|assumeTrue\s*\(\s*false|assumeFalse\s*\(\s*true)\b')
JS_TEST = re.compile(r'(?<![\w.$])(?:(x|f)?(test|it|specify)((?:\.\w+)*))\s*(\()')


def cases(text, lang, parsed=None):
    """Every test of a file: [{name, params, body, off, only}]."""
    code, mask, funcs = parsed or parse(text, lang); out = []
    if lang == 'js':
        for m in JS_TEST.finditer(mask):
            a = m.end() - 1; e = close(mask, a); args = split_args(code[a + 1:e - 1], mask[a + 1:e - 1]); mods = m.group(3) or ''
            if not args or not re.match(r'''["'`]''', args[0]) : 
                if '.each' in mods and e < len(mask) and mask[e:e + 1] == '(':
                    a = e; e = close(mask, a); args = split_args(code[a + 1:e - 1], mask[a + 1:e - 1])
                if not args or not re.match(r'''["'`]''', args[0]): continue
            off = m.group(1) == 'x' or '.skip' in mods or '.todo' in mods or bool(re.search(r'\b(?:skip|todo)\s*:\s*(?!false)', mask[a:e].split('=>')[0][:300])) or len(args) < 2
            out.append(dict(name=args[0][1:-1], params='', body=(a + 1, e - 1), off=off, only=m.group(1) == 'f' or '.only' in mods))
        return out
    if lang == 'cpp':
        for m in re.finditer(r'\b(TEST|TEST_F|TEST_P|TYPED_TEST|TEST_CASE|SCENARIO|BOOST_AUTO_TEST_CASE)\s*(\()', mask):
            a = m.end() - 1; e = close(mask, a); args = split_args(code[a + 1:e - 1], mask[a + 1:e - 1]); s = re.match(r'\s*\{', mask[e:e + 60])
            if not args or not s: continue
            b = close(mask, e + s.end() - 1); name = '.'.join(x.strip('"') for x in (args[:2] if m.group(1).startswith(('TEST_F', 'TEST_P', 'TYPED')) or m.group(1) == 'TEST' else args[:1]))
            out.append(dict(name=name, params='', body=(e + s.end(), b - 1), off='DISABLED_' in name, only=False))
        return out
    junit3 = lang in ('kt', 'java') and re.search(r'\bTestCase\b', mask)
    for f in funcs:
        if lang == 'py': yes = f['name'].startswith('test')
        elif lang == 'go': yes = bool(re.match(r'(?:Test|Fuzz)(?![a-z])', f['name']))
        else: yes = bool(re.search(TEST_HEAD.get(lang) or r'(?!)', f['head'])) or bool(junit3 and f['name'].startswith('test'))
        if yes: out.append(dict(name=f['name'], params=f['params'], body=f['body'], off=bool(re.search(OFF.get(lang) or r'(?!)', f['head'])), only=False))
    return out


LIB = r'''["'](?:node:)?(?:assert|chai|@std/assert|jsr:@std/assert[^"']*|uvu/assert)(?:/strict)?["']'''
def aliases(text, lang):
    """An assertion library under another name (import a from 'node:assert', { equal }, a := assert.New(t)) gets its own name back."""
    if lang == 'go':
        for a in set(re.findall(r'\b(\w+)\s*:?=\s*(?:assert|require|is)\.New\(', text)): text = re.sub(rf'(?<![\w.]){a}(?=\s*\.\s*[A-Z]\w*\()', 'assert', text)
        return text
    if lang != 'js': return text
    whole = re.findall(rf'import\s+(?:\*\s*as\s+)?(\w+)\s*(?:,\s*\{{[^}}]*\}}\s*)?from\s*{LIB}', text) + re.findall(rf'\b(\w+)\s*=\s*require\(\s*{LIB}\s*\)', text)
    parts = re.findall(rf'import\s+(?:\w+\s*,\s*)?\{{([^}}]*)\}}\s*from\s*{LIB}', text) + re.findall(rf'\{{([^{{}}]*)\}}\s*=\s*require\(\s*{LIB}\s*\)', text)
    for a in set(whole) - {'assert', 'chai'}: text = re.sub(rf'(?<![\w$.]){re.escape(a)}(?=\s*[.(])', 'assert', text)
    for x in (y.strip() for p in parts for y in p.split(',') if y.strip()):
        m = re.match(r'(\w+)(?:\s*(?:as|:)\s*(\w+))?$', x)
        if m and m.group(1) not in ('expect', 'assert', 'strict'): text = re.sub(rf'(?<![\w$.]){re.escape(m.group(2) or m.group(1))}(?=\()', 'assert.' + m.group(1), text)
        elif m and m.group(2): text = re.sub(rf'(?<![\w$.]){re.escape(m.group(2))}(?=\s*[.(])', 'expect' if m.group(1) == 'expect' else 'assert', text)
    return text


def parse(text, lang):
    text = aliases(text, lang); code, mask = lex(text, lang); return code, mask, functions(code, mask, lang)


# ---------------------------------------------------------------- assertions
CALL = re.compile(r'(?<![\w$])((?:[\w$]+\s*\.\s*)?(?:assert\w*|Assert\w*|expect\w*|EXPECT_\w+|ASSERT_\w+|CHECK\w*|REQUIRE\w*|BOOST_\w+|verify\w*)!?(?:\s*\.\s*\w+)*|(?:require|t|Assert|assert)\s*\.\s*\w+|fail|(?:pytest\s*\.\s*)?raises)\s*(\()')
GO_FAIL = re.compile(r'^t\s*\.\s*(?:Error|Errorf|Fatal|Fatalf|Fail|FailNow)$')
EQUAL = re.compile(r'(?:equal|same|_eq|\.eq|\bis$|arrayequals|strictequal|deepequal)', re.I); NEGATIVE = re.compile(r'not|_ne\b|_ne!|unequal|differ', re.I)
LITERAL = re.compile(r'(?:[-+]?[\d.][\w.]*|true|false|null|nil|None|True|False|undefined|"[^"]*"|\'[^\']*\')$')


def _call_ok(name, lang):
    n = squeeze(name)
    if n.startswith('t.'): return lang == 'go' and bool(GO_FAIL.match(n)) or lang == 'js' and bool(re.match(r't\.(?:is|not|deepEqual|true|false|truthy|falsy|throws|assert|equal|ok|same|strictEqual|snapshot|pass|fail|regex|like)', n))
    if n.startswith('require.'): return lang == 'go'
    return not n.endswith(('.Companion', '.Rule', 'assertionError', 'AssertionError'))


def assertions(code, mask, span, lang):
    """[(text, name, args, position)] of every assertion in this part of the file."""
    a, b = span; out = []; last = -1
    for m in CALL.finditer(mask, a, b):
        if m.start() < last or not _call_ok(m.group(1), lang) or re.match(r'\s*(?:AssertionError|expected\b)', m.group(1)) and 'expected' == squeeze(m.group(1)): continue
        if re.search(r'\b(?:fun|def|func|fn|function|void|new)\s+$', mask[max(0, m.start() - 12):m.start()]): continue
        s = m.end() - 1; e = min(close(mask, s), b); args = split_args(code[s + 1:e - 1], mask[s + 1:e - 1]); tail = e
        while (t := re.match(r'\s*\.\s*\w+(?:\s*(\())?', mask[tail:b])) and re.match(r'(?:\w+\.)?(?:expect|assertThat|verify)', squeeze(m.group(1))):
            tail = close(mask, tail + t.end() - 1) if t.group(1) else tail + t.end()
        out.append((code[m.start():tail], squeeze(m.group(1)), args, m.start())); last = tail
    if lang == 'py':
        for m in re.finditer(r'(?m)^[ \t]*assert\b(?!\s*\()|(?<=[:;])\s*assert\s', mask[a:b]):
            s = a + m.end(); k = s
            while k < b and mask[k] != '\n':
                if mask[k] in '([{': k = close(mask, k); continue
                if mask[k] == '\\' and mask[k + 1:k + 2] == '\n': k += 1
                k += 1
            parts = split_args(code[s:k], mask[s:k]); out.append((code[s:k].strip(), 'assert', parts[:1], s))
        for m in re.finditer(r'(?m)^[ \t]*assert\s*(\()', mask[a:b]):   # assert (x == y), maybe with more after it
            s = a + m.start(1); k = close(mask, s); line = mask.find('\n', k); line = b if line < 0 else min(line, b)
            if not any(p == s or abs(p - s) < 8 for _, _, _, p in out): out.append((code[s:line].strip(), 'assert', split_args(code[s:line], mask[s:line])[:1], s))
    for m in re.finditer(r'(?m)^[ \t]*([^\n={}]+?)\s+(should(?:Be|Equal|NotBe)\w*)\s+([^\n]+)$', mask[a:b]):
        x = a + m.start(1); out.append((code[x:a + m.end()], 'shouldEqual' if 'Not' not in m.group(2) else 'shouldNotBe', [code[a + m.start(1):a + m.end(1)], code[a + m.start(3):a + m.end(3)]], x))
    for m in re.finditer(r'(?m)^[ \t]*[^\n]*?\.\s*(?:Should\s*\(\s*\)|should)\s*\.[^\n]+$', mask[a:b]):   # x.Should().Be(1), x.should.equal(1)
        if not any(a + m.start() <= p < a + m.end() for _, _, _, p in out): out.append((code[a + m.start():a + m.end()].strip(), 'expectShould', [], a + m.start()))
    return sorted(out, key=lambda r: r[3])


def meaning(text, name, args):
    """An assertion without its free text message and layout: what it really checks."""
    if name.startswith(('expect', 'verify')) or 'assertThat' in name: return squeeze(text)
    rows = list(args)
    if len(rows) >= 2 and re.match(r'[f$]?"', rows[0]) and (len(rows) >= 3 or re.search(r'(?:True|False|Null)$', name)): rows = rows[1:]
    return f'{name.split(".")[-1]}({",".join(squeeze(x) for x in rows)})'


def _top(expr, lang, ops):
    """Split an expression on the first of these operators at top level: (left, operator, right) or None."""
    _, mask = lex(expr, lang); depth = 0; k = 0
    while k < len(mask):
        c = mask[k]
        if c in '([{': depth += 1
        elif c in ')]}': depth -= 1
        elif depth == 0:
            for op in ops:
                if mask.startswith(op, k) and not (op[0].isalpha() and (mask[k - 1:k].isalnum() or mask[k + len(op):k + len(op) + 1].isalnum())): return expr[:k].strip(), op, expr[k + len(op):].strip()
        k += 1
    return None


def constant(expr, lang, want=True):
    """Is this condition always `want`?"""
    e = expr.strip()
    while e.startswith('(') and close(lex(e, lang)[1], 0) == len(e): e = e[1:-1].strip()
    yes, no = ('true', 'True', '1', '!false', 'not False', '!0'), ('false', 'False', '0', '!true', 'not True')
    if e in (yes if want else no): return True
    if want and (x := _top(e, lang, ('||', ' or '))) and (constant(x[0], lang) or constant(x[2], lang)): return True
    if not want and (x := _top(e, lang, ('&&', ' and '))) and (constant(x[0], lang, False) or constant(x[2], lang, False)): return True
    x = _top(e, lang, ('===', '==', '!==', '!=', '>=', '<='))
    if not x: return False
    left, op, right = squeeze(x[0]), x[1], squeeze(x[2])
    if _top(e, lang, ('&&', '||', ' and ', ' or ')): return False
    if left == right: return (op in ('==', '===', '>=', '<=')) == want
    if want and op == '>=' and right == '0' and re.search(r'(?:\.size(?:\(\))?|\.length(?:\(\))?|\.count(?:\(\))?|\.Count|\.Length|^len\(.*\))$', left): return True
    return bool(LITERAL.match(left) and LITERAL.match(right) and op in ('==', '===') and (left == right) == want)


def pair(name, args, text, lang):
    """(expected, actual) of an equality assertion, or None."""
    m = re.match(r'^\w*expect\((.*)\)\.(?:to\.)?(?:be\.)?(?:toBe|toEqual|toStrictEqual|toMatchObject|equal|equals|eql|eq)\((.*)\);?$', squeeze(text)) if name.startswith('expect') else None
    if m: return m.group(2), m.group(1)
    m = re.match(r'^(?:\w+\.)?assertThat\((.*)\)\.(?:isEqualTo|isSameAs|isSameInstanceAs)\((.*)\);?$', squeeze(text))
    if m: return m.group(2), m.group(1)
    if EQUAL.search(name) and not NEGATIVE.search(name) and len(args) >= 2 and not name.startswith('expect'):
        rows = args[1:] if len(args) >= 3 and (re.match(r'[f$]?"', args[0]) or args[0] == 't') else args
        return (squeeze(rows[0]), squeeze(rows[1])) if len(rows) >= 2 else None
    if name == 'assert' and args and not _top(args[0], lang, ('&&', '||', ' and ', ' or ')) and (x := _top(args[0], lang, ('===', '==', ' is '))): return squeeze(x[0]), squeeze(x[2])
    return None


DECL = re.compile(r'(?m)^[ \t]*(?:(?:private |final |static |internal )*(?:val|var|const|let|auto|final|let mut)\s+)?(?:[A-Z][\w<>\[\], .]*\s+|(?:int|long|short|byte|char|float|double|boolean|bool|string|unsigned|size_t|u?int\d+(?:_t)?)\s+)?([A-Za-z_$][\w$]*)\s*(?::\s*[^=\n]+?)?\s*(:?=)(?![=>])\s*')


def definitions(code, mask, span):
    """{name: [(expression, position after it, position of it)]} of the values set in this part of the file."""
    out = {}; a, b = span
    for m in DECL.finditer(mask, a, b):
        e = m.end()
        while e < b and mask[e] not in '\n;':
            if mask[e] in '([{': e = close(mask, e); continue
            if mask[e] in ')]}': break
            e += 1
        if e > b: e = b
        out.setdefault(m.group(1), []).append((code[m.end():e].strip(), e, m.start()))
    return out


def params(raw, lang):
    """Names of the parameters."""
    _, mask = lex(raw, lang); out = []
    for p in split_args(raw, mask):
        p = re.sub(r'=.*', '', p, flags=re.S).strip(); p = re.sub(r'^(?:@\w+(?:\([^)]*\))?\s*)+', '', p)
        if lang in ('kt', 'rs', 'js', 'py'): n = re.match(r'(?:vararg |crossinline |noinline |mut |\.\.\.)*([A-Za-z_$][\w$]*)', p); n = n.group(1) if n else ''
        elif lang == 'go': n = (re.match(r'\w+', p) or [''])[0]
        else: n = (re.findall(r'[A-Za-z_]\w*', re.sub(r'\[[^\]]*\]$', '', p)) or [''])[-1]
        if n and n not in ('self', 'cls', 'this') and not n.startswith('_'): out.append(n)
    return out


def scan(rel, text, production=()):
    """[(kind, detail)] for everything in a test file that can not fail or does not count. `production`: names that production code defines."""
    lang = language(rel)
    if not lang or not str(text or '').strip(): return []
    parsed = parse(text, lang); code, mask, funcs = parsed; tests = cases(text, lang, parsed); out = []
    add = lambda kind, detail: out.append((kind, re.sub(r'\s+', ' ', detail).strip()[:220]))
    where = lambda p: next((t['name'] for t in reversed(tests) if t['body'][0] <= p <= t['body'][1]), '') or next((f['name'] for f in reversed(funcs) if f['body'][0] <= p <= f['body'][1]), '')
    found = assertions(code, mask, (0, len(code)), lang)
    defs = {}
    for t, name, args, p in found:
        short = f'{where(p)}: {t}'; low = name.lower(); p2 = pair(name, args, t, lang)
        if p2 and p2[0] == p2[1]: add('always_true' if LITERAL.match(p2[0]) else 'self_compare', short); continue
        cond = None
        if re.search(r'(?:assert|expect)_?(?:is)?_?true$|^assert!?$|^debug_assert!$|^(?:check|require)$', low) or low in ('t.true', 't.truthy', 't.ok', 'assert.ok', 'assert.istrue', 'assert.true'): cond = True
        elif re.search(r'(?:assert|expect)_?(?:is)?_?false$', low) or low in ('t.false', 't.falsy', 'assert.isfalse', 'assert.false'): cond = False
        rows = [x for x in args if not re.match(r'[f$]?"', x) and x != 't'] or args
        if cond is not None and rows and constant(rows[0], lang, cond): add('always_true', short); continue
        m = re.match(r'^expect\((.*)\)\.(?:to\.)?(?:be\.)?(toBeTruthy\(\)|toBe\(true\)|true|ok|toBeFalsy\(\)|toBe\(false\)|false);?$', squeeze(t))
        if m and constant(m.group(1), lang, not re.search('alse|alsy', m.group(2))): add('always_true', short); continue
        if p2 and 'same' not in (name + t).lower():   # identity of two calls is a real claim. Expected and actual from the same call, with nothing happening in between
            scope = next((x['body'] for x in reversed([*funcs, *tests]) if x['body'][0] <= p <= x['body'][1]), (0, len(code)))
            d = defs.setdefault(scope, definitions(code, mask, scope))
            def real(x):
                r = d.get(x) or []
                if len(r) != 1 or r[0][1] > p: return x
                if LITERAL.match(squeeze(r[0][0])): return r[0][0]
                other = [q for y in p2 if y != x for q in d.get(y) or []]; rest = ''.join(c for k, c in enumerate(mask[r[0][1]:p], r[0][1]) if not any(q[2] <= k < q[1] for q in other))
                return squeeze(r[0][0]) if rest.strip(' \t\n;') in ('', 'assert') else x   # something happened in between: "before" and "after" may well differ
            a, b = real(p2[0]), real(p2[1])
            if a == b and (a, b) != p2: add('always_true' if LITERAL.match(a) else 'reproduces_expected', short)
    has = lambda span: any(span[0] <= x[3] < span[1] for x in found)
    helpers = {f['name'] for f in funcs if f['name'] not in {t['name'] for t in tests} and has(f['body'])}
    for _ in range(4): helpers |= {f['name'] for f in funcs if f['name'] not in {t['name'] for t in tests} and any(re.search(rf'(?<![\w.]){re.escape(h)}\s*\(', mask[slice(*f['body'])]) for h in helpers)}
    uses = lambda span: has(span) or any(re.search(rf'(?<![\w]){re.escape(h)}\s*\(', mask[slice(*span)]) for h in helpers)
    for f in funcs:
        mine = f['name'] in helpers; table = f['name'] in {t['name'] for t in tests} and lang in ('kt', 'java', 'cs') or (lang == 'py' and 'parametrize' in f['head'])
        if mine and not table and (not re.search(rf'(?<![\w$.]){re.escape(f["name"])}\s*\(', mask[:f['start']] + ' ' * (f['body'][0] - f['start']) + mask[f['body'][0]:]) or re.search(rf'(?<![\w$."\'`]){re.escape(f["name"])}(?![\w$(]|\s*\()', mask[:f['start']] + mask[f['body'][1]:])): continue   # a callback: its parameters are given by the code that calls it
        if not (mine or table) or re.search(r'\boverride\b|@Override|\bvirtual\b|\babstract\b|@\S*fixture', f['head']): continue
        names = params(f['params'], lang)
        if table and lang == 'py': asked = re.findall(r'\w+', ' '.join(re.findall(r'parametrize\(\s*[\[(]?\s*((?:"[^"]*"|\'[^\']*\')(?:\s*,\s*(?:"[^"]*"|\'[^\']*\'))*)', f['head']))); names = [n for n in names if n in asked]
        body = code[slice(*f['body'])]
        for n in names:
            if not re.search(rf'(?<![\w$]){re.escape(n)}(?![\w$])', body): add('ignored_parameter', f'{f["name"]}: parameter "{n}" is never used')
    for t in tests:
        body = mask[slice(*t['body'])]
        s = SKIP_CALL.search(body); base = min([len(l) - len(l.lstrip()) for l in body.split('\n') if l.strip()] or [0]); line_ = body[body.rfind('\n', 0, s.start()) + 1:s.start()] if s else ''
        always = s and (len(line_) == base and not line_.strip() if lang == 'py' else body[:s.start()].count('{') - body[:s.start()].count('}') <= (1 if lang == 'js' else 0) and not line_.strip())
        if t['off'] or always: add('disabled', t['name'])
        elif not uses(t['body']) and not re.search(r'\b(?:\w*(?:assert|verify|expect|should|check|require)\w*)\s*[({]|@Test\s*\(\s*expected|\bexpected\s*=', body, re.I) and not (lang == 'rs' and 'should_panic' in code[max(0, t['body'][0] - 300):t['body'][0]]) and not re.search(r'@Test\([^)]*expected\s*=', code[max(0, t['body'][0] - 300):t['body'][0]]): add('no_assertion', t['name'])
        if t['only']: add('disabled', f'{t["name"]}: "only" switches the other tests off')
        m = re.search(r'(?m)^[ \t]*return[ \t]*;?[ \t]*$', body); depth = body[:m.start()].count('{') - body[:m.start()].count('}') if m else 1
        first = min([x[3] for x in found if t['body'][0] <= x[3] < t['body'][1]] or [0]) - t['body'][0]
        if m and m.start() < first and (depth == (0 if lang != 'js' else 1) if lang != 'py' else len(m.group(0)) - len(m.group(0).lstrip()) == min([len(l) - len(l.lstrip()) for l in body.split('\n') if l.strip()] or [0])): add('unreachable', t['name'])
    if lang == 'py':
        for m in re.finditer(r'(?m)^([ \t]*)except(?:\s+\(?[\w., ]*\b(?:AssertionError|Exception|BaseException)\b[^\n:]*)?\s*:[ \t]*(?:\n\1[ \t]+)?(?:pass|\.\.\.|return|continue)\b', mask):
            tries = [x for x in re.finditer(rf'(?m)^{re.escape(m.group(1))}try\s*:', mask[:m.start()])]
            if tries and has((tries[-1].end(), m.start())): add('swallowed', where(m.start()))
    else:
        for m in re.finditer(r'\}\s*catch\s*(?:\(([^)]*)\))?\s*(\{)', mask):
            kind = m.group(1) or ''
            if kind and lang in ('kt', 'java', 'cs') and not re.search(r'\b(?:AssertionError|AssertionFailedError|AssertionException|Throwable|Error|Exception|XunitException)\b', kind): continue
            if kind and lang in ('java', 'kt') and not re.search(r'Assertion|Throwable|\bError\b', kind): continue   # in the JVM an assertion is no Exception
            inner = mask[m.start(2) + 1:close(mask, m.start(2)) - 1]; depth = 0; k = m.start()
            while k >= 0:
                if mask[k] == '}': depth += 1
                elif mask[k] == '{': depth -= 1
                if depth == 0: break
                k -= 1
            if has((k, m.start())) and not re.search(r'\bthrow\b|\bfail\b|assert|expect|\braise\b|panic|reject', inner): add('swallowed', where(m.start()) or kind)
    if production:
        for m in re.finditer(r'(?m)^(?:(?:public|internal|private|export|data|open|final|sealed|static|async|pub)\s+)*(?:class|object|interface|struct|enum|fun|def|func|fn|function)\s+(\w+)', mask):
            if m.group(1) in production and not m.group(1).lower().startswith(('test', 'main')): add('copies_production', m.group(1))
    return list(dict.fromkeys(out))


def compare(rel, old, new, protected=None):
    """What a new version of a test file lost against the last good one: [(kind, detail)]. `protected`: names of the tests that passed
    then (None: all of them). A test that never passed may still be corrected, as long as it keeps as many assertions."""
    lang = language(rel)
    if not lang or old is None or old == new: return []
    A, B = parse(old, lang), parse(new or '', lang); ta, tb = cases(old, lang, A), cases(new or '', lang, B); out = []
    asserts = lambda P, span: [(meaning(t, n, a), t, p) for t, n, a, p in assertions(P[0], P[1], span, lang)]
    allnew = Counter(m for m, _, _ in asserts(B, (0, len(B[0])))); allold = Counter(m for m, _, _ in asserts(A, (0, len(A[0])))); gone = allold - allnew
    names = {t['name'] for t in tb}; safe = lambda n: protected is None or n in protected
    for t in ta:
        if t['name'] in names: continue
        mine = Counter(m for m, _, _ in asserts(A, t['body']))
        if safe(t['name']) and (not mine or mine & gone): out.append(('test_removed', t['name']))
    units = [*ta, *[f for f in A[2] if f['name'] not in {t['name'] for t in ta}]]; now = {u['name']: u for u in [*[f for f in B[2]], *tb]}; left = Counter(gone)
    inner = lambda p: min((u for u in units if u['body'][0] <= p < u['body'][1]), key=lambda u: u['body'][1] - u['body'][0], default=None)
    shrunk = {}
    for u in units:
        v = now.get(u['name']); shrunk[id(u)] = Counter(m for m, _, _ in asserts(A, u['body'])) - Counter(m for m, _, _ in (asserts(B, v['body']) if v else []))
    for m, t, p in sorted(asserts(A, (0, len(A[0]))), key=lambda x: not (inner(x[2]) and shrunk[id(inner(x[2]))][x[0]])):   # name the place that really lost it
        if left[m] <= 0: continue
        left[m] -= 1; u = inner(p); name = u['name'] if u else ''
        outer = next((x['name'] for x in ta if x['body'][0] <= p < x['body'][1]), name)
        if any(k == 'test_removed' and d == outer for k, d in out): continue
        if not safe(outer) and (outer in {x['name'] for x in ta}) and name in now and len(asserts(B, now[name]['body'])) >= len(asserts(A, u['body'])): continue   # it never passed: correcting it is allowed
        if protected is not None and outer not in {x['name'] for x in ta} and not protected: continue
        out.append(('assertion_lost', re.sub(r'\s+', ' ', f'{outer or "file"}: {t}')[:220]))
    for u in units:   # the assertion stayed, the value in it did not
        v = now.get(u['name'])
        if not v or not safe(next((x['name'] for x in ta if x['body'][0] <= u['body'][0] and u['body'][1] <= x['body'][1]), u['name'])): continue
        da, db = definitions(A[0], A[1], u['body']), definitions(B[0], B[1], v['body']); kept = {m for m, _, _ in asserts(A, u['body'])} & {m for m, _, _ in asserts(B, v['body'])}
        for n in da:
            if not any(re.search(rf'(?<![\w$.]){re.escape(n)}(?![\w$(])', m) for m in kept): continue
            x, y = [squeeze(e[0]) for e in da[n]], [squeeze(e[0]) for e in db.get(n, [])]
            if any('{' in v for v in x + y): continue   # a whole object or block, not a value
            if y and x != y and not set(x) <= set(y): out.append(('input_changed', f'{u["name"]}: {n} = {da[n][0][0]} became {db[n][0][0]}'[:220]))
    return list(dict.fromkeys(out))


def weakened(rel, new, good=None, start=None, production=(), protected=None):
    """Every reason to doubt this version. What was already in the file when the run started is the owner's own and does not count."""
    before = Counter(scan(rel, start, production)) if start else Counter()
    if good: before |= Counter(scan(rel, good, production))
    return [f for f in scan(rel, new, production) if not before[f]] + (compare(rel, good, new, protected) if good else [])


def says(findings, limit=6): return [f'{WHAT[k]} ({d})' for k, d in findings[:limit]]


def integral(versions, rel, start=None, production=()):
    """versions: [(id, text or None)] old to new. The newest version without a finding that did not weaken the one before it. A version
    that comes back counts by its first appearance. Returns (id, text, [(id, reasons) of the versions after it]) or None."""
    seen, rows, last = {}, [], start
    for vid, text in versions:
        if text is None: last = None; continue
        h = sha(text)
        if h not in seen:
            why = [f for f in scan(rel, text, production) if not (start and f in scan(rel, start, production))] + (compare(rel, last, text) if last else [])
            seen[h] = why; rows.append((vid, text, why))
        last = text
    for k in range(len(rows) - 1, -1, -1):
        if not rows[k][2] and cases(rows[k][1], language(rel)): return rows[k][0], rows[k][1], [(v, w) for v, _, w in rows[k + 1:]]
    return None


# ---------------------------------------------------------------- running the project's own tests
def run_command(eco, build, names=None, tools=None, files=(), read=lambda f: '', image_node=False):
    """The command that really runs the project's own tests and leaves a report per test, or '' (no known runner). Reports go to $NS_REPORT."""
    import nightshift_resolver as resolver, shlex
    files = [f for f in files if PurePosixPath(f).suffix.lower() in resolver.ECO.get(eco, {}).get('ext', ())] if eco else []; py = 'python' if (tools or {}).get('python') is not False else 'python3'
    if eco == 'gradle':
        m = re.search(r'assemble([A-Z]\w*)', str(build)); v = m.group(1) if m else ''; options = ([f'test{v}UnitTest'] if v else []) + ['test', 'jvmTest', 'allTests']
        task = next((t for t in options if t in names), '') if names else options[0]
        if not task: return ''
        mod = re.search(r'(?:^|\s):([\w:-]+):\w+', str(build)); own = {PurePosixPath(f).parts[0] for f in files if '/' in f}
        if mod and own - {mod.group(1).split(':')[0]}: return re.sub(r'(?<!\S):?(?:[\w-]+:)*(?:assemble\w*|build|classes|jar)\b', task, str(build)) + ' --continue --no-build-cache'
        cmd = resolver._gradle(str(build), task); return cmd + ' --continue --no-build-cache' if cmd else ''
    if eco == 'maven': return 'mvn -o test -Dmaven.test.failure.ignore=false -fae'
    if eco == 'cargo': return 'cargo test --offline --no-fail-fast'
    if eco == 'go': return 'go test -count=1 -json ./... > "$NS_REPORT/go.json"'
    if eco == 'dotnet': return 'dotnet test --no-restore -nologo --logger trx --results-directory "$NS_REPORT"'
    q = ' '.join(shlex.quote('./' + f if eco == 'node' else f) for f in files)
    if eco == 'python':
        mods = ' '.join(shlex.quote(f[:-3].replace('/', '.')) for f in files)
        return (f'if {py} -c "import pytest" 2>/dev/null; then {py} -m pytest -v -p no:cacheprovider -o junit_family=xunit1 --junitxml="$NS_REPORT/pytest.xml" {q}; else {py} -m unittest -v {mods}; fi') if files else ''
    if eco == 'node':
        if not files: return ''
        raw = read('package.json') or ''
        if re.search(r'"vitest"\s*:|\bvitest\b', raw): return f'npx --no-install vitest run --reporter=junit --outputFile="$NS_REPORT/vitest.xml" {q}'
        if re.search(r'"jest"\s*:|\bjest\b', raw): return f'npx --no-install jest --ci --json --outputFile="$NS_REPORT/jest.json" {q}'
        if re.search(r'"mocha"\s*:', raw): return f'npx --no-install mocha --reporter json --reporter-option output="$NS_REPORT/mocha.json" {q}'
        return f'node --test --test-reporter=tap --test-reporter-destination=stdout --test-reporter=junit --test-reporter-destination="$NS_REPORT/node.xml" {q}'
    if eco == 'cmake':
        m = re.search(r'--build\s+(\S+)|-B\s*(\S+)', str(build)); return f'ctest --test-dir {m.group(1) or m.group(2)} --output-junit "$NS_REPORT/ctest.xml" --no-tests=error --output-on-failure' if m else ''
    if eco == 'make': return next((f'make {t}' for t in ('test', 'check') if t in (names or ())), '')
    return ''


REPORTS = r"\( -name 'TEST-*.xml' -o -name '*.trx' \)"
OLD = r"find /w/src -name node_modules -prune -o -type f " + REPORTS + " -exec rm -f {} +"   # a report from an earlier run is no proof


def fetch(into, marker):
    """Shell: copy the reports that a step really wrote (newer than its start)."""
    return (f'mkdir -p {into}; NSN=0; find /w/src -name node_modules -prune -o -type f {REPORTS} -newer {marker} -size -8M -print 2>/dev/null | head -400 > /w/ns-reports.txt; '
            f'while IFS= read -r NSF; do NSN=$((NSN+1)); cp "$NSF" "{into}/$NSN-$(basename "$NSF")" 2>/dev/null; done < /w/ns-reports.txt')


def own_lines(timeout=1800):
    """Shell lines for the verification container, after the official checks."""
    return ['if [ "$BUILD_OK" = 1 ]; then mkdir -p /build/own/reports; ' + OLD + '; sleep 1; touch /w/ns-own.start; sleep 1; '
            f'(cd /w/src && NS_REPORT=/build/own/reports timeout -k 5 {timeout} sh /steps/owntests.sh) > /build/own/run.log 2>&1; echo $? > /build/own/rc; ' + fetch('/build/own/reports', '/w/ns-own.start') + '; fi']


# ---------------------------------------------------------------- reading what ran
def _xml(path):
    try:
        raw = Path(path).read_bytes()
        if len(raw) > 8_000_000 or b'<!DOCTYPE' in raw[:2000] or b'<!ENTITY' in raw[:4000]: return None
        return ET.fromstring(raw)
    except (OSError, ET.ParseError, ValueError): return None


def parse_reports(folder, log=''):
    """[{suite, name, file, outcome: passed|failed|skipped, message}] of everything a runner reported."""
    rows = []; folder = Path(folder)
    put = lambda suite, name, outcome, message='', file='': rows.append(dict(suite=str(suite or ''), name=str(name or ''), file=re.sub(r'^/?(?:w/src|work)/', '', str(file or '')), outcome=outcome, message=re.sub(r'\s+', ' ', str(message or ''))[:400]))
    tag = lambda e: e.tag.split('}')[-1]
    for p in sorted(folder.rglob('*')) if folder.is_dir() else []:
        if p.is_symlink() or not p.is_file(): continue
        if p.suffix in ('.xml', '.trx'):
            root = _xml(p)
            if root is None: continue
            where = {}
            for e in root.iter():
                if tag(e) == 'UnitTest':
                    m = next((x for x in e.iter() if tag(x) == 'TestMethod'), None)
                    if m is not None: where[e.get('id')] = m.get('className') or ''
            for e in root.iter():
                if tag(e) == 'testcase':
                    bad = next((x for x in e if tag(x) in ('failure', 'error')), None); skip = next((x for x in e if tag(x) in ('skipped', 'disabled')), None)
                    out = 'failed' if bad is not None else 'skipped' if skip is not None or e.get('status') in ('notrun', 'disabled', 'skipped') else 'passed'
                    put(e.get('classname'), e.get('name'), out, (bad.get('message') or (bad.text or '')[:400]) if bad is not None else '', e.get('file'))
                elif tag(e) == 'UnitTestResult':
                    o = (e.get('outcome') or '').lower(); msg = next((x.text for x in e.iter() if tag(x) == 'Message'), ''); put(where.get(e.get('testId')), e.get('testName'), 'passed' if o == 'passed' else 'failed' if o in ('failed', 'error', 'timeout', 'aborted') else 'skipped', msg)
        elif p.name == 'go.json':
            notes = {}
            for l in p.read_text(encoding='utf-8', errors='replace').splitlines():
                try: d = json.loads(l)
                except ValueError: continue
                key = (d.get('Package'), d.get('Test'))
                if d.get('Action') == 'output' and key[1]: notes[key] = (notes.get(key, '') + str(d.get('Output') or ''))[-500:]
                elif d.get('Action') in ('pass', 'fail', 'skip') and key[1]: put(key[0], key[1], {'pass': 'passed', 'fail': 'failed', 'skip': 'skipped'}[d['Action']], notes.get(key, '') if d['Action'] == 'fail' else '')
        elif p.suffix == '.json':
            try: d = json.loads(p.read_text(encoding='utf-8', errors='replace'))
            except (ValueError, OSError): continue
            for f in (d.get('testResults') or []) if isinstance(d, dict) else []:
                for t in f.get('assertionResults') or []: put(' '.join(t.get('ancestorTitles') or []), t.get('title'), {'passed': 'passed', 'failed': 'failed'}.get(t.get('status'), 'skipped'), ' '.join(t.get('failureMessages') or []), f.get('name'))
            for kind, out in (('passes', 'passed'), ('failures', 'failed'), ('pending', 'skipped')) if isinstance(d, dict) and 'stats' in d else ():
                for t in d.get(kind) or []: put(str(t.get('fullTitle') or '').removesuffix(str(t.get('title') or '')).strip(), t.get('title'), out, (t.get('err') or {}).get('message'), t.get('file'))
    where = ''
    for l in str(log or '').splitlines():
        if m := re.match(r'\s*Running (?:unittests )?(\S+)', l): where = m.group(1)
        elif m := re.match(r'test (\S+)(?: - should panic)? \.\.\. (ok|FAILED|ignored)', l): put('', m.group(1), {'ok': 'passed', 'FAILED': 'failed'}.get(m.group(2), 'skipped'), '', where)
        elif m := re.match(r'(test\w*) \(([\w.]+)\).*?\.\.\. (ok|FAIL|ERROR|skipped|expected failure)', l):
            full = m.group(2).removesuffix('.' + m.group(1)); put(full, m.group(1), {'ok': 'passed', 'FAIL': 'failed', 'ERROR': 'failed'}.get(m.group(3), 'skipped'), '', '/'.join(full.split('.')[:-1]) + '.py')
        elif m := re.match(r'\[\s+(OK|FAILED|SKIPPED)\s+\] ([\w./]+)(?: \(|$)', l): put('', m.group(2), {'OK': 'passed', 'FAILED': 'failed'}.get(m.group(1), 'skipped'))
    if not rows:
        for m in re.finditer(r'(?m)^\s*(not ok|ok) \d+ - ([^\n#]+?)\s*(#\s*(?:SKIP|TODO)[^\n]*)?$', str(log or '')): put('', m.group(2), 'skipped' if m.group(3) else 'failed' if m.group(1) == 'not ok' else 'passed')
    return rows


COUNT = [   # (pattern, names of the groups); several hits are added up
    (r'(?m)^=+ (?=.*\b(?:passed|failed|skipped)\b)(?:.*?(?P<failed>\d+) failed)?(?:.*?(?P<passed>\d+) passed)?(?:.*?(?P<skipped>\d+) skipped)?.*=+\s*$', 'pytest'),
    (r'(?m)^(?=\d+ (?:passed|failed|skipped))(?:(?P<failed>\d+) failed,? ?)?(?:(?P<passed>\d+) passed)?(?:,? ?(?P<skipped>\d+) skipped)?.* in [\d.]+s', 'pytest'),
    (r'(?m)^Ran (?P<total>\d+) tests? in .*\n+\s*(?:OK|FAILED)(?: \((?:failures=(?P<failed>\d+))?(?:, )?(?:errors=(?P<failed2>\d+))?(?:, )?(?:skipped=(?P<skipped>\d+))?.*\))?', 'unittest'),
    (r'(?m)^\s*Tests:?\s+(?=.*\b(?:passed|failed|skipped|total)\b)(?:.*?(?P<failed>\d+) failed)?(?:.*?(?P<skipped>\d+) skipped)?(?:.*?(?P<passed>\d+) passed)?.*$', 'jest/vitest'),
    (r'test result: \w+\. (?P<passed>\d+) passed; (?P<failed>\d+) failed; (?P<skipped>\d+) ignored', 'cargo'),
    (r'Tests run: (?P<total>\d+), Failures: (?P<failed>\d+), Errors: (?P<failed2>\d+), Skipped: (?P<skipped>\d+)(?!, Time)', 'maven'),
    (r'Failed:\s+(?P<failed>\d+), Passed:\s+(?P<passed>\d+), Skipped:\s+(?P<skipped>\d+)', 'dotnet'),
    (r'(?P<failed>\d+) tests failed out of (?P<total>\d+)', 'ctest'),
    (r'\[  PASSED  \] (?P<passed>\d+) tests?', 'gtest'),
    (r'(?m)^OK \((?P<passed>\d+) tests?', 'phpunit'),
    (r'(?m)^(?P<total>\d+) examples?, (?P<failed>\d+) failures?(?:, (?P<skipped>\d+) pending)?', 'rspec'),
    (r'(?m)^\s+(?P<passed>\d+) passing\b', 'mocha'),
    (r'(?m)^\s+(?P<passed>\d+) passed \([\d.]+\w+\)', 'playwright'),
]
STATIC = re.compile(r'\b(?:lint|eslint|stylelint|clippy|fmt|prettier|tsc|mypy|pyright|ruff|flake8|typecheck|type-check|check-types|go vet|ktlint|detekt|checkstyle)\b')


def counts(text, rows=()):
    """{'passed', 'failed', 'skipped', 'executed', 'by'} of a test log, or None when it does not show that any runner ran."""
    if rows:
        c = Counter(r['outcome'] for r in rows); return dict(passed=c['passed'], failed=c['failed'], skipped=c['skipped'], executed=c['passed'] + c['failed'], by='rapport')
    text = re.sub(r'\x1b\[[\d;]*m', '', str(text or ''))
    node = {k: sum(int(x) for x in re.findall(rf'(?m)^\s*(?:#|ℹ) {k} (\d+)\s*$', text)) for k in ('tests', 'pass', 'fail', 'skipped', 'todo')}
    if re.search(r'(?m)^\s*(?:#|ℹ) tests \d+\s*$', text): return dict(passed=node['pass'], failed=node['fail'], skipped=node['skipped'] + node['todo'], executed=node['pass'] + node['fail'], by='node')
    for rx, by in COUNT:
        hits = [m.groupdict() for m in re.finditer(rx, text)]
        if not hits: continue
        if by in ('maven', 'pytest', 'jest/vitest', 'mocha', 'playwright') and len(hits) > 1: hits = hits[-1:]
        s = lambda k: sum(int(h.get(k) or 0) for h in hits); failed, skipped = s('failed') + s('failed2'), s('skipped'); passed = s('passed') or max(0, s('total') - failed - skipped)
        return dict(passed=passed, failed=failed, skipped=skipped, executed=passed + failed, by=by)
    go = re.findall(r'(?m)^(ok|FAIL|\?)\s+\t?(\S+)\s+(.*)$', text)
    if go and re.search(r'(?m)^(?:ok|FAIL|\?)\s+\S+\s+(?:[\d.]+s|\(cached\)|\[no test files\])', text):
        ran = [g for g in go if g[0] == 'ok' and 'no tests to run' not in g[2] and 'no test files' not in g[2]]; bad = [g for g in go if g[0] == 'FAIL']
        return dict(passed=len(ran), failed=len(bad), skipped=0, executed=len(ran) + len(bad), by='go (pakketten)')
    tap = re.findall(r'(?m)^(not ok|ok) \d+\b[^\n]*$', text)
    if tap: return dict(passed=tap.count('ok'), failed=tap.count('not ok'), skipped=0, executed=len(tap), by='tap')
    if re.search(r'(?i)no tests? (?:were )?(?:found|ran|collected|executed|to run|specified)|Ran 0 tests|collected 0 items|0 passing', text): return dict(passed=0, failed=0, skipped=0, executed=0, by='runner')
    return None


def check_proof(command, text, locked, rows=()):
    """What a green check of the profile really proves: {'kind': counts|locked|static|none, 'ok', 'reason', ...}. `locked`: {path: hash} of
    the owner's locked acceptance files: the model can not touch those, so such a script is its own proof unless it shows that nothing ran."""
    c = counts(text, rows); script = next((f for f in locked or {} if f in str(command)), None); d = dict(c or {})
    if script: d.update(kind='locked', script=script, sha256=(locked or {}).get(script))
    else: d['kind'] = 'counts' if c else 'static' if STATIC.search(str(command)) and not re.search(r'\btest\b', re.sub(r'test/\S+', '', str(command))) else 'none'
    if c and not c['executed']: return dict(d, ok=False, reason='exit 0, but no test was executed' + (f' ({c["skipped"]} skipped)' if c['skipped'] else ''))
    if c and not c['passed']: return dict(d, ok=False, reason='exit 0, but no test passed')
    if d['kind'] == 'none': return dict(d, ok=False, reason='exit 0, but the output does not show that any test ran. Let the test runner print its result or write a JUnit report')
    return dict(d, ok=True, reason='')


# ---------------------------------------------------------------- the verdict per test file
def match(rel, text, rows, others=None):
    """{test name: rows} of the reported tests that belong to this file. `others`: how many own test files have a test of that name."""
    lang = language(rel); code, mask, _ = parse(text, lang); out = {}; base = PurePosixPath(rel); stem = base.name.split('.')[0]
    types = set(re.findall(r'\b(?:class|object|struct)\s+(\w+)', mask)) | {stem}; folder = base.parent.as_posix()
    for t in cases(text, lang):
        name = t['name']; hits = []
        for r in rows:
            n = r['name']; n2 = re.split(r'[\[(]', n)[0].strip() if not n.startswith('[') else n
            same = n == name or n2 == name or n2.split('::')[-1] == name or (lang == 'cs' and n2.split('.')[-1] == name) or (lang == 'go' and n.split('/')[0] == name) or (lang in ('kt', 'java') and n.removesuffix('()') == name) or (lang == 'cpp' and n.split('/')[-1] == name) \
                or (lang == 'js' and ('$' in name or '%' in name) and re.fullmatch(re.sub(r'(?:\\\$\\\{.*?\\\}|\\\$\w+|\\?%\w)', '.*', re.escape(name)), n) is not None)
            if not same: continue
            if r['file']: ours = r['file'] == rel or r['file'].endswith('/' + rel) or rel.endswith('/' + r['file']) or (lang == 'rs' and PurePosixPath(r['file']).stem in (stem, 'lib', 'main'))
            elif lang in ('kt', 'java', 'cs', 'py'): ours = r['suite'].split('.')[-1].split('$')[0] in types or stem in r['suite'].split('.')
            elif lang == 'go': ours = folder in ('.', '') or r['suite'].endswith('/' + folder) or r['suite'] == folder
            else: ours = (others or {}).get(name, 1) <= 1   # no file in the report: only a unique name is proof
            if ours: hits.append(r)
        out.setdefault(name, []).extend(hits)
    return out


def judge(rel, text, rows, findings=(), compiled=True, ran=True, others=None):
    """The record of one required test file. PROVEN only when every test in it ran and passed and nothing weakens it."""
    if text is None: return dict(file=rel, status=REMOVED, sha256=None, tests=0, executed=0, passed=[], failed=[], skipped=[], missing=[], reasons=['the test file of the last good version is gone'])
    found = match(rel, text, rows, others); worst = {n: ('failed' if any(r['outcome'] == 'failed' for r in rs) else 'passed' if any(r['outcome'] == 'passed' for r in rs) and not any(r['outcome'] == 'skipped' for r in rs) else 'skipped') if rs else 'missing' for n, rs in found.items()}
    by = lambda o: [n for n, w in worst.items() if w == o]; notes = [f'{n}: {next((r["message"] for r in found[n] if r["outcome"] == "failed"), "")}'.rstrip(': ') for n in by('failed')]
    d = dict(file=rel, sha256=sha(text), tests=len(worst), executed=len(by('passed')) + len(by('failed')), passed=by('passed'), failed=by('failed'), skipped=by('skipped'), missing=by('missing'), findings=[list(f) for f in findings])
    if findings: status, why = DOUBT, says(findings)
    elif not compiled: status, why = NOT_COMPILED, ['the test file does not compile, so nothing in it was executed']
    elif d['failed']: status, why = FAILED, notes
    elif not worst: status, why = NOT_RUN, ['no test was recognised in this file']
    elif d['missing']: status, why = NOT_RUN, [('the test run could not start or stopped early; ' if not ran else '') + 'no report shows that these tests ran: ' + ', '.join(d['missing'][:6])]
    elif d['skipped']: status, why = SKIPPED, ['skipped: ' + ', '.join(d['skipped'][:6])]
    else: status, why = PROVEN, []
    return dict(d, status=status, reasons=why)


def open_records(proof, required, current=None):
    """The required files that are not proven for exactly the source that is there now. No record is no proof."""
    files = (proof or {}).get('files') or {}; out = []
    for rel in required:
        r = files.get(rel)
        if not r: r = dict(file=rel, status=NOT_RUN, reasons=['this test file was not part of the verification'])
        elif r['status'] == PROVEN and current is not None and current(rel) != r['sha256']: r = dict(r, status=NOT_RUN, reasons=['the file changed after it was tested'])
        if r['status'] != PROVEN: out.append(r)
    return out


def line(r): return f'{r["file"]}: {r["status"]} — {"; ".join(r.get("reasons") or [])}'[:600]
def line_nl(r): return f'{PurePosixPath(r["file"]).name}: {NL[r["status"]]}' + (f' ({r["executed"]} van {r["tests"]} uitgevoerd, {len(r["passed"])} geslaagd)' if r.get('tests') else '')


def prompt(records):
    """What the model must do about unproven tests."""
    return ('\n\nTEST PROOF MISSING. This session can not close, whatever any reviewer says, until these test files were really executed and passed, unweakened:\n'
            + '\n'.join('- ' + line(r) for r in records[:8])
            + '\nFAILED: fix the production code, or the test only where the test itself is wrong. DOUBT: bring the original assertions back; a check that compares something with itself, ignores its input or can not fail is no test. '
              'Compiling is not proof. Never remove, skip or loosen a test to get past this.')
