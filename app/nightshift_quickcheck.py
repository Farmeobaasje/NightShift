"""Fast check right after the model changes a file: does it still parse? Milliseconds, nothing is executed.

15 December, cycle 5: the model overwrote src/stijl.css with a cut-off version, then spent 25 steps wondering why the page
looked wrong ("it looks truncated") and the cycle was rolled back. A parse check right after the write names the problem at once.
JavaScript: `node --check` (parses only, never runs the file). CSS/HTML, Kotlin, Java and C/C++: bracket and block balance. JSON/Python: parsed in process.
Standard library only. Returns '' when fine or unknown, otherwise one short Dutch/English line per problem.
"""
import ast, json, os, re, shutil, subprocess
from pathlib import Path

JS = ('.js', '.mjs', '.cjs')
NATIVE = ('.kt', '.kts', '.java', '.c', '.cc', '.cpp', '.cxx', '.h', '.hpp')


def _native(text, ext):
    """Brackets of Kotlin, Java and C/C++ (18-12: one surplus } in ns_core.cpp, 30 broken builds in one run). A small scanner that
    skips comments, strings, characters, string templates and C++ preprocessor lines. '' when it balances or when it cannot be sure."""
    kt, cpp = ext in ('.kt', '.kts'), ext not in ('.kt', '.kts', '.java'); n = len(text); i = 0; line = 1; stack = []
    pair = {')': '(', ']': '[', '}': '{'}; strings = []   # strings: open Kotlin strings around a ${ } template
    unsure = cpp and bool(re.search(r'(?m)^[ \t]*#[ \t]*(?:else|elif)\b', text))
    def string(i, line, mark, tpl='${'):
        """Rest of a string that opened with mark; stops at its end or at a Kotlin ${ template."""
        while i < n:
            if text.startswith(mark, i):
                i += len(mark)
                while mark == '"""' and i < n and text[i] == '"': i += 1
                return i, line, False
            c = text[i]
            if c == '\n':
                line += 1
                if mark == '"': return i + 1, line, False
            if c == '\\' and (mark == '"' or not kt): i += 2; continue
            if kt and text.startswith(tpl, i): return i + len(tpl), line, True
            i += 1
        return i, line, False
    start = True
    while i < n:
        c = text[i]
        if c == '\n': line += 1; i += 1; start = True; continue
        if c in ' \t\r': i += 1; continue
        if cpp and c == '#' and start:
            while i < n and text[i] != '\n':
                if text.startswith('/*', i):
                    end = text.find('*/', i + 2); end = n if end < 0 else end + 2; line += text.count('\n', i, end); i = end; continue
                if text.startswith('//', i): i = text.find('\n', i); i = n if i < 0 else i; break
                if text[i] == '\\' and text[i + 1:i + 2] == '\n': line += 1; i += 1
                i += 1
            continue
        start = False
        if text.startswith('//', i):
            i = text.find('\n', i); i = n if i < 0 else i; continue
        if text.startswith('/*', i):
            depth, i = 1, i + 2
            while i < n and depth:
                if text.startswith('*/', i): depth -= 1; i += 2
                elif kt and text.startswith('/*', i): depth += 1; i += 2
                else: line += text[i] == '\n'; i += 1
            if depth: return 'commentaar /* is niet gesloten'
            continue
        if cpp and (m := re.compile(r'(?:u8|[uUL])?R"([^()\\\s]{0,16})\(').match(text, i)) and not (i and (text[i - 1].isalnum() or text[i - 1] == '_')):
            end = text.find(')' + m.group(1) + '"', m.end())
            if end < 0: return f'regel {line}: raw string is niet gesloten'
            line += text.count('\n', i, end); i = end + len(m.group(1)) + 2; continue
        if c == '"':
            mark = '"""' if not cpp and text.startswith('"""', i) else '"'
            many = re.search(r'\$\$+$', text[max(0, i - 8):i]) if kt else None; tpl = (many.group(0) if many else '$') + '{'   # Kotlin $$"..." strings
            i, line, template = string(i + len(mark), line, mark, tpl)
            if template: stack.append(('{', line)); strings.append((len(stack), mark, tpl))
            continue
        if c == "'":
            if cpp and i and text[i - 1].isalnum() and text[i + 1:i + 2].isalnum() and re.search(r'(?<![\w])\d[\w\']*$', text[max(0, i - 40):i]): i += 1; continue
            m = re.compile(r"'(?:\\.[^'\n]*|[^'\\\n]+)'").match(text, i); i = m.end() if m else i + 1; continue
        if kt and c == '`':
            end = text.find('`', i + 1); i = (end if end >= 0 else i) + 1; continue
        if c in '([{': stack.append((c, line))
        elif c in pair:
            if not stack: return '' if unsure else f'regel {line}: een {c} te veel'
            o, at = stack.pop()
            if o != pair[c]: return '' if unsure else f'regel {line}: {c} sluit niet wat op regel {at} met {o} opende'
            if strings and c == '}' and len(stack) == strings[-1][0] - 1:
                _, mark, tpl = strings.pop(); i, line, template = string(i + 1, line, mark, tpl)
                if template: stack.append(('{', line)); strings.append((len(stack), mark, tpl))
                continue
        i += 1
    if stack and not unsure: return f'{stack[-1][0]} van regel {stack[-1][1]} is niet gesloten ({len(stack)} open; afgekapt bestand?)'
    return ''


