import { useEffect, useState } from 'react';
import { get } from '../lib/api';
import type { RunEvent } from '../lib/types';
import { clock } from './ui';

type Row = {
  server: string; connected: boolean | null; available: number | null; missing: number | null;
  calls: number; errors: number; codex: number; local: number; mean: number | null; used: string[]; skipped?: string[];
};

function ranges(cycles:number[]) {
  const values = [...new Set(cycles)].sort((a,b)=>a-b);
  const chunks:string[] = [];
  for (let i=0;i<values.length;i++) {
    const start=values[i];
    while (values[i+1] === values[i]+1) i++;
    chunks.push(start===values[i] ? String(start) : start+'–'+values[i]);
  }
  return chunks.join(', ');
}

function summarize(row:Row, events:RunEvent[], recent:boolean) {
  const choices = new Map<number,RunEvent>();
  const calls:RunEvent[] = [];
  const skipped:string[] = [];
  for (const e of events) {
    if ((e.type==='mcp_selection'||e.type==='workorder') && Array.isArray(e.mcp) && e.cycle!=null) choices.set(e.cycle,e);
    if (e.server!==row.server) continue;
    if (e.type==='mcp') calls.push(e);
    if (e.type==='mcp_skipped') skipped.push('Cyclus '+e.cycle+' · '+e.tool+' · '+e.reason);
  }
  const picked = [...choices.values()].filter(e=>Array.isArray(e.mcp) && e.mcp.some(x=>x?.server===row.server));
  const local = picked.filter(e=>e.source==='local').length;
  const seconds = calls.map(e=>e.seconds).filter((x):x is number=>typeof x==='number');
  const called = calls.flatMap(e=>e.cycle==null?[]:[e.cycle]);
  const selected = picked.map(e=>e.cycle!);
  const missingCalls = selected.filter(n=>!called.includes(n));
  const counts = recent ? {
    calls:calls.length, errors:calls.filter(e=>e.ok!==true).length, local, codex:picked.length-local, skipped,
    mean:seconds.length ? seconds.reduce((a,b)=>a+b,0)/seconds.length : null,
    used:[...new Set(calls.map(e=>String(e.tool)))],
  } : {};
  return {...row,...counts,selected,called,missingCalls,lastPick:picked.at(-1),lastCall:calls.at(-1)};
}

export function McpDiagnostics({run,events}:{run:string;events:RunEvent[]}) {
  const [rows,setRows] = useState<Row[] | null>(null);
  const [error,setError] = useState(false);
  const [all,setAll] = useState(false);
  const version = events.at(-1)?._line;
  useEffect(()=>{
    let current=true;
    const timer=setTimeout(()=>{
      void get<{rows:Row[]}>('/v2/runs/'+run+'/mcp-diagnostics').then(data=>{
        if(current){setRows(data.rows);setError(false);}
      }).catch(()=>{if(current)setError(true);});
    },150);
    return ()=>{current=false;clearTimeout(timer);};
  },[run,version]);
  const start = events.filter(e=>e.type==='run' && e.status==='RUNNING').at(-1);
  const recent = !!start && !all;
  const windowEvents = recent ? events.slice(events.indexOf(start)) : events;
  const stats = rows?.map(r=>summarize(r,windowEvents,recent)).sort((a,b)=>b.calls-a.calls || b.selected.length-a.selected.length || a.server.localeCompare(b.server));
  const total = (key:'calls'|'errors')=>stats?.reduce((s,r)=>s+r[key],0);
  return <section className="card stack">
    <div className="sec-head"><h3>MCP-gebruik</h3>
      <div className="row-in wrap">
        <button className={'btn small'+(recent?' primary':'')} aria-pressed={recent} disabled={!start} onClick={()=>setAll(false)}>Sinds laatste start {clock(start?.t)}</button>
        <button className={'btn small'+(!recent?' primary':'')} aria-pressed={!recent} onClick={()=>setAll(true)}>Hele run</button>
      </div>
    </div>
    {error ? <div role="alert">De MCP-gegevens konden niet worden geladen.</div> :
      !stats ? <div>Gegevens laden…</div> : !stats.length ? <div>Er zijn nog geen MCP-controles of aanroepen vastgelegd.</div> : <>
        <strong>{stats.filter(r=>r.connected).length} van {stats.length} verbindingen gecontroleerd en bereikbaar · {total('calls')} aanroepen · {total('errors')} fouten</strong>
        <div className="muted">{recent ? 'Alleen keuzes en aanroepen sinds de laatste start of hervatting.' : 'Inclusief eerdere starts van deze run.'} Codex en Lokaal tellen gekozen cycli. Bereikbaarheid komt uit de laatste verbindingscontrole.</div>
        <div style={{overflowX:'auto'}}><table>
          <thead><tr>{['Server','Bereikbaar','Tools','Ontbreken','Codex','Lokaal','Aanroepen','Fouten','Gem. duur','Gebruik per cyclus'].map(h=><th key={h}>{h}</th>)}</tr></thead>
          <tbody>{stats.map(r=><tr key={r.server}>
            <td><strong>{r.server}</strong></td><td>{r.connected == null ? 'Onbekend' : r.connected ? 'Ja' : 'Nee'}</td>
            <td>{r.available ?? '—'}</td><td>{r.missing ?? '—'}</td><td>{r.codex}</td><td>{r.local}</td>
            <td>{r.calls}</td><td>{r.errors}</td><td>{r.mean == null ? '—' : r.mean.toLocaleString('nl-NL',{maximumFractionDigits:2})+' s'}</td>
            <td style={{overflowWrap:'anywhere',minWidth:235}}>
              {r.used.join(', ') || (r.codex+r.local ? 'Nog geen aanroep geregistreerd' : 'Niet gekozen')}
              {r.lastPick && <div className="muted">Gekozen · {ranges(r.selected)} · laatst {clock(r.lastPick.t)}</div>}
              {r.lastCall && <div className="muted">Aangeroepen · {ranges(r.called)} · laatst {clock(r.lastCall.t)}</div>}
              {!!r.missingCalls.length && <div style={{color:'var(--warn)'}}>Zonder aanroep · {ranges(r.missingCalls)}</div>}
              {recent && !r.selected.length && !r.calls && !!(rows?.find(x=>x.server===r.server && x.local+x.codex>0)) &&
                <button className="btn small ghost" onClick={()=>setAll(true)}>Eerdere keuzes bekijken</button>}
              {r.skipped?.map((s,i)=><div className="muted" key={i}>{s}</div>)}
            </td>
          </tr>)}</tbody>
        </table></div>
      </>}
  </section>;
}
