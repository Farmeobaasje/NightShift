"""F04 — baseline collector and compatibility gate.

- `collect()` builds a manifest: candidate commit, policy id, fixture hashes, model identity, budget, test oracle hashes,
  environment (runner/OS/Docker/Node), read-route measurements and (optionally) a read-only runtime summary of a run.
- `freeze()` writes it ONCE: an existing baseline is never overwritten (F04-AC04); a new baseline needs a new name.
- `gate()` = PASS only when the frozen manifest is intact, the protected oracles are unchanged, every feature-off smoke
  test passes and (with full=True) the full suite has no failure outside the known baseline failures. Otherwise BLOCKED.
- Waivers: a manual close with open criteria (`session_owner_close` with passed < total) is counted as WAIVED, never as
  verified (F04-AC05). The worker's own semantics are unchanged.

CLI:  python -m nightshift_nie.baseline collect --out docs/nie/baseline/<name>.json [--run <run_dir>]
      python -m nightshift_nie.baseline gate --manifest docs/nie/baseline/<name>.json [--full]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

from .contracts import ContractError, digest, policy_id

ROOT = Path(__file__).resolve().parent.parent
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

SMOKE = {
    'start': ['test_v10.ControlLayer.test_create_validate_queue_pump'],
    'queue': ['test_v2_service.QueueOwner.test_pump_lock_and_service_ownership', 'test_v2_service.QueueOwner.test_single_service_instance_and_stale_lock'],
    'stop': ['test_handoff.Handoff.test_real_worker_stop_mid_cycle_creates_final_handoff'],
    'resume_approval': ['test_v10.ControlLayer.test_interrupted_resume_and_approve', 'test_v10.Criteria.test_approval_flags_validated'],
    'rollback': ['test_rea.ReaTest.test_update_then_rollback', 'test_efficiency.DuplicateQa.test_after_rollback_check_is_allowed'],
    'protected_acceptance': ['test_nightshift.WorkerTests.test_baseline_acceptance', 'test_nightshift.WorkerTests.test_double_lock',
                             'test_side.Chat.test_locked_test_waits_for_the_owner'],
    'nie_on_worker': ['test_nie_gate.NieOnWorker.test_real_worker_with_telemetry_on_stops_the_same_way'],
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tree_hash(paths, root=ROOT):
    files = sorted(Path(p) for p in paths if Path(p).is_file())
    return digest([[f.relative_to(root).as_posix(), sha(f)] for f in files])


def oracle_hashes(root=ROOT):
    """Protected oracles: the legacy tests (not the NIE ones), the golden validation tasks and the A01 baseline."""
    root = Path(root)
    legacy = [p for p in root.glob('test_*.py') if not p.name.startswith('test_nie_')]
    out = {'legacy_tests': tree_hash(legacy, root), 'legacy_test_files': len(legacy),
           'validation': tree_hash(list((root / 'validation').rglob('*')), root)}
    b = root / 'docs/nie/inventory/baseline.json'
    out['a01_baseline'] = sha(b) if b.is_file() else None
    return out


def _run(cmd, cwd=None, timeout=30):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, encoding='utf-8', errors='replace', creationflags=NO_WINDOW)
        return r.returncode, (r.stdout or '') + (r.stderr or '')
    except (OSError, subprocess.SubprocessError) as e:
        return None, f'{type(e).__name__}: {e}'


def environment():
    def version(cmd, pattern=r'(\d+\.\d+[\w.\-]*)'):
        rc, out = _run(cmd, timeout=15)
        m = re.search(pattern, out or '') if rc == 0 else None
        return {'version': m.group(1) if m else None, 'available': rc == 0, 'reason': None if rc == 0 else (out or '')[:120].strip()}
    return {'python': platform.python_version(), 'os': f'{platform.system()} {platform.release()} {platform.version()}', 'machine': platform.machine(),
            'git': version(['git', '--version']), 'node': version(['node', '--version'], r'v?(\d+\.\d+\.\d+)'),
            'docker_server': version(['docker', 'version', '--format', '{{.Server.Version}}'], r'(\d+\.\d+\.\d+)'),
            'limitations': ['TS/Node-QA draait niet op de host (Docker-beleid); mini_ts alleen gehasht',
                            'Unittests draaien op de host met de stdlib; browser-QA en Docker-runs vallen buiten deze poort',
                            'Tijden zijn wandkloktijden op een gedeelde werkplek (Ollama/llama-server kunnen tegelijk draaien)']}


def model_identity(run_dir):
    """Name from the run, digest from the local Ollama tags API when reachable (read-only GET); unknown stays null."""
    if not run_dir: return {'model': None, 'digest': None, 'reason': 'geen run opgegeven'}
    state = json.loads((Path(run_dir) / 'state.json').read_text(encoding='utf-8'))
    name = state.get('model'); found = None; reason = None
    try:
        import urllib.request
        with urllib.request.urlopen('http://127.0.0.1:11434/api/tags', timeout=5) as r:
            for m in json.loads(r.read().decode('utf-8')).get('models', []):
                if m.get('name') == name or m.get('model') == name: found = m.get('digest'); break
        if not found: reason = 'model niet (meer) in Ollama-tags'
    except Exception as e:
        reason = f'Ollama niet bereikbaar: {type(e).__name__}'
    return {'model': name, 'digest': found, 'reason': reason, 'num_ctx': state.get('num_ctx'), 'runtime_context': state.get('runtime_context'),
            'note': 'digest is van NU, niet bewezen gelijk aan de digest tijdens de run' if found else None}


def budget(run_dir):
    if not run_dir: return None
    cfg = json.loads((Path(run_dir) / 'config.json').read_text(encoding='utf-8'))
    cx = cfg.get('codex') or {}
    return {'hours': cfg.get('hours'), 'cycles': cfg.get('cycles'), 'actions': cfg.get('actions'), 'num_ctx': cfg.get('num_ctx'),
            'codex_enabled': cx.get('enabled'), 'codex_budget': {k: cx.get(k) for k in ('max_runs', 'timeout_min', 'workorder_max', 'per_session', 'repair', 'proactive')}}


# ---------- fixtures ----------
def read_route_fixture(lines=616):
    """Deterministic 616-line JS file (the size the NIE plan names) with repeated structure, like a real project's big files."""
    out = []
    for i in range(lines):
        if i % 40 == 0: out.append(f'export function tool{i // 40}(ctx, x, y) {{')
        elif i % 40 == 39: out.append('}')
        else: out.append(f'  ctx.fillRect(x + {i % 7}, y + {i % 11}, 1, 1); // step {i}')
    return '\n'.join(out) + '\n'


