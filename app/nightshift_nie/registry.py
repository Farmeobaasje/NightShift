"""N01 — model registry with capability evidence (Nexus).

Source of truth for capabilities is the existing model qualification (`nightshift_qualify.qualify` profiles stored by
`nightshift_models` in the intelligence store). The registry reads those profiles; it never writes them back, never
repairs, pulls or creates a model (M N01-AC03/AC05).

Identity: `contracts.model_config_id` over provider, model name, digest, template hash, quantization, LoRA, context,
think profile and engine. The same name with another digest or config is another entry (N01-AC01).

Per capability the registry keeps two things apart:
  advertised  what the provider metadata claims (Ollama `capabilities`), never used to satisfy a requirement
  observed    what the qualification measured: supported | unsupported | unknown, with test version, date and step ref
Only an observed 'supported' satisfies a mandatory capability; unknown and unavailable never do (N01-AC02). Values come
only from real qualification results; a model without a profile has every capability 'unknown' (N01-AC04).
A model whose current digest/config differs from the qualified one is 'stale' until it is qualified again.
"""
from __future__ import annotations

import hashlib
import json
import urllib.parse

from .contracts import ContractError, model_config_id, utc_now

CAPABILITIES = ('thinking', 'vision', 'tool_calling', 'json_output', 'json_schema', 'exact_edits', 'anchor_edits')
STATES = ('supported', 'unsupported', 'unknown', 'unavailable')
READ_ONLY_PATHS = ('/api/tags', '/api/show', '/api/ps')


class OllamaReadOnly:
    """The only provider calls the registry may make: local, read-only metadata. Anything else is refused here."""
    def __init__(self, fetch):
        self.fetch = fetch   # fetch(path, body=None) -> dict ; injected (the worker's existing local Ollama access)

    def call(self, path, body=None):
        if path not in READ_ONLY_PATHS: raise ContractError('DENIED', f'registry may not call {path}')
        return self.fetch(path, body)


class MockProvider:
    """Offline provider for tests and dry runs."""
    def __init__(self, tags, shows=None):
        self.tags = tags; self.shows = shows or {}; self.calls = []

    def __call__(self, path, body=None):
        self.calls.append(path)
        if path == '/api/tags': return {'models': self.tags}
        if path == '/api/show':
            r = self.shows.get((body or {}).get('model'))
            if r is None: raise ValueError('model not found')
            return r
        if path == '/api/ps': return {'models': []}
        raise AssertionError(f'unexpected provider call {path}')


def _state(v):
    return 'supported' if v is True else 'unsupported' if v is False else 'unknown'


def identity_of(provider, tag, show=None, context=None, think=None, lora=None, engine=None):
    show = show or {}; d = tag.get('details') or show.get('details') or {}
    template = show.get('template')
    return {'provider': provider, 'model': tag.get('name') or tag.get('model'), 'digest': tag.get('digest'),
            'template': hashlib.sha256(template.encode()).hexdigest()[:16] if isinstance(template, str) else None,
            'quantization': d.get('quantization_level'), 'lora': lora, 'context': context, 'think': think, 'engine': engine or provider}


def config_id(ident):
    return model_config_id(ident['provider'], ident['model'], ident['digest'], ident['template'], ident['quantization'], ident['lora'],
                           ident['context'], ident['think'], ident['engine'])


