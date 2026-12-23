"""What the model knows now, and one small context per microtask (owner 18-12, after cycles 103-106 of run 20261217-230132).

  Known       per file version which lines the model has seen and which of them are still in its context. Reading something new is never
              refused; reading what still stands in the conversation is. After a compaction the lost lines may be read again.
  Failures    the same failure across edits, whatever the output options of the command were.
  canonical   two build commands that differ only in output options are the same command.
  from_advice the numbered steps of a repair advice become microtasks; until now only a JSON work order did (58 of 89 cycles had no plan).
  Plan store  finished microtasks stay finished in the next cycle while their files are unchanged; open ones go on.
  context     the prompt of one microtask: its order, its files, the signatures it uses, the last result. Nothing of earlier tasks.
Standard library only; no model calls.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import shlex
from pathlib import Path, PurePosixPath

import nightshift_integrity as integrity

WARN, REFUSE = 2, 3          # repeated reads of lines that are all still in the context
SAME_FAILURE, FAILED_RUNS = 3, 6
IDLE, SECONDS, CHARS = 8, 600, 44000
PROJECT_EXT = {'.kt', '.kts', '.java', '.c', '.cc', '.cpp', '.h', '.hpp', '.py', '.js', '.mjs', '.cjs', '.jsx', '.ts', '.tsx', '.html', '.css', '.json', '.xml', '.md', '.gradle', '.toml', '.rs', '.go', '.cs', '.txt'}


def sha(text): return hashlib.sha1(str(text or '').encode('utf-8', 'replace')).hexdigest()


# ---------------------------------------------------------------- what the model knows
class Known:
    def __init__(self): self.files, self.clock = {}, 0

    def _file(self, rel, lines):
        f = self.files.setdefault(rel, {'lines': list(lines), 'seen': {}, 'here': set(), 'repeat': 0})
        if f['lines'] != list(lines):
            seen, here, same = {}, set(), difflib.SequenceMatcher(None, f['lines'], list(lines), autojunk=False)
            for op, a, b, c, d in same.get_opcodes():
                if op == 'equal':
                    for k in range(b - a):
                        if a + k + 1 in f['seen']: seen[c + k + 1] = f['seen'][a + k + 1]
                        if a == c and a + k + 1 in f['here']: here.add(c + k + 1)      # moved lines have other numbers: not known any more
                else:
                    for n in range(c + 1, d + 1): seen[n] = self.clock                 # changed here: worth keeping at a compaction
            f.update(lines=list(lines), seen=seen, here=here, repeat=0)
        return f

    def shown(self, rel, lines, spans):
        f = self._file(rel, lines); self.clock += 1
        for a, b in spans:
            for n in range(max(1, int(a)), min(len(lines), int(b)) + 1): f['seen'][n] = self.clock; f['here'].add(n)

    def read(self, rel, lines, a, b):
        """'' | 'LOOP WARNING ...' | 'READ REFUSED ...' for reading lines a..b of this version of the file."""
        f = self._file(rel, lines); want = range(max(1, a), min(len(lines), b) + 1); new = [n for n in want if n not in f['here']]
        if len(new) >= max(1, min(5, len(want) // 10)): f['repeat'] = 0; self.shown(rel, lines, [(a, b)]); return ''
        f['repeat'] += 1; self.shown(rel, lines, [(a, b)]); n = f['repeat']
        if n >= REFUSE:
            return (f'READ REFUSED: lines {a}-{b} of {rel} are still in this conversation, complete and unchanged ({n} repeats). Other lines of it may be read. '
                    'Make the smallest edit you believe is right, run the failing check, or finish with done and say exactly what blocks you.')
        return f'LOOP WARNING: lines {a}-{b} of {rel} are already in this conversation, unchanged. Use them; the next repeat is refused.' if n >= WARN else ''

    def next_line(self, rel, lines):
        """First line that is not in the context, or None."""
        f = self._file(rel, lines); return next((n for n in range(1, len(lines) + 1) if n not in f['here']), None)

    def allow(self, rel):
        if rel in self.files: self.files[rel].update(repeat=0, here=set())

    def forget(self):
        """The conversation was replaced: nothing is in the context until it is shown again."""
        for f in self.files.values(): f['here'] = set(); f['repeat'] = 0

    def keep(self, read, number, limit, first=(), skip=None, only=None):
        """Exact current text of what matters most: the files in `first`, then what was seen last. Marks it as shown."""
        out, used = [], 0
        order = sorted((r for r in self.files if only is None or r in only), key=lambda r: (r not in first, -max(self.files[r]['seen'].values(), default=0)))
        for rel in order:
            text = read(rel)
            if not text: continue
            lines = text.splitlines(); f = self._file(rel, lines); have = set((skip or {}).get(rel) or ()); pick = []
            for n in sorted((n for n in f['seen'] if n not in have), key=lambda n: (-f['seen'][n], n)):
                size = min(len(lines[n - 1]), 400) + 9
                if used + size > limit: break
                pick.append(n); used += size
            if pick: out.append(f'--- {rel} ---\n' + part(lines, pick, number)); self.shown(rel, lines, [(n, n) for n in pick])
            if used > limit * .95: break
        return '\n'.join(out)


def part(lines, want, number):
    """These lines with their numbers; '…' where something is left out."""
    out, last = [], 0
    for n in sorted(set(want)):
        if last and n != last + 1: out.append('…')
        out.append(number([lines[n - 1]], n)); last = n
    return '\n'.join(out)


def around(total, points, reach=25):
    return sorted({n for p in points for n in range(max(1, p - reach), min(total, p + reach) + 1)})


# ---------------------------------------------------------------- the same command, the same failure
OUTPUT = re.compile(r'--(?:console|warning-mode|color|max-workers)(?:=.*)?|--(?:no-)?daemon|--no-color|--(?:no-)?parallel|--quiet|--silent|-q|--batch-mode|--no-transfer-progress|-ntp')
VALUED = {'--console', '--warning-mode', '--color', '--max-workers'}


def canonical(cmd):
    """The command without options that only change its output or speed."""
    text = re.sub(r'\s+2>&1\s*$', '', ' '.join(str(cmd or '').split())); text = re.sub(r'^cd (?:/work|\.)/? && ', '', text)
    if re.search(r'[|;<>]|&&', text): return text
    try: words = shlex.split(text)
    except ValueError: return text
    out, skip = [], False
    for w in words:
        if skip: skip = False; continue
        if OUTPUT.fullmatch(w): skip = w in VALUED; continue
        out.append(w)
    return shlex.join(out)


def failure_keys(obs):
    """[(file, message)] without line numbers: what failed, not where it happens to stand now."""
    s = str(obs or '')
    if s.startswith('exit 0') or not re.match(r'exit [1-9?]', s): return []
    plain = re.sub(r'(?m)^\s*[ew]: .*$', '', s)   # compiler lines have their own reader
    rows = [(f, re.sub(r'^\(?\d+(?:[:,]\d+)?\)?:?\s*', '', m)[:160]) for f, m in integrity.error_rows(s)]
    rows += [(m.group(1).rsplit('.', 1)[-1], m.group(2).strip()[:120] + ' FAILED') for m in re.finditer(r'(?m)^([\w.$]+) > (.+?) FAILED\s*$', s)]
    rows += [(m.group(1), 'assertion') for m in re.finditer(r'file:///work/([\w./-]{1,200}):[1-9]\d{0,7}:\d+', plain[:30000])]
    rows += [(m.group(1), m.group(2)[:120]) for m in re.finditer(r'(?m)^FAILED ([\w./-]+\.py)::(\S+)', s)]
    return list(dict.fromkeys(rows))[:20]


class Failures:
    """Failing builds and tests in a row, also when the code was edited in between."""
    def __init__(self): self.rows = []

    def observe(self, obs):
        """None, or (file, message, how often the same one stands, failing runs in a row)."""
        if str(obs).startswith('exit 0'): self.rows = []; return None
        keys = failure_keys(obs)
        if not keys: return None
        self.rows.append(keys); best = (0, keys[0])
        for k in keys:
            n = next((i for i, r in enumerate(reversed(self.rows)) if k not in r), len(self.rows))
            if n > best[0]: best = (n, k)
        file = best[1][0]; runs = next((i for i, r in enumerate(reversed(self.rows)) if not any(f == file for f, _ in r)), len(self.rows))
        return file, best[1][1], best[0], runs

    def verdict(self, hit):
        if not hit: return ''
        return 'isolate' if hit[2] >= SAME_FAILURE or hit[3] >= FAILED_RUNS else 'notice' if hit[2] == 2 else ''


# ---------------------------------------------------------------- microtasks out of a repair advice
PATHS = re.compile(r'(?:`|\]\(|\b)((?:[A-Za-z]:)?[\w./\\-]*[\w-]+\.(?:kts?|java|c|cc|cpp|h|hpp|py|[cm]?jsx?|tsx?|html?|css|json|xml|md|gradle|toml|rs|go|cs))\b')


def project_path(raw, files):
    raw = raw.replace('\\', '/').lstrip('./'); hit = [f for f in files if raw == f or raw.endswith('/' + f)]
    if hit: return max(hit, key=len)
    named = [f for f in files if f.endswith('/' + raw)]; return named[0] if len(named) == 1 else None


def from_advice(text, files, prefer=()):
    """Raw microtasks from "1. ..." steps. files: the project files. A step without a known file joins the step before it."""
    m = re.search(r'(?im)^\W*(?:steps|stappen)\b.*$', str(text or '')); body = str(text or '')[m.end():] if m else str(text or '')
    marks = list(re.finditer(r'(?m)^(?:#+\s*)?\**(\d{1,2})[.)]\s+', body)); out = []; nextnum = 1; starts = []
    for x in marks:
        if int(x.group(1)) == nextnum: starts.append(x); nextnum += 1
    for k, x in enumerate(starts[:8]):
        block = body[x.start():starts[k + 1].start() if k + 1 < len(starts) else len(body)]
        if k + 1 == len(starts): block = re.split(r'(?m)^#{1,3} ', block)[0]
        plain = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', block); head = ' '.join(re.sub(r'[*`#]', '', re.sub(r'^\W*\d{1,2}[.)]\s*', '', plain.strip().split('\n')[0])).split())
        found = list(dict.fromkeys(p for raw in PATHS.findall(block.split('\n')[0] + '\n' + block) if (p := project_path(raw, files))))
        main = [p for p in found if p in {project_path(r, files) for r in PATHS.findall(block.split('\n')[0])}] or found[:1] or ([] if out else [f for f in prefer if f in files][:2])
        detail = re.sub(r'\n{2,}', '\n', plain).strip()
        if not main:
            if out: out[-1]['details'] = (out[-1]['details'] + '\n' + detail)[:2600]
            continue
        out.append({'task_id': f'A{len(out) + 1}', 'objective': head[:600], 'details': detail[:2600], 'where': '', 'allowed_files': main[:3], 'dependencies': [], 'acceptance_tests': [], 'max_attempts': 3, 'rollback_on_failure': True})
    return out


def from_criteria(failing, files):
    """The last resort: one task per open criterion, at most three, on the files of the session."""
    return [{'task_id': f'C{n}', 'objective': 'Meet this criterion with the smallest change: ' + ' '.join(str(c).split())[:500], 'where': '', 'allowed_files': list(files)[:6], 'dependencies': [], 'acceptance_tests': [], 'max_attempts': 3, 'rollback_on_failure': False}
            for n, c in enumerate(failing[:3], 1)] if files else []


# ---------------------------------------------------------------- a plan survives the cycle
def task_key(t): return sha(json.dumps([' '.join(str(t['objective']).lower().split()), sorted(t['allowed_files'])]))


def save_plan(path, session, source, micro, read, resumed=0):
    rows = [{'task': t, 'status': micro.state[t['task_id']]['status'], 'failures': micro.state[t['task_id']]['failures'][-3:], 'files': {f: sha(read(f)) for f in t['allowed_files'] + t['acceptance_tests']}} for t in micro.tasks]
    try: Path(path).write_text(json.dumps({'session': session, 'source': source, 'resumed': resumed, 'tasks': rows}, ensure_ascii=False, indent=1), encoding='utf-8')
    except OSError: pass


def load_plan(path, session):
    try: d = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError): return None
    return d if isinstance(d, dict) and d.get('session') == session and isinstance(d.get('tasks'), list) else None


def finished(old, read):
    """Keys of tasks that a test proved and whose files did not change since."""
    return {task_key(r['task']) for r in (old or {}).get('tasks') or [] if r['status'] == 'PASSED' and all(sha(read(f)) == h for f, h in r['files'].items())}


def resume(old, read, limit=2):
    """Raw tasks of an unfinished plan, or []. A plan is taken up again at most twice; a task that failed for good is not repeated."""
    if not old or int(old.get('resumed') or 0) >= limit: return []
    done = finished(old, read); rows = [r for r in old['tasks'] if r['status'] != 'FAILED']
    return [r['task'] for r in rows] if any(r['status'] in ('pending', 'active') or (r['status'] == 'PASSED' and task_key(r['task']) not in done) for r in rows) else []


# ---------------------------------------------------------------- the small context
def task_files(files, read, number, points, known, limit):
    """Text of the files of a task: complete when short, otherwise the top, the places that matter and what was read last."""
    out, used = [], 0
    for rel in files:
        text = read(rel)
        if not text: out.append(f'--- {rel} (does not exist yet; create it with write) ---'); continue
        lines = text.splitlines(); room = max(0, limit - used); size = sum(min(len(l), 300) + 9 for l in lines)
        if len(lines) <= 450 and size <= room: want, label = range(1, len(lines) + 1), f'{len(lines)} lines, complete'
        else:
            seen = known._file(rel, lines)['seen']; rank = around(len(lines), [p for p in points.get(rel) or [] if 1 <= p <= len(lines)]) + list(range(1, min(31, len(lines) + 1))) + sorted(seen, key=lambda n: -seen[n]) + list(range(1, len(lines) + 1)); want, got = [], set()
            for n in rank:
                if n in got: continue
                room -= min(len(lines[n - 1]), 300) + 9
                if room < 0: break
                got.add(n); want.append(n)
            label = f'{len(want)} of {len(lines)} lines; read the rest with start and count when you need it'
        body = part(lines, want, number); known.shown(rel, lines, [(n, n) for n in want]); used += len(body); out.append(f'--- {rel} ({label}) ---\n{body}')
    return '\n'.join(out)


def context(parts):
    return '\n\n'.join(f'{t}:\n{b}' if t else b for t, b in parts if b)