def _css(text):
    t = re.sub(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', '""', text)
    if t.count('/*') > t.count('*/'): return 'commentaar /* is niet gesloten'
    t = re.sub(r'/\*.*?\*/', '', t, flags=re.S); depth = 0
    for n, line in enumerate(t.splitlines(), 1):
        for ch in line:
            depth += (ch == '{') - (ch == '}')
            if depth < 0: return f'regel {n}: een }} te veel'
    return f'{depth} {"blok" if depth == 1 else "blokken"} niet gesloten met }} (afgekapt bestand?)' if depth > 0 else ''


def _html(text):
    low = text.lower(); out = []
    for tag in ('script', 'style'):
        o, c = len(re.findall(rf'<{tag}\b', low)), low.count(f'</{tag}>')
        if o != c: out.append(f'<{tag}> {o}× geopend, {c}× gesloten')
    if '<html' in low and '</html>' not in low: out.append('</html> ontbreekt (afgekapt bestand?)')
    css = ''.join(re.findall(r'<style\b[^>]*>(.*?)</style>', text, flags=re.S | re.I))
    if css and (e := _css(css)): out.append('CSS in <style>: ' + e)
    return '; '.join(out)


def _js(path):
    node = shutil.which('node')
    if not node: return ''
    try:
        r = subprocess.run([node, '--check', str(path)], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL,
                           cwd=str(Path(path).parent), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        return ''
    if r.returncode == 0: return ''
    lines = [l for l in (r.stderr or '').splitlines() if l.strip()]
    where = next((l for l in lines if re.search(r':\d+$', l.strip())), '')
    what = next((l for l in lines if re.search(r'Error\b', l)), lines[-1] if lines else 'parse error')
    code = next((lines[k + 1] for k, l in enumerate(lines[:-1]) if l is where), '')
    return (f'{what.strip()[:200]}' + (f' (regel {where.rsplit(":", 1)[-1]}' + (f': {code.strip()[:120]}' if code else '') + ')' if where else '')
            + _js_hint(what, code))


def _js_hint(what, code):
    """What the parser means, for the errors a small model keeps repeating (17-12 night log: six rewrites of the same
    'Unexpected reserved word' on an await line, never adding async)."""
    if 'reserved word' in what and re.search(r'\bawait\b', code):
        return (' HINT: this await is inside a function that is not async. Add async to the enclosing function '
                '(test callbacks too: test(\'x\', async () => { ... })); moving or rewording the await line does not help.')
    if re.search(r"Unexpected token '(case|default)'", what):
        return ' HINT: this case/default is outside its switch: a closing brace } above it ends the switch too early.'
    if re.search(r"Unexpected token '[)}\],]'", what) or 'Unexpected end of input' in what:
        return ' HINT: brackets do not balance around this line; read the lines above it and fix the pair, do not rewrite other code.'
    if 'Duplicate export' in what:
        return (' HINT: this name is exported twice (an export keyword on its declaration AND an export { ... } list). Keep ONE: '
                'remove the name from the export { } list; do not add another export line.')
    if 'has already been declared' in what:
        return ' HINT: the same name is declared twice in one scope; remove or rename one declaration.'
    return ''


def check(path, rel=None):
    """Problem text for one file on disk, or ''."""
    p = Path(path); ext = p.suffix.lower()
    if not p.is_file() or p.stat().st_size > 2 * 1024 ** 2: return ''
    try: text = p.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError): return ''
    try:
        if ext == '.json': json.loads(text); return ''
        if ext == '.py': ast.parse(text); return ''
    except json.JSONDecodeError as e: return f'JSON klopt niet op regel {e.lineno}: {e.msg}'
    except SyntaxError as e: return f'Python-syntaxfout op regel {e.lineno}: {e.msg}'
    except ValueError as e: return str(e)[:200]
    if ext == '.css': return _css(text)
    if ext in ('.html', '.htm'): return _html(text)
    if ext in JS: return _js(p)
    if ext in NATIVE: return _native(text, ext)
    return ''


def report(base, rels):
    """One block for the model when any of the changed files no longer parses, or ''."""
    probs = []
    for rel in dict.fromkeys(r for r in rels if isinstance(r, str) and r):
        p = (Path(base) / rel)
        try:
            if not p.resolve().is_relative_to(Path(base).resolve()): continue
        except OSError: continue
        if (e := check(p, rel)): probs.append(f'- {rel}: {e}')
    if not probs: return ''
    return ('QUICK CHECK FAILED right after your change (the file no longer parses). Fix this first, before anything else; '
            'the page and the tests cannot work like this:\n' + '\n'.join(probs[:6]))


def dropped(old, new):
    """Lines of the old file that a full rewrite silently loses: [(first line, last line, sample)] of the larger removed blocks,
    plus totals. 15 December, cycle 5: a write from a partial read dropped lines 1-46 of stijl.css (49 removed, 3 added)."""
    import difflib
    a, b = old.replace('\r\n', '\n').splitlines(), new.replace('\r\n', '\n').splitlines()
    removed = added = 0; blocks = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ('delete', 'replace'): removed += i2 - i1
        if tag in ('insert', 'replace'): added += j2 - j1
        if tag in ('delete', 'replace') and (i2 - i1) - (j2 - j1) >= 8:
            blocks.append((i1 + 1, i2, ' | '.join(x.strip()[:50] for x in a[i1:i2] if x.strip())[:160]))
    return removed, added, len(a), blocks


def drop_warning(rel, old, new):
    """Refusal text when a rewrite would lose a large block of the old file for almost nothing in return, or ''."""
    removed, added, total, blocks = dropped(old, new)
    if removed < 20 or removed < 5 * max(1, added) or removed < 0.2 * total or not blocks: return ''
    where = '; '.join(f'lines {s}-{e} ({sample})' for s, e, sample in blocks[:3])
    return (f'NOT written: this rewrite of {rel} removes {removed} of its {total} lines and adds only {added}. It would lose {where}. '
            'You probably wrote from a partial read. Change only the part you mean with replace/edit. If removing these lines is really intended, send the same write once more.')