def measure_read_route():
    """Current behaviour, measured with the production functions (no model): line anchors, stale anchors, read limits,
    and what happens when mandatory context alone exceeds the budget."""
    import nightshift as ns, nightshift_focus as focus
    import nightshift_anchors as anchors
    text = read_route_fixture(); lines = text.splitlines(keepends=True)
    plain = [l.rstrip('\r\n') for l in lines]
    tags = [anchors.tag(l) for l in plain]
    shifted = plain[:10] + ['// inserted'] + plain[10:]
    def after_shift(n):  # anchor read before one line was inserted above it
        try: return anchors.resolve(shifted, f'{n}#{tags[n - 1]}') == n
        except ValueError: return False
    ref = f'200#{tags[199]}'
    changed = list(plain); changed[199] = '  ctx.clearRect(0, 0, 1, 1); // edited elsewhere'
    try: anchors.resolve(changed, ref); stale_refused = False
    except ValueError: stale_refused = True
    est_tokens = round(len(text) / 3.0)        # the worker's chars-per-token estimate (context.md: cpt 3.0)
    small_ctx = 8192
    return {'fixture_sha256': hashlib.sha256(text.encode()).hexdigest(), 'lines': len(plain),
            'distinct_tags': len(set(tags)), 'tag_collisions': len(plain) - len(set(tags)),
            'anchor_unique_line_found_after_shift': after_shift(201),      # 'export function tool5(...)'
            'anchor_repeated_line_found_after_shift': after_shift(200),    # a lone '}' whose tag repeats nearby
            'stale_anchor_refused': stale_refused,
            'read_warn': focus.WARN, 'read_refuse': focus.REFUSE,   # repeats of lines that are still in the context
            'estimated_tokens_whole_file': est_tokens, 'small_context': small_ctx,
            'mandatory_over_budget_behaviour': 'auto-compact op 75% / geen BLOCKED of opsplitsing (gap voor C03)',
            'whole_file_fits_small_context': est_tokens < small_ctx * 0.75}


