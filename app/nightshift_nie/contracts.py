"""F01 — versioned contracts with deterministic validation.

Every contract is a plain dict (JSON-friendly) with `schema_version`. `validate(kind, obj)` returns the normalized object or
raises ContractError with a stable code from CODES. Unknown fields are dropped (not trusted), unknown versions are refused.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import uuid

SCHEMA_VERSION = 1
CODES = ('INVALID_INPUT', 'NOT_FOUND', 'STALE_REVISION', 'DENIED', 'BUDGET_EXCEEDED', 'UNSUPPORTED', 'DEGRADED', 'BLOCKED')
ID_KINDS = ('project', 'run', 'session', 'cycle', 'workorder', 'attempt', 'model_config', 'revision', 'policy', 'event', 'record')
_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$')


class ContractError(ValueError):
    def __init__(self, code, message):
        if code not in CODES: code = 'INVALID_INPUT'
        super().__init__(f'{code}: {message}')
        self.code = code; self.message = message


def new_id(kind):
    if kind not in ID_KINDS: raise ContractError('INVALID_INPUT', f'unknown id kind {kind!r}')
    return f'{kind}-{uuid.uuid4().hex}'


def digest(value):
    """Canonical sha256 of JSON-able data (sorted keys, no whitespace)."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str).encode('utf-8')).hexdigest()


def model_config_id(provider, model, digest_=None, template=None, quantization=None, lora=None, context=None, think=None, engine=None):
    """Identity of a model *configuration*, not of a name: same name with another digest or context is another config."""
    return 'model_config-' + digest({'provider': provider, 'model': model, 'digest': digest_, 'template': template, 'quantization': quantization,
                                     'lora': lora, 'context': context, 'think': think, 'engine': engine})[:32]


def policy_id(version, content):
    return f'policy-{int(version)}-' + digest(content)[:24]


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


# ---------- field checks ----------
def _id(v, name, required=True):
    if v is None and not required: return None
    if not isinstance(v, str) or not _ID.match(v): raise ContractError('INVALID_INPUT', f'{name} must be an opaque id ([A-Za-z0-9._:-], max 128)')
    return v

def _str(v, name, required=True, limit=4000):
    if v is None and not required: return None
    if not isinstance(v, str) or (required and not v.strip()): raise ContractError('INVALID_INPUT', f'{name} must be a non-empty string')
    if len(v) > limit: raise ContractError('INVALID_INPUT', f'{name} longer than {limit}')
    return v

def _ts(v, name):
    if not isinstance(v, str): raise ContractError('INVALID_INPUT', f'{name} must be an ISO-8601 UTC timestamp')
    try: t = dt.datetime.fromisoformat(v.replace('Z', '+00:00'))
    except ValueError: raise ContractError('INVALID_INPUT', f'{name} is not ISO-8601') from None
    if t.tzinfo is None or t.utcoffset() != dt.timedelta(0): raise ContractError('INVALID_INPUT', f'{name} must be UTC')
    return v

def _num_or_null(v, name):
    """Unknown stays null: never a made-up 0 (F03-AC02)."""
    if v is None: return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0: raise ContractError('INVALID_INPUT', f'{name} must be a number >= 0 or null')
    return v

def _enum(v, name, allowed):
    if v not in allowed: raise ContractError('INVALID_INPUT', f'{name} must be one of {", ".join(allowed)}')
    return v

def _list(v, name, item, limit=200):
    if v is None: return []
    if not isinstance(v, list) or len(v) > limit: raise ContractError('INVALID_INPUT', f'{name} must be a list (max {limit})')
    return [item(x, f'{name}[]') for x in v]

def _version(obj):
    if not isinstance(obj, dict): raise ContractError('INVALID_INPUT', 'contract must be an object')
    v = obj.get('schema_version')
    if v is None: raise ContractError('INVALID_INPUT', 'schema_version missing')
    if v != SCHEMA_VERSION: raise ContractError('UNSUPPORTED', f'schema_version {v!r} not supported (expected {SCHEMA_VERSION})')
    return v


# ---------- contracts ----------
METRIC_SOURCES = ('observed', 'estimated', 'unavailable')
OUTCOMES = ('verified', 'failed', 'blocked', 'inconclusive', 'waived', 'running', 'unknown')
CORRELATION_KEYS = ('project_id', 'run_id', 'session_id', 'cycle_id', 'workorder_id', 'attempt_id', 'revision', 'model_config_id', 'policy_id', 'correlation_id')