class Registry:
    def __init__(self, store):
        self.store = store

    # ---- write ----
    def _put(self, ident, advertised, observed, evidence, status, source, tested_at, test_version):
        mid = config_id(ident); t = utc_now()
        with self.store.tx(write=True) as db:
            db.execute('INSERT INTO nie_models VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(model_config_id) DO UPDATE SET advertised=excluded.advertised,'
                       ' observed=excluded.observed, evidence=excluded.evidence, status=excluded.status, source=excluded.source,'
                       ' tested_at=excluded.tested_at, test_version=excluded.test_version, updated=excluded.updated',
                       (mid, ident['provider'], ident['model'], ident['digest'], json.dumps(ident, sort_keys=True), json.dumps(advertised),
                        json.dumps(observed), json.dumps(evidence), status, source, tested_at, test_version, t))
        return mid

    def sync(self, provider_fetch, profiles, provider='ollama', context=None, think=None):
        """Register every local model from read-only discovery plus the stored qualification profiles.
        profiles: {model name: profile dict} as nightshift_models.settings()['items'][name]['profile'] (read, not changed)."""
        api = OllamaReadOnly(provider_fetch)
        try:
            tags = api.call('/api/tags').get('models') or []
        except ContractError:
            raise
        except Exception as e:
            return {'status': 'unavailable', 'reason': f'{type(e).__name__}: {str(e)[:120]}', 'registered': []}
        out = []
        for tag in tags:
            name = tag.get('name') or tag.get('model')
            if not isinstance(name, str) or not name: continue
            try: show = api.call('/api/show', {'model': name})
            except ContractError: raise
            except Exception: show = {}                                   # malformed/failed show: identity without template
            if not isinstance(show, dict): show = {}
            ident = identity_of(provider, tag, show, context, think)
            advertised = sorted(c for c in (show.get('capabilities') or tag.get('capabilities') or []) if isinstance(c, str))
            prof = (profiles or {}).get(name)
            if isinstance(prof, dict) and prof.get('capabilities') and isinstance(prof.get('capabilities'), dict):
                same = not prof.get('digest') or prof.get('digest') == ident['digest']
                caps = prof['capabilities']
                observed = {k: (_state(caps.get(k)) if same else 'unknown') for k in CAPABILITIES}
                think_unknown = caps.get('thinking') is None
                evidence = {k: {'step': k, 'qualification_when': prof.get('when'), 'verdict': prof.get('verdict'),
                                'digest_matches': same} for k in CAPABILITIES}
                status = ('qualified' if prof.get('verdict') in ('ok', 'warn') else 'failed') if same else 'stale'
                if think_unknown: evidence['thinking']['note'] = 'thinking not measured'
                mid = self._put(ident, advertised, observed, evidence, status, 'nightshift_qualify', prof.get('when'), str(prof.get('version') or ''))
            else:
                mid = self._put(ident, advertised, {k: 'unknown' for k in CAPABILITIES}, {}, 'unqualified', 'discovery', None, None)
            out.append(mid)
        with self.store.tx(write=True) as db:   # models no longer present: unavailable, history kept
            known = {r[0] for r in db.execute('SELECT model_config_id FROM nie_models WHERE provider=?', (provider,)).fetchall()}
            for mid in known - set(out):
                db.execute("UPDATE nie_models SET status='unavailable', updated=? WHERE model_config_id=? AND status!='unavailable'", (utc_now(), mid))
        return {'status': 'ok', 'registered': out}

    # ---- read ----
    def get(self, mid):
        with self.store.tx() as db:
            r = db.execute('SELECT model_config_id, provider, model, digest, identity, advertised, observed, evidence, status, source, tested_at,'
                           ' test_version FROM nie_models WHERE model_config_id=?', (mid,)).fetchone()
        if not r: return None
        keys = ('model_config_id', 'provider', 'model', 'digest', 'identity', 'advertised', 'observed', 'evidence', 'status', 'source', 'tested_at', 'test_version')
        d = dict(zip(keys, r))
        for k in ('identity', 'advertised', 'observed', 'evidence'): d[k] = json.loads(d[k])
        return d

    def all(self, provider=None):
        with self.store.tx() as db:
            ids = [r[0] for r in db.execute('SELECT model_config_id FROM nie_models' + (' WHERE provider=?' if provider else '') + ' ORDER BY model, model_config_id',
                                            (provider,) if provider else ()).fetchall()]
        return [self.get(i) for i in ids]

    def lookup(self, provider, model, digest, **config):
        """The entry for exactly this configuration, or None (a changed digest/config never inherits old evidence)."""
        for e in self.all(provider):
            if e['model'] == model and e['digest'] == digest and all(e['identity'].get(k) == v for k, v in config.items()):
                return e
        return None

    @staticmethod
    def satisfies(entry, required):
        """(ok, missing): only observed 'supported' counts; unknown/unavailable/stale entries never satisfy."""
        if entry is None: return False, list(required)
        if entry['status'] in ('unavailable', 'stale', 'failed'): return False, [f'model {entry["status"]}'] + list(required)
        missing = [c for c in required if entry['observed'].get(c) != 'supported']
        return not missing, missing


def read_profiles_readonly(db_path):
    """Qualification profiles from an intelligence database, opened read-only (the production install is never written)."""
    import sqlite3
    uri = 'file:' + urllib.parse.quote(str(db_path).replace('\\', '/')) + '?mode=ro'
    con = sqlite3.connect(uri, uri=True)
    try:
        row = con.execute("SELECT body FROM records WHERE kind='settings' AND id='models'").fetchone()
    finally:
        con.close()
    items = (json.loads(row[0]).get('items') or {}) if row else {}
    return {name: r['profile'] for name, r in items.items() if isinstance(r, dict) and isinstance(r.get('profile'), dict)}