def measure_python_fixture(root=ROOT, runs=3):
    """Cold = first run (fresh interpreter, cold caches); warm = median of the next runs. Real unittest outcome."""
    cwd = Path(root) / 'nie_fixtures/mini_python'; times = []; outcome = None
    for _ in range(runs):
        t = time.perf_counter(); rc, out = _run([sys.executable, '-B', '-m', 'unittest', '-q'], cwd=cwd, timeout=120)
        times.append(round((time.perf_counter() - t) * 1000)); outcome = 'pass' if rc == 0 else 'fail'
        if rc != 0: break
    warm = sorted(times[1:])[len(times[1:]) // 2] if len(times) > 1 else None
    return {'outcome': outcome, 'cold_ms': times[0], 'warm_ms': warm, 'runs': len(times), 'source': 'observed'}


def fixtures(root=ROOT):
    root = Path(root)
    return {'mini_python': {'sha256': tree_hash(list((root / 'nie_fixtures/mini_python').rglob('*.py')), root), **measure_python_fixture(root)},
            'mini_ts': {'sha256': tree_hash([p for p in (root / 'nie_fixtures/mini_ts').rglob('*') if p.is_file()], root),
                        'outcome': None, 'status': 'not_run_on_host', 'reason': 'Docker-beleid: Node/TS-QA alleen in de NightShift-container'},
            'read_route': measure_read_route()}


# ---------- waivers ----------
def waivers_from_events(events):
    """Worker events (events.jsonl dicts). A manual close with open criteria is WAIVED, never verified."""
    out = []
    for e in events:
        if e.get('type') == 'session_owner_close':
            passed, total = e.get('passed'), e.get('total')
            full = isinstance(passed, int) and isinstance(total, int) and total > 0 and passed >= total
            out.append({'session': e.get('session'), 'passed': passed, 'total': total, 'status': 'VERIFIED_BY_CHECKS' if full else 'WAIVED'})
    return out


def count_outcomes(sessions_state, events):
    """Closed sessions split into verified (all criteria by checks) and waived (owner close with open criteria)."""
    waived = {w['session'] for w in waivers_from_events(events) if w['status'] == 'WAIVED'}
    verified = []; parked = []
    for sid, st in ((sessions_state or {}).get('sessions') or {}).items():
        if st.get('status') in ('done', 'closed', 'verified'):
            (verified if sid not in waived else []).append(sid)
        elif st.get('status') == 'parked': parked.append(sid)
    return {'verified': sorted(verified), 'waived': sorted(waived), 'parked': sorted(parked)}


# ---------- collect / freeze ----------
def runtime_summary(run_dir):
    """Read-only: counts straight from the run files (the same numbers the telemetry import produces)."""
    run_dir = Path(run_dir); src = run_dir / 'events.jsonl'
    events = [json.loads(l) for l in src.read_text(encoding='utf-8', errors='replace').splitlines() if l.strip()]
    acts = [e for e in events if e.get('type') == 'action']
    ss = json.loads((run_dir / 'sessions-state.json').read_text(encoding='utf-8')) if (run_dir / 'sessions-state.json').exists() else {}
    return {'run_id': run_dir.name, 'source': str(src), 'source_sha256': sha(src), 'events': len(events), 'actions': len(acts),
            'reads': sum(1 for a in acts if a.get('action') == 'read'), 'failed_actions': sum(1 for a in acts if a.get('ok') is False),
            'anchor_actions': sum(1 for a in acts if str(a.get('result') or '').startswith('OK: regels')),
            'cycles': sum(1 for e in events if e.get('type') == 'cycle'), 'outcomes': count_outcomes(ss, events),
            'waivers': waivers_from_events(events)}


def collect(root=ROOT, run_dir=None):
    import nightshift as ns, nightshift_focus as focus
    root = Path(root)
    rc, head = _run(['git', '--no-optional-locks', '-C', str(root), 'rev-parse', 'HEAD'])
    rc2, dirty = _run(['git', '--no-optional-locks', '-C', str(root), 'status', '--porcelain'])
    pol = {'POLICY': {k: sorted(v) if isinstance(v, set) else v for k, v in ns.POLICY.items() if k != 'evidence'},
           'READ_WARN': focus.WARN, 'READ_REFUSE': focus.REFUSE}
    return {'schema_version': 1, 'created_at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
            'candidate_commit': head.strip() if rc == 0 else None, 'candidate_dirty': bool(dirty.strip()) if rc2 == 0 else None,
            'policy_id': policy_id(1, pol), 'oracles': oracle_hashes(root),
            'known_failures': json.loads((root / 'docs/nie/inventory/baseline.json').read_text(encoding='utf-8'))['known_failures_preexisting'],
            'smoke': SMOKE, 'environment': environment(), 'fixtures': fixtures(root),
            'model_identity': model_identity(run_dir), 'budget': budget(run_dir),
            'runtime': runtime_summary(run_dir) if run_dir else None, 'provenance': {'run_dir_read_only': bool(run_dir)}}


def freeze(manifest, dest):
    dest = Path(dest)
    if dest.exists(): raise ContractError('DENIED', f'baseline {dest.name} is frozen; write a new baseline under a new name')
    dest.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(manifest, ensure_ascii=False, indent=1).encode('utf-8')
    with open(dest, 'xb') as f: f.write(body)                       # 'x': fails if another process created it meanwhile
    Path(str(dest) + '.sha256').write_text(hashlib.sha256(body).hexdigest() + '\n', encoding='ascii')
    return dest


def load_frozen(path):
    path = Path(path); side = Path(str(path) + '.sha256')
    if not path.is_file() or not side.is_file(): raise ContractError('NOT_FOUND', 'baseline or its .sha256 is missing')
    if sha(path) != side.read_text(encoding='ascii').strip(): raise ContractError('BLOCKED', 'baseline was changed after freezing')
    return json.loads(path.read_text(encoding='utf-8'))


# ---------- gate ----------
def _failures(output):
    return sorted(set(l.strip() for l in output.splitlines() if l.startswith(('FAIL:', 'ERROR:'))))


def gate(manifest_path, root=ROOT, full=False, timeout=900):
    reasons = []; report = {'checked_at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')}
    try: m = load_frozen(manifest_path)
    except ContractError as e: return dict(report, status='BLOCKED', reasons=[e.message])
    now = oracle_hashes(root)
    for k, v in m['oracles'].items():
        if now.get(k) != v: reasons.append(f'beschermd orakel gewijzigd: {k}')
    ids = [t for group in m['smoke'].values() for t in group]
    rc, out = _run([sys.executable, '-B', '-m', 'unittest', *ids], cwd=root, timeout=timeout)
    smoke_fail = _failures(out)
    report['smoke'] = {'tests': len(ids), 'exit_code': rc, 'failures': smoke_fail}
    if rc != 0: reasons.append(f'rooktests faalden: {smoke_fail or (out or "")[-300:]}')
    if full:
        t = time.perf_counter()
        rc, out = _run([sys.executable, '-B', '-m', 'unittest', 'discover', '-p', 'test_*.py'], cwd=root, timeout=timeout)
        got = _failures(out); known = set(m['known_failures'])
        new = [f for f in got if f not in known]
        ran = re.search(r'Ran (\d+) tests', out or '')
        report['full'] = {'exit_code': rc, 'ran': int(ran.group(1)) if ran else None, 'failures': len(got), 'new_failures': new,
                          'known_fixed': sorted(known - set(got)), 'seconds': round(time.perf_counter() - t)}
        if new: reasons.append(f'nieuwe fouten t.o.v. baseline: {new}')
        if ran is None: reasons.append('volledige suite gaf geen resultaat')
    report.update(status='BLOCKED' if reasons else 'PASS', reasons=reasons, manifest=str(manifest_path))
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(prog='nightshift_nie.baseline')
    ap.add_argument('command', choices=['collect', 'gate'])
    ap.add_argument('--out'); ap.add_argument('--run'); ap.add_argument('--manifest'); ap.add_argument('--full', action='store_true')
    ap.add_argument('--report')
    a = ap.parse_args(argv)
    if a.command == 'collect':
        print(freeze(collect(ROOT, a.run), a.out)); return 0
    r = gate(a.manifest, ROOT, a.full)
    if a.report:
        Path(a.report).parent.mkdir(parents=True, exist_ok=True); Path(a.report).write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding='utf-8')
    json.dump(r, sys.stdout, ensure_ascii=False, indent=1); print()
    return 0 if r['status'] == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
