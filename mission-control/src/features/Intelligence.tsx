import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { get } from '../lib/api';
import { Kpi, SeverityChip, clock } from './ui';
import { IntelligenceAdmin } from './IntelligenceAdmin';

/** U01: read-only view of the NightShift Intelligence Engine. No actions; the backend stays the only owner of run state.
 *  Unknown values show as "onbekend" with the reason, never as 0. */

type Missing = { available: false; reason: string };
type Project = { project_id: string; root: string; revision: string; built: string; age_hours: number | null; state: 'live' | 'stale' | 'unknown';
  files: number | null; symbols: number | null; edges: number | null };
type Model = { model_config_id: string; provider: string; model: string; status: string; tested_at: string | null; source: string };
type Ev = { event_id: string; run_id: string | null; kind: string; occurred_at: string; body: unknown };
type Snap = {
  at: string; enabled: boolean; degraded?: string; schema: string | null; config_error: string | null; unknown_flags: string[];
  flags: Record<string, boolean>;
  cortex: Missing | { available: true; projects: Project[] };
  memory: Missing | { available: true; total: number; by_status: Record<string, Record<string, number>>; audit_entries: number | null };
  nexus: Missing | { available: true; models: Model[]; decisions: number | null; decisions_reason?: string };
  events: Missing | { available: true; total: number; kinds: Record<string, number>; offset: number; limit: number; items: Ev[] };
  evolution: Missing | { available: true; current: string; previous: string | null; since: string; versions: number; proposals: number | null };
};

const REFRESH_MS = 15000;
const PAGE = 50;
const FLAG_LABEL: Record<string, string> = { telemetry: 'Telemetrie', store: 'Opslag', context: 'Context (Cortex)', memory: 'Geheugen', routing: 'Modelkeuze (Nexus)', network: 'Netwerk' };
const n = (v: number | null | undefined) => (v == null ? 'onbekend' : v.toLocaleString('nl-NL'));
const short = (h?: string | null) => (h ? h.replace(/^sha256:/, '').slice(0, 12) : '—');

function Unavailable({ m }: { m: Missing }) {
  return <div className="faint">Onbekend — {m.reason}.</div>;
}

function Fold({ title, sub, onOpen, children }: { title: string; sub: string; onOpen?: () => void; children: ReactNode }) {
  return (
    <details className="card section fold" onToggle={(e) => { if ((e.target as HTMLDetailsElement).open) onOpen?.(); }}>
      <summary><span><b>{title}</b> <span className="faint">{sub}</span></span></summary>
      <div className="stack">{children}</div>
    </details>
  );
}

