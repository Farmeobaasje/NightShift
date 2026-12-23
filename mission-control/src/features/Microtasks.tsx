import { useEffect, useState } from 'react';
import { get } from '../lib/api';
import { Kpi, fmtInt } from './ui';

/** 17-12 owner: microtask telemetry. Plans per cycle, each task's status (PASSED / FAILED / SKIPPED / UNVERIFIED / BLOCKED),
 *  Diff Guard and reviewer catches, exceptions used, sandbox preflight, unproven acceptance tests and the engine identity. */
interface Task { task_id: string; objective: string; files?: string[]; tests?: string[]; dependencies?: string[]; max_attempts?: number; status: string; attempts: number;
  failures: string[]; why?: string; seconds?: number; tokens?: number; overridden?: string[]; escalate?: boolean }
interface Cycle { cycle: number | null; source?: string | null; tasks: Task[]; plan_problems: string[]; architect?: { ok?: boolean; seconds?: number; problems?: string[] };
  rollbacks: { step?: number; kinds?: string[]; findings?: string[] }[]; reviews: { task?: string; path?: string; ok?: boolean | null; problems?: string[] }[];
  overrides: { task?: string; what?: string; step?: number }[]; tests: { task?: string; test?: string; status?: string; detail?: string }[];
  summary?: { total?: number; accepted?: number; rolled_back?: number; guard?: Record<string, number>; targeted_runs?: number; regressions?: number } | null }
interface Metrics { microtasks?: number; microtask_success_rate?: number | null; proven_rate?: number | null; first_pass_success_rate?: number | null; kept_changes?: number;
  individual_rollbacks?: number; cycle_rollbacks?: number; diff_guard_prevented?: Record<string, number>; reviewer_found?: number; reviews?: number; overrides?: number;
  status_counts?: Record<string, number>; tokens_per_done_microtask?: number | null; seconds_per_done_microtask?: number | null;
  local_architect?: { tried?: number; valid?: number; success_rate?: number | null }; targeted_test_runs?: number; regressions_caught?: number;
  unproven_acceptance_tests?: Record<string, { task: string; test: string; status: string; reason: string; cycle?: number }[]> }
interface View { metrics: Metrics | null; strategies: Record<string, { strategy: string; tried: number; worked: number }> | null;
  preflight: { tools?: Record<string, boolean | Record<string, string>> | null; raw?: string } | null;
  engine: { commit?: string; verified?: boolean; files_checked?: number; mismatch?: string[]; missing?: string[]; last_deploy?: string; versions?: Record<string, string>; config?: string } | null;
  gate: { t?: string; cycle?: number; session?: string; unproven?: { test: string; status: string; reason: string }[] }[]; cycles: Cycle[] }

const CHIP: Record<string, string> = { PASSED: 'ok', FAILED: 'critical', SKIPPED: 'warn', UNVERIFIED: 'warn', BLOCKED: 'critical', active: 'info', PENDING: '' };
const pct = (x?: number | null) => (x == null ? '—' : `${Math.round(x * 100)}%`);
const Chip = ({ s }: { s?: string }) => <span className={'chip ' + (CHIP[s ?? ''] ?? '')}>{s ?? '—'}</span>;

