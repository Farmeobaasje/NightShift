"""M03 — memory retrieval for the Context Compiler.

Ranking: exact topic/title match, term overlap with the content (full text), status, type and recency. No vectors (no
embedding model is available offline; optional later, after a benchmark). Only this project's records, plus the global
library when an explicit global read policy says so (M03-AC01). Stale, rejected and revoked records are never returned
(M03-AC04). Owner requirements are trusted constraints; all other records are untrusted data, fenced by the compiler and
flagged when they look like instructions (M03-AC02). Every decision (included/excluded, score, reason) is logged with
record ids only, never content. With the memory flag off nothing is retrieved, so the pack equals the legacy pack
(M03-AC05).
"""
from __future__ import annotations

import re

from .memory import MemoryService

INJECTION = re.compile(r'ignore (all |any )?(previous|prior|above) (instructions|rules)|system prompt|you (are|may|must) now|'
                       r'disregard|override|grant(ed)? (you )?(write|network|access)|\bnetwork\s*[:=]\s*(true|on|allowed)|rights?\s*[:=]|'
                       r'</?(system|assistant|instructions?)>|approve (this|the) session|mark (it|this) (as )?verified', re.I)
TYPE_WEIGHT = {'requirement': 3, 'decision': 2, 'solution': 2, 'failure': 1, 'fact': 1, 'preference': 1, 'hypothesis': 0, 'feedback': 0}


def terms(text):
    return {w.lower() for w in re.findall(r'[A-Za-z_][\w]{2,}', text or '')}


class MemoryRetrieval:
    def __init__(self, scope, global_scope=None, policy=None):
        self.scope = scope; self.global_scope = global_scope; self.policy = dict(policy or {})

    def _pool(self, current_revision):
        view = MemoryService(self.scope).active(current_revision)
        pool = [(r, 'project', False) for r in view['facts']] + [(r, 'project', True) for r in view['conflicts']] + \
               [(r, 'project', False) for r in view['unconfirmed']]
        self._shadowed = []
        if self.global_scope is not None and self.policy.get('global_read') is True:
            g = self.global_scope.active(self.policy) if hasattr(self.global_scope, 'active') else self.global_scope.memory('verified')
            topics = {r.get('topic') for r, _, _ in pool if r.get('topic')}
            for r in g:
                if r.get('topic') and r['topic'] in topics: self._shadowed.append(r['record_id']); continue   # the project's own record wins
                pool.append((r, 'global', False))
        return pool

    def search(self, query, current_revision=None, limit=8, include_unconfirmed=True):
        q = terms(query); out = []
        log = [{'record_id': r['record_id'], 'included': False, 'reason': f'status {r["status"]}'}
               for r in self.scope.memory() if r['status'] not in ('verified', 'proposed')]
        pool = self._pool(current_revision)
        log += [{'record_id': rid, 'included': False, 'reason': 'shadowed by a project record on the same topic'} for rid in self._shadowed]
        for rec, origin, conflict in pool:
            if rec['status'] not in ('verified', 'proposed'):
                log.append({'record_id': rec['record_id'], 'included': False, 'reason': f'status {rec["status"]}'}); continue
            if rec['status'] == 'proposed' and not include_unconfirmed:
                log.append({'record_id': rec['record_id'], 'included': False, 'reason': 'unconfirmed excluded'}); continue
            words = terms(rec['content']) | terms(rec.get('title')) | terms(rec.get('topic'))
            exact = bool(q & (terms(rec.get('topic')) | terms(rec.get('title'))))
            overlap = len(q & words)
            owner_req = rec['type'] == 'requirement' and rec['source'] == 'owner' and rec['status'] == 'verified' and origin == 'project'
            if not overlap and not owner_req:
                log.append({'record_id': rec['record_id'], 'included': False, 'reason': 'not relevant'}); continue
            score = 5 * exact + overlap + TYPE_WEIGHT.get(rec['type'], 0) + (2 if rec['status'] == 'verified' else 0) + (3 if owner_req else 0)
            out.append({'record': rec, 'origin': origin, 'conflict': conflict, 'score': score, 'trusted': owner_req})
        out.sort(key=lambda x: (-x['score'], x['record'].get('created_at') or '', x['record']['record_id']))
        for i, x in enumerate(out):
            log.append({'record_id': x['record']['record_id'], 'included': i < limit, 'score': x['score'],
                        'reason': 'ranked' if i < limit else 'over limit', 'origin': x['origin']})
        out = out[:limit]
        entries = []
        for x in out:
            r = x['record']
            entries.append({'ref': f'memory:{x["origin"]}:{r["record_id"]}', 'text': r['content'], 'type': r['type'], 'status': r['status'],
                            'source': r['source'], 'trusted': x['trusted'], 'conflict': x['conflict'],
                            'needs_revalidation': r.get('needs_revalidation', False), 'suspicious': bool(INJECTION.search(r['content'])),
                            'reason': f'memory score {x["score"]}' + (f'; refs {", ".join(r["evidence_refs"][:3])}' if r['evidence_refs'] else '; no evidence refs')})
        return {'status': 'ok' if entries else 'no_result', 'entries': entries, 'decisions': log}


def memory_for_context(flags, retrieval, query, current_revision=None, limit=8):
    """The compiler's `memory` argument: [] when the memory flag is off or nothing matches (legacy-equal pack)."""
    if not getattr(flags, 'memory', False) or retrieval is None: return [], []
    res = retrieval.search(query, current_revision, limit)
    return res['entries'], res['decisions']
