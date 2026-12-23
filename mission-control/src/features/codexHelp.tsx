import { useEffect, useRef, useState } from 'react';
import { get, post } from '../lib/api';
import type { Draft, HelperRow } from '../lib/ops';
import { ApiAccount, ApiFacts } from './ApiAccount';
import { Field, Toggle } from './form';

export type Repair = 'advies' | 'projectmap' | 'volledig';
type Codex = Draft['codex'];

/** What the helper may do when a session is stuck. Same three modes as the V1.1 app. */
export const REPAIR: { key: Repair; label: string; hint: string }[] = [
  { key: 'advies', label: 'Alleen advies', hint: 'De hulp mag de projectmap alleen lezen.' },
  { key: 'projectmap', label: 'In de projectmap', hint: 'De hulp mag lezen en controles draaien, alleen in de projectmap.' },
  { key: 'volledig', label: 'Volledige toegang', hint: 'De hulp werkt zonder vragen, met toegang tot heel deze pc en internet. Alleen voor een pc die je vertrouwt.' },
];

const STATE: Record<string, { text: string; cls: string }> = {
  verbonden: { text: 'Verbonden', cls: 'ok' }, inloggen: { text: 'Niet ingelogd', cls: 'warn' }, verlopen: { text: 'Login verlopen', cls: 'warn' },
  niet_geinstalleerd: { text: 'Niet geïnstalleerd', cls: '' }, later: { text: 'Komt later', cls: '' },
};

const age = (unix?: number) => { if (!unix) return ''; const m = Math.round((Date.now() / 1000 - unix) / 60);
  return m < 1 ? 'zojuist' : m < 60 ? `${m} min geleden` : m < 1440 ? `${Math.round(m / 60)} uur geleden` : `${Math.round(m / 1440)} dag(en) geleden`; };
const day = (s?: string) => { const d = s ? new Date(s) : null; return d && !isNaN(+d) ? d.toLocaleDateString('nl-NL', { day: 'numeric', month: 'short', year: 'numeric' }) : ''; };
const when = (unix?: number | null) => { if (!unix) return 'onbekend'; const d = new Date(unix * 1000); const today = new Date().toDateString() === d.toDateString();
  return d.toLocaleString('nl-NL', today ? { hour: '2-digit', minute: '2-digit' } : { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }); };
const windowName = (w: { kind: string; minutes?: number | null; label?: string }) => w.label ? w.label : w.minutes === 300 ? '5 uur' : w.minutes === 10080 ? 'Week' : w.minutes ? `${Math.round(w.minutes / 60)} uur` : (w.kind === 'primary' ? 'Kort venster' : 'Lang venster');

/** Everything known about one linked account: who, workspace, plan, valid until, and every limit window with its reset. */
function AccountFacts({ r }: { r: HelperRow }) {
  const a = r.account; if (!a) return null;
  const facts = [a.email, a.plan, a.workspace && `werkruimte ${a.workspace}`, a.until && `geldig tot ${day(a.until)}`, a.tier && `limietniveau ${a.tier}`].filter(Boolean);
  return (
    <div className="facts">
      <small className="acct">{facts.join(' · ')}</small>
      {r.limits?.windows?.length ? <div className="limits">
        {r.limits.windows.map((w) => (
          <span key={w.kind} className="limit" title={`Reset ${when(w.reset)}`}>
            <span>{windowName(w)}: <b>{Math.round(w.remaining)}% over</b> · reset {when(w.reset)}</span>
            <span className="bar"><i style={{ width: `${Math.max(0, Math.min(100, w.remaining))}%` }} className={w.remaining <= 10 ? 'low' : ''} /></span>
          </span>))}
        {r.limits.balance && <span className="limit"><span>Extra tegoed: <b>{r.limits.balance}</b></span></span>}
        {r.limits.blocked && <span className="limit warn-text">Limiet bereikt: dit account kan nu niet helpen tot de reset.</span>}
        {r.limits.source === 'statusregel' && <small className="muted">Doorgegeven door Claude Code, {age(r.limits.checked)}. Wordt bijgewerkt telkens als Claude Code iets doet.</small>}
      </div> : r.kind === 'codex' ? <small className="muted">Limieten: niet uit te lezen (Codex gaf geen antwoord).</small>
        : <small className="muted">Limieten: nog niet bekend. {r.statusline ? 'Ze verschijnen zodra je Claude Code met dit account één vraag laat beantwoorden.' : 'De Night Shift-statusregel staat voor dit account nog niet in Claude Code.'}</small>}
    </div>
  );
}

