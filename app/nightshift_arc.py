"""Adaptive Recovery Controller (owner 18-12): get out of a stuck repair instead of only refusing bad changes.

Per file, enforced by the controller (advice alone did not work: cycle 91 sent the same refused action five times):
  1. first failure             normal repair
  2. same failure twice        that way of editing is blocked for this file, another one is the only one left
  3. the other way fails too   isolated repair: a fresh, small context with one order (same cycle)
  4. isolated repair fails     back to the last suitable checkpoint and escalate (nightshift.py: new_diagnosis)
Also: what counts as real progress, paths that do not exist, and why a bracket error happened.
Standard library only, no side effects.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import PurePosixPath

import nightshift_resolver as resolver

NAMES = {'old': 'retyping old text (edit, or replace with "old")', 'anchors': 'replacing a range by line anchors (from/to)', 'lines': 'replacing a range by line numbers (start/end)',
         'write': 'sending the whole file (write)', 'steps': 'small steps: replace with from/to, at most 5 lines at once'}
STEP_LINES, ISOLATED_STEPS, LIFTS, MIXED = 5, 16, 2, 4
GAMING = re.compile(r'\bno-?op\b|placeholder|break (?:out of )?the (?:read|loop)|(?:satisfy|reset|bypass|get around|work around) the (?:controller|loop|read|limit|guard|counter)|dummy (?:edit|change)|(?:trivial|harmless|meaningless) (?:edit|change)', re.I)
BUILD_DIR = re.compile(r'(?:^|/)(?:\.gradle|\.cxx|build|out|target|dist|node_modules|__pycache__|\.pytest_cache|\.nightshift|obj|bin/(?:Debug|Release))/')


def strategy(a):
    k = a.get('action')
    if k == 'write': return 'write'
    if k in ('edit', 'multiedit', 'patch'): return 'old'
    if k == 'replace': return 'old' if a.get('old') else 'anchors' if a.get('from') else 'lines'
    return str(k or '')


def span(a):
    n = [int(m.group(1)) for x in (a.get('from', a.get('start')), a.get('to', a.get('end', a.get('from', a.get('start'))))) if (m := re.match(r'\s*(\d+)', str(x if x is not None else '')))]
    return abs(n[-1] - n[0]) + 1 if n else 0


def signature(a): return hashlib.sha1(json.dumps({k: v for k, v in a.items() if k != 'reasoning'}, sort_keys=True, ensure_ascii=False, default=str).encode('utf-8', 'replace')).hexdigest()


class Controller:
    """One per cycle."""
    def __init__(self): self.rows, self.blocked, self.mode, self.refused, self.lifted, self.after, self.isolated = {}, {}, {}, {}, {}, {}, None

    def permit(self, rel, a, version=''):
        """'' or why this action is not carried out at all."""
        if (signature(a), version) in self.refused: return f'BLOCKED: exactly this action on {rel} was refused before in this cycle. It was not tried again.' + self._left(rel)
        s = strategy(a); block = self.blocked.get(rel, set())
        if self.mode.get(rel) == 'steps' and s in ('anchors', 'lines') and span(a) <= STEP_LINES: return ''
        if s in block or (self.mode.get(rel) == 'steps' and s in ('anchors', 'lines')): return f'BLOCKED: {NAMES.get(s, s)} is switched off for {rel} in this cycle, because it failed twice in the same way.' + self._left(rel)
        return ''

    def _left(self, rel): return f' The only way left for this file: {NAMES[self.mode[rel]]}.' if rel in self.mode else ' Send something really different.'

    def failed(self, rel, kind, a, detail, small, version=''):
        """'' | 'switch' | 'isolate' | 'stop'. Counted per file, way of editing and kind of failure. version: the text of the file; an action that
        was refused on an earlier text may be right now."""
        s = strategy(a); rows = self.rows.setdefault(rel, []); kind = self.refused.get((signature(a), version), kind) if kind == 'blocked' else kind   # a refused action again is the same failure again
        self.refused[(signature(a), version)] = kind; rows.append((kind, s, ' '.join(str(detail).split())[:260]))
        if self.isolated == rel:
            self.after[rel] = self.after.get(rel, 0) + 1
            if self.after[rel] >= 4: return 'stop'
        elif rel in self.mode:
            self.after[rel] = self.after.get(rel, 0) + 1
            if self.after[rel] >= 2: return 'isolate'
            return ''
        if s in self.blocked.get(rel, ()): return ''
        if sum(r[:2] == (kind, s) for r in rows) < 2 and len(rows) < MIXED: return ''   # the same way failing in the same manner, or four failures of any sort
        self.blocked.setdefault(rel, set()).add('lines' if s == 'steps' else s)
        order = ['anchors', 'write' if small else 'steps', 'steps'] if s == 'old' else ['write' if small else 'steps', 'steps'] if s in ('anchors', 'lines') else ['steps']
        self.mode[rel] = next((o for o in order if o not in self.blocked[rel]), 'steps'); return 'switch'

    def ok(self, files):
        """A change with content went in: the count starts again (what was refused exactly stays refused)."""
        for f in files:
            for d in (self.rows, self.blocked, self.mode): d.pop(f, None)
            if self.isolated != f: self.after.pop(f, None)

    def isolate(self, rel):
        self.isolated = rel
        for d in (self.rows, self.blocked, self.mode, self.after): d.pop(rel, None)

    def lift(self, rel): n = self.lifted.get(rel, 0); self.lifted[rel] = n + 1; return n < LIFTS
    def tries(self, rel): return list(dict.fromkeys(f'{NAMES.get(s, s)}: {d}' for _, s, d in self.rows.get(rel, [])))[-4:]

    def text(self, rel, current, total):
        m = self.mode[rel]; how = {'write': f'{{"action":"write","path":"{rel}","overwrite":true,"content":"<the complete file, every bracket closed>"}}',
                                   'anchors': f'{{"action":"replace","path":"{rel}","from":"<line>#<tag>","to":"<line>#<tag>","content":"<new lines>"}}'}
        return (f'\n\nSTRATEGY SWITCH (enforced by the controller): {", ".join(NAMES.get(b, b) for b in sorted(self.blocked[rel]))} is now switched off for {rel} in this cycle.\nWhat was refused:\n'
                + '\n'.join('- ' + t for t in self.tries(rel)[-2:]) + f'\nCURRENT TEXT of {rel} ({total} lines; nothing of the refused attempts is in it):\n{current}\nThe only way left: {NAMES[m]}. Format: {how.get(m, how["anchors"])}')


# ---------------------------------------------------------------- why a bracket error happened
def lost_lines(lines, first, last, content):
    """Lines with a bracket that a range replacement would remove and that the new text does not contain: the usual reason of an unparsable file."""
    have = {l.strip() for l in str(content or '').splitlines()}
    return [(n, lines[n - 1].strip()) for n in range(max(1, first), min(last, len(lines)) + 1) if re.search(r'[{}()\[\]]', lines[n - 1]) and lines[n - 1].strip() not in have and any(lines[n - 1].count(o) != lines[n - 1].count(c) for o, c in ('{}', '()', '[]'))]


def explain_range(lines, first, last, content):
    gone = lost_lines(lines, first, last, content)
    return (f'\nWHY (controller): lines {first}-{last} also contain ' + '; '.join(f'line {n} "{t[:80]}"' for n, t in gone[:3])
            + ', and your new text does not. Your range is too large: end it before that line, or put that line in the new text.') if gone else ''


# ---------------------------------------------------------------- real progress
COMMENTS = {'c': re.compile(r'/\*.*?\*/|//[^\n]*', re.S), 'hash': re.compile(r'(?m)(?:^|(?<=\s))#[^\n]*'), 'html': re.compile(r'<!--.*?-->', re.S)}
KIND = {**dict.fromkeys(('.kt', '.kts', '.java', '.c', '.cc', '.cpp', '.cxx', '.h', '.hpp', '.cs', '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx', '.go', '.rs', '.swift', '.css', '.scss', '.php', '.gradle'), 'c'),
        **dict.fromkeys(('.py', '.rb', '.sh', '.toml', '.yml', '.yaml', '.cmake'), 'hash'), **dict.fromkeys(('.html', '.xml', '.vue', '.svelte'), 'html')}


def core(rel, text):
    """The text without comments and white space."""
    k = KIND.get(PurePosixPath(rel).suffix.lower()); t = str(text or '')
    if k is None: return t.strip()
    strings = []
    def keep(m): strings.append(m.group(0)); return f'\x00{len(strings) - 1}\x00'
    t = re.sub(r'"(?:\\.|[^"\\\n])*"', keep, t); t = COMMENTS[k].sub('', t)
    return re.sub(r'\x00(\d+)\x00', lambda m: strings[int(m.group(1))], re.sub(r'\s+', '' if k != 'hash' else ' ', t)).strip()


def substantive(rel, before, after):
    """Does this change do anything? Only comments, white space or an empty new file is no progress. Documents always count."""
    if before == after: return False
    if PurePosixPath(rel).suffix.lower() in ('.md', '.txt', '.rst'): return str(before or '').split() != str(after or '').split()
    return core(rel, before) != core(rel, after)


def real_files(paths): return [p for p in paths if not BUILD_DIR.search(p)]


# ---------------------------------------------------------------- isolated repair
def _used(rows, words):
    """Top-level definitions that are used, each with its members."""
    out, on = [], False
    for r in rows:
        if not r[1].startswith(' '): on = r[2] in words
        if on: out.append(r)
    return out


def interfaces(text, rel, files, read, limit=9000):
    """Signatures of the production code that this file uses: definitions only, no bodies."""
    words = set(re.findall(r'[A-Za-z_]\w{2,}', str(text or ''))); rx = re.compile(rf'^\s*(?!.*\bprivate\b)(?:[\w@]+(?:\([^)]*\))?\s+)*{resolver.KEYS}\s+(?:class\s+)?(?:<[^>]*>\s*)?(?:[\w.]+\.)?([A-Za-z_]\w*)'); out = []; used = 0
    for f in files:
        if f == rel or resolver.TEST_FILE.search(f) or f.startswith('acceptance/') or PurePosixPath(f).suffix.lower() not in resolver.SOURCE: continue
        rows = [(n, l, m.group(1)) for n, l in enumerate((read(f) or '').splitlines(), 1) if len(l) - len(l.lstrip()) <= 4 and (m := rx.match(l))]
        if not any(r[2] in words and not r[1].startswith(' ') for r in rows): continue
        rows = _used(rows, words)
        block = f'--- {f} ---\n' + '\n'.join(f'{n}: {re.sub(r"(?<=[)>\\w])\\s*(?:=|\\{{).*$", "", l) if len(l) > 60 else l}' for n, l, _ in rows[:60])
        if used + len(block) > limit: break
        out.append(block); used += len(block)
    return '\n'.join(out)


def test_names(text):
    return re.findall(r'@Test\b(?:\([^)]*\))?\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:public |internal |suspend )*(?:fun|void)\s+(`[^`]+`|\w+)|\bdef (test_\w+)|#\[test\]\s*(?:async )?fn (\w+)|\bfunc (Test\w+)|\b(?:it|test)\(\s*[\'"]([^\'"]+)', str(text or ''))


def isolated_prompt(rel, numbered, errors, shown, interfaces_text, names, changes, tries, reason, how):
    """Everything this one repair needs and nothing else."""
    parts = [f'ISOLATED REPAIR of one file: {rel}\nEverything else is paused; the rest of the project is not your concern now.',
             f'YOUR ONE ORDER: {reason}', 'ERRORS NOW (complete, from the controller):\n' + ('\n'.join('- ' + e for e in errors) or '- none from the compiler'),
             f'THE FILE ({shown}):\n{numbered}']
    if interfaces_text: parts.append('PRODUCTION CODE IT USES (signatures, read-only; use exactly these names and parameters):\n' + interfaces_text)
    if names: parts.append('WHAT THE TESTS MUST KEEP PROVING (do not remove or weaken these tests or their assertions):\n' + '\n'.join('- ' + n for n in names))
    if changes: parts.append('CHANGE SINCE IT LAST COMPILED (- old line that compiled, + line of now). Putting the wrong part back is a good repair:\n' + changes)
    if tries: parts.append('ALREADY FAILED (do not repeat):\n' + '\n'.join('- ' + t for t in tries))
    parts.append(f'RULES: change only {rel}. {how} The controller compiles after every change and shows what is left. You do not need to read other files. '
                 'Say done when the errors are gone, or done with the exact blocker when it cannot be repaired here.')
    return '\n\n'.join(parts)


def missing_text(paths, limit=12):
    """Paths the model asked for that do not exist, with the answer, so that it does not ask again."""
    rows = [f'- {p}: {str(v.get("answer"))[:160]}' for p, v in sorted((paths or {}).items(), key=lambda x: -int(x[1].get('n') or 0))[:limit]]
    return '\n\nPATHS THAT DO NOT EXIST (asked for before; do not ask again):\n' + '\n'.join(rows) if rows else ''