export function MicrotasksView({ run, version }: { run: string; version: number }) {
  const [data, setData] = useState<View | null>(null);
  const [err, setErr] = useState('');
  const [open, setOpen] = useState<number | null>(null);
  useEffect(() => { void get<View>(`/v2/runs/${run}/microtasks`).then((d) => { setData(d); setErr(''); }).catch((e: Error) => setErr(e.message)); }, [run, version]);
  if (err) return <div className="card"><span className="chip critical">Fout</span> {err}</div>;
  if (!data) return <div className="faint">Microtaken laden…</div>;
  const m = data.metrics ?? {}; const sc = m.status_counts ?? {};
  const cycles = [...data.cycles].reverse();
  const sel = cycles.find((c) => c.cycle === open) ?? cycles[0];
  const tools = Object.entries(data.preflight?.tools ?? {}).filter(([k]) => k !== '_versions') as [string, boolean][];
  const unproven = Object.entries(m.unproven_acceptance_tests ?? {});
  return (
    <div className="stack">
      <div className="grid cols-4">
        <Kpi label="Microtaken" value={fmtInt(m.microtasks)} sub={`klaar ${pct(m.microtask_success_rate)} · bewezen ${pct(m.proven_rate)}`} />
        <Kpi label="In één keer goed" value={pct(m.first_pass_success_rate)} sub={`${fmtInt(m.kept_changes)} wijzigingen behouden`} />
        <Kpi label="Teruggedraaid" value={fmtInt(m.individual_rollbacks)} sub={`los · ${fmtInt(m.cycle_rollbacks)} hele cycli`} />
        <Kpi label="Diff Guard" value={fmtInt(Object.values(m.diff_guard_prevented ?? {}).reduce((a, b) => a + b, 0))} sub={Object.entries(m.diff_guard_prevented ?? {}).map(([k, v]) => `${k} ${v}`).join(' · ') || 'niets tegengehouden'} />
        <Kpi label="Reviewer" value={fmtInt(m.reviewer_found)} sub={`afgekeurd van ${fmtInt(m.reviews)} reviews`} />
        <Kpi label="Per microtaak" value={m.seconds_per_done_microtask == null ? '—' : `${Math.round(m.seconds_per_done_microtask)} s`} sub={m.tokens_per_done_microtask == null ? '' : `${fmtInt(m.tokens_per_done_microtask)} tokens`} />
        <Kpi label="Lokale architect" value={pct(m.local_architect?.success_rate)} sub={`${fmtInt(m.local_architect?.valid)} van ${fmtInt(m.local_architect?.tried)} plannen geldig`} />
        <Kpi label="Uitzonderingen" value={fmtInt(m.overrides)} sub="gebruikt (taak telt als UNVERIFIED)" />
      </div>
      <div className="card small">
        <b>Status</b>{' '}{(['PASSED', 'UNVERIFIED', 'BLOCKED', 'FAILED'] as const).map((s) => <span key={s} style={{ marginRight: 8 }}><Chip s={s} /> {fmtInt(sc[s] ?? 0)}</span>)}
        {' · '}gerichte tests {fmtInt(m.targeted_test_runs)} · regressies gevonden {fmtInt(m.regressions_caught)}
      </div>
      {(unproven.length > 0 || data.gate.length > 0) && (
        <div className="card">
          <b>Niet bewezen acceptatietests</b> <span className="faint small">houden volledige goedkeuring van de sessie tegen tot ze slagen</span>
          <table className="t"><thead><tr><th>Sessie</th><th>Taak</th><th>Test</th><th>Status</th><th>Reden</th></tr></thead>
            <tbody>{unproven.flatMap(([sid, rows]) => rows.map((u) => <tr key={sid + u.test}><td>{sid}</td><td>{u.task}</td><td className="mono">{u.test}</td><td><Chip s={u.status} /></td><td>{u.reason}</td></tr>))}</tbody></table>
          {data.gate.length > 0 && <div className="faint small">Quality Gate hield {data.gate.length}× volledige goedkeuring tegen (laatste: cyclus {data.gate[data.gate.length - 1].cycle}).</div>}
        </div>
      )}
      <div className="grid2">
        <div className="card">
          <table className="t"><thead><tr><th>Cyclus</th><th>Plan</th><th>Taken</th><th>Terug</th></tr></thead>
            <tbody>{cycles.map((c) => (
              <tr key={String(c.cycle)} className={'click' + (c === sel ? ' sel' : '')} onClick={() => setOpen(c.cycle)}>
                <td>{c.cycle ?? '—'}</td><td>{c.plan_problems.length ? <span className="chip warn">afgekeurd</span> : (c.source ?? '—')}</td>
                <td>{c.tasks.map((t) => <span key={t.task_id} title={`${t.task_id}: ${t.objective}`} style={{ marginRight: 4 }}><Chip s={t.status} /></span>)}</td>
                <td>{c.rollbacks.length || ''}</td>
              </tr>))}
              {!cycles.length && <tr><td colSpan={4} className="faint">Nog geen microtaken in deze run.</td></tr>}</tbody></table>
        </div>
        <div className="card">{sel ? <CycleDetail c={sel} /> : <div className="faint">Kies een cyclus.</div>}</div>
      </div>
      <div className="grid2">
        <div className="card small">
          <b>Sandbox-preflight</b>
          {tools.length ? <div>{tools.map(([k, v]) => <span key={k} className={'chip ' + (v ? 'ok' : 'warn')} style={{ marginRight: 4 }}>{k}</span>)}</div>
            : <div className="faint">{data.preflight?.raw ? `kon niet draaien: ${data.preflight.raw}` : 'nog niet uitgevoerd'}</div>}
          {data.strategies && <><b>Herstelstrategieën</b><table className="t"><tbody>{Object.entries(data.strategies).map(([k, v]) => <tr key={k}><td>{k}</td><td>{v.worked}/{v.tried} werkte</td><td className="faint">{v.strategy}</td></tr>)}</tbody></table></>}
        </div>
        <div className="card small">
          <b>Engine</b>
          {data.engine ? <div>
            commit <span className="mono">{data.engine.commit?.slice(0, 10) ?? '—'}</span>{' '}
            <span className={'chip ' + (data.engine.verified ? 'ok' : 'critical')}>{data.engine.verified ? `${fmtInt(data.engine.files_checked)} bestanden geverifieerd` : 'wijkt af van het manifest'}</span>
            <div className="faint">versie {data.engine.versions?.engine ?? '—'} · service {data.engine.versions?.service ?? '—'} · config <span className="mono">{data.engine.config?.slice(0, 12) ?? '—'}</span> · uitgerold {data.engine.last_deploy ?? '—'}</div>
            {!data.engine.verified && <div className="mono">{[...(data.engine.mismatch ?? []), ...(data.engine.missing ?? [])].join(', ')}</div>}
          </div> : <div className="faint">Nog niet vastgelegd (wordt bij de start of hervatting van een run vastgelegd).</div>}
        </div>
      </div>
    </div>
  );
}

