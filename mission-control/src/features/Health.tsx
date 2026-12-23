import { useState } from 'react';
import type { EvidenceRef, RunEvent } from '../lib/types';
import { findingKey, latest, recentFirst, type HealthFilters } from '../lib/health';
import { SeverityChip, clock } from './ui';

function stamp(ev?: EvidenceRef) {
  const d = ev?.t ? new Date(ev.t) : null;
  const time = d && !isNaN(d.getTime()) ? d.toLocaleString('nl-NL', {day:'2-digit', month:'short',hour:'2-digit',minute:'2-digit',second:'2-digit'}) : 'Tijd onbekend';
  return [time, ev?.cycle != null && 'cyclus '+ev.cycle, ev?.step != null && 'stap '+ev.step, ev?.line && 'r'+ev.line].filter(Boolean).join(' · ');
}

export function HealthView({ filters, events }: { filters: HealthFilters; events: RunEvent[] }) {
  const [open, setOpen] = useState<EvidenceRef | null>(null);
  const [showMuted,setShowMuted] = useState(false);
  const {health,hidden,keys,mute,restore,clear} = filters;
  if (!health) return <div className="empty">Diagnose laden…</div>;
  const byLine = new Map(events.map(e => [e._line,e]));
  const muted = showMuted && keys.length > 0;
  const items = (muted ? hidden : health.findings).map(f => {
    // Older services send only the first 40 references. This rule counts consecutive model requests.
    if (f.rule !== 'tokens_without_progress' || f.evidence_count <= f.evidence.length || !f.evidence[0]?.line) return f;
    const start = f.evidence[0].line;
    const models = events.filter(e => e.type === 'model' && e._line >= start).slice(0,f.evidence_count);
    if (models.length !== f.evidence_count || models[0]?._line !== start) return f;
    return {...f,evidence:models.map<EvidenceRef>(({_line:line,t,type,cycle,step}) => ({line,t,type,cycle,step}))};
  }).sort(recentFirst);
  const allMuted = hidden.length > 0 && !health.findings.length;
  const orphanRules = keys.filter(k => k.startsWith('rule:') && !hidden.some(f => 'rule:'+f.rule === k));
  return (
    <div className="stack" style={{ gap: 'var(--gap)' }}>
      <div className={'banner ' + (allMuted ? '' : health.overall)}>
        {allMuted ? <span className="chip idle">Gedempt</span> : <SeverityChip s={health.overall} />}
        <b>{health.summary}</b>
        <span className="muted">{health.findings.length} zichtbaar · {hidden.length} gedempt</span>
      </div>
      <div className="card">
        <h3>Gebieden</h3>
        <div className="areas">
          {Object.entries(health.areas).map(([k,a]) => {
            const count = hidden.filter(f => f.area === k).length;
            return <div key={k} className="area"><span>{a.label}</span>
              {count && !a.findings ? <span className="chip idle">{count} gedempt</span> : <SeverityChip s={a.status} label={a.findings ? String(a.findings) : 'ok'} />}
            </div>;
          })}
        </div>
      </div>
      <div className="grid cols-main">
        <div className="card">
          <div className="row health-controls">
            <button className={'btn'+(!muted?' primary':'')} aria-pressed={!muted} onClick={() => {setShowMuted(false);setOpen(null);}}>Meldingen ({health.findings.length})</button>
            <button className={'btn'+(muted?' primary':'')} aria-pressed={muted} disabled={!keys.length} onClick={() => {setShowMuted(true);setOpen(null);}}>Gedempt ({hidden.length})</button>
            {muted && <button className="btn small" onClick={() => {clear();setShowMuted(false);setOpen(null);}}>Alles weer tonen</button>}
            <span className="muted" style={{marginLeft:'auto'}}>Nieuwste eerst</span>
          </div>
          <p className="muted">Dempen geldt alleen voor deze run in deze browser. De controles blijven actief.</p>
          {filters.failed && <p role="alert">Opslaan mislukt. De keuze geldt tijdelijk.</p>}
          {muted && orphanRules.map(id => <button key={id} className="btn small" onClick={() => restore(id)}>Regel {id.slice(5)} weer tonen</button>)}
          <div className="stack">
            {items.map((f,i) => {
              const last = latest(f), id = findingKey(f), rule = 'rule:'+f.rule;
              const byRule = keys.includes(rule);
              const refs = f.evidence.slice().sort((a,b) => (b.line ?? 0)-(a.line ?? 0));
              return <div key={id} className={'finding ' + f.severity}>
                <div className="row health-controls">
                  {i === 0 && (last?.line || last?.t) && <span className="chip plain info">Meest recent</span>}
                  <strong className="mono">{stamp(last)}</strong>
                  {last && <button className="btn small" onClick={() => setOpen(last)}>Gebeurtenis bekijken</button>}
                </div>
                <div className="row health-controls" style={{marginTop:8}}><SeverityChip s={f.severity} /><span className="title">{f.title}</span></div>
                <div style={{marginTop:6}}>{f.explanation}</div>
                {f.action && <div className="muted" style={{marginTop:4}}>Mogelijke reactie: {f.action}</div>}
                <div className="meta">Regel <code>{f.rule}</code> · {f.area_label} · gemeten {String(f.value ?? '—')} · drempel {String(f.threshold ?? '—')} · {f.evidence_count} gebeurtenissen</div>
                <div className="row health-controls" style={{marginTop:8}}>
                  {muted ? <button className="btn small" onClick={() => {restore(byRule ? rule : id);if (keys.length === 1) setShowMuted(false);setOpen(null);}}>{byRule ? 'Regel weer tonen' : 'Weer tonen'}</button> :
                    <><button className="btn small" onClick={() => {mute(id);setOpen(null);}}>Melding dempen</button>
                    <button className="btn small" title={'Ook toekomstige meldingen van '+f.rule+' in deze run'} onClick={() => {mute(rule);setOpen(null);}}>Regel dempen</button></>}
                </div>
                {!!refs.length && <details>
                  <summary>Onderliggende gebeurtenissen{f.evidence_count > refs.length ? ' ('+refs.length+' van '+f.evidence_count+')' : ''}</summary>
                  <table className="t" style={{marginTop:6}}><tbody>
                    {refs.map((ev,j) => <tr key={ev.event_id ?? j} className="click" onClick={() => setOpen(ev)}>
                      <td className="mono faint">r{ev.line}</td><td className="mono">{clock(ev.t)}</td><td>{ev.type}</td><td>{ev.cycle != null ? 'cyclus '+ev.cycle : ''}{ev.step != null ? ' · stap '+ev.step : ''}</td>
                    </tr>)}
                  </tbody></table>
                </details>}
              </div>;
            })}
            {!items.length && <div className="empty">{muted ? 'Geen gedempte meldingen op dit moment.' : allMuted ? 'Alle meldingen zijn terug te vinden onder Gedempt.' : 'Geen afwijkingen in de gemeten signalen.'}</div>}
          </div>
        </div>
        <div className="card health-event">
          <h3>Gebeurtenis</h3>
          {open ? <pre className="stream" style={{maxHeight:'70vh'}}>{JSON.stringify(byLine.get(open.line ?? -1) ?? open,null,2)}</pre>
            : <div className="faint">Kies een gebeurtenis om de gegevens te bekijken.</div>}
        </div>
      </div>
    </div>
  );
}
