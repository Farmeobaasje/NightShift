import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { get, post } from '../lib/api';
import { SeverityChip } from './ui';

/** U02: the owner manages memory, model pins and policy. Every check is server-side; this screen only asks.
 *  One click = one request_id; destructive and promotion actions need a second, explicit confirm. */

type Mem = { record_id: string; project_id: string; type: string; status: string; updated: string; version: number; title: string; source: string };
type MemPage = { available: boolean; reason?: string; total: number; offset?: number; items: Mem[] };
type MemDetail = { project_id: string; record: Record<string, unknown> & { version?: number; content?: string; status?: string }; audit: { actor: string; transition: string; reason: string | null; at: string }[] };
type Explain = { task: string; pinned: string | null; note: string; models: { model_config_id: string; model: string; provider: string; status: string; eligible: boolean; pinned: boolean; reasons: string[] }[] };
type Proposal = { proposal_hash: string; base: string; diff: Record<string, [unknown, unknown]>; rationale: string; evidence: string[]; risk: string; expected_effect: string; rollback_target: string; created_at: string };
type Policy = { available: boolean; reason?: string; current?: string; previous?: string | null; policy?: Record<string, unknown>; mode: string; proposals: Proposal[] };
type Audit = { total: number; items: { at: string; action: string; target: string; revision: unknown; result: string; error: string | null }[] };

