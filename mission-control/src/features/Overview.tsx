import type { Health, Live, RunEvent, RunSummary } from '../lib/types';
import { FoldersCard } from './Target';
import { Kpi, SeverityChip, clock, fmtInt, fmtSeconds, whoLine } from './ui';

interface Props { allMuted?: boolean; run: string; summary: RunSummary | null; events: RunEvent[]; health: Health | null; live: Live | null; openHealth: () => void }

type StageState = 'done' | 'active' | 'wait' | 'failed';

/** Pipeline of the current cycle, derived from measured events and the worker phase (no guessing beyond those). */
function pipeline(summary: RunSummary | null, events: RunEvent[]): { name: string; state: StageState; note: string }[] {
  const cyc = summary?.cycle ?? 0; const phase = summary?.phase ?? '';
  const inCycle = (e: RunEvent) => e.cycle === cyc;
  const has = (pred: (e: RunEvent) => boolean) => events.some(pred);
  const started = has((e) => e.type === 'cycle_start');
  const baseline = has((e) => e.type === 'qa' && e.cycle === 0);
  const wo = has((e) => e.type === 'workorder' && inCycle(e) && e.what !== 'start');
  const woStart = has((e) => e.type === 'workorder' && inCycle(e) && e.what === 'start');
  const acts = events.filter((e) => e.type === 'action' && inCycle(e)).length;
  const lastAction = events.reduce((n, e, i) => inCycle(e) && e.type === 'action' ? i : n, -1);
  const qa = events.some((e, i) => i > lastAction && e.type === 'qa' && inCycle(e) && cyc > 0) && !summary?.qa_remaining;
  const failedOrder = has((e) => e.type === 'workorder' && inCycle(e) && e.ok === false);
  const crit = has((e) => e.type === 'criteria' && inCycle(e));
  const handoff = has((e) => e.type === 'handoff' && e.final === true);
  const s = (done: boolean, active: boolean): StageState => (done ? 'done' : active ? 'active' : 'wait');
  return [
    { name: 'Preflight', state: s(started || baseline, phase === 'preflight' || phase === 'setup'), note: '' },
    { name: 'Baseline QA', state: s(baseline || started, phase === 'baseline'), note: '' },
    { name: 'Codex-werkorder', state: failedOrder ? 'failed' : s(wo, woStart && !wo), note: wo ? '' : 'nog niet' },
    { name: 'Lokale uitvoering', state: s(qa || crit || !!summary?.qa_remaining || phase === 'qa', phase === 'model'), note: acts ? `${acts} stappen` : '' },
    { name: 'Onafhankelijke QA', state: summary?.qa_remaining ? 'failed' : s(qa, phase === 'qa'), note: summary?.qa_remaining ? (summary.status === 'STOPPED' ? 'gestopt' : 'tijdslimiet') : '' },
    { name: 'Review', state: s(crit, phase === 'review' || phase === 'judge'), note: '' },
    { name: 'Overdracht', state: s(handoff, false), note: '' },
  ];
}

