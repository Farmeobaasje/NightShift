import { useEffect, useMemo, useRef, useState } from 'react';
import { fileUrl, get } from '../lib/api';
import type { RunEvent } from '../lib/types';
import { clock, fmtSeconds, fmtInt } from './ui';

interface Step { rc: number | null; seconds: number | null; log_tail: string; counts: Record<string, number> }
interface QaRoute { route: string; viewport: string; status?: number; title?: string; h1?: number; overflow?: number; missingAlt?: number; textLength?: number; bytes?: number; loadMs?: number; consoleErrors?: number; canvas?: number; webgl?: boolean; screenshot?: string }
interface QCycle {
  cycle: number; steps: Record<string, Step>;
  qa?: { ok?: boolean; mode?: string; errors: string[]; warnings: string[]; duration_ms?: number; routes: QaRoute[] } | null;
  criteria?: { passed?: number; total?: number; failing?: string[] } | null;
  review?: { accepted?: boolean; remaining?: string[]; summary?: string; reasoning?: string; model?: string; confirm?: boolean; error?: string }[] | null;
}
const STEP_LABEL: Record<string, string> = { build: 'Build', typecheck: 'Typecheck', test: 'Tests' };

import { indexCycles, activityText } from '../lib/cycleActivity';
import { ChangedFiles } from './ChangedFiles';