const PAGE = 50;
const rid = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`);
const short = (h?: string | null) => (h ? h.replace(/^sha256:/, '').slice(0, 12) : '—');
const MODE_LABEL: Record<string, string> = { off: 'Uit', observer: 'Alleen waarnemen', advisor: 'Adviseren (voorstellen, nooit zelf toepassen)' };

function Section({ title, sub, children }: { title: string; sub: string; children: ReactNode }) {
  return <details className="card section fold"><summary><span><b>{title}</b> <span className="faint">{sub}</span></span></summary><div className="stack">{children}</div></details>;
}

/** Second step for destructive or promotion actions. Escape cancels; the confirm button gets focus. */
function Confirm({ text, label, busy, onYes, onNo }: { text: ReactNode; label: string; busy: boolean; onYes: () => void; onNo: () => void }) {
  return (
    <div className="banner warn" role="alertdialog" aria-label={label} onKeyDown={(e) => { if (e.key === 'Escape') onNo(); }}>
      <b>Weet je het zeker?</b><span>{text}</span>
      <span className="row-in" style={{ gap: 8 }}>
        <button className="btn small" autoFocus disabled={busy} onClick={onYes}>{label}</button>
        <button className="btn ghost small" disabled={busy} onClick={onNo}>Annuleren</button>
      </span>
    </div>
  );
}

export function IntelligenceAdmin() {
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const act = async (path: string, body: Record<string, unknown>, ok: string, after: () => void) => {
    if (busy) return;                                   // client guard; the server de-duplicates by request_id too
    setBusy(true); setMsg(null);
    try { const r = await post<{ duplicate?: boolean }>(path, { ...body, request_id: rid() }); setMsg({ ok: true, text: r.duplicate ? 'Was al gedaan.' : ok }); }
    catch (e) { setMsg({ ok: false, text: e instanceof Error ? e.message : String(e) }); }
    finally { setBusy(false); after(); }
  };
  return (
    <div className="stack">
      <h3 style={{ margin: '8px 0 0' }}>Beheer</h3>
      {msg && <div className={'banner ' + (msg.ok ? 'info' : 'critical')} role="status"><span>{msg.text}</span></div>}
      <MemoryAdmin act={act} busy={busy} />
      <ModelAdmin act={act} busy={busy} />
      <PolicyAdmin act={act} busy={busy} />
      <AuditView version={busy ? 0 : 1} />
    </div>
  );
}

type Act = (path: string, body: Record<string, unknown>, ok: string, after: () => void) => Promise<void>;

function MemoryAdmin({ act, busy }: { act: Act; busy: boolean }) {
  const [status, setStatus] = useState(''); const [type, setType] = useState(''); const [q, setQ] = useState(''); const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<MemPage | null>(null); const [sel, setSel] = useState<string | null>(null); const [detail, setDetail] = useState<MemDetail | null>(null);
  const [ask, setAsk] = useState(false); const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => {
    const p = new URLSearchParams({ offset: String(offset), limit: String(PAGE) }); if (status) p.set('status', status); if (type) p.set('type', type); if (q) p.set('q', q);
    void get<MemPage>(`/v2/intelligence/memory?${p}`).then((x) => { setPage(x); setErr(null); }).catch((e) => setErr(String(e)));
  }, [status, type, q, offset]);
  useEffect(load, [load]);
  useEffect(() => { setAsk(false); if (!sel) { setDetail(null); return; } void get<MemDetail>(`/v2/intelligence/memory/${encodeURIComponent(sel)}`).then(setDetail).catch(() => setDetail(null)); }, [sel]);
  const reload = () => { load(); const s = sel; setSel(null); window.setTimeout(() => setSel(s), 0); };
  const v = detail?.record.version ?? 1;
  return (
    <Section title="Geheugen beheren" sub="filteren, bewijs bekijken, intrekken of wissen">
      <div className="row-in" style={{ gap: 8, flexWrap: 'wrap' }}>
        <label>Status <select value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}>
          <option value="">alle</option>{['proposed', 'verified', 'stale', 'rejected'].map((s) => <option key={s}>{s}</option>)}</select></label>
        <label>Soort <select value={type} onChange={(e) => { setType(e.target.value); setOffset(0); }}>
          <option value="">alle</option>{['fact', 'decision', 'requirement', 'preference', 'failure', 'feedback'].map((s) => <option key={s}>{s}</option>)}</select></label>
        <label>Zoeken <input value={q} maxLength={80} onChange={(e) => { setQ(e.target.value); setOffset(0); }} /></label>
      </div>
      {err && <div className="banner critical"><span>{err}</span></div>}
      {page && !page.available ? <div className="faint">Onbekend — {page.reason}.</div> : page && <>
        <table className="t"><thead><tr><th>Titel</th><th>Soort</th><th>Status</th><th>Bron</th><th>Bijgewerkt</th></tr></thead>
          <tbody>{page.items.map((m) => <tr key={m.record_id} className={'click' + (sel === m.record_id ? ' sel' : '')} tabIndex={0}
            onClick={() => setSel(m.record_id)} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSel(m.record_id); } }}>
            <td>{m.title || m.record_id}</td><td>{m.type}</td><td>{m.status}</td><td>{m.source}</td><td>{m.updated.slice(0, 16).replace('T', ' ')}</td></tr>)}</tbody></table>
        <div className="row-in" style={{ gap: 8 }}>
          <button className="btn small" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>← Vorige</button>
          <span className="faint">{page.total ? `${offset + 1}–${Math.min(offset + PAGE, page.total)} van ${page.total}` : 'geen items'}</span>
          <button className="btn small" disabled={offset + PAGE >= page.total} onClick={() => setOffset(offset + PAGE)}>Volgende →</button>
        </div></>}
      {detail && sel && <div className="card">
        <div><b>{String(detail.record.title || sel)}</b> <span className="faint">versie {v} · {String(detail.record.status)}</span></div>
        <div style={{ whiteSpace: 'pre-wrap', margin: '6px 0' }}>{String(detail.record.content ?? '')}</div>
        <div className="faint">Bewijs: {Array.isArray(detail.record.evidence_refs) && detail.record.evidence_refs.length ? (detail.record.evidence_refs as string[]).join(', ') : 'geen'}</div>
        <div className="faint">Geschiedenis: {detail.audit.map((a) => `${a.at.slice(0, 16).replace('T', ' ')} ${a.actor} → ${a.transition}`).join(' · ')}</div>
        <div className="row-in" style={{ gap: 8, marginTop: 8 }}>
          <button className="btn small" disabled={busy || !['proposed', 'verified'].includes(String(detail.record.status))}
            onClick={() => void act('/v2/intelligence/memory/invalidate', { record_id: sel, expected: v }, 'Ingetrokken: telt niet meer mee, blijft zichtbaar in de geschiedenis.', reload)}>Intrekken</button>
          <button className="btn small" disabled={busy} onClick={() => setAsk(true)}>Wissen…</button>
        </div>
        {ask && <Confirm label="Ja, definitief wissen" busy={busy} onNo={() => setAsk(false)}
          text={<>Dit wist “{String(detail.record.title || sel)}” definitief. De inhoud is daarna weg; alleen wie, wanneer en waarom blijft bewaard.</>}
          onYes={() => void act('/v2/intelligence/memory/delete', { record_id: sel, expected: v, confirm: sel }, 'Gewist.', () => { setSel(null); load(); })} />}
      </div>}
    </Section>
  );
}

function ModelAdmin({ act, busy }: { act: Act; busy: boolean }) {
  const [task, setTask] = useState('code'); const [ex, setEx] = useState<Explain | null>(null);
  const load = useCallback(() => void get<Explain>(`/v2/intelligence/models?task=${task}`).then(setEx).catch(() => setEx(null)), [task]);
  useEffect(load, [load]);
  return (
    <Section title="Modelkeuze" sub="uitleg en vastzetten per taaksoort">
      <label>Taaksoort <select value={task} onChange={(e) => setTask(e.target.value)}>{['code', 'review', 'vision', 'plan', 'default'].map((t) => <option key={t}>{t}</option>)}</select></label>
      {ex && <>
        <div className="faint">{ex.note}. Vastgezet: {ex.pinned ?? 'geen'}.</div>
        {ex.models.length === 0 ? <div className="faint">Nog geen modellen in het register.</div> :
          <table className="t"><thead><tr><th>Model</th><th>Geschikt</th><th>Waarom</th><th></th></tr></thead>
            <tbody>{ex.models.map((m) => <tr key={m.model_config_id}><td>{m.model} <span className="faint">{m.provider}</span></td>
              <td>{m.eligible ? <SeverityChip s="ok" label="ja" /> : <SeverityChip s="warn" label="nee" />}</td>
              <td>{m.reasons.join(', ') || '—'}</td>
              <td>{m.pinned
                ? <button className="btn small" disabled={busy} onClick={() => void act('/v2/intelligence/models/pin', { task, model_config_id: null, expected: String(ex.pinned) }, 'Vastzetting opgeheven.', load)}>Losmaken</button>
                : <button className="btn small" disabled={busy || !m.eligible} onClick={() => void act('/v2/intelligence/models/pin', { task, model_config_id: m.model_config_id, expected: String(ex.pinned) }, 'Vastgezet.', load)}>Vastzetten</button>}</td></tr>)}</tbody></table>}
      </>}
    </Section>
  );
}

function PolicyAdmin({ act, busy }: { act: Act; busy: boolean }) {
  const [p, setP] = useState<Policy | null>(null); const [ask, setAsk] = useState<string | null>(null); const [mode, setMode] = useState('off');
  const load = useCallback(() => void get<Policy>('/v2/intelligence/policy').then((x) => { setP(x); setMode(x.mode); }).catch(() => setP(null)), []);
  useEffect(load, [load]);
  const exportBundle = async () => {
    const r = await get<{ bundle: string }>('/v2/intelligence/export');
    const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([r.bundle], { type: 'application/json' })); a.download = 'nie-beleid.json'; a.click(); URL.revokeObjectURL(a.href);
  };
  if (!p) return <Section title="Beleid" sub="stand, voorstellen en terugzetten"><div className="faint">Laden…</div></Section>;
  return (
    <Section title="Beleid" sub="stand, voorstellen en terugzetten">
      <div className="row-in" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <label>Stand <select value={mode} onChange={(e) => setMode(e.target.value)}>{Object.entries(MODE_LABEL).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        <button className="btn small" disabled={busy || mode === p.mode} onClick={() => void act('/v2/intelligence/policy/mode', { mode, expected: p.mode }, 'Stand opgeslagen.', load)}>Opslaan</button>
        {p.available && <button className="btn ghost small" onClick={() => void exportBundle()}>Exporteren</button>}
      </div>
      {!p.available ? <div className="faint">Onbekend — {p.reason}.</div> : <>
        <div>Huidig beleid <code>{short(p.current)}</code>{p.previous && <> · vorige <code>{short(p.previous)}</code>{' '}
          <button className="btn small" disabled={busy} onClick={() => setAsk('rollback')}>Terugzetten…</button></>}</div>
        {ask === 'rollback' && <Confirm label="Ja, terugzetten" busy={busy} onNo={() => setAsk(null)} text={<>Het beleid gaat terug naar <code>{short(p.previous)}</code>. Lopende runs houden hun eigen kopie.</>}
          onYes={() => void act('/v2/intelligence/policy/rollback', { expected: p.current, confirm: (p.previous ?? '').slice(0, 19) }, 'Teruggezet.', () => { setAsk(null); load(); })} />}
        {p.proposals.length === 0 ? <div className="faint">Geen open voorstellen.</div> : p.proposals.map((x) => <div key={x.proposal_hash} className="card">
          <div><b>Voorstel {short(x.proposal_hash)}</b> <span className="faint">{x.created_at?.slice(0, 16).replace('T', ' ')}</span></div>
          <table className="t"><thead><tr><th>Instelling</th><th>Nu</th><th>Wordt</th></tr></thead>
            <tbody>{Object.entries(x.diff || {}).map(([k, [a, b]]) => <tr key={k}><td>{k}</td><td>{String(a)}</td><td>{String(b)}</td></tr>)}</tbody></table>
          <div>Waarom: {x.rationale}</div>
          <div className="faint">Bewijs: {(x.evidence || []).join(', ') || 'geen'} · Risico: {x.risk} · Verwacht: {x.expected_effect}</div>
          <div className="faint">Terugzetpunt: <code>{short(x.rollback_target)}</code>{x.base !== p.current && <> · <span className="crit-text">verouderd: gemaakt op een ander beleid</span></>}</div>
          <button className="btn small" disabled={busy || x.base !== p.current} onClick={() => setAsk(x.proposal_hash)}>Goedkeuren…</button>
          {ask === x.proposal_hash && <Confirm label="Ja, goedkeuren en toepassen" busy={busy} onNo={() => setAsk(null)}
            text={<>Dit verandert {Object.keys(x.diff || {}).length} instelling(en) voor volgende runs. Terugzetten kan naar <code>{short(x.rollback_target)}</code>.</>}
            onYes={() => void act('/v2/intelligence/policy/apply', { proposal_hash: x.proposal_hash, expected: p.current, confirm: x.proposal_hash.slice(0, 19) }, 'Goedgekeurd en toegepast.', () => { setAsk(null); load(); })} />}
        </div>)}
      </>}
    </Section>
  );
}

function AuditView({ version }: { version: number }) {
  const [a, setA] = useState<Audit | null>(null); const [offset, setOffset] = useState(0);
  useEffect(() => { void get<Audit>(`/v2/intelligence/audit?offset=${offset}&limit=${PAGE}`).then(setA).catch(() => setA(null)); }, [offset, version]);
  return (
    <Section title="Auditlog" sub="wie deed wat, wanneer, op welke versie">
      {!a || a.total === 0 ? <div className="faint">Nog geen acties.</div> : <>
        <table className="t"><thead><tr><th>Tijd</th><th>Actie</th><th>Doel</th><th>Versie</th><th>Uitslag</th></tr></thead>
          <tbody>{a.items.map((x, i) => <tr key={i}><td>{x.at.slice(0, 19).replace('T', ' ')}</td><td>{x.action}</td><td>{x.target}</td><td>{x.revision == null ? '—' : String(x.revision).slice(0, 19)}</td>
            <td>{x.result === 'ok' ? <SeverityChip s="ok" label="gedaan" /> : <span title={x.error ?? ''}><SeverityChip s="warn" label="geweigerd" /></span>}</td></tr>)}</tbody></table>
        {a.total > PAGE && <div className="row-in" style={{ gap: 8 }}>
          <button className="btn small" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>← Nieuwer</button>
          <button className="btn small" disabled={offset + PAGE >= a.total} onClick={() => setOffset(offset + PAGE)}>Ouder →</button></div>}
      </>}
    </Section>
  );
}