function CycleDetail({ c }: { c: Cycle }) {
  return (
    <div className="stack small">
      <div><b>Cyclus {c.cycle}</b> · plan van {c.source ?? '—'}{c.architect && <> · architect {c.architect.ok ? 'geldig' : 'afgekeurd'} ({Math.round(c.architect.seconds ?? 0)} s)</>}</div>
      {c.plan_problems.length > 0 && <div><span className="chip warn">Plan niet bruikbaar</span> {c.plan_problems.join('; ')}</div>}
      {c.summary && <div className="faint">wijzigingen {c.summary.accepted}/{c.summary.total} behouden · {c.summary.rolled_back} teruggedraaid · gerichte tests {c.summary.targeted_runs ?? 0}</div>}
      <table className="t"><thead><tr><th>Taak</th><th>Status</th><th>Pogingen</th><th>Doel</th></tr></thead>
        <tbody>{c.tasks.map((t) => (
          <tr key={t.task_id}><td className="mono">{t.task_id}{t.dependencies?.length ? <span className="faint"> ← {t.dependencies.join(',')}</span> : null}</td>
            <td><Chip s={t.status} />{t.escalate && <span className="chip critical">geëscaleerd</span>}</td>
            <td>{t.attempts}/{t.max_attempts ?? '—'}{t.seconds != null && <span className="faint"> · {Math.round(t.seconds)} s</span>}</td>
            <td>{t.objective}<div className="faint mono">{(t.files ?? []).join(', ')}{t.tests?.length ? ` · test ${t.tests.join(', ')}` : ''}</div>
              {t.failures.length > 0 && <div className="faint">{t.failures.slice(-3).join(' | ')}</div>}
              {t.overridden?.length ? <div className="faint">uitzondering: {t.overridden.join(', ')}</div> : null}</td></tr>))}</tbody></table>
      {c.tests.length > 0 && <div><b>Acceptatietests</b>{c.tests.map((x, i) => <div key={i}><Chip s={x.status} /> {x.task} <span className="mono">{x.test}</span> <span className="faint">{x.detail}</span></div>)}</div>}
      {c.rollbacks.length > 0 && <div><b>Diff Guard</b>{c.rollbacks.map((r, i) => <div key={i}>stap {r.step}: {(r.kinds ?? []).join(', ')} <span className="faint">{(r.findings ?? []).join('; ')}</span></div>)}</div>}
      {c.reviews.length > 0 && <div><b>Reviewer</b>{c.reviews.map((r, i) => <div key={i}><span className={'chip ' + (r.ok ? 'ok' : r.ok === false ? 'critical' : 'warn')}>{r.ok ? 'akkoord' : r.ok === false ? 'afgekeurd' : 'geen oordeel'}</span> {r.task} <span className="mono">{r.path}</span> <span className="faint">{(r.problems ?? []).join('; ')}</span></div>)}</div>}
      {c.overrides.length > 0 && <div><b>Uitzonderingen</b>{c.overrides.map((o, i) => <div key={i}>{o.task ?? `stap ${o.step}`}: {o.what}</div>)}</div>}
    </div>
  );
}