/** The ordered helper ids from the row list (only the switched-on, runnable ones). */
const ladderOf = (rows: HelperRow[]) => rows.filter((r) => r.enabled && r.runnable).map((r) => r.id);

/** "Als een sessie vastzit": on/off, what the helper may do, and the helpers in the owner's order.
 *  Used on Settings (default for new runs) and on New run (this run only). */
export function HelpLadder({ codex, onChange, rows, onRows, scope }: {
  codex: Codex; onChange: (c: Codex) => void; rows: HelperRow[]; onRows: (r: HelperRow[]) => void;
  usage?: string | null; scope: 'standaard' | 'run';
}) {
  const [note, setNote] = useState<string | null>(null);
  const repair = (codex.repair ?? 'advies') as Repair;
  const writes = codex.writer === 'hulp' && repair !== 'advies';
  const set = (p: Partial<Codex>) => onChange({ ...codex, ...p });
  const apply = (next: HelperRow[]) => { onRows(next); set({ helpers: ladderOf(next) }); };
  const move = (i: number, d: number) => { const n = [...rows]; const j = i + d; if (j < 0 || j >= n.length) return; [n[i], n[j]] = [n[j], n[i]]; apply(n); };
  const flip = (i: number, on: boolean) => apply(rows.map((r, k) => (k === i ? { ...r, enabled: on } : r)));
  const order = ladderOf(rows).map((id) => rows.find((r) => r.id === id)?.label ?? id);
  const [busy, setBusy] = useState(false);
  const watch = useRef<number | null>(null);
  useEffect(() => () => { if (watch.current) window.clearInterval(watch.current); }, []);
  /** Fresh state and account per helper; the owner's order and on/off choices stay as they are on screen. */
  const refresh = async () => {
    setBusy(true);
    try {
      const fresh = (await get<{ helpers: HelperRow[] }>('/v2/helpers?refresh=1')).helpers;
      const byId = new Map(fresh.map((r) => [r.id, r]));
      onRows(rows.map((r) => { const f = byId.get(r.id); return f ? { ...f, enabled: r.enabled } : r; }));
      return byId;
    } catch (e) { setNote(String(e instanceof Error ? e.message : e)); return null; } finally { setBusy(false); }
  };
  const err = (e: unknown) => setNote(String(e instanceof Error ? e.message : e));
  const login = async (id: string) => {
    try { setNote((await post<{ message: string }>('/v2/helpers/login', { id })).message); } catch (e) { err(e); return; }
    if (watch.current) window.clearInterval(watch.current);
    let tries = 0;
    watch.current = window.setInterval(async () => {
      tries += 1; const m = await refresh();
      if (m?.get(id)?.state === 'verbonden' || tries > 45) { if (watch.current) window.clearInterval(watch.current); watch.current = null; if (m?.get(id)?.state === 'verbonden') setNote(`${m.get(id)?.label} is gekoppeld.`); }
    }, 4000);
  };
  const [kind, setKind] = useState<'codex' | 'claude' | 'api'>('codex');
  const [editing, setEditing] = useState<string | null>(null);
  const [testing, setTesting] = useState<string | null>(null);
  const test = async (r: HelperRow) => {
    setTesting(r.id); setNote(`${r.label} wordt getest…`);
    try { const x = await post<{ message: string }>('/v2/helpers/api/test', { id: r.id }); await refresh(); setNote(x.message); } catch (e) { err(e); } finally { setTesting(null); }
  };
  const [name, setName] = useState('');
  /** Server rows after add/remove: keep the on-screen order and on/off, append new accounts, drop removed ones. */
  const merge = (fresh: HelperRow[]) => {
    const byId = new Map(fresh.map((r) => [r.id, r]));
    const kept = rows.filter((r) => byId.has(r.id)).map((r) => ({ ...byId.get(r.id)!, enabled: r.enabled }));
    const added = fresh.filter((r) => !rows.some((x) => x.id === r.id));
    const later = kept.filter((r) => !r.runnable); const run = kept.filter((r) => r.runnable);
    apply([...run, ...added.filter((r) => r.runnable), ...later, ...added.filter((r) => !r.runnable)]);
  };
  const add = async () => {
    try { const x = await post<{ helpers: HelperRow[]; message: string }>('/v2/helpers/add', { kind, name }); merge(x.helpers); setName(''); setNote(x.message); } catch (e) { err(e); }
  };
  const remove = async (r: HelperRow) => {
    if (!confirm(`Account "${r.label}" verwijderen? ${r.kind === 'api' ? 'De sleutel en de verbruiksteller' : 'De login van dit account'} op deze pc ${r.kind === 'api' ? 'worden' : 'wordt'} ook gewist.`)) return;
    try { const x = await post<{ helpers: HelperRow[]; message: string }>('/v2/helpers/remove', { id: r.id }); merge(x.helpers); setNote(x.message); } catch (e) { err(e); }
  };
  const logout = async (r: HelperRow) => {
    const extra = r.id === 'claude' ? '\n\nLet op: dit logt Claude Code op deze hele pc uit, ook in je eigen Claude Code-sessies.' : '';
    if (r.kind === 'api' && !confirm(`De API-sleutel van ${r.label} van deze pc wissen?`)) return;
    if (r.kind !== 'api' && !confirm(`${r.label} ontkoppelen (${r.account?.email || 'dit account'})?${extra}`)) return;
    try { const x = await post<{ helpers: HelperRow[]; message: string }>('/v2/helpers/logout', { id: r.id }); setNote(x.message); await refresh(); } catch (e) { err(e); }
  };

  return (
    <div className="stack">
      <Toggle label="Hulp van buitenaf mag bijspringen" checked={codex.enabled} onChange={(v) => set({ enabled: v })}
        hint="Alleen als het lokale model vastzit. Night Shift controleert het resultaat altijd zelf: eindtests, browsercontrole en terugdraaien als het slechter wordt." />
      {codex.enabled && <>
        <div className="flow">
          <span>Lokaal model</span>
          {order.length ? order.map((l) => <span key={l}><b aria-hidden="true">→</b>{l}</span>) : <span className="muted">→ geen hulp aangezet</span>}
        </div>

        <div className="flabel">Wie schrijft de code</div>
        <div className="seg" role="radiogroup" aria-label="Wie schrijft de code">
          <button type="button" role="radio" aria-checked={!writes} className={writes ? '' : 'on'} onClick={() => set({ writer: 'lokaal' })}>Het lokale model</button>
          <button type="button" role="radio" aria-checked={writes} className={writes ? 'on' : ''} disabled={repair === 'advies'} title={repair === 'advies' ? 'Kan niet bij Alleen advies' : undefined} onClick={() => set({ writer: 'hulp' })}>De hulp repareert zelf</button>
        </div>
        <div className="small muted">{writes ? 'De hulp past zelf bestanden aan als een sessie vastzit. Kost meer tegoed.' : 'De hulp zoekt het uit en geeft een werkbrief met feiten, regels en valkuilen. Het lokale model schrijft de code.'}</div>

        <div className="flabel">Wat mag de hulp</div>
        <div className="seg" role="radiogroup" aria-label="Wat mag de hulp">
          {REPAIR.map((r) => <button key={r.key} type="button" role="radio" aria-checked={repair === r.key} className={repair === r.key ? 'on' : ''} onClick={() => set({ repair: r.key })}>{r.label}</button>)}
        </div>
        <div className="small muted">{REPAIR.find((r) => r.key === repair)?.hint}</div>

        <div className="row-in" style={{ marginTop: 6, justifyContent: 'space-between' }}>
          <span className="flabel">Volgorde {scope === 'run' ? 'voor deze run' : ''} · bovenaan eerst</span>
          <button type="button" className="btn ghost" onClick={() => void refresh()} disabled={busy}>{busy ? 'Bezig…' : 'Vernieuwen'}</button>
        </div>
        <div className="helpers">
          {rows.map((r, i) => (
            <div key={r.id} className={'helper' + (r.runnable ? '' : ' off')}>
              <span className="order">
                <button type="button" className="btn ghost tiny" aria-label={`${r.label} omhoog`} onClick={() => move(i, -1)} disabled={i === 0}>▲</button>
                <button type="button" className="btn ghost tiny" aria-label={`${r.label} omlaag`} onClick={() => move(i, 1)} disabled={i === rows.length - 1}>▼</button>
              </span>
              <input type="checkbox" aria-label={`${r.label} mag helpen`} checked={r.enabled && r.runnable} disabled={!r.runnable} onChange={(e) => flip(i, e.target.checked)} />
              <span className="who"><b>{r.label}</b>
                {r.kind === 'api' ? <ApiFacts r={r} repair={writes ? repair : 'advies'} /> : <AccountFacts r={r} />}
                {!r.account && r.kind !== 'api' && <small>{r.cost}</small>}
                {r.same_as && <small className="warn-text">Zelfde account als {r.same_as}: ze delen één limiet. Ontkoppel en log in met een ander account.</small>}</span>
              <span className={'chip ' + (STATE[r.state]?.cls ?? '')} title={r.note}>{r.kind === 'api' ? (r.state === 'verbonden' ? 'Sleutel opgeslagen' : 'Geen sleutel') : STATE[r.state]?.text ?? r.state}</span>
              <span className="acts">
                {r.kind === 'api' ? <>
                  {r.state === 'verbonden' && <button type="button" className="btn ghost" disabled={testing === r.id} onClick={() => void test(r)}>Testen</button>}
                  {scope === 'standaard' && <button type="button" className="btn ghost" onClick={() => setEditing(editing === r.id ? null : r.id)}>Wijzigen</button>}
                  {r.state === 'verbonden' && scope === 'standaard' && <button type="button" className="btn ghost" onClick={() => void logout(r)}>Sleutel wissen</button>}
                </> : r.state === 'inloggen' || r.state === 'verlopen' ? <button type="button" className="btn" onClick={() => login(r.id)}>Inloggen</button>
                  : r.state === 'verbonden' && r.runnable ? <button type="button" className="btn ghost" onClick={() => logout(r)}>Ontkoppelen</button> : null}
                {r.removable && <button type="button" className="btn ghost danger-text" aria-label={`${r.label} verwijderen`} title="Account verwijderen" onClick={() => remove(r)}>✕</button>}
              </span>
              {editing === r.id && scope === 'standaard' && <ApiAccount row={r} onCancel={() => setEditing(null)} onDone={(x) => { merge(x.helpers); setEditing(null); setNote(x.message); }} />}
            </div>
          ))}
        </div>
        {scope === 'standaard' && <div className="addacct">
          <span className="flabel">Account toevoegen</span>
          <div className="row-in">
            <select value={kind} onChange={(e) => setKind(e.target.value as 'codex' | 'claude' | 'api')} aria-label="Soort account">
              <option value="codex">ChatGPT (Codex)</option><option value="claude">Claude (Claude Code)</option><option value="api">OpenAI-compatibele API</option>
            </select>
            {kind !== 'api' && <><input value={name} maxLength={40} placeholder={kind === 'codex' ? 'Naam, bijv. ChatGPT werk 2' : 'Naam, bijv. Claude van Sam'} aria-label="Naam van het account" onChange={(e) => setName(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') void add(); }} />
            <button type="button" className="btn" onClick={() => void add()}>Toevoegen</button></>}
          </div>
          {kind === 'api' && <ApiAccount key={rows.length} onDone={(x) => { merge(x.helpers); setNote(x.message); }} />}
          <span className="small muted">{kind === 'api' ? 'Voor OpenAI, DeepSeek, OpenRouter of een eigen server. Betaald per verzoek. Na toevoegen: Testen, aanvinken en onderaan Opslaan.' : 'Elk account krijgt een eigen login op deze pc. Na toevoegen: Inloggen, dan aanvinken.'}</span>
        </div>}
        {note && <div className="small muted">{note}</div>}
        <div className="small muted">De volgende hulp neemt het over als de vorige aan zijn limiet zit, niet is ingelogd, zijn beurten op heeft of een beurt niets oplevert. Een API springt pas bij als alle aangevinkte Codex-accounts op zijn.</div>
      </>}
    </div>
  );
}

/** Less-used knobs of the helper, folded away. */
export function HelpDetails({ codex, onChange }: { codex: Codex; onChange: (c: Codex) => void }) {
  const set = (p: Partial<Codex>) => onChange({ ...codex, ...p });
  return (
    <div className="stack">
      <div className="grid2">
        <Field label="Beurten per hulp per sessie" hint="Daarna is de volgende hulp aan de beurt.">
          <input type="number" min={1} max={10} value={codex.max_runs} onChange={(e) => set({ max_runs: e.target.value })} />
        </Field>
        <Field label="Werkorders per sessie" hint="Korte opdrachten van Codex die het lokale model uitvoert.">
          <input type="number" min={1} max={200} value={codex.workorder_max} onChange={(e) => set({ workorder_max: e.target.value })} />
        </Field>
      </div>
      <Toggle label="Werkorder per cyclus: Codex kiest bestanden en stappen, het lokale model voert uit" checked={codex.workorder} onChange={(v) => set({ workorder: v })} />
      <Toggle label="Werkorder één keer hergebruiken als de vorige cyclus criteria opleverde (spaart Codex-tegoed; de coderegels zijn altijd vers)" checked={codex.workorder_reuse !== false} onChange={(v) => set({ workorder_reuse: v })} />
      <Toggle label="Advies bij de start van een sessie als er geen werkorder of ontwerpbrief is" checked={codex.proactive} onChange={(v) => set({ proactive: v })} />
    </div>
  );
}
