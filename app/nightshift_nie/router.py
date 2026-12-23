"""N03 — task classifier and explainable router (advice; the orchestrator decides).

classify(): rules first (paths -> language, existing `nightshift_models.detect_task` -> task type, protected paths and
size -> risk, images -> vision). An optional LLM label is kept as an untrusted hint in the trace and changes nothing.

route(): hard filters BEFORE any score, in this order, each with a rejection reason:
  rights (provider allowed; external only when policy allows) -> availability -> mandatory capability (observed only)
  -> resources (N02 preflight) -> budget.
No score can bring a filtered candidate back (N03-AC01). Then normalised parts (quality, reliability, time, hardware,
context), cold-start prior from the qualification with an `uncertain` flag below min_samples, a deterministic
tie-break on model_config_id, and a trace with policy id and config version (N03-AC03).
Pinned model: used only when it passes every filter, else BLOCKED with reasons; never a silent (external) fallback
(N03-AC02). No candidate: the existing legacy model when it passes the filters, else BLOCKED (N03-AC04).
Shadow mode returns the legacy choice as effective; the advice is only logged (N03-AC05).
"""
from __future__ import annotations

import json
from pathlib import PurePosixPath

from .contracts import new_id, policy_id, validate
from .registry import Registry

LOCAL_PROVIDERS = ('ollama', 'llama-server')
DEFAULT_POLICY = {'version': 1, 'mode': 'shadow', 'allowed_providers': ['ollama'], 'external_allowed': False, 'min_samples': 5,
                  'weights': {'quality': 0.45, 'reliability': 0.2, 'time': 0.15, 'hardware': 0.1, 'context': 0.1},
                  'prior': {'qualified': 0.6, 'qualified_warn': 0.5, 'unqualified': 0.35}, 'confirmed_by': None}
LANG = {'.py': 'python', '.js': 'javascript', '.mjs': 'javascript', '.ts': 'typescript', '.tsx': 'typescript', '.css': 'css', '.html': 'html',
        '.astro': 'astro', '.vue': 'vue', '.json': 'json', '.md': 'markdown'}
PROTECTED = ('acceptance/', 'package.json', 'package-lock.json', '.nightshift/', 'validation/')


def classify(workorder, hint=None):
    paths = [str(p).replace('\\', '/') for p in workorder.get('paths') or []]
    langs = sorted({LANG.get(PurePosixPath(p).suffix.lower(), 'other') for p in paths})
    try:
        import nightshift_models as nsm
        task, words = nsm.detect_task(workorder.get('objective') or '')
    except Exception:
        task, words = None, []
    risky = [p for p in paths if p.startswith(PROTECTED) or p in PROTECTED]
    risk = 'high' if risky or len(paths) > 10 else 'medium' if len(paths) > 3 else 'low'
    mandatory = ['json_output']
    if workorder.get('edits', True): mandatory.append('exact_edits')
    if workorder.get('edit_format') == 'anchors': mandatory.append('anchor_edits')
    if workorder.get('images'): mandatory.append('vision')
    if workorder.get('needs_thinking'): mandatory.append('thinking')
    return {'languages': langs, 'task': task or 'general', 'task_words': words[:8], 'risk': risk, 'risky_paths': risky[:10],
            'mandatory': mandatory, 'context_tokens': int(workorder.get('context_tokens') or 8192),
            'estimated_actions': int(workorder.get('estimated_actions') or 20), 'llm_hint': (str(hint)[:200] if hint else None),
            'hint_trusted': False}


def _rate(samples, task, min_samples):
    rel = [s for s in samples if s.get('task') == task] or samples
    n = len(rel)
    if n < min_samples: return None, n
    ok = sum(1 for s in rel if s.get('outcome') == 'success')
    return ok / n, n