def _event(o):
    out = {'schema_version': _version(o), 'event_id': _id(o.get('event_id'), 'event_id'), 'kind': _str(o.get('kind'), 'kind', limit=80),
           'occurred_at': _ts(o.get('occurred_at'), 'occurred_at'), 'source': _str(o.get('source'), 'source', limit=40)}
    for k in CORRELATION_KEYS: out[k] = _id(o.get(k), k, required=False)
    if o.get('sequence') is not None:
        if isinstance(o['sequence'], bool) or not isinstance(o['sequence'], int) or o['sequence'] < 0: raise ContractError('INVALID_INPUT', 'sequence must be an int >= 0')
        out['sequence'] = o['sequence']
    payload = o.get('payload') or {}
    if not isinstance(payload, dict): raise ContractError('INVALID_INPUT', 'payload must be an object')
    p = dict(payload)
    for k in ('duration_ms', 'prompt_tokens', 'output_tokens'):
        if k in p: p[k] = _num_or_null(p[k], f'payload.{k}')
    if 'token_source' in p: _enum(p['token_source'], 'payload.token_source', METRIC_SOURCES)
    if 'outcome' in p: _enum(p['outcome'], 'payload.outcome', OUTCOMES)
    if len(json.dumps(p, default=str)) > 16000: raise ContractError('INVALID_INPUT', 'payload larger than 16 KB')
    out['payload'] = p
    return out

def _context_item(x, n):
    if not isinstance(x, dict): raise ContractError('INVALID_INPUT', f'{n} must be an object')
    return {'ref': _str(x.get('ref'), f'{n}.ref', limit=400), 'kind': _enum(x.get('kind'), f'{n}.kind', ('mandatory', 'code', 'test', 'memory', 'evidence')),
            'reason': _str(x.get('reason'), f'{n}.reason', limit=400), 'tokens': _num_or_null(x.get('tokens'), f'{n}.tokens'),
            'token_source': _enum(x.get('token_source', 'estimated'), f'{n}.token_source', METRIC_SOURCES), 'stale': bool(x.get('stale', False))}

def _context_pack(o):
    out = {'schema_version': _version(o), 'workorder_id': _id(o.get('workorder_id'), 'workorder_id'), 'revision': _id(o.get('revision'), 'revision')}
    budget = _num_or_null(o.get('budget_tokens'), 'budget_tokens')
    if budget is None: raise ContractError('INVALID_INPUT', 'budget_tokens required')
    out.update(budget_tokens=budget, reserve_tokens=_num_or_null(o.get('reserve_tokens', 0), 'reserve_tokens'),
               items=_list(o.get('items'), 'items', _context_item, limit=500),
               omitted=_list(o.get('omitted'), 'omitted', lambda x, n: _str(x, n, limit=400)))
    return out

def _candidate(x, n):
    if not isinstance(x, dict): raise ContractError('INVALID_INPUT', f'{n} must be an object')
    return {'model_config_id': _id(x.get('model_config_id'), f'{n}.model_config_id'), 'score': _num_or_null(x.get('score'), f'{n}.score'),
            'eligible': bool(x.get('eligible')), 'reasons': _list(x.get('reasons'), f'{n}.reasons', lambda y, m: _str(y, m, limit=300))}

def _routing_decision(o):
    out = {'schema_version': _version(o), 'attempt_id': _id(o.get('attempt_id'), 'attempt_id'), 'task': _str(o.get('task'), 'task', limit=80),
           'candidates': _list(o.get('candidates'), 'candidates', _candidate), 'chosen': _id(o.get('chosen'), 'chosen', required=False),
           'advice_only': True}  # the orchestrator decides; a decision object never carries authority
    if out['chosen'] and out['chosen'] not in {c['model_config_id'] for c in out['candidates'] if c['eligible']}:
        raise ContractError('DENIED', 'chosen must be an eligible candidate')
    return out

MEMORY_STATES = ('proposed', 'verified', 'stale', 'revoked', 'rejected')

MEMORY_TYPES = ('decision', 'failure', 'solution', 'fact', 'preference', 'requirement', 'hypothesis', 'feedback')
MEMORY_SOURCES = ('owner', 'system', 'qa', 'model', 'tool', 'import')

