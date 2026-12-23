"""M02 — failure memory and solution library: turns real QA results into reusable lessons.

Fingerprint = sha256 over (test id, error class, source location, environment family). The message text is NOT part of
the key: two identical messages from different places are different failures, and the same failure with changing
numbers or paths stays one. Only a normalised, redacted message sample is kept (privacy, M02-AC01).

Attempts link a patch to the QA that followed it. Success is attributed to a patch only when independent QA passed on
exactly the revision the patch produced and the patch was not rolled back (M02-AC03). A solution stays proposed until
such an attempt exists (M02-AC02) and always carries preconditions, steps and evidence refs (M02-AC04). Failed or
inconclusive strategies are returned as hints, never as a block (M02-AC05).
"""
from __future__ import annotations

import hashlib
import json
import re

from .contracts import ContractError, utc_now
from .memory import INDEPENDENT, MemoryService
from .telemetry import redact

OUTCOMES = ('success', 'failed', 'inconclusive', 'rolled_back', 'regression')
STALE_DAYS = 30


def _norm_text(s, limit=300):
    s = redact(str(s or ''))
    s = re.sub(r'(?:[A-Za-z]:)?(?:[\\/][\w.@~-]+){2,}', '<path>', s)
    s = re.sub(r'0x[0-9a-fA-F]+|\b[0-9a-f]{8,}\b', '<hex>', s)
    s = re.sub(r'(["\'`])(?:(?!\1).){0,200}\1', '<str>', s)
    s = re.sub(r'\d+', '<n>', s)
    return ' '.join(s.split())[:limit]


def _location(f):
    """file:function of the failing place, without line numbers or absolute prefixes."""
    src = f.get('source')
    if not src and f.get('stack'):
        frames = re.findall(r'(?:File "([^"]+)", line \d+, in (\S+))|(?:at (?:(\S+) \()?([^\s()]+?):\d+:\d+\)?)', str(f['stack']))
        for py_file, py_fn, js_fn, js_file in frames:
            path = py_file or js_file
            if path and 'node_modules' not in path and 'site-packages' not in path and not path.startswith(('node:', 'internal/')):
                src = f'{path}:{py_fn or js_fn or "?"}'; break
    if not src: return ''
    s = re.sub(r'^file:/+', '/', str(src).replace('\\', '/'))
    s = re.sub(r'^/?[A-Za-z]:', '', s)
    path, _, fn = s.partition(':')
    path = re.sub(r'^.*?/(src|lib|app|tests?|acceptance|pkg|packages)/', r'\1/', path)
    fn = '' if re.fullmatch(r'[\d:]*', fn) else re.sub(r':\d+(:\d+)?$', '', fn)
    return f'{path}:{fn}' if fn else path


def _env(env):
    out = {}
    for k, v in sorted((env or {}).items()):
        m = re.match(r'(\d+)(?:\.(\d+))?', str(v))
        out[str(k)] = f'{m.group(1)}.{m.group(2)}' if m and m.group(2) and k == 'python' else (m.group(1) if m else _norm_text(v, 40))
    return out


def fingerprint(f):
    parts = {'test': _norm_text(f.get('test_id'), 200), 'class': str(f.get('error_class') or 'unknown')[:80],
             'where': _location(f), 'env': _env(f.get('env'))}
    return 'fp-' + hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:20], parts


def from_qa_event(rec):
    """Failures from a worker `qa` or `quick_check` event (the shapes seen in the baseline run)."""
    out = []
    if rec.get('type') == 'quick_check':
        probs = rec.get('problems') or []
        if isinstance(probs, str):
            try: probs = json.loads(probs)
            except ValueError: probs = [probs]
        for p in probs:
            m = re.match(r'\s*-\s*([^:]+):\s*(\w+(?:Error|Exception)?):\s*(.*)', str(p))
            if m: out.append({'test_id': f'quick_check:{m.group(1).strip()}', 'error_class': m.group(2), 'message': m.group(3), 'source': m.group(1).strip()})
        return out
    for e in rec.get('first_errors') or []:
        e = str(e)
        m = re.match(r'(\w[\w-]*): exit (\d+)\W+falende tests: (.*)', e)
        if m:
            for t in [x.strip() for x in m.group(3).split('|') if x.strip()]:
                out.append({'test_id': f'{m.group(1)}:{t}', 'error_class': 'test_failure', 'message': f'exit {m.group(2)}', 'source': m.group(1)})
            continue
        m = re.match(r'(/\S*) \[(\w+)\]: (.*)', e)
        if m:
            out.append({'test_id': f'page:{m.group(1)}', 'error_class': 'page_check', 'message': m.group(3), 'source': f'page:{m.group(1)}',
                        'env': {'viewport': m.group(2)}})
            continue
        out.append({'test_id': 'qa', 'error_class': 'qa_error', 'message': e, 'source': 'qa'})
    return out