class Router:
    def __init__(self, registry: Registry, planner=None, policy=None, samples=None):
        self.registry = registry; self.planner = planner
        self.policy = dict(DEFAULT_POLICY, **(policy or {})); self.policy['weights'] = dict(DEFAULT_POLICY['weights'], **((policy or {}).get('weights') or {}))
        self.samples = samples or {}   # model_config_id -> [{'task','outcome'}] (from nie_model_samples)
        self.policy_id = policy_id(self.policy['version'], json.dumps(self.policy, sort_keys=True))

    def _filters(self, c, task):
        """Reasons this candidate is not eligible ([] = eligible). Order matters only for readability; all are hard."""
        e = c['entry']; why = []
        prov = e['provider']
        if prov not in self.policy['allowed_providers']: why.append(f'rights: provider {prov} not allowed by policy')
        if prov not in LOCAL_PROVIDERS and not self.policy['external_allowed']: why.append('rights: external providers forbidden')
        if e['status'] in ('unavailable', 'stale', 'failed'): why.append(f'availability: model {e["status"]}')
        ok, missing = Registry.satisfies(e, task['mandatory'])
        if not ok: why.append('capability: ' + ', '.join(f'{m} not proven' for m in missing))
        if self.planner is not None:
            pf = self.planner.preflight(e['model_config_id'], c.get('size_bytes') or 0, task['context_tokens'], c.get('kv_bytes_per_token'))
            if not pf['ok']: why.append('resources: ' + pf['reason'])
        if c.get('budget_left') is not None and c['budget_left'] <= 0: why.append('budget: exhausted')
        return why

    def _score(self, c, task, all_c):
        e = c['entry']; w = self.policy['weights']
        rate, n = _rate(self.samples.get(e['model_config_id'], []), task['task'], self.policy['min_samples'])
        verdict = next(iter((e.get('evidence') or {}).values()), {}).get('verdict')
        prior = self.policy['prior']['unqualified' if e['status'] != 'qualified' else 'qualified_warn' if verdict == 'warn' else 'qualified']
        quality = rate if rate is not None else prior
        fails = [s for s in self.samples.get(e['model_config_id'], []) if s.get('outcome') in ('error', 'timeout', 'malformed')]
        reliability = 1 - len(fails) / n if rate is not None and n else 0.5
        tps = [x.get('gen_tps') or 0 for x in all_c]; top = max(tps) or 1
        time_ = (c.get('gen_tps') or 0) / top
        hardware = 0.5
        if self.planner is not None:
            pf = self.planner.preflight(e['model_config_id'], c.get('size_bytes') or 0, task['context_tokens'], c.get('kv_bytes_per_token'))
            hardware = max(0.0, 1 - pf['need']['total'] / pf['limit']) if pf['limit'] > 0 else 0.0
        context = min(1.0, (c.get('max_context') or task['context_tokens']) / task['context_tokens'])
        parts = {'quality': round(quality, 4), 'reliability': round(reliability, 4), 'time': round(time_, 4), 'hardware': round(hardware, 4), 'context': round(context, 4)}
        total = round(sum(parts[k] * w[k] for k in parts), 4)
        return total, parts, {'samples': n, 'uncertain': rate is None, 'quality_source': 'samples' if rate is not None else 'qualification prior',
                              'verdict': verdict}

    def route(self, task, candidates, pinned=None, legacy=None, attempt_id=None):
        """candidates: [{'entry': registry entry, 'size_bytes', 'kv_bytes_per_token', 'gen_tps', 'max_context', 'budget_left'}].
        legacy: the model_config_id NightShift would use today (cfg model). Returns {'decision', 'effective', 'status', 'trace'}."""
        attempt_id = attempt_id or new_id('attempt')
        rows = []
        for c in sorted(candidates, key=lambda c: c['entry']['model_config_id']):
            why = self._filters(c, task)
            row = {'model_config_id': c['entry']['model_config_id'], 'model': c['entry']['model'], 'eligible': not why, 'reasons': why}
            if not why:
                row['score'], row['parts'], row['meta'] = self._score(c, task, candidates)
            else:
                row['score'] = None
            rows.append(row)
        eligible = sorted([r for r in rows if r['eligible']], key=lambda r: (-r['score'], r['model_config_id']))
        status, chosen, note = 'ok', None, ''
        if pinned:
            p = next((r for r in rows if r['model_config_id'] == pinned), None)
            if p is None: status, note = 'BLOCKED', f'pinned model {pinned} is not a known candidate'
            elif not p['eligible']: status, note = 'BLOCKED', f'pinned model is unsuitable: {"; ".join(p["reasons"])}'
            else: chosen, note = pinned, 'pinned by owner'
        elif eligible:
            chosen, note = eligible[0]['model_config_id'], 'highest score' + (' (tie broken by id)' if len(eligible) > 1 and eligible[1]['score'] == eligible[0]['score'] else '')
        else:
            leg = next((r for r in rows if r['model_config_id'] == legacy), None)
            if leg is not None and not any(x.startswith(('rights', 'resources')) for x in leg['reasons']) and legacy:
                status, chosen, note = 'legacy_fallback', legacy, 'no eligible candidate; existing configured model kept'
            else:
                status, note = 'BLOCKED', 'no eligible candidate and no permitted fallback'
        decision = validate('routing_decision', {'schema_version': 1, 'attempt_id': attempt_id, 'task': task['task'][:80],
                                                 'candidates': [{'model_config_id': r['model_config_id'], 'score': r['score'], 'eligible': r['eligible'],
                                                                 'reasons': (r['reasons'] or [f'score {r["score"]}'])[:10]} for r in rows],
                                                 'chosen': chosen if chosen in {r['model_config_id'] for r in eligible} else None})
        mode = self.policy['mode']
        if mode == 'live' and self.policy.get('confirmed_by') != 'owner': mode = 'shadow'   # live needs owner-confirmed policy (N05)
        effective = legacy if mode == 'shadow' else (None if status == 'BLOCKED' else chosen)   # shadow never changes today's choice
        trace = {'policy_id': self.policy_id, 'policy_version': self.policy['version'], 'mode': mode, 'task': task, 'rows': rows,
                 'status': status, 'note': note, 'chosen': chosen, 'effective': effective, 'pinned': pinned, 'legacy': legacy}
        return {'decision': decision, 'effective': effective, 'status': status, 'trace': trace}