export function OverviewView({ run, summary, events, health, live, openHealth, allMuted }: Props) {
  const stages = pipeline(summary, events);
  const lastModel = [...events].reverse().find((e) => e.type === 'model') as (RunEvent & { context_used?: number; prompt_tokens?: number; output_tokens?: number; tokens_per_second?: number }) | undefined;
  const ctx = summary?.runtime_context ?? 0; const pct = Number(lastModel?.context_used ?? 0);  // context_used is a percentage
  const used = Number(lastModel?.prompt_tokens ?? 0) + Number(lastModel?.output_tokens ?? 0);
  const local = [...events].reverse().find(e => e.type === 'mcp_selection' && e.cycle === summary?.cycle) as (RunEvent & { source?: string; mcp?: { server: string; tool: string }[] }) | undefined;
  const wo = [...events].reverse().find((e) => e.type === 'workorder' && e.what !== 'start' && e.cycle === summary?.cycle) as (RunEvent & { model?: string | null; model_why?: string; mcp?: { server: string; tool: string; use: string }[] | null; step_list?: string[]; summary?: string; adapter?: string; adapter_why?: string }) | undefined;
  const lastActions = events.filter((e) => e.type === 'action').slice(-8).reverse();
  const crit = [...events].reverse().find((e) => e.type === 'criteria' && e.cycle === summary?.cycle) as (RunEvent & { passed?: number; total?: number; failing?: string[] }) | undefined;
  const top = health?.findings[0];
  return (
    <div className="stack" style={{ gap: 'var(--gap)' }}>
      {summary?.nie_degraded && <div className="banner warn"><b>NIE werkt beperkt</b><span>{summary.nie_degraded} De run gaat gewoon door zonder dat onderdeel.</span></div>}
      {health && (
        <div className={'banner ' + (allMuted ? '' : health.overall)}>
          {allMuted ? <span className="chip idle">Gedempt</span> : <SeverityChip s={health.overall} />}
          <div style={{ flex: 1 }}>
            <b>{health.summary}</b>
            {top && <div className="muted">Belangrijkste punt: {top.title}</div>}
          </div>
          {allMuted && <button className="btn" onClick={openHealth}>Gedempte meldingen</button>}
          {health.findings.length > 0 && <button className="btn" onClick={openHealth}>Diagnose bekijken ({health.findings.length})</button>}
        </div>
      )}
      <FoldersCard run={run} summary={summary} version={events.length} />
      <details className="tech-details">
        <summary>Uitvoering en modelprestaties · cyclus {summary?.cycle ?? '—'}</summary>
        <div className="stack">
      <div className="grid cols-4">
        <Kpi label="Actieve tijd" value={fmtSeconds(summary?.active_seconds)} sub={summary?.message ?? ''} />
        <Kpi label="Sessie / criteria" value={summary?.session ? `${summary.session.passed ?? 0} / ${summary.session.criteria ?? '?'}` : crit ? `${crit.passed} / ${crit.total}` : '—'}
          sub={summary?.session ? `sessie ${summary.session.number}/${summary.session.total} · ${summary.session.name ?? ''}` : 'laatste beoordeling'} />
        <Kpi label="Generatiesnelheid" value={live?.tps ? `${live.tps} tok/s` : lastModel?.tokens_per_second ? `${lastModel.tokens_per_second} tok/s` : '—'} sub={live?.active ? 'live' : 'laatste verzoek'} />
        <Kpi label="Context laatste verzoek" value={pct ? `${Math.round(pct)}%` : '—'} sub={used ? `${fmtInt(used)} / ${fmtInt(ctx)} tokens` : ''} />
      </div>
      <div className="card">
        <h3>Uitvoering cyclus {summary?.cycle ?? '—'}{summary?.step ? ` · stap ${summary.step}/${summary.actions_per_cycle ?? '?'}` : ''}</h3>
        <div className="pipeline">
          {stages.map((s) => (
            <div key={s.name} className={'stage ' + s.state}>
              <div className="n">{s.name}</div>
              <div className="s">{s.state === 'done' ? 'gereed' : s.state === 'active' ? 'actief' : s.state === 'failed' ? 'mislukt' : 'wacht'}{s.note ? ` · ${s.note}` : ''}</div>
            </div>
          ))}
        </div>
      </div>
      <div className="grid cols-main">
        <div className="card">
          <h3>Nu</h3>
          <div className="stack">
            <div className="who"><span className={'chip ' + (live?.active ? 'info' : 'idle')}>{live?.active ? 'model actief' : 'geen verzoek actief'}</span><b>{whoLine(live)}</b></div>
            {live?.purpose && <div className="muted">{live.purpose}</div>}
            {live?.adaptive?.reason && <div className="faint">Waarom dit model: {live.adaptive.reason}</div>}
            <h3 style={{ marginTop: 10 }}>Laatste stappen</h3>
            <table className="t"><tbody>
              {lastActions.map((a) => (
                <tr key={a._line}><td className="faint mono">{clock(a.t)}</td><td>{a.cycle}·{a.step}</td><td><b>{String(a.action ?? '')}</b></td>
                  <td className="ellipsis mono">{String(a.path ?? '')}</td><td>{a.ok ? <span className="chip ok plain">ok</span> : <span className="chip critical plain">fout</span>}</td></tr>
              ))}
              {!lastActions.length && <tr><td className="faint">Nog geen acties.</td></tr>}
            </tbody></table>
          </div>
        </div>
        <div className="card">
          <h3>Codex-werkorder</h3>
          {local?.source === 'local' && <div>Lokale MCP-keuze · {local.mcp?.map(m => m.server + '/' + m.tool).join(', ') || 'geen passende tools'}</div>}
          {wo?.ok === false ? <div className="muted">De werkorder is mislukt. Night Shift werkte lokaal verder.</div> : wo ? (
            <div className="stack">
              <div>{wo.summary}</div>
              {wo.model && wo.model !== 'main' && <div className="muted">Model: <b>{wo.model}</b>{wo.model_why ? ` — ${wo.model_why}` : ''}</div>}
              {local?.source !== 'local' && wo.mcp && <div className="muted">MCP: <b>{wo.mcp.map((m) => `${m.server}/${m.tool}`).join(', ') || 'geen'}</b></div>}
              {wo.adapter && <div className="muted">LoRA: <b>{wo.adapter}</b>{wo.adapter_why ? ` — ${wo.adapter_why}` : ''}</div>}
              <ol style={{ margin: 0, paddingLeft: 20 }}>{(wo.step_list ?? []).map((s, i) => <li key={i} style={{ marginBottom: 4 }}>{s}</li>)}</ol>
            </div>
          ) : <div className="faint">Geen werkorder in deze cyclus.</div>}
          {crit?.failing && crit.failing.length > 0 && (<><h3 style={{ marginTop: 14 }}>Nog open doelen</h3><ul style={{ margin: 0, paddingLeft: 18 }}>{crit.failing.map((f, i) => <li key={i}>{f}</li>)}</ul></>)}
        </div>
      </div>
        </div>
      </details>
    </div>
  );
}
