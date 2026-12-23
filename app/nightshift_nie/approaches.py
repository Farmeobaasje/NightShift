"""Approaches that were tried and failed, per file (owner 17-12).

NIE found relevant code, but did not remember what had already been tried. In run 20261217-140658 the local model rewrote
src/engine/cpu.mjs again and again, sent the same edit five times and re-read files it had just read, cycle after cycle.
This module reads the run's own events (the controller's record of every action), turns repeated failures into records like

    {"file": "src/engine/cpu.mjs", "problem": "04 · ARM7TDMI ARM instructies", "failed_approach": "rewrite_entire_file",
     "attempts": 5, "failure": "Repeated writes without progress", "next_strategy": "split_into_small_edits",
     "status": "unresolved"}

and hands the unresolved ones to the model at the start of the next cycle. A record is resolved when the session gains a
criterion in a cycle that changed that file. Nothing here raises into the worker.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

FILE = 'nie-approaches.json'
MAX_SHOWN = 6

# kind -> (failure, next_strategy, what to do instead, how many times in one cycle before it counts)
KINDS = {
    'rewrite_entire_file': ('Repeated whole-file writes without progress', 'split_into_small_edits',
                            'Do not rewrite the whole file. Change one function or one instruction family at a time '
                            '(move a large family into its own module), and run the failing test after each change.', 2),
    'repeat_applied_change': ('The same change was sent again although it was already in the file', 'run_test_instead',
                              'The change is already there. Run the failing test and act on its first error; do not send the edit again.', 2),
    'edit_with_stale_text': ('Edits whose old text was not in the file', 'reread_exact_lines',
                             'Read the exact line range right before editing and copy the old text from it; prefer one small anchored edit.', 2),
    'reread_without_acting': ('The file was read again and again without an edit', 'act_on_known_text',
                              'You know this file. Make the smallest edit for the failing criterion, or run the test to learn more.', 1),
    'write_protected_file': ('Writes to a controller-only file were refused', 'use_generator',
                             'This path belongs to the controller. For evidence write a generator in tools/evidence/<name>.mjs that prints the content.', 1),
    'syntax_error_after_edit': ('Edits left a syntax error in the file', 'fix_reported_line_only',
                                'Fix only the reported line and its brackets, check with node --check (or the language check), then continue.', 2),
    'change_rolled_back': ('NightShift rolled the change back because it broke the checks', 'smaller_change_keep_tests_green',
                           'Make a smaller change that keeps the existing tests passing; verify before widening it.', 1),
}


def classify(ev):
    """[(file, kind)] that one controller event shows."""
    kind = ev.get('type')
    if kind == 'action' and ev.get('ok') is False and isinstance(ev.get('path'), str) and ev['path']:
        res, act, path = str(ev.get('result') or ''), str(ev.get('action') or ''), ev['path']
        if 'beschermd' in res or 'controller-only' in res or 'alleen-lezen' in res: return [(path, 'write_protected_file')]
        if 'already exactly this text' in res or 'ALREADY APPLIED' in res: return [(path, 'repeat_applied_change')]
        if 'READ REFUSED' in res: return [(path, 'reread_without_acting')]
        if 'old komt niet voor' in res or 'old not found' in res.lower(): return [(path, 'edit_with_stale_text')]
        if act == 'write': return [(path, 'rewrite_entire_file')]
    if kind == 'loop' and ev.get('action') == 'write' and isinstance(ev.get('path'), str):
        return [(ev['path'], 'rewrite_entire_file')] * max(1, int(ev.get('repeats') or 1) - 1)
    if kind == 'read_loop' and isinstance(ev.get('path'), str):
        return [(ev['path'], 'reread_without_acting')]
    if kind == 'quick_check' and ev.get('ok') is False:
        out = []
        for p in ev.get('problems') or []:
            m = re.match(r'\s*-\s*([\w./-]+\.\w+):\s*SyntaxError', str(p))
            if m: out.append((m.group(1), 'syntax_error_after_edit'))
        return out
    if kind == 'rollback':
        return [(p, 'change_rolled_back') for p in ev.get('paths') or [] if isinstance(p, str)]
    return []


class Approaches:
    def __init__(self, run_dir):
        self.run_dir = Path(run_dir); self.path = self.run_dir / FILE
        try: state = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError): state = {}
        self.offset = int(state.get('offset') or 0)
        self.records = {r['key']: r for r in state.get('records') or [] if isinstance(r, dict) and r.get('key')}
        self.sessions = state.get('sessions') or {}       # session id -> name
        self.passed = state.get('passed') or {}           # session id -> best passed count seen
        self.current = state.get('current') or {}         # cycle -> session id

    def save(self):
        data = {'offset': self.offset, 'records': list(self.records.values()), 'sessions': self.sessions, 'passed': self.passed, 'current': self.current}
        tmp = self.path.with_suffix('.tmp'); tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8'); tmp.replace(self.path)

    def update(self, before_cycle):
        """Read the events of cycles before `before_cycle` that were not read yet. Returns the records that are new."""
        events = self.run_dir / 'events.jsonl'
        try:
            with events.open('rb') as f:
                f.seek(self.offset); raw = f.read()
        except OSError: return []
        cut = raw.rfind(b'\n') + 1
        by_cycle, consumed = {}, 0
        for line in raw[:cut].splitlines(keepends=True):
            try: ev = json.loads(line)
            except ValueError: consumed += len(line); continue
            cyc = ev.get('cycle')
            if isinstance(cyc, int) and cyc >= before_cycle: break     # the running cycle: read it next time
            consumed += len(line)
            if isinstance(cyc, int): by_cycle.setdefault(cyc, []).append(ev)
        self.offset += consumed
        new = []
        for cyc in sorted(by_cycle):        # cycle by cycle: a record made in cycle 3 can be resolved by the gain of cycle 4
            tally, changed = {}, set()
            for ev in by_cycle[cyc]:
                if ev.get('type') == 'cycle_start':
                    self.current[str(cyc)] = ev.get('session'); self.sessions[str(ev.get('session'))] = str(ev.get('session_name') or '')
                if ev.get('type') == 'cycle':
                    changed |= {str(p).split(' (')[0] for p in ((ev.get('diff') or {}).get('paths') or [])}
                for item in classify(ev): tally[item] = tally.get(item, 0) + 1
            sid = str(self.current.get(str(cyc)) or '')
            for (path, kind), n in sorted(tally.items()):
                failure, strategy, instead, needed = KINDS[kind]
                key = f'{path}|{kind}'; r = self.records.get(key)      # one record per file and approach, across sessions
                if r is None and n < needed: continue
                if r is None:
                    r = self.records[key] = {'key': key, 'file': path, 'problem': self.sessions.get(sid, ''), 'session': sid,
                                             'failed_approach': kind, 'attempts': 0, 'failure': failure, 'next_strategy': strategy,
                                             'instead': instead, 'status': 'unresolved', 'cycles': []}
                    new.append(r)
                r['attempts'] += n; r['status'] = 'unresolved'; r['session'] = sid; r['problem'] = self.sessions.get(sid, r['problem'])
                if cyc not in r['cycles']: r['cycles'] = (r['cycles'] + [cyc])[-8:]
                r['last_cycle'] = cyc
            for ev in by_cycle[cyc]:
                if ev.get('type') != 'criteria': continue
                s = str(ev.get('session')); got = int(ev.get('passed') or 0); before = self.passed.get(s)
                if before is not None and got > int(before):
                    for r in self.records.values():
                        if r['status'] == 'unresolved' and r['session'] == s and r['file'] in changed:
                            r.update(status='resolved', resolved_cycle=cyc)
                self.passed[s] = max(got, int(self.passed.get(s, 0)))
        if consumed or new: self.save()
        return new

    def text(self, session_files=(), session_name=''):
        """The block for the model: unresolved approaches of this session's files first, most recent first."""
        open_ = [r for r in self.records.values() if r['status'] == 'unresolved']
        if not open_: return ''
        files = set(session_files or ())
        if files:   # this session's files first; others only when there is room
            open_.sort(key=lambda r: (r['file'] not in files, -int(r.get('last_cycle') or 0)))
        else:
            open_.sort(key=lambda r: -int(r.get('last_cycle') or 0))
        rows = [json.dumps({k: r[k] for k in ('file', 'problem', 'failed_approach', 'attempts', 'failure', 'next_strategy', 'status')}, ensure_ascii=False)
                + f'\n  instead: {r["instead"]}' for r in open_[:MAX_SHOWN]]
        return ('TRIED AND FAILED IN THIS RUN (NIE, from the controller\'s own record; do not repeat these approaches, use next_strategy):\n'
                + '\n'.join(rows))