class FailureMemory:
    def __init__(self, scope):
        self.mem = MemoryService(scope); self.scope = scope

    @staticmethod
    def _rid(fp): return 'record-' + fp

    def record(self, failure, revision=None, ref=None):
        fp, parts = fingerprint(failure)
        rid = self._rid(fp); rec = self.scope.memory_record(rid); now = utc_now()
        occ = {'revision': revision, 'at': now, 'ref': (redact(str(ref))[:200] if ref else None), 'message': _norm_text(failure.get('message'))}
        if rec is None:
            rec = self.mem.propose('failure', f'{parts["class"]} in {parts["test"]}' + (f' at {parts["where"]}' if parts['where'] else ''),
                                   'system', source='qa', evidence_refs=[occ['ref'] or f'qa@{revision}'], revision=revision,
                                   details={'fingerprint': fp, 'key': parts, 'occurrences': [occ], 'attempts': []}, record_id=rid)
            return rec
        d = rec['details']; d['occurrences'] = (d.get('occurrences', []) + [occ])[-50:]
        rec.update(revision=revision or rec.get('revision'), version=rec.get('version', 1) + 1)
        return self.scope.put_memory(rec, actor='system', reason='occurrence')

    def attempt(self, fp, patch_ref, revision_before, revision_after, rolled_back, qa_after):
        """Record what happened after a patch. qa_after = {'passed': bool|None, 'source': 'qa'|'model'|..., 'revision': ..., 'ref': ...}."""
        rec = self.scope.memory_record(self._rid(fp))
        if rec is None: raise ContractError('NOT_FOUND', f'unknown failure {fp}')
        qa = qa_after or {}
        independent = qa.get('source') in INDEPENDENT and qa.get('ref')
        if rolled_back: outcome = 'rolled_back'                      # whatever passes later is not this patch's merit
        elif not independent or qa.get('passed') is None: outcome = 'inconclusive'
        elif qa.get('revision') != revision_after: outcome = 'inconclusive'
        elif qa['passed']: outcome = 'success'
        else: outcome = 'failed'
        att = {'patch': str(patch_ref)[:200], 'before': revision_before, 'after': revision_after, 'outcome': outcome,
               'qa_ref': qa.get('ref') if independent else None, 'qa_source': qa.get('source'), 'at': utc_now()}
        rec['details']['attempts'] = (rec['details'].get('attempts', []) + [att])[-50:]
        rec['version'] = rec.get('version', 1) + 1
        self.scope.put_memory(rec, actor='system', reason=f'attempt {outcome}')
        return att

    def propose_solution(self, fp, steps, preconditions, actor, evidence_refs=(), contraindications=(), patch_ref=None):
        if not steps or not preconditions: raise ContractError('INVALID_INPUT', 'a solution needs preconditions and steps')
        if self.scope.memory_record(self._rid(fp)) is None: raise ContractError('NOT_FOUND', f'unknown failure {fp}')
        return self.mem.propose('solution', '\n'.join(f'{i}. {s}' for i, s in enumerate(steps, 1)), actor,
                                source='model' if actor == 'model' else 'system', evidence_refs=list(evidence_refs),
                                details={'fingerprint': fp, 'preconditions': list(preconditions), 'steps': list(steps),
                                         'contraindications': list(contraindications), 'patch': patch_ref})

    def promote(self, solution_id, actor='system'):
        """Verified only with an attributed success: independent QA on the patch's own revision, not rolled back."""
        sol = self.scope.memory_record(solution_id)
        if sol is None or sol['type'] != 'solution': raise ContractError('NOT_FOUND', 'unknown solution')
        fail = self.scope.memory_record(self._rid(sol['details']['fingerprint']))
        patch = sol['details'].get('patch')
        wins = [a for a in fail['details'].get('attempts', []) if a['outcome'] == 'success' and (patch is None or a['patch'] == patch)]
        if not wins: raise ContractError('DENIED', 'no independently verified success for this solution; it stays proposed')
        return self.mem.verify(solution_id, actor, [w['qa_ref'] for w in wins], 'qa', revision=wins[-1]['after'])

    def regression(self, solution_id, qa_ref):
        sol = self.scope.memory_record(solution_id)
        self.mem.invalidate(solution_id, 'system', f'regression seen in {qa_ref}; retest needed')
        fail = self.scope.memory_record(self._rid(sol['details']['fingerprint']))
        fail['details']['attempts'] = fail['details'].get('attempts', []) + [{'patch': sol['details'].get('patch'), 'outcome': 'regression',
                                                                             'qa_ref': qa_ref, 'at': utc_now()}]
        self.scope.put_memory(fail, actor='system', reason='regression')

    def needs_retest(self, now_iso=None, current_revision=None):
        import datetime as dt
        now = dt.datetime.fromisoformat((now_iso or utc_now()).replace('Z', '+00:00'))
        out = []
        for s in self.scope.memory('verified'):
            if s['type'] != 'solution': continue
            last = dt.datetime.fromisoformat((s.get('last_verified') or s['created_at']).replace('Z', '+00:00'))
            if (now - last).days >= STALE_DAYS or (current_revision and s.get('revision') and s['revision'] != current_revision and s['details'].get('code_bound')):
                out.append(s['record_id'])
        return out

    def hints(self, failure):
        """Advice for a failure: verified solutions first, then what was tried and did not work. Never a block."""
        fp, _ = fingerprint(failure)
        fail = self.scope.memory_record(self._rid(fp))
        if fail is None: return []
        out = []
        for s in self.scope.memory():
            if s['type'] == 'solution' and s['details'].get('fingerprint') == fp and s['status'] in ('verified', 'proposed'):
                out.append({'kind': 'solution', 'status': s['status'], 'record_id': s['record_id'], 'preconditions': s['details']['preconditions'],
                            'steps': s['details']['steps'], 'evidence_refs': s['evidence_refs'], 'blocking': False})
        for a in fail['details'].get('attempts', []):
            if a['outcome'] in ('failed', 'inconclusive', 'rolled_back', 'regression'):
                out.append({'kind': 'tried_before', 'outcome': a['outcome'], 'patch': a['patch'], 'blocking': False,
                            'note': 'hint only: conditions may differ; trying it again is allowed'})
        out.sort(key=lambda h: (h['kind'] != 'solution', h.get('status') != 'verified'))
        return out
