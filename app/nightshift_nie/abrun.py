"""A/B model run for the NIE context flag (owner request 16-12-2026: "NIE A/B-modelrun").

Two arms, same everything except cfg['intelligence']['nie']:
  A  NIE off (today's behaviour)
  B  NIE telemetry + store + context (Cortex symbol answers and span hints)
Same bootstrap (generic example), same pinned local model, same hours, Codex/helpers off (no external calls), a fresh
empty project folder per arm, and a separate NIGHTSHIFT_HOME/NIGHTSHIFT_ROOT per arm under the bench folder, so the
production home, queue, runs and projects are never touched. Generated code runs under the worker's own Docker policy.

    python -B -m nightshift_nie.abrun prepare --arm A --bench D:/bench --hours 1
    python -B -m nightshift_nie.abrun run --run <run dir>          (blocks until the worker ends)
    python -B -m nightshift_nie.abrun report --bench D:/bench
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
BOOTSTRAP = HERE / 'bootstraps' / 'voorbeeld-urenbriefje.nsboot.json'
MODEL = 'mimo-coder-nightshift:9b-q6'
ARMS = {'A': {}, 'B': {'telemetry': True, 'store': True, 'context': True},
        'C': {'telemetry': True, 'store': True, 'context': True, 'memory': True}}   # C = Instellingen 'helpen' (16-12)


def arm_env(bench, arm):
    home = Path(bench) / f'home-{arm}'; root = Path(bench) / f'root-{arm}'
    home.mkdir(parents=True, exist_ok=True); root.mkdir(parents=True, exist_ok=True)
    return {'NIGHTSHIFT_HOME': str(home), 'NIGHTSHIFT_ROOT': str(root)}


def prepare(bench, arm, hours, model=MODEL, stamp=None):
    os.environ.update(arm_env(bench, arm))
    sys.path.insert(0, str(HERE))
    import nightshift_v2ops as v2, nightshift_control as nc
    ctl = nc.Control(Path(os.environ['NIGHTSHIFT_HOME']))
    d = v2.apply_bootstrap(ctl.home, str(BOOTSTRAP), keep_project=False)
    proj = Path(bench) / 'projects' / f'{arm}-{stamp or time.strftime("%Y%m%d-%H%M%S")}'
    proj.mkdir(parents=True, exist_ok=False)
    d.update(project=str(proj), model=model, hours=hours, night_hours=hours, mcp={},
             codex=dict(d.get('codex') or {}, enabled=False, proactive=False, workorder=False))
    models = dict(d.get('models') or {}); models.update(reserve='', escalation=''); d['models'] = models
    cfg = v2.build_config(d)
    cfg.setdefault('intelligence', {})['nie'] = dict(ARMS[arm])
    cfg['ab'] = {'arm': arm, 'bootstrap': BOOTSTRAP.name, 'model': model, 'hours': hours}
    p = ctl.create_run(cfg)
    return {'arm': arm, 'run': str(p), 'project': str(proj), 'nie': ARMS[arm], 'codex_enabled': cfg['codex']['enabled'], 'model': cfg.get('model'),
            'hours': cfg.get('hours'), 'sessions': len(cfg.get('sessions') or [])}


def run(run_dir):
    run_dir = Path(run_dir); arm = json.loads((run_dir / 'config.json').read_text(encoding='utf-8'))['ab']['arm']
    env = dict(os.environ, **arm_env(run_dir.parents[2], arm))   # <bench>/home-<arm>/Runs/<run>
    with (run_dir / 'worker-bootstrap.log').open('ab') as f:
        code = subprocess.call([sys.executable, str(HERE / 'nightshift.py'), '--run', str(run_dir)], cwd=str(run_dir), env=env,
                               stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
    try:  # free the video memory again (one heavy test at a time on this pc)
        import urllib.request
        urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:11434/api/generate', json.dumps({'model': MODEL, 'keep_alive': 0}).encode(),
                                                      {'Content-Type': 'application/json'}), timeout=30).read()
    except OSError:
        pass
    return code


def summarize(run_dir):
    run_dir = Path(run_dir); st = json.loads((run_dir / 'state.json').read_text(encoding='utf-8'))
    cfg = json.loads((run_dir / 'config.json').read_text(encoding='utf-8'))
    reads = dup = 0; seen = set(); kinds = {}; symbol = 0
    ev = run_dir / 'events.jsonl'
    for line in (ev.read_text(encoding='utf-8', errors='replace').splitlines() if ev.exists() else []):
        try: e = json.loads(line)
        except ValueError: continue
        k = e.get('kind') or e.get('type'); kinds[k] = kinds.get(k, 0) + 1
        if k == 'action' and e.get('action') == 'symbol': symbol += 1
        if k == 'action' and e.get('action') == 'read':
            reads += 1; key = (e.get('cycle'), e.get('path'), e.get('start'), e.get('end'))
            dup += key in seen; seen.add(key)
    try: sess = json.loads((run_dir / 'sessions-state.json').read_text(encoding='utf-8')).get('sessions') or {}
    except (OSError, ValueError): sess = st.get('sessions') or {}
    tok = st.get('tokens') or {}
    return {'arm': cfg['ab']['arm'], 'run': run_dir.name, 'status': st.get('status'), 'phase': st.get('phase'), 'cycles': st.get('cycle'),
            'started': st.get('started'), 'ended': st.get('ended') or st.get('updated'), 'nie_degraded': st.get('nie_degraded'),
            'sessions_done': sum(1 for s in (sess.values() if isinstance(sess, dict) else sess) if (s or {}).get('status') in ('done', 'completed', 'closed')),
            'criteria': [[(s or {}).get('name'), (s or {}).get('status'), (s or {}).get('passed'), (s or {}).get('total'), (s or {}).get('cycles')] for s in (sess.values() if isinstance(sess, dict) else sess)],
            'active_minutes': round((st.get('active_seconds') or 0) / 60, 1),
            'sessions_total': len(sess) or len(cfg.get('sessions') or []), 'tokens': tok, 'reads': reads, 'duplicate_reads_same_cycle': dup,
            'symbol_actions': symbol, 'event_kinds': dict(sorted(kinds.items(), key=lambda x: -x[1])[:25])}


def main(argv=None):
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('prepare'); p.add_argument('--arm', choices=sorted(ARMS), required=True); p.add_argument('--bench', required=True)
    p.add_argument('--hours', type=float, default=1.0); p.add_argument('--model', default=MODEL); p.add_argument('--stamp')
    r = sub.add_parser('run'); r.add_argument('--run', required=True)
    s = sub.add_parser('report'); s.add_argument('--runs', nargs='+', required=True)
    a = ap.parse_args(argv)
    if a.cmd == 'prepare': print(json.dumps(prepare(a.bench, a.arm, a.hours, a.model, a.stamp), indent=1))
    elif a.cmd == 'run': sys.exit(run(a.run))
    else: print(json.dumps([summarize(x) for x in a.runs], indent=1, ensure_ascii=False))


if __name__ == '__main__':
    main()
