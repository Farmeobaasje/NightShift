"""The run side of nightshift_testproof (owner 19-12): which own tests are required, their last good version, the record of every
verification and the sessions that closed without proof. Kept in test-proof.json and test-proof/ of the run; the project is only touched
by putting back a file that NightShift itself had checkpointed. No model has a say in any of this."""
from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from pathlib import Path, PurePosixPath

import nightshift_testproof as tp

KEEP = 200      # records of earlier verifications


def plain(data): return None if data is None else data.decode('utf-8', 'replace').replace('\r\n', '\n')


class TestGate:
    def __init__(self, w, git, checkpoint, inventory, write_json):
        self.w, self._git, self.checkpoint, self.inventory, self.write_json = w, git, checkpoint, inventory, write_json
        self.path = w.dir / 'test-proof.json'; self.store = w.dir / 'test-proof'
        try: d = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError): d = {}
        self.d = d if isinstance(d, dict) else {}
        for k in ('sessions', 'good', 'files'): self.d.setdefault(k, {})
        self.d.setdefault('log', []); self.old_run = 'seen' not in self.d and bool(list(w.dir.glob('cycle-[0-9][0-9][0-9].json'))); self._names = None

    # -- small helpers
    def git(self, *a): return self._git(self.w.candidate, *a)
    def save(self): self.d['log'] = self.d['log'][-KEEP:]; self.write_json(self.path, self.d)
    def start(self): return self.w.state.get('start_commit') or self.w.state.get('baseline')
    def names(self, *a): return [x for x in self.git(*a, '-z').split('\x00') if x]
    def blob(self, commit, rel):
        """The exact bytes of a file in a checkpoint, or None."""
        try: r = subprocess.run(['git', '-c', 'core.autocrlf=false', 'cat-file', 'blob', f'{commit}:{rel}'], cwd=self.w.candidate, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (OSError, subprocess.SubprocessError): return None
        return r.stdout if r.returncode == 0 else None
    def show(self, commit, rel): return plain(self.blob(commit, rel))
    def bytes_(self, rel):
        p = self.w.candidate / rel
        try: return p.read_bytes() if p.is_file() and not p.is_symlink() else None
        except OSError: return None
    def text(self, rel):
        return plain(self.bytes_(rel))
    def sha(self, rel): t = self.text(rel); return None if t is None else tp.sha(t)

    def own(self, rel):
        """A test file of the project itself, not one of the owner's locked tests."""
        import nightshift_integrity as integrity, nightshift_resolver as resolver
        acc = self.w.state.get('acceptance') or {}
        if rel in (acc.get('hashes') or {}) or (acc.get('dir') and rel.startswith(str(acc['dir']).rstrip('/') + '/')) or rel.startswith(('.nightshift/', 'node_modules/')) or '/node_modules/' in rel: return False
        return bool(tp.language(rel)) and bool(resolver.TEST_FILE.search(rel)) and not re.search(r'(?:^|/)(?:build|dist|target|out|\.gradle|__pycache__)/', rel) and PurePosixPath(rel).name not in ('__init__.py',)

    def touched(self):
        """Own test files that differ from the start of the run, or are gone."""
        s = self.start()
        if not s: return []
        try: rows = self.names('diff', '--name-only', '--no-renames', s) + self.names('ls-files', '--others', '--exclude-standard')
        except Exception: return []
        return sorted({r for r in rows if self.own(r)})

    # -- which session is responsible for which test
    def sync(self, act=None):
        """Note the sessions that changed each test. An older run is read back from its cycle files once."""
        try: head = self.git('rev-parse', 'HEAD')
        except Exception: return
        who = self.d['sessions']
        def add(a, b, sid):
            if not sid or not a or a == b: return
            try: rows = self.names('diff', '--name-only', '--no-renames', a, *([b] if b else []))
            except Exception: return
            if b is None: rows += self.names('ls-files', '--others', '--exclude-standard')
            for r in rows:
                if self.own(r) and sid not in who.setdefault(r, []): who[r].append(sid)
        if 'seen' not in self.d:
            last = self.start()
            for p in sorted(self.w.dir.glob('cycle-[0-9][0-9][0-9].json')):
                try: c = json.loads(p.read_text(encoding='utf-8'))
                except (OSError, ValueError): continue
                s = c.get('session'); add(last, c.get('commit'), s.get('id') if isinstance(s, dict) else None); last = c.get('commit') or last
        elif act: add(self.d['seen'], None, act)
        self.d['seen'] = head

    def required(self, act=None):
        """Tests that must be proven before this session closes (None: every own test the run changed)."""
        rows = [r for r in self.touched() if act is None or act in self.d['sessions'].get(r, [])]
        return [r for r in rows if self.counts(r)]

    def counts(self, rel):
        t = self.text(rel); g = self.d['good'].get(rel)
        if t is None: return bool(g)   # gone: only a loss when it once was a good test
        return bool(tp.cases(t, tp.language(rel))) or bool(self.doubt(rel, t))

    # -- the last good version
    def good(self, rel):
        g = self.d['good'].get(rel)
        if g is None and self.start() and (t := self.blob(self.start(), rel)) is not None:
            g = self.keep(rel, t, 'start', self.start(), 0)   # what the owner had is the standard from the beginning
        return g
    def good_bytes(self, rel):
        g = self.good(rel)
        if not g: return None
        try: b = (self.store / g['sha256']).read_bytes()
        except OSError: b = self.blob(g.get('commit'), rel) if g.get('commit') else None
        return b if b is not None and tp.sha(plain(b)) == g['sha256'] else None   # never put back anything else than the recorded version
    def good_text(self, rel): return plain(self.good_bytes(rel))
    def keep(self, rel, data, how, commit, cycle, passed=None):
        self.store.mkdir(exist_ok=True); h = tp.sha(plain(data)); p = self.store / h
        if not p.exists(): p.write_bytes(data)
        self.d['good'][rel] = dict(sha256=h, how=how, commit=commit, cycle=cycle, passed=passed); return self.d['good'][rel]

    def start_text(self, rel): return self.show(self.start(), rel) if self.start() else None

    def production(self):
        """Names that production code defines, for tests that bring their own copy."""
        if self._names is None:
            self._names = set()
            for f in self.inventory(self.w.candidate):
                if not tp.language(f) or self.own(f): continue
                import nightshift_resolver as resolver
                if resolver.TEST_FILE.search(f): continue
                t = self.text(f) or ''
                if len(t) < 400_000: self._names |= set(re.findall(r'(?m)^(?:(?:public|internal|export|default|data|open|final|sealed|abstract|async|pub)\s+)*(?:class|object|interface|struct|fun|def|func|fn|function)\s+(\w{4,})', t))
        return self._names

    def doubt(self, rel, text=None):
        text = self.text(rel) if text is None else text; g = self.good(rel)
        return tp.weakened(rel, text, self.good_text(rel), self.start_text(rel), self.production(), (g or {}).get('passed')) if text is not None else []

    def guard(self, rel, before, after):
        """For the Diff Guard: what this one change takes away from the last good version."""
        if after is None or not self.own(rel): return []
        ref = self.good_text(rel)
        if ref is None: return []
        safe = (self.good(rel) or {}).get('passed'); dec = lambda b: plain(b or b'')
        lost = tp.compare(rel, ref, dec(after), safe)
        if not lost: return []
        had = Counter(tp.compare(rel, ref, dec(before), safe)) if before is not None else Counter()
        return tp.says([f for f in lost if not had[f]], 4)

    # -- around one verification
    def prepare(self, src, eco, build, names, tools, read):
        """Before the checks: the command and the exact sources that go in. '' when there is nothing to prove."""
        self._names = None; self.sync((getattr(self.w, 'sstate', None) or {}).get('active')); files = self.required()
        self.now = {'files': {}, 'raw': {}, 'all': files}
        for rel in files:
            p = Path(src) / rel
            self.now['raw'][rel] = p.read_bytes() if p.is_file() else None; self.now['files'][rel] = plain(self.now['raw'][rel])
        live = [f for f in files if self.now['files'][f] is not None]
        self.now['command'] = tp.run_command(eco, build, names, tools, live, read) if live else ''
        self.now['eco'] = eco; return self.now['command']

    def record(self, build_dir, cycle, digest, broken=(), build_ok=True, probe=False):
        """After the checks: the proof per test file. Compares with the last good version and remembers a proven one as the new standard."""
        own = Path(build_dir) / 'own'; files = self.now['all']
        if not files: return dict(files={}, command='', source=digest, cycle=cycle, totals={})
        log = tp_read(own / 'run.log'); rows = tp.parse_reports(own / 'reports', log); rc = tp_read(own / 'rc').strip()
        seen = Counter(t['name'] for f in files if self.now['files'][f] for t in {t['name']: t for t in tp.cases(self.now['files'][f], tp.language(f))}.values())
        try: head = self.git('rev-parse', 'HEAD')
        except Exception: head = None
        out = {}
        for rel in files:
            text = self.now['files'][rel]; found = self.doubt(rel, text) if text is not None else []
            r = tp.judge(rel, text, rows, found, rel not in broken, rc in ('0', '1', '100', '101'), seen)
            if not build_ok and r['status'] not in (tp.DOUBT, tp.REMOVED): r.update(status=tp.NOT_RUN, reasons=['the build failed, so no test was executed'])
            elif not self.now['command'] and r['status'] == tp.NOT_RUN: r['reasons'] = ['no known way to run the tests of this project' if text is not None else 'gone']
            out[rel] = r; g = self.d['good'].get(rel)
            if r['status'] == tp.PROVEN: self.keep(rel, self.now['raw'][rel], 'executed', head, cycle, r['passed'])
            elif g and g['sha256'] == r['sha256'] and g['how'] != 'executed' and r.get('executed'): g['passed'] = r['passed']   # now it is known which of its tests really pass
        c = Counter(x['outcome'] for x in rows); proof = dict(cycle=cycle, source=digest, commit=head, command=self.now['command'], rc=rc, ran=bool(rows), log='own/run.log',
                                                              totals=dict(executed=c['passed'] + c['failed'], passed=c['passed'], failed=c['failed'], skipped=c['skipped']), files=out)
        if not probe:
            self.d['files'] = out; self.d['log'].append({k: proof[k] for k in ('cycle', 'source', 'commit', 'command', 'rc', 'totals')} | {'files': {f: dict(status=r['status'], sha256=r['sha256'], executed=r['executed'], tests=r['tests']) for f, r in out.items()}})
        self.save(); return proof

    def open(self, act, qa):
        """Required tests of this session without proof for the files as they are now."""
        self.sync(act); return tp.open_records((qa or {}).get('test_proof'), self.required(act), self.sha)

    # -- putting back and opening again
    def put_back(self, i, rels, why):
        """The last good version of these files, through a checkpoint. Only these files; the work of now stays in Git under a tag."""
        rows = [(r, self.good_bytes(r)) for r in rels]; rows = [(r, b) for r, b in rows if b is not None and plain(b) != self.text(r)]
        if not rows: return None
        tag = f'uitgeholde-tests-cyclus-{int(i):03d}'; before, _ = self.checkpoint(self.w.candidate, f'Cycle {int(i):03d}: stand vóór terugzetten van verzwakte tests'); self.git('tag', '-f', tag, before)
        for rel, data in rows: p = self.w.candidate / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data)
        back, _ = self.checkpoint(self.w.candidate, f'Cycle {int(i):03d}: testbestand terug naar de laatste goede versie ({why})')
        changed = self.names('diff', '--name-only', before, back)
        if set(changed) - {r for r, _ in rows}: raise ValueError('Er veranderde meer dan het testbestand: ' + ', '.join(changed[:5]))
        self.d['seen'] = back; self.save(); return dict(commit=back, before=before, tag=tag, files=[r for r, _ in rows])

    def history(self):
        """An older run: find the last version with its checks intact from the checkpoints. Returns {file: what was found after it}."""
        out = {}
        for rel in self.touched():
            if rel in self.d['good'] or not self.start() or self.show(self.start(), rel) is not None: continue
            try: commits = self.git('log', '--reverse', '--format=%H%x09%s', f'{self.start()}..HEAD', '--', rel).splitlines()
            except Exception: continue
            hit = tp.integral([(c.split('\t')[0], self.show(c.split('\t')[0], rel)) for c in commits], rel, None, self.production())
            if not hit: continue
            subject = next((c.split('\t', 1)[1] for c in commits if c.startswith(hit[0])), ''); n = re.match(r'Cycle (\d+)', subject)
            self.keep(rel, self.blob(hit[0], rel), 'history', hit[0], int(n.group(1)) if n else None)
            if hit[2]: out[rel] = dict(cycle=int(n.group(1)) if n else None, commit=hit[0], later=[(v, tp.says(w, 3)) for v, w in hit[2]])
        return out


def tp_read(path, limit=8_000_000):
    try:
        with Path(path).open('rb') as f: return f.read(limit).decode('utf-8', 'replace')
    except OSError: return ''


def reopen(st):
    """A finished session opens again without any score: everything is measured anew."""
    for k in ('verdicts', 'results', 'passed', 'finished', 'done_commit', 'gate_block', 'verification', 'codex_base', 'recovery_decision', 'fresh_diagnosis', 'rolled_back', 'last_sig'): st.pop(k, None)
    st.update(status='pending', best_passed=0, stagnant=0, no_edits=0, judge_faults=0, diagnoses=0, intelligence_progress=[], retried=False, codex_no_gain=0, helper=0, helper_runs=0)
    return st
