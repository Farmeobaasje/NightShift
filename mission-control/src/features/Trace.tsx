import { useEffect, useMemo, useState } from 'react';
import { fileUrl, get } from '../lib/api';
import type { Trace, TraceRequest } from '../lib/types';
import { fmtInt, fmtSeconds } from './ui';

interface Explain { path: string; changes: { cycle: number; step?: number; action?: string; ok?: boolean; why?: string; workorder?: string; adapter?: string; tokens: [number, number]; feedback: string[]; kept_in_commit?: string; criteria_after?: { passed?: number; total?: number } }[] }

export function TraceView({ run, version }: { run: string; version: number }) {
  const [trace, setTrace] = useState<Trace | null>(null);
  const [cycle, setCycle] = useState<number | null>(null);
  const [req, setReq] = useState<TraceRequest | null>(null);
  const [shot, setShot] = useState<string | null>(null);
  const [file, setFile] = useState('');
  const [explain, setExplain] = useState<Explain | null>(null);

  const bucket = Math.floor(version / 25);  // refresh while the run grows, not on every single event
  useEffect(() => { void get<Trace>(`/v2/runs/${run}/trace`).then((t) => { setTrace(t); setCycle((c) => c ?? t.cycles.filter((x) => x.cycle > 0).at(-1)?.cycle ?? null); }); }, [run, bucket]);
  const cur = useMemo(() => trace?.cycles.find((c) => c.cycle === cycle) ?? null, [trace, cycle]);
  const files = useMemo(() => Array.from(new Set(trace?.cycles.flatMap((c) => c.requests.map((r) => r.action?.edit ? r.action.path : null).filter(Boolean) as string[]) ?? [])), [trace]);

  if (!trace) return <div className="empty">Trace opbouwen…</div>;
  return (
    <div className="stack" style={{ gap: 'var(--gap)' }}>
      <div className="card">
        <h3>Waarom is dit bestand gewijzigd?</h3>
        <div className="row wrap">
          <input list="trace-files" value={file} onChange={(e) => setFile(e.target.value)} placeholder="pad, bijv. src/styles/main.css" style={{ minWidth: 360 }} />
          <datalist id="trace-files">{files.map((f) => <option key={f} value={f} />)}</datalist>
          <button className="btn primary" disabled={!file} onClick={() => void get<Explain>(`/v2/runs/${run}/explain?path=${encodeURIComponent(file)}`).then(setExplain)}>Herleiden</button>
        </div>
        {explain && (
          <table className="t" style={{ marginTop: 10 }}>
            <thead><tr><th>Cyclus·stap</th><th>Actie</th><th>Reden van het model</th><th>Werkorder</th><th>LoRA</th><th className="num">Tokens in/uit</th><th>Feedback</th><th>Behouden</th></tr></thead>
            <tbody>
              {explain.changes.map((c, i) => (
                <tr key={i}><td>{c.cycle}·{c.step}</td><td>{c.action}{c.ok ? '' : ' (mislukt)'}</td><td>{c.why}</td><td className="muted">{c.workorder}</td><td>{c.adapter ?? '—'}</td>
                  <td className="num">{fmtInt(c.tokens?.[0])} / {fmtInt(c.tokens?.[1])}</td><td>{c.feedback.join(', ') || '—'}</td><td className="mono">{c.kept_in_commit ? c.kept_in_commit.slice(0, 10) : 'nee'}</td></tr>
              ))}
              {!explain.changes.length && <tr><td colSpan={8} className="faint">Geen acties op dit pad gevonden.</td></tr>}
            </tbody>
          </table>
        )}
      </div>

      <div className="row wrap">
        {trace.cycles.map((c) => (
          <button key={c.cycle} className={'btn' + (c.cycle === cycle ? ' primary' : '')} onClick={() => { setCycle(c.cycle); setReq(null); }}>
            Cyclus {c.cycle} · {c.summary.edits} wijz.{c.summary.discarded ? ` · ${c.summary.discarded} weggegooid` : ''}
          </button>
        ))}
      </div>

      {cur && (
        <div className="grid cols-main">
          <div className="card">
            <h3>Keten cyclus {cur.cycle}{cur.session ? ` · sessie ${cur.session}` : ''}</h3>
            <div className="stack" style={{ marginBottom: 10 }}>
              <div className="muted">Werkorder: {cur.workorder ? <>{cur.workorder.summary} {cur.workorder.adapter && <b> · LoRA {cur.workorder.adapter}</b>}</> : 'geen'}</div>
              <div className="row wrap">
                <span className="chip plain info">{cur.summary.requests} modelverzoeken</span>
                <span className="chip plain ok">{cur.summary.edits} wijzigingen</span>
                {cur.summary.discarded > 0 && <span className="chip plain critical">{cur.summary.discarded} weggegooid</span>}
                <span className="chip plain idle">{fmtInt(cur.summary.output_tokens)} uitvoertokens</span>
                <span className={'chip plain ' + (cur.commit ? 'ok' : 'idle')}>{cur.commit ? 'commit ' + cur.commit.slice(0, 10) : 'geen commit'}</span>
                {cur.criteria && <span className="chip plain info">criteria {cur.criteria.passed}/{cur.criteria.total}</span>}
              </div>
            </div>
            <table className="t">
              <thead><tr><th>Stap</th><th>Actie</th><th>Pad</th><th>Model / LoRA</th><th className="num">In</th><th className="num">Uit</th><th className="num">Tijd</th><th>FB</th></tr></thead>
              <tbody>
                {cur.requests.map((r) => (
                  <tr key={r.id} className={'click' + (!r.action ? ' discard' : '')} onClick={() => setReq(r)}>
                    <td>{r.step ?? '—'}</td>
                    <td>{r.action ? <b style={{ color: r.action.ok ? undefined : 'var(--crit)' }}>{r.action.kind}</b> : <span className="faint" title={r.purpose}>{(r.purpose ?? 'geen actie').replace(/^Cyclus \d+ · /, '').slice(0, 34)}</span>}</td>
                    <td className="ellipsis mono">{r.action?.path ?? ''}</td>
                    <td className="ellipsis">{r.adapter ?? r.model ?? '—'}</td>
                    <td className="num">{fmtInt(r.prompt_tokens)}</td><td className="num">{fmtInt(r.output_tokens)}</td><td className="num">{fmtSeconds(r.seconds)}</td>
                    <td>{r.feedback.join(',')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="stack" style={{ gap: 'var(--gap)', alignContent: 'start' }}>
            <div className="card">
              <h3>Detail</h3>
              {req ? (
                <div className="stack">
                  <div className="muted">{req.purpose}</div>
                  <div>Model: <b>{req.model ?? '—'}</b>{req.adapter ? <> · LoRA <b>{req.adapter}</b></> : null}</div>
                  {req.route_reason && <div className="faint">Routering: {req.route_reason}</div>}
                  <div className="faint">Tokens {fmtInt(req.prompt_tokens)} in · {fmtInt(req.output_tokens)} uit · {fmtInt(req.thinking_chars)} tekens denken · {req.tokens_per_second ?? '—'} tok/s</div>
                  {req.action ? (<>
                    <div><b>Redenering</b><div className="stream" style={{ marginTop: 4 }}>{req.action.reasoning || '—'}</div></div>
                    <div><b>Resultaat</b><div className="stream" style={{ marginTop: 4 }}>{req.action.result || '—'}</div></div>
                  </>) : <div className="faint">Dit verzoek leverde geen uitgevoerde actie op (bijv. weggegooid of een beoordeling).</div>}
                </div>
              ) : <div className="faint">Klik op een stap voor model, LoRA, tokens, redenering en resultaat.</div>}
            </div>
            <div className="card">
              <h3>Bewijs: screenshots ({cur.screenshots.length})</h3>
              <div className="shots">
                {cur.screenshots.map((s) => <div key={s} className="shot" onClick={() => setShot(s)}><img loading="lazy" src={fileUrl(run, s)} alt={s} /><div>{s.split('/').pop()}</div></div>)}
              </div>
              {!cur.screenshots.length && <div className="faint">Geen screenshots in deze cyclus.</div>}
            </div>
          </div>
        </div>
      )}
      {shot && <div className="lightbox" onClick={() => setShot(null)}><img src={fileUrl(run, shot)} alt={shot} /></div>}
    </div>
  );
}