/** Quality Center: what the independent verification measured per cycle (read from qa-runs and events, nothing re-run). */
export function QualityView({ run, events }: { run: string; events: RunEvent[] }) {
  const {history,version} = useMemo(()=>indexCycles(events),[events]);
  const list = useRef<HTMLDivElement>(null);
  const [error,setError] = useState('');
  const [data, setData] = useState<QCycle[] | null>(null);
  const [sel, setSel] = useState<number | null>(null);
  const [image,setImage] = useState('');
  const [log, setLog] = useState<string | null>(null);
  useEffect(()=>{
    let live=true;
    void get<{cycles:QCycle[]}>('/v2/runs/'+run+'/quality').then(d=>{
      if (live) {setData(d.cycles);setError('');}
    }).catch(()=>{if(live)setError('Kwaliteitsgegevens konden niet worden vernieuwd.');});
    return ()=>{live=false;};
  },[run,version]);
  if (!data) return <div className="faint">{error || 'Kwaliteitsgegevens laden…'}</div>;
  const rows = [...data];
  const measured = new Set(data.map(x=>x.cycle));
  for (const [cycle,item] of history) {
    if ((item.start || item.end) && !measured.has(cycle)) rows.push({cycle,steps:{}});
  }
  rows.sort((a,b)=>b.cycle-a.cycle);
  if (!rows.length) return <div className="card faint">{error || 'Nog geen controle uitgevoerd in deze run.'}</div>;
  const c = rows.find(x=>x.cycle===sel) ?? rows[0];
  const info = history.get(c.cycle);
  const actions = info?.actions ?? [];
  const failures = actions.filter(e=>e.ok===false).length;
  const calls = info?.calls ?? [];
  const note = String(info?.end?.note || '').trim();
  const bad = (r: QaRoute) => r.status !== 200 || (r.overflow ?? 0) > 3 || (r.consoleErrors ?? 0) > 0 || (r.missingAlt ?? 0) > 0;
  return (
    <div className="stack">
      {error && <div role="alert">{error}</div>}
      <div className="card cycle-list">
        <div className="row-in wrap">
          <h3>Cycli · {rows.length}</h3>
          <span className="muted small">Nieuwste bovenaan · kies een rij voor details</span>
          <span className="spacer"/>
          <button className="btn small" onClick={()=>{setSel(null);list.current?.scrollTo(0,0);}}>Naar nieuwste · {rows[0].cycle}</button>
        </div>
        <div className="cycle-scroll" ref={list} tabIndex={0} role="region" aria-label="Cyclusgeschiedenis">
        <table className="t">
          <thead><tr><th>Cyclus</th><th>Sessie en activiteit</th><th>Duur</th><th>Build</th><th>Tests</th><th>Browser</th><th>Criteria</th><th>Review</th></tr></thead>
          <tbody>{rows.map((x) => {
            const item = history.get(x.cycle);
            const description = activityText(x.cycle,item);
            const t = x.steps.test?.counts ?? {};
            return (
              <tr key={x.cycle} className={'click' + (x.cycle === c.cycle ? ' sel' : '')} onClick={() => setSel(x.cycle)}>
                <td><button className="cycle-number" aria-pressed={x.cycle===c.cycle} aria-label={'Cyclus '+x.cycle}>{x.cycle}</button>
                  <div className="small muted">{clock(item?.start)}</div></td>
                <td className="cycle-activity"><strong>{item?.name || (x.cycle===0?'Startcontrole':'Cyclus '+x.cycle)}</strong>
                  <div className="muted small" title={description}>{description}</div></td>
                <td>{typeof item?.end?.seconds==='number'?fmtSeconds(item.end.seconds):'—'}</td>
                <td><Rc s={x.steps.build} /></td>
                <td>{x.steps.test ? <span className={'chip ' + (x.steps.test.rc === 0 && !t.fail && !t.skipped ? 'ok' : x.steps.test.rc === 0 ? 'warn' : 'critical')}>{t.tests != null ? `${t.pass ?? 0}/${t.tests}${t.skipped ? ` · ${t.skipped} overgeslagen` : ''}` : x.steps.test.rc === 0 ? 'geslaagd' : 'mislukt'}</span> : '—'}</td>
                <td>{x.qa ? <span className={'chip ' + (x.qa.ok ? 'ok' : 'critical')}>{x.qa.ok ? 'OK' : 'FAIL'} · {x.qa.routes.length} metingen{x.qa.errors.length ? ` · ${x.qa.errors.length} fouten` : ''}</span> : '—'}</td>
                <td>{x.criteria ? <span className={'chip ' + (x.criteria.passed === x.criteria.total ? 'ok' : 'warn')}>{x.criteria.passed}/{x.criteria.total}</span> : '—'}</td>
                <td>{x.review?.length ? <span className={'chip ' + (x.review.every((r) => r.accepted) ? 'ok' : 'warn')}>{x.review.every((r) => r.accepted) ? 'AKKOORD' : 'AFGEWEZEN'}</span> : <span className="faint">niet beoordeeld</span>}</td>
              </tr>);
          })}</tbody>
        </table>
        </div>
      </div>
      <section className="card stack cycle-info">
        <div className="row-in wrap">
          <h3>Cyclus {c.cycle} · {info?.name || (c.cycle===0?'Nulmeting':'Activiteit')}</h3>
          {info?.start && <span className="muted">{clock(info.start)}{info.end?.t && ' – '+clock(info.end.t)}</span>}
          {!!info?.end?.commit && <code>{String(info.end.commit).slice(0,8)}</code>}
        </div>
        {c.cycle > 0 ? <ChangedFiles run={run} cycle={c.cycle} version={version} running={!!info?.start && !info?.end} /> : <div>{activityText(c.cycle,info)}</div>}
        {note && <div className="muted clamp" title={note}>Modelnotitie · {note}</div>}
        {(!!actions.length || !!calls.length) && <details key={c.cycle}><summary>{actions.length} acties · {calls.length} MCP-aanroepen · {failures} mislukte acties</summary>
          {!!calls.length && <div className="muted">{calls.map(e=>[e.server,e.tool,e.ok===false?'(mislukt)':''].filter(Boolean).join(' ')).join(' · ')}</div>}
          <ol>{actions.map(e=><li key={e._line}>{clock(e.t)} · {String(e.action)} {String(e.path || '')} {e.ok===false?'· mislukt':''}</li>)}</ol>
        </details>}
      </section>
      <div className="grid2">
        <div className="card">
          <h3>Cyclus {c.cycle} · controlestappen</h3>
          {Object.entries(c.steps).map(([k, s]) => (
            <div key={k} className="qstep"><b>{STEP_LABEL[k] ?? k}</b> <Rc s={s} /> <span className="faint">{s.seconds != null ? `${s.seconds} s` : ''}</span>
              {Object.keys(s.counts).length > 0 && <span className="faint"> · {Object.entries(s.counts).filter(([, v]) => v).map(([kk, v]) => `${kk} ${v}`).join(' · ')}</span>}
              <button className="btn ghost small" onClick={() => setLog(s.log_tail || '(leeg)')}>Log</button></div>
          ))}
          {c.criteria?.failing?.length ? <><h4>Niet gehaalde criteria</h4><ul>{c.criteria.failing.map((f, i) => <li key={i}>{f}</li>)}</ul></> : null}
          {c.review?.map((r, i) => <div key={i} className="review"><span className={'chip ' + (r.accepted ? 'ok' : 'warn')}>{r.accepted ? 'AKKOORD' : 'AFGEWEZEN'}</span> <span className="faint">{r.model}{r.confirm ? ' · bevestiging' : ''}</span><div>{r.summary}</div><div className="faint small">{r.reasoning}</div></div>)}
        </div>
        <div className="card">
          <h3>Browsercontrole {c.qa ? `· ${c.qa.mode} · ${((c.qa.duration_ms ?? 0) / 1000).toFixed(1)} s` : ''}</h3>
          {!c.qa && <div className="faint">Geen browserresultaat beschikbaar.</div>}
          {c.qa && c.qa.errors.length > 0 && <><h4>Fouten ({c.qa.errors.length})</h4><ul className="errs">{c.qa.errors.map((e, i) => <li key={i}>{e}</li>)}</ul></>}
          {c.qa && c.qa.warnings.length > 0 && <><h4>Waarschuwingen ({c.qa.warnings.length})</h4><ul className="warns">{c.qa.warnings.map((e, i) => <li key={i}>{e}</li>)}</ul></>}
        </div>
      </div>

      {c.qa && c.qa.routes.length > 0 && (
        <div className="card">
          <table className="t">
            <thead><tr><th>Route</th><th>Viewport</th><th>HTTP</th><th>Titel</th><th>H1</th><th>Overflow</th><th>Zonder alt</th><th>Tekst</th><th>Bytes</th><th>Laadtijd</th><th>3D</th><th>Console</th><th></th></tr></thead>
            <tbody>{c.qa.routes.map((r, i) => (
              <tr key={i} className={bad(r) ? 'bad' : ''}>
                <td>{r.route}</td><td>{r.viewport}</td><td>{r.status ?? '—'}</td><td className="clip">{r.title}</td><td>{r.h1 ?? '—'}</td><td>{r.overflow != null ? `${r.overflow}px` : '—'}</td>
                <td>{r.missingAlt ?? '—'}</td><td>{fmtInt(r.textLength)}</td><td>{r.bytes != null ? `${(r.bytes / 1024).toFixed(0)} KiB` : '—'}</td><td>{r.loadMs != null ? `${r.loadMs} ms` : '—'}</td>
                <td>{r.canvas ? `${r.canvas} · WebGL ${r.webgl ? 'ja' : 'nee'}` : '—'}</td><td>{r.consoleErrors ?? '—'}</td>
                <td>{r.screenshot && <button className="btn small" onClick={()=>setImage(fileUrl(run, `qa-runs/${String(c.cycle).padStart(3, '0')}/output/screenshots/${r.screenshot}`))}>beeld</button>}</td>
              </tr>))}</tbody>
          </table>
        </div>
      )}
      {image && <button className="lightbox" aria-label="Afbeelding sluiten" onClick={()=>setImage('')}><img src={image} alt="Browsercontrole"/></button>}
      {log !== null && <div className="modal-back" onMouseDown={(e) => e.target === e.currentTarget && setLog(null)}><div className="modal wide"><div className="modal-head"><h3>Log (laatste deel)</h3><button className="btn ghost" onClick={() => setLog(null)}>Sluiten</button></div><pre className="logpre">{log}</pre></div></div>}
    </div>
  );
}

function Rc({ s }: { s?: Step }) {
  if (!s) return <>—</>;
  return <span className={'chip ' + (s.rc === 0 ? 'ok' : s.rc == null ? 'idle' : 'critical')}>{s.rc === 0 ? 'geslaagd' : s.rc == null ? 'onbekend' : `exit ${s.rc}`}</span>;
}
