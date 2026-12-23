"""N05 — Nexus qualification (measurement only; never switches anything on).

Runs the router on a frozen task set against registry entries built from the real qualification profiles (read-only)
or from fixtures, with a mock provider and the network blocked. Reports selection accuracy for required capabilities,
pinned vs router agreement, decision latency, switch/resource overhead (observed or unknown), external calls, budget
exhaustion, OFF/shadow no-op, pinned rollback. Model quality vs baseline needs real model runs; without them the
verdict is INCONCLUSIVE and the policy stays in shadow (N05-AC03).

    python -B -m nightshift_nie.nexus_qualify [--profiles-db PATH] [--out docs/nie/qualification/N05-raw.json]
"""
from __future__ import annotations

import argparse
import json
import socket
import statistics
import tempfile
import time
from pathlib import Path

from .handover import SwitchJournal, escalate
from .registry import CAPABILITIES, MockProvider, Registry, read_profiles_readonly
from .resources import GIB, Planner
from .router import Router, classify
from .store import Store

FROZEN_TASKS = [
    {'id': 't1', 'objective': 'fix the undo history bug', 'paths': ['src/history.mjs'], 'context_tokens': 16384},
    {'id': 't2', 'objective': 'three.js webgl scene with shaders', 'paths': ['src/scene.ts'], 'context_tokens': 16384},
    {'id': 't3', 'objective': 'check screenshot layout', 'paths': ['src/ui/panel.css'], 'images': True, 'context_tokens': 8192},
    {'id': 't4', 'objective': 'anchor edit in large module', 'paths': ['src/a.mjs', 'src/b.mjs'], 'edit_format': 'anchors', 'context_tokens': 32768},
    {'id': 't5', 'objective': 'plan the architecture', 'paths': ['docs/plan.md'], 'needs_thinking': True, 'context_tokens': 16384},
    {'id': 't6', 'objective': 'update acceptance fixture', 'paths': ['acceptance/x.test.mjs', 'package.json'], 'context_tokens': 8192},
]


class NetworkBlocked(Exception):
    pass


class no_network:
    """Context manager: any socket connect inside raises (N05-AC01 evidence)."""
    def __enter__(self):
        self.orig = socket.socket.connect; self.attempts = 0
        def refuse(sock, *a, **k):
            self.attempts += 1; sock.close(); raise NetworkBlocked('network blocked during qualification')
        socket.socket.connect = refuse; return self
    def __exit__(self, *exc):
        socket.socket.connect = self.orig; return False


def fixture_profiles():
    def prof(name, digest, **caps):
        c = {k: True for k in CAPABILITIES}; c.update(caps)
        return name, {'version': 3, 'model': name, 'digest': digest, 'when': 'fixture', 'verdict': 'ok', 'capabilities': c}
    return dict([prof('coder9b', 'd1', thinking=None), prof('vision9b', 'd2', anchor_edits=False), prof('small3b', 'd3', vision=False, thinking=False)])