export function IntelligenceView() {
  const [snap, setSnap] = useState<Snap | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lastOk, setLastOk] = useState<number | null>(null);
  const [offset, setOffset] = useState(0);
  const [eventsOpen, setEventsOpen] = useState(false);
  const busy = useRef(false);                       // coalesce: never two requests at once

  const load = useCallback(async () => {
    if (busy.current || document.hidden) return;
    busy.current = true;
    try {
      const s = await get<Snap>(`/v2/intelligence?offset=${offset}&limit=${eventsOpen ? PAGE : 1}`);
      setSnap(s); setError(null); setLastOk(Date.now());
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { busy.current = false; }
  }, [offset, eventsOpen]);

  useEffect(() => { void load(); const t = window.setInterval(() => void load(), REFRESH_MS); return () => window.clearInterval(t); }, [load]);

  if (!snap) return error ? <div className="banner critical"><b>Intelligence niet bereikbaar</b><span>{error}</span></div> : <div className="faint">Intelligence laden…</div>;

  const stale = !!error;
  const ev = snap.events;
  return (
    <div className="stack">
      <div className="row-in" style={{ gap: 10, alignItems: 'center' }}>
        {stale ? <SeverityChip s="warn" label="verouderd" /> : <SeverityChip s="ok" label="live" />}
        <span className="faint">Bijgewerkt {clock(snap.at)}{stale && lastOk ? ` · laatste verbinding ${Math.round((Date.now() - lastOk) / 1000)} s geleden` : ''} · alleen lezen</span>
      </div>
      {stale && <div className="banner warn"><b>Geen verbinding met de service</b><span>Dit is de laatst bekende stand. {error}</span></div>}
      {snap.degraded && <div className="banner warn"><b>Beperkt beschikbaar</b><span>{snap.degraded}</span></div>}
      {snap.config_error && <div className="banner critical"><b>NIE-instelling ongeldig</b><span>{snap.config_error}. Daarom staat alles uit; pas de instelling aan.</span></div>}
      {snap.unknown_flags?.length > 0 && <div className="banner warn"><b>Onbekende NIE-instelling</b><span>Genegeerd: {snap.unknown_flags.join(', ')}.</span></div>}
      {!snap.enabled && <div className="banner info"><b>NIE staat uit</b><span>Alle NIE-functies staan uit. Hieronder zie je alleen wat er al is opgeslagen; er wordt niets bijgehouden.</span></div>}

      <div className="card">
        <h3>Functies</h3>
        <div className="row-in" style={{ gap: 8, flexWrap: 'wrap' }}>
          {Object.entries(snap.flags).map(([k, v]) => <span key={k} className={'chip ' + (v ? 'ok' : 'idle')} title={k === 'network' ? 'Netwerk staat vast uit' : ''}>{FLAG_LABEL[k] ?? k}: {v ? 'aan' : 'uit'}</span>)}
        </div>
      </div>

      <div className="grid cols-4">
        <Kpi label="Geïndexeerde projecten" value={snap.cortex.available ? n(snap.cortex.projects.length) : 'onbekend'} sub={snap.cortex.available ? undefined : snap.cortex.reason} />
        <Kpi label="Geheugenitems" value={snap.memory.available ? n(snap.memory.total) : 'onbekend'} sub={snap.memory.available ? undefined : snap.memory.reason} />
        <Kpi label="Modellen in register" value={snap.nexus.available ? n(snap.nexus.models.length) : 'onbekend'} sub={snap.nexus.available ? undefined : snap.nexus.reason} />
        <Kpi label="NIE-gebeurtenissen" value={ev.available ? n(ev.total) : 'onbekend'} sub={ev.available ? undefined : ev.reason} />
      </div>

      <Fold title="Cortex" sub="index en codegraaf per project">
        {!snap.cortex.available ? <Unavailable m={snap.cortex} /> : snap.cortex.projects.length === 0 ? <div className="faint">Nog geen project geïndexeerd.</div> :
          <table className="t"><thead><tr><th>Project</th><th>Stand</th><th>Revisie</th><th>Bestanden</th><th>Symbolen</th><th>Verbanden</th><th>Gebouwd</th></tr></thead>
            <tbody>{snap.cortex.projects.map((p) => <tr key={p.project_id}>
              <td title={p.root}>{p.root.split(/[\\/]/).pop()}</td>
              <td>{p.state === 'live' ? <SeverityChip s="ok" label="actueel" /> : p.state === 'stale' ? <SeverityChip s="warn" label="verouderd" /> : <SeverityChip s="info" label="onbekend" />}</td>
              <td>{short(p.revision)}</td><td>{n(p.files)}</td><td>{n(p.symbols)}</td><td>{n(p.edges)}</td>
              <td>{p.age_hours == null ? 'onbekend' : `${p.age_hours} uur geleden`}</td></tr>)}</tbody></table>}
      </Fold>

      <Fold title="Geheugen" sub="aantallen per status">
        {!snap.memory.available ? <Unavailable m={snap.memory} /> : snap.memory.total === 0 ? <div className="faint">Het geheugen is leeg.</div> :
          <table className="t"><thead><tr><th>Status</th><th>Soorten</th></tr></thead>
            <tbody>{Object.entries(snap.memory.by_status).map(([st, kinds]) => <tr key={st}><td>{st}</td>
              <td>{Object.entries(kinds).map(([k, c]) => `${k}: ${c}`).join(' · ')}</td></tr>)}</tbody></table>}
        {snap.memory.available && <div className="faint">Auditregels: {n(snap.memory.audit_entries)}</div>}
      </Fold>

      <Fold title="Nexus" sub="modelregister en keuzes">
        {!snap.nexus.available ? <Unavailable m={snap.nexus} /> : <>
          <div className="faint">Modelkeuzes: {snap.nexus.decisions == null ? `onbekend — ${snap.nexus.decisions_reason ?? 'niet vastgelegd'}` : n(snap.nexus.decisions)}</div>
          {snap.nexus.models.length === 0 ? <div className="faint">Nog geen modellen geregistreerd.</div> :
            <table className="t"><thead><tr><th>Model</th><th>Bron</th><th>Keuring</th><th>Getest</th></tr></thead>
              <tbody>{snap.nexus.models.map((m) => <tr key={m.model_config_id}><td>{m.model}</td><td>{m.provider}</td>
                <td>{m.status === 'ok' ? <SeverityChip s="ok" label="gekeurd" /> : m.status === 'warn' ? <SeverityChip s="warn" label="met waarschuwing" /> : <SeverityChip s="info" label={m.status} />}</td>
                <td>{m.tested_at ? m.tested_at.slice(0, 16).replace('T', ' ') : 'niet getest'}</td></tr>)}</tbody></table>}
        </>}
      </Fold>

      <Fold title="Evolution" sub="beleid en voorstellen (alleen lezen)">
        {!snap.evolution.available ? <Unavailable m={snap.evolution} /> : <div className="stack">
          <div>Huidig beleid: <code>{short(snap.evolution.current)}</code> sinds {snap.evolution.since?.slice(0, 16).replace('T', ' ')}</div>
          <div className="faint">Vorige versie: {snap.evolution.previous ? <code>{short(snap.evolution.previous)}</code> : 'geen'} · versies: {n(snap.evolution.versions)} · open voorstellen: {n(snap.evolution.proposals)}</div>
          <div className="faint">Goedkeuren en terugzetten staan onder Beheer.</div>
        </div>}
      </Fold>

      <Fold title="Gebeurtenissen" sub="nieuwste eerst, per pagina geladen" onOpen={() => setEventsOpen(true)}>
        {!ev.available ? <Unavailable m={ev} /> : <>
          <div className="faint">{Object.entries(ev.kinds).map(([k, c]) => `${k}: ${c}`).join(' · ') || 'geen'}</div>
          {eventsOpen && <table className="t"><thead><tr><th>Tijd</th><th>Soort</th><th>Run</th></tr></thead>
            <tbody>{ev.items.map((x) => <tr key={x.event_id} title={JSON.stringify(x.body).slice(0, 600)}><td>{x.occurred_at.slice(0, 19).replace('T', ' ')}</td><td>{x.kind}</td><td>{x.run_id ?? '—'}</td></tr>)}</tbody></table>}
          {eventsOpen && ev.total > PAGE && <div className="row-in" style={{ gap: 8 }}>
            <button className="btn small" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>← Nieuwer</button>
            <span className="faint">{offset + 1}–{Math.min(offset + PAGE, ev.total)} van {n(ev.total)}</span>
            <button className="btn small" disabled={offset + PAGE >= ev.total} onClick={() => setOffset(offset + PAGE)}>Ouder →</button>
          </div>}
        </>}
      </Fold>
      <IntelligenceAdmin />
    </div>
  );
}