def _memory_record(o):
    """M01 adds optional lifecycle/provenance fields; older records without them stay valid (additive)."""
    out = {'schema_version': _version(o), 'record_id': _id(o.get('record_id'), 'record_id'), 'project_id': _id(o.get('project_id'), 'project_id'),
           'type': _enum(o.get('type'), 'type', MEMORY_TYPES),
           'content': _str(o.get('content'), 'content', limit=8000), 'status': _enum(o.get('status', 'proposed'), 'status', MEMORY_STATES),
           'evidence_refs': _list(o.get('evidence_refs'), 'evidence_refs', lambda x, n: _str(x, n, limit=400)),
           'revision': _id(o.get('revision'), 'revision', required=False)}
    out['source'] = _enum(o.get('source', 'system'), 'source', MEMORY_SOURCES)
    for k in ('topic', 'title'): out[k] = _str(o.get(k), k, required=False, limit=200)
    for k in ('valid_from', 'last_verified', 'created_at'): out[k] = _ts(o[k], k) if o.get(k) is not None else None
    out['source_refs'] = _list(o.get('source_refs'), 'source_refs', lambda x, n: _str(x, n, limit=400))
    out['supersedes'] = _id(o.get('supersedes'), 'supersedes', required=False)
    out['scope'] = _enum(o.get('scope', 'project'), 'scope', ('project', 'global'))
    out['privacy'] = _enum(o.get('privacy', 'project'), 'privacy', ('project', 'customer', 'general'))
    out['version'] = int(o.get('version') or 1) if isinstance(o.get('version', 1), int) and not isinstance(o.get('version'), bool) else 1
    details = o.get('details') if isinstance(o.get('details'), dict) else {}
    raw = json.dumps(details, ensure_ascii=False)
    if len(raw) > 20000: raise ContractError('INVALID_INPUT', 'details longer than 20000 characters')
    out['details'] = json.loads(raw)
    return out

EVIDENCE_STATES = ('VERIFIED', 'FAILED', 'BLOCKED', 'INCONCLUSIVE', 'WAIVED')

def _criterion(x, n):
    if not isinstance(x, dict) or not x.get('id') or x.get('status') not in EVIDENCE_STATES + ('PASS',):
        raise ContractError('INVALID_INPUT', f'{n} needs id and a known status')
    return {'id': str(x['id']), 'status': x['status'], 'evidence_refs': list(x.get('evidence_refs') or []), 'reason': str(x.get('reason') or '')}

def _evidence(o):
    out = {'schema_version': _version(o), 'session_id': _str(o.get('session_id'), 'session_id', limit=40),
           'status': _enum(o.get('status'), 'status', EVIDENCE_STATES), 'criteria': _list(o.get('criteria'), 'criteria', _criterion),
           'reviewer': o.get('reviewer')}
    if out['status'] == 'VERIFIED':
        if not out['reviewer']: raise ContractError('DENIED', 'VERIFIED requires an independent reviewer')
        if any(c['status'] not in ('PASS', 'VERIFIED') for c in out['criteria']): raise ContractError('DENIED', 'VERIFIED requires every criterion to pass')
    return out

FORBIDDEN_POLICY_KEYS = {'criteria', 'acceptance', 'security', 'protected', 'budget', 'spend', 'providers', 'rights', 'permissions', 'tests'}

def _policy_proposal(o):
    patch = o.get('patch')
    if not isinstance(patch, dict) or not patch: raise ContractError('INVALID_INPUT', 'patch must be a non-empty object')
    if FORBIDDEN_POLICY_KEYS & {str(k).lower() for k in patch}:
        raise ContractError('DENIED', 'a policy proposal may not touch criteria, security, protected tests, budget or rights')
    return {'schema_version': _version(o), 'base_policy_id': _id(o.get('base_policy_id'), 'base_policy_id'), 'patch': patch,
            'evidence_refs': _list(o.get('evidence_refs'), 'evidence_refs', lambda x, n: _str(x, n, limit=400)), 'status': 'proposed'}

VALIDATORS = {'event': _event, 'context_pack': _context_pack, 'routing_decision': _routing_decision, 'memory_record': _memory_record,
              'evidence': _evidence, 'policy_proposal': _policy_proposal}


def validate(kind, obj):
    fn = VALIDATORS.get(kind)
    if fn is None: raise ContractError('UNSUPPORTED', f'unknown contract {kind!r}')
    return fn(obj)