def run(profiles, sizes=None, out=None, legacy_name=None):
    tmp = Path(tempfile.mkdtemp(prefix='nie-n05-')); store = Store(tmp / 'nie.sqlite3'); reg = Registry(store)
    names = sorted(profiles); sizes = sizes or {}
    tags = [{'name': n, 'digest': profiles[n].get('digest'), 'details': {}} for n in names]
    provider = MockProvider(tags, {n: {'template': '{{ .Messages }}', 'capabilities': []} for n in names})
    result = {'generated': time.strftime('%Y-%m-%dT%H:%M:%S'), 'models': len(names), 'tasks': len(FROZEN_TASKS)}
    with no_network() as net:
        mids = reg.sync(provider, profiles)['registered']
        entries = [reg.get(m) for m in mids]
        planner = Planner({'vram': 16 * GIB, 'source': 'observed'}, legacy={'num_ctx': 32768})
        cands = [{'entry': e, 'size_bytes': sizes.get(e['model'], 7 * GIB), 'kv_bytes_per_token': 96 * 1024, 'gen_tps': 40.0, 'max_context': 32768} for e in entries]
        legacy = next((e['model_config_id'] for e in entries if e['model'] == legacy_name), entries[0]['model_config_id'] if entries else None)
        live = Router(reg, planner, {'mode': 'live', 'confirmed_by': 'owner'}); shadow = Router(reg, planner, {'mode': 'shadow'})
        rows = []; lat = []; correct = 0; total = 0; agree = 0; traces_ok = 0
        for t in FROZEN_TASKS:
            task = classify(t)
            t0 = time.perf_counter(); r = live.route(task, cands, legacy=legacy, attempt_id=f'attempt-{t["id"]}'); lat.append((time.perf_counter() - t0) * 1000)
            s = shadow.route(task, cands, legacy=legacy, attempt_id=f'attempt-{t["id"]}')
            pinned = live.route(task, cands, pinned=legacy, legacy=legacy, attempt_id=f'attempt-{t["id"]}')
            truth = {e['model_config_id'] for e in entries if Registry.satisfies(e, task['mandatory'])[0]}
            ok = (r['effective'] in truth) if truth else (r['status'] == 'BLOCKED' or r['effective'] == legacy and r['status'] == 'legacy_fallback')
            correct += bool(ok); total += 1; agree += r['effective'] == pinned['effective']
            tr = r['trace']; explained = bool(tr['policy_id']) and all(x['reasons'] or x.get('parts') for x in tr['rows'])
            traces_ok += explained
            rows.append({'task': t['id'], 'mandatory': task['mandatory'], 'eligible': len(truth), 'status': r['status'],
                         'router_model': next((e['model'] for e in entries if e['model_config_id'] == r['effective']), None),
                         'pinned_status': pinned['status'], 'shadow_effective_is_legacy': s['effective'] == legacy, 'capability_correct': ok,
                         'explained': explained})
        # budget exhaustion and permission
        ladder = {'no_permission': escalate({'tried': ['context_adjust', 'retry_strategy', 'alt_local'], 'alternatives': 1, 'external_budget_left': 9}, {})['step'],
                  'budget_exhausted': escalate({'tried': ['context_adjust', 'retry_strategy', 'alt_local'], 'alternatives': 1, 'external_budget_left': 0}, {'external_help': True})['step']}
        # rollback to pinned without data loss
        j = SwitchJournal(tmp / 'journal'); j.acquire(); j.begin('attempt-r1', 'pinned', 'routed', 'rev', 'rev'); j.commit('attempt-r1')
        j.begin('attempt-r2', 'routed', 'pinned', 'rev', 'rev'); back = j.commit('attempt-r2'); hist = j.state()['attempts']; j.release()
        # switch overhead and OOM (no real loads: cost unknown, OOM handled by planner)
        rec = planner.record_switch('a', 'b'); oom = planner.on_oom('x', 32768, 7 * GIB, 96 * 1024)
    result.update({
        'network_attempts': net.attempts, 'provider_calls': sorted(set(provider.calls)), 'external_calls': 0,
        'selection_accuracy': f'{correct}/{total}', 'pinned_agreement': f'{agree}/{total}', 'explained_traces': f'{traces_ok}/{total}',
        'decision_latency_ms': {'median': round(statistics.median(lat), 2), 'max': round(max(lat), 2)},
        'shadow_noop': all(r['shadow_effective_is_legacy'] for r in rows), 'ladder': ladder,
        'rollback_to_pinned': {'current': back, 'attempts': hist},
        'switch_overhead': {'cost_source': rec['cost_source'], 'note': 'no real model loads in this qualification'},
        'oom': oom, 'quality_vs_baseline': 'INCONCLUSIVE: no model runs; policy stays shadow', 'rows': rows})
    store.close() if hasattr(store, 'close') else None
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True); Path(out).write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding='utf-8')
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument('--profiles-db'); ap.add_argument('--out'); ap.add_argument('--legacy')
    a = ap.parse_args(argv)
    profiles = read_profiles_readonly(a.profiles_db) if a.profiles_db else fixture_profiles()
    r = run(profiles, out=a.out, legacy_name=a.legacy)
    print(json.dumps({k: v for k, v in r.items() if k != 'rows'}, indent=1))


if __name__ == '__main__':
    main()
