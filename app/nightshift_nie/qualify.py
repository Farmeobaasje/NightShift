"""C05 — Cortex qualification. Measures only; adds no behaviour. Every number carries its denominator, failed runs are
kept, and an improvement is only claimed with comparable evidence (otherwise INCONCLUSIVE).

  python -m nightshift_nie.qualify --manifest docs/nie/baseline/F04-baseline-v2.json --out docs/nie/qualification

Sources: the frozen F04 manifest (fixtures, runtime baseline run, oracles), the candidate repository itself, a generated
large repository in a temp folder, and the baseline run's events.jsonl (read-only). No model is called.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path

from . import baseline as B
from . import flags as F
from .context import Compiler, estimate
from .contracts import ContractError
from .graph import Graph
from .index import Index
from .store import Store
from .tools import CortexTools

ROOT = Path(__file__).resolve().parent.parent
RUNS = 15


def stats(values):
    v = sorted(values)
    if not v: return {'n': 0}
    p95 = v[min(len(v) - 1, max(0, round(0.95 * len(v)) - 1))]
    return {'n': len(v), 'median_ms': round(statistics.median(v), 2), 'p95_ms': round(p95, 2), 'min_ms': round(v[0], 2), 'max_ms': round(v[-1], 2)}


def timed(fn, runs=RUNS):
    out, failures = [], []
    for i in range(runs):
        t = time.perf_counter()
        try: fn(i)
        except Exception as e: failures.append(f'run {i}: {type(e).__name__}: {str(e)[:120]}'); continue
        out.append((time.perf_counter() - t) * 1000)
    return dict(stats(out), attempted=runs, failed=len(failures), failures=failures)


# ---- 1. index overhead and parse coverage ----
def index_metrics(root, label, runs=RUNS):
    tmp = Path(tempfile.mkdtemp())
    try:
        st = Store(tmp / 'nie.sqlite3'); scope = st.project(root)
        cold = timed(lambda i: (scope.reset_index(), Index(scope, root).build()), runs=max(3, runs // 3))
        ix = Index(scope, root); s = ix.build()
        warm = timed(lambda i: Index(scope, root).build(), runs)          # new process view: hashes, no stat cache
        hinted = timed(lambda i: ix.build(), runs)                        # same process: stat hint
        files = scope.files(ix.revision)
        by = {}
        for f in files: by[f['parse_status']] = by.get(f['parse_status'], 0) + 1
        code = [f for f in files if f['language'] in ('python', 'javascript', 'typescript')]
        parsed_ok = sum(1 for f in code if f['parse_status'] in ('ok', 'heuristic'))
        names = [r['name'] for r in scope.symbols(ix.revision)][:200:10] or ['x']
        lookup = timed(lambda i: ix.find_symbol(names[i % len(names)]), runs)
        g_targets = [f['path'] for f in code][:runs] or ['x']
        impact = timed(lambda i: Graph.load(scope, ix.revision).impact([g_targets[i % len(g_targets)]]), runs)
        db_bytes = sum(p.stat().st_size for p in tmp.glob('nie.sqlite3*'))
        return {'label': label, 'files_indexed': s['files'], 'skipped': s['skipped'], 'symbols': s['symbols'], 'edges': s['edges'],
                'uncertain_edges': s['uncertain_edges'], 'parse_status': by,
                'parse_coverage_code': {'parsed': parsed_ok, 'of': len(code), 'errors': sum(1 for f in code if f['parse_status'] == 'error')},
                'build_cold': cold, 'build_unchanged_rehash': warm, 'build_unchanged_stat_hint': hinted, 'find_symbol': lookup,
                'impact': impact, 'store_bytes': db_bytes}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def large_repo(n_py=1500, n_ts=1500, n_other=500):
    root = Path(tempfile.mkdtemp()) / 'large'
    for i in range(n_py):
        p = root / f'pkg{i % 30}' / f'mod{i}.py'; p.parent.mkdir(parents=True, exist_ok=True)
        dep = f'from pkg{(i - 1) % 30}.mod{i - 1} import f{i - 1}\n' if i else ''
        p.write_text(dep + f'\n\ndef f{i}(x):\n    return x + {i}\n\n\nclass C{i}:\n    def m(self):\n        return {i}\n', encoding='utf-8')
    for i in range(n_ts):
        p = root / 'web' / f'part{i % 30}' / f'c{i}.ts'; p.parent.mkdir(parents=True, exist_ok=True)
        dep = f"import {{ t{i - 1} }} from '../part{(i - 1) % 30}/c{i - 1}';\n" if i else ''
        p.write_text(dep + f'export function t{i}(a: number): number {{\n  return a * {i};\n}}\n', encoding='utf-8')
    for i in range(n_other):
        p = root / 'native' / f'x{i}.rs'; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f'fn x{i}() -> u32 {{ {i} }}\n', encoding='utf-8')
    for name in ('pkg0/__init__.py',): (root / name).write_text('', encoding='utf-8')
    return root


# ---- 2. duplicate reads in the baseline run (legacy) and the shadow effect of Cortex dedup ----
def duplicate_reads(events_path):
    reads, within_cycle, across_run, chars_within, chars_across = 0, 0, 0, 0, 0
    seen_cycle, seen_run, failed = {}, set(), 0
    for line in Path(events_path).open(encoding='utf-8', errors='replace'):
        try: r = json.loads(line)
        except ValueError: failed += 1; continue
        if r.get('type') != 'action' or r.get('action') != 'read': continue
        reads += 1
        rid = r.get('read_id'); cyc = r.get('cycle')
        if not rid or not r.get('ok'): continue
        chars = int(r.get('result_chars') or len(r.get('result') or ''))
        if rid in seen_cycle.setdefault(cyc, set()): within_cycle += 1; chars_within += chars
        if rid in seen_run: across_run += 1; chars_across += chars
        seen_cycle[cyc].add(rid); seen_run.add(rid)
    return {'reads': reads, 'unparseable_lines': failed,
            'duplicate_same_content_and_range_within_cycle': within_cycle, 'duplicate_within_cycle_est_tokens': round(chars_within / 3),
            'duplicate_same_content_and_range_across_run': across_run, 'duplicate_across_run_est_tokens': round(chars_across / 3),
            'definition': 'same read_id (content+range) read again; within a cycle the context still holds it'}


# ---- 3. shadow retrieval on known answers ----
SHADOW = [  # (query, expected defining file) in the candidate repository
    ('revision_of', 'nightshift_nie/store.py'), ('replace_range', 'nightshift_anchors.py'), ('read_route_fixture', 'nightshift_nie/baseline.py'),
    ('Compiler', 'nightshift_nie/context.py'), ('select_tests', 'nightshift_nie/graph.py'), ('safe_rel', 'nightshift_nie/tools.py'),
    ('compact_paths', 'nightshift_codeindex.py'), ('project_map', 'nightshift.py'), ('redact', 'nightshift_nie/telemetry.py'),
    ('narrow', 'nightshift_nie/permissions.py'),
]


def shadow_retrieval(root):
    tmp = Path(tempfile.mkdtemp())
    try:
        st = Store(tmp / 'nie.sqlite3'); ix = Index(st.project(root), root); ix.build(); c = Compiler(ix)
        rows, hits, fp, items_total, times = [], 0, 0, 0, []
        for q, expected in SHADOW:
            t = time.perf_counter()
            p = c.compile({'objective': f'change {q}'}, 12000, reserve_output=2000, reserve_tools=1000, query=q)
            times.append((time.perf_counter() - t) * 1000)
            code = [i for i in p['items'] if i['kind'] == 'code']
            top = code[0]['path'] if code else None
            hit = top == expected; hits += hit
            bad = [i['ref'] for i in code if q.split('.')[-1] not in i['content']]
            fp += len(bad); items_total += len(code)
            rows.append({'query': q, 'expected': expected, 'top': top, 'top_is_expected': hit, 'items': len(code),
                         'items_without_the_term': bad, 'tokens': p['used_tokens'], 'omitted': len(p['omitted'])})
        return {'queries': len(SHADOW), 'top1_hits': hits, 'items': items_total, 'items_without_the_term': fp,
                'compile': stats(times), 'rows': rows}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---- 4. read-route fixture: tokens and repeated requests ----
def read_route():
    tmp = Path(tempfile.mkdtemp())
    try:
        root = tmp / 'p'; (root / 'src').mkdir(parents=True); text = B.read_route_fixture(616)
        (root / 'src/draw.js').write_text(text, encoding='utf-8')
        ix = Index(Store(tmp / 's.db').project(root), root); ix.build(); c = Compiler(ix)
        delivered = {}; rounds = []
        for i in range(3):
            p = c.compile({'objective': 'edit tool5'}, 9000, query='tool5', delivered=delivered)
            rounds.append({'code_tokens': sum(x['tokens'] for x in p['items'] if x['kind'] == 'code'), 'references': len(p['already_delivered'])})
        return {'fixture_sha256': hashlib.sha256(text.encode()).hexdigest(), 'whole_file_est_tokens': estimate(text), 'rounds': rounds,
                'legacy_equivalent': 'without dedup each round re-reads at least the same span; not measured with a model'}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---- 5. robustness: corrupt index, reset, fallback, unsupported, protected paths ----
def robustness():
    tmp = Path(tempfile.mkdtemp()); out = {}
    try:
        root = tmp / 'p'; root.mkdir()
        (root / 'a.py').write_text('def a():\n    return 1\n'); (root / 'b.go').write_text('package main\nfunc b() {}\n')
        (root / '.env').write_text('KEY=1\n'); (root / 'id_ed25519').write_text('secret\n')
        db = tmp / 'nie.sqlite3'; st = Store(db); ix = Index(st.project(root), root); ix.build()
        out['unsupported_language'] = ix.file_info('b.go')['parse_status']
        out['secret_files_indexed'] = [f['path'] for f in st.project(root).files(ix.revision) if f['path'] in ('.env', 'id_ed25519')]
        # corrupt: checkpoint the WAL, then overwrite the SQLite header and the first page
        con = sqlite3.connect(db); con.execute('PRAGMA wal_checkpoint(TRUNCATE)'); con.close()
        del st, ix
        data = bytearray(db.read_bytes()); data[0:1024] = b'\xff' * 1024
        for side in ('-wal', '-shm'):
            if Path(str(db) + side).exists(): Path(str(db) + side).unlink()
        db.write_bytes(bytes(data))
        try:
            st2 = Store(db); ix2 = Index(st2.project(root), root); ix2.build(); out['corrupt_detected'] = False
        except (ContractError, sqlite3.DatabaseError) as e:
            out['corrupt_detected'] = True; out['corrupt_error'] = f'{type(e).__name__}: {str(e)[:120]}'
        # fallback: a broken Cortex never breaks the caller (the worker keeps the grep answer; see test_nie_tools)
        out['fallback'] = 'worker symbol action returns the legacy answer when Cortex raises (test_nie_tools.Worker.test_cortex_failure_falls_back_to_grep)'
        # reset: a fresh store file and a rebuild give the same symbols
        db.unlink()
        for side in ('-wal', '-shm'):
            if Path(str(db) + side).exists(): Path(str(db) + side).unlink()
        st3 = Store(db); sc = st3.project(root); ix3 = Index(sc, root); ix3.build()
        sc.reset_index(); out['after_reset_state'] = sc.index_state()
        ix3.build(); out['rebuilt_symbol_a'] = [r['path'] for r in ix3.find_symbol('a')]
        tools = CortexTools(ix3, F.parse({'intelligence': {'nie': {'context': True}}}))
        try: tools.call('impact', {'paths': ['.env']}); out['protected_path_refused'] = False
        except ContractError as e: out['protected_path_refused'] = e.code == 'DENIED'
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def collect(manifest_path, gate_report=None):
    manifest = B.load_frozen(manifest_path)
    started = time.time()
    fixture_now = hashlib.sha256(B.read_route_fixture(616).encode()).hexdigest()
    big = large_repo()
    try:
        res = {
            'schema_version': 1, 'manifest': str(manifest_path), 'manifest_commit': manifest['candidate_commit'],
            'model_calls': 0, 'note': 'no model was called; task success with a model is not measured here',
            'fixtures_unchanged': {'read_route': fixture_now == manifest['fixtures']['read_route']['fixture_sha256']},
            'oracles_unchanged': B.oracle_hashes() == manifest['oracles'],
            'index_candidate_repo': index_metrics(ROOT, 'candidate repository'),
            'index_large_generated_repo': index_metrics(big, 'generated: 1500 py, 1500 ts, 500 rust', runs=5),
            'duplicate_reads_baseline_run': duplicate_reads(manifest['runtime']['source']),
            'shadow_retrieval': shadow_retrieval(ROOT),
            'read_route': read_route(),
            'robustness': robustness(),
        }
    finally:
        shutil.rmtree(big.parent, ignore_errors=True)
    if gate_report: res['gate'] = json.loads(Path(gate_report).read_text(encoding='utf-8'))
    res['seconds'] = round(time.time() - started, 1)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--manifest', required=True); ap.add_argument('--out', required=True); ap.add_argument('--gate-report')
    a = ap.parse_args(argv)
    res = collect(a.manifest, a.gate_report)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    (out / 'C05-raw.json').write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps({k: res[k] for k in ('fixtures_unchanged', 'oracles_unchanged', 'seconds')}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
