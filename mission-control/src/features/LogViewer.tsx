import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { ApiError, get } from '../lib/api';
import { classify, display, KINDS, type Kind } from '../lib/logKind';
import { t } from '../lib/taal';

/* 16-12 owner: "net zo goed als de Verkenner van Windows". The whole log in columns (tijd, soort, cyclus, bericht), filters per
   soort with counts, cycle choice, search with highlight, newest first or last, follow, jump between errors, a details pane,
   copy and save. Only the visible rows are drawn, so 2 MB of log stays smooth. */

interface Row { n: number; time: number; stamp: string; kind: Kind; cycle: number | null; msg: string }
const LINE = /^\[(\d{4}-\d\d-\d\dT[\d:.]+(?:[+-]\d\d:\d\d|Z)?)\]\s?(.*)$/;
const CYCLE = /\b(?:Cyclus|Cycle)\s+0*(\d+)/i;
const ROW_H = 26;

function parse(text: string, from: number): Row[] {
  const out: Row[] = []; let n = from;
  for (const raw of text.replace(/\r/g, '').split('\n')) {
    if (!raw.trim()) continue;
    const m = LINE.exec(raw); const msg = m ? m[2] : raw; const time = m ? Date.parse(m[1]) : NaN;
    const c = CYCLE.exec(msg);
    out.push({ n: ++n, time, stamp: m ? m[1] : '', kind: classify(msg), cycle: c ? Number(c[1]) : null, msg });
  }
  // a line without its own cycle belongs to the last cycle mentioned before it
  let last: number | null = null;
  for (const r of out) { if (r.cycle != null) last = r.cycle; else if (last != null) r.cycle = last; }
  return out;
}
// 18-12 owner: "een Clear knop waarbij we alleen nieuwe logs zien". Only the view starts after this point; the log itself is never touched.
// Line numbers shift when an old log is loaded in part, so the point is a time plus how many lines of that same second were there.
interface Cleared { time: number; same: number }
const clearKey = (run: string) => `ns-log-leeg-${run}`;
function readCleared(run: string): Cleared | null {
  try { const c = JSON.parse(localStorage.getItem(clearKey(run)) ?? 'null') as Cleared | null; return c && Number.isFinite(c.time) && Number.isFinite(c.same) ? c : null; } catch { return null; }
}
function writeCleared(run: string, c: Cleared | null) {
  try { if (c) localStorage.setItem(clearKey(run), JSON.stringify(c)); else localStorage.removeItem(clearKey(run)); } catch { /* only this window then */ }
}
export function clearPoint(rows: Pick<Row, 'time'>[]): Cleared | null {
  let time = NaN, same = 0;
  for (const r of rows) { if (Number.isFinite(r.time) && r.time !== time) { time = r.time; same = 1; } else same++; }
  return Number.isFinite(time) ? { time, same } : null;
}
/** Index of the first line after the point. */
export function firstNew(rows: Pick<Row, 'time'>[], c: Cleared | null): number {
  if (!c) return 0;
  let time = NaN, same = 0;
  for (let i = 0; i < rows.length; i++) {
    if (Number.isFinite(rows[i].time) && rows[i].time !== time) { time = rows[i].time; same = 1; } else same++;
    if (time > c.time || (time === c.time && same > c.same)) return i;
  }
  return rows.length;
}
const clock = (t: number) => Number.isFinite(t) ? new Date(t).toLocaleTimeString('nl-NL') : '';
const full = (t: number) => Number.isFinite(t) ? new Date(t).toLocaleString('nl-NL', { dateStyle: 'medium', timeStyle: 'medium' }) : '';

function Mark({ text, q }: { text: string; q: string }) {
  if (!q) return <>{text}</>;
  const parts: ReactNode[] = []; const low = text.toLowerCase(); const ql = q.toLowerCase(); let i = 0, k = 0;
  for (let j = low.indexOf(ql); j >= 0; j = low.indexOf(ql, i)) { parts.push(text.slice(i, j), <mark key={k++}>{text.slice(j, j + q.length)}</mark>); i = j + q.length; }
  parts.push(text.slice(i)); return <>{parts}</>;
}

async function toClipboard(text: string): Promise<boolean> {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* no focus or not allowed: the old way */ }
  const a = document.createElement('textarea'); a.value = text; a.style.position = 'fixed'; a.style.opacity = '0'; document.body.appendChild(a); a.select();
  try { return document.execCommand('copy'); } catch { return false; } finally { a.remove(); }
}

export function LogViewer({ run, active }: { run: string; active: boolean }) {
  const [all, setRows] = useState<Row[]>([]);
  const [cleared, setCleared] = useState<Cleared | null>(() => readCleared(run));
  const [truncated, setTruncated] = useState(false);
  const [updated, setUpdated] = useState<number>(0);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [hidden, setHidden] = useState<Set<Kind>>(new Set());
  const [cycle, setCycle] = useState<string>('');
  // owner 16-12: newest message on top by default; a click on the Tijd column flips it and is remembered
  const [newestFirst, setNewestFirst] = useState(() => localStorage.getItem('ns-log-order') !== 'oud-boven');
  const [follow, setFollow] = useState(true);
  const [sel, setSel] = useState<number | null>(null);
    const [height, setHeight] = useState(400);
  const [note, setNote] = useState('');
  // 18-12 owner: "als ik er op klik gebeurt er niets": the answer stood in small print at the bottom. It is now on the button itself.
  const [done, setDone] = useState<{ id: string; text: string } | null>(null);
  useEffect(() => { if (!done) return; const t = window.setTimeout(() => setDone(null), 2000); return () => window.clearTimeout(t); }, [done]);
  const face = (id: string, text: string) => (done?.id === id ? done.text : text);
  const offset = useRef(-1);
  const list = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);

  const load = useCallback(async (fresh = false) => {
    try {
      if (fresh) offset.current = -1;
      let r: { text: string; offset: number; reset: boolean; truncated?: boolean };
      try { r = await get<typeof r>(`/v2/runs/${run}/log-tail?offset=${offset.current}`); }
      catch (e) {
        // A service that started before this window version knows only /log (the last 400 KB). Read it whole and only redraw on change.
        if (!(e instanceof ApiError) || e.status !== 404) throw e;
        const old = await get<{ text: string }>(`/v2/runs/${run}/log`);
        const size = old.text.length; const big = size >= 399_000;
        if (size === offset.current) { setUpdated(Date.now()); setError(''); return; }
        r = { text: old.text, offset: size, reset: true, truncated: big };
      }
      offset.current = r.offset;
      setRows((cur) => { const base = r.reset ? [] : cur; return r.text ? [...base, ...parse(r.text, base.length ? base[base.length - 1].n : 0)] : base; });
      if (r.reset) setTruncated(!!r.truncated);
      setUpdated(Date.now()); setError('');
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  }, [run]);
  useEffect(() => {
    let alive = true, timer = 0;
    const tick = async () => { await load(); if (alive && active) timer = window.setTimeout(tick, document.hidden ? 8000 : 2000); };
    offset.current = -1; setRows([]); void tick();
    return () => { alive = false; window.clearTimeout(timer); };
  }, [run, active, load]);

  useEffect(() => setCleared(readCleared(run)), [run]);
  const old = useMemo(() => firstNew(all, cleared), [all, cleared]);
  const rows = useMemo(() => (old ? all.slice(old) : all), [all, old]);
  const clearView = () => {
    const c = clearPoint(all); if (!c) return;
    writeCleared(run, c); setCleared(c); setSel(null); setCycle(''); setFollow(true); setNote('Leeggemaakt. Het logboek zelf is bewaard.');
  };
  const showOld = () => { writeCleared(run, null); setCleared(null); setNote('Alle regels zijn weer zichtbaar.'); };

  const counts = useMemo(() => { const m = new Map<Kind, number>(); for (const r of rows) m.set(r.kind, (m.get(r.kind) ?? 0) + 1); return m; }, [rows]);
  const cycles = useMemo(() => [...new Set(rows.map((r) => r.cycle).filter((c): c is number => c != null))].sort((a, b) => a - b), [rows]);
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    const f = rows.filter((r) => !hidden.has(r.kind) && (!cycle || String(r.cycle) === cycle) && (!q || t(display(r.kind, r.msg), true).toLowerCase().includes(q)));
    return newestFirst ? f.reverse() : f;
  }, [rows, hidden, cycle, query, newestFirst]);
  const selIndex = sel == null ? -1 : shown.findIndex((r) => r.n === sel);
  const selected = selIndex >= 0 ? shown[selIndex] : null;

  // follow: keep the newest line in view
  useEffect(() => {
    const el = list.current; if (!el || !follow) return;
    // rows get their real height only once drawn (long lines wrap), so go to the end again after the next frames
    const go = () => { el.scrollTop = newestFirst ? 0 : el.scrollHeight; };
    go(); const rows = el.firstElementChild; const ro = new ResizeObserver(go); if (rows) ro.observe(rows);
    return () => ro.disconnect();
  }, [shown.length, follow, newestFirst]);
  useEffect(() => {
    const el = list.current; if (!el) return;
    const ro = new ResizeObserver(() => setHeight(el.clientHeight)); ro.observe(el); setHeight(el.clientHeight);
    return () => ro.disconnect();
  }, []);
  const onScroll = () => {
    const el = list.current; if (!el) return;
    const atNewest = newestFirst ? el.scrollTop < 4 : el.scrollHeight - el.scrollTop - el.clientHeight < 4;
    if (follow !== atNewest) setFollow(atNewest);
  };
  const reveal = (n: number) => requestAnimationFrame(() => list.current?.querySelector(`[data-n="${n}"]`)?.scrollIntoView({ block: 'nearest' }));
  const pick = (i: number) => { const r = shown[Math.max(0, Math.min(shown.length - 1, i))]; if (!r) return; setSel(r.n); setFollow(false); reveal(r.n); };
  const jumpError = (dir: 1 | -1) => {
    for (let k = 1; k <= shown.length; k++) { const i = (Math.max(selIndex, dir > 0 ? -1 : shown.length) + dir * k + shown.length * 2) % shown.length; if (shown[i].kind === 'fout') return pick(i); }
    setNote('Geen fouten in deze weergave.');
  };
  const asText = (rs: Row[]) => rs.map((r) => (r.stamp ? `[${r.stamp}] ` : '') + r.msg).join('\n');
  const copy = async (rs: Row[], what: string) => { const ok = await toClipboard(asText(rs)); setNote(ok ? what + ' gekopieerd.' : 'Kopiëren lukte niet.'); return ok; };
  const save = () => {
    const url = URL.createObjectURL(new Blob([asText(newestFirst ? [...shown].reverse() : shown) + '\n'], { type: 'text/plain;charset=utf-8' }));
    const a = document.createElement('a'); a.href = url; a.download = `nightshift-${run}${hidden.size || cycle || query ? '-gefilterd' : ''}.log`; document.body.appendChild(a); a.click(); a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000);   // dropped at once, the download could fail
    setNote(`${shown.length.toLocaleString('nl-NL')} regels opgeslagen in je map Downloads.`); setDone({ id: 'save', text: '✓ Opgeslagen' });
  };
  useEffect(() => { if (!note) return; const t = window.setTimeout(() => setNote(''), 2500); return () => window.clearTimeout(t); }, [note]);
  const onKey = (e: KeyboardEvent) => {
    const page = Math.max(1, Math.floor(height / ROW_H) - 1);
    const k = e.key;
    if ((e.ctrlKey || e.metaKey) && k.toLowerCase() === 'f') { e.preventDefault(); search.current?.focus(); search.current?.select(); return; }
    if ((e.ctrlKey || e.metaKey) && k.toLowerCase() === 'c' && selected && !window.getSelection()?.toString()) { e.preventDefault(); void copy([selected], 'Regel'); return; }
    if (k === 'F5') { e.preventDefault(); void load(true); return; }
    if (k === 'F8') { e.preventDefault(); jumpError(e.shiftKey ? -1 : 1); return; }
    if (e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement) { if (k === 'Escape' && e.target === search.current) { setQuery(''); list.current?.focus(); } return; }
    const moves: Record<string, number> = { ArrowDown: selIndex + 1, ArrowUp: selIndex - 1, PageDown: selIndex + page, PageUp: selIndex - page, Home: 0, End: shown.length - 1 };
    if (k in moves) { e.preventDefault(); pick(selIndex < 0 && (k === 'ArrowDown' || k === 'ArrowUp') ? (newestFirst ? 0 : shown.length - 1) : moves[k]); }
    if (k === 'Escape') setSel(null);
  };
  const toggleKind = (id: Kind, only: boolean) => setHidden((h) => {
    if (only) return h.size === KINDS.length - 1 && !h.has(id) ? new Set() : new Set(KINDS.map((x) => x.id).filter((x) => x !== id));
    const n = new Set(h); if (n.has(id)) n.delete(id); else n.add(id); return n;
  });

  const errors = counts.get('fout') ?? 0;
  return <div className="lv" onKeyDown={onKey}>
    <div className="lv-bar">
      <input ref={search} type="search" placeholder="Zoeken in logboek (Ctrl+F)" aria-label="Zoeken in logboek" value={query} onChange={(e) => setQuery(e.target.value)} />
      <select aria-label="Cyclus" value={cycle} onChange={(e) => setCycle(e.target.value)}>
        <option value="">Alle cycli</option>{cycles.map((c) => <option key={c} value={c}>Cyclus {c}</option>)}
      </select>
      <button className={'btn small' + (follow ? ' on' : '')} title="Nieuwe regels automatisch in beeld houden" onClick={() => { setFollow(true); const el = list.current; if (el) el.scrollTop = newestFirst ? 0 : el.scrollHeight; }}>{follow ? '● Volgen' : '○ Volgen'}</button>
      <button className="btn small" title="Vorige fout (Shift+F8)" disabled={!errors} onClick={() => jumpError(-1)}>↑ Fout</button>
      <button className="btn small" title="Volgende fout (F8)" disabled={!errors} onClick={() => jumpError(1)}>↓ Fout</button>
      <span className="spacer" />
      {cleared && <button className="btn small" title="De oude regels weer in beeld" onClick={showOld}>Oude tonen{old ? ` (${old.toLocaleString('nl-NL')})` : ''}</button>}
      <button className="btn small" title="Haal de huidige regels uit beeld en toon alleen wat er nieuw bij komt. Het logboek zelf blijft bewaard." disabled={!rows.length} onClick={clearView}>Leegmaken</button>
      <button className="btn small" title="Opnieuw laden (F5)" onClick={() => { setDone({ id: 'load', text: '…' }); void load(true).then(() => setDone({ id: 'load', text: '✓ Bijgewerkt' })); }}>{face('load', '⟳')}</button>
      <button className="btn small" disabled={!shown.length} onClick={() => void copy(newestFirst ? [...shown].reverse() : shown, `${shown.length.toLocaleString('nl-NL')} regels`).then((ok) => setDone({ id: 'copy', text: ok ? '✓ Gekopieerd' : 'Lukte niet' }))}>{face('copy', 'Kopiëren')}</button>
      <button className="btn small" disabled={!shown.length} onClick={save}>{face('save', 'Opslaan…')}</button>
    </div>
    <div className="lv-kinds" role="group" aria-label="Soorten regels">
      {KINDS.map((k) => { const n = counts.get(k.id) ?? 0; const on = !hidden.has(k.id); return (
        <button key={k.id} className={`lv-kind k-${k.id}${on ? ' on' : ''}`} aria-pressed={on} title={(k.about ? k.about + ' ' : '') + 'Klik: aan/uit · Ctrl+klik: alleen deze'}
          onClick={(e) => toggleKind(k.id, e.ctrlKey || e.metaKey)}><i />{k.label}<b>{n}</b></button>); })}
      {hidden.size > 0 && <button className="btn small ghost" onClick={() => setHidden(new Set())}>Alles tonen</button>}
    </div>
    <div className="lv-head" role="row">
      <button className="lv-c lv-time" onClick={() => setNewestFirst((v) => { localStorage.setItem('ns-log-order', v ? 'oud-boven' : 'nieuw-boven'); return !v; })} title="Klik: nieuwste boven of onder">Tijd {newestFirst ? '▼' : '▲'}</button>
      <span className="lv-c lv-k">Soort</span><span className="lv-c lv-cyc">Cyclus</span><span className="lv-c lv-msg">Bericht</span>
    </div>
    <div className="lv-list" ref={list} tabIndex={0} onScroll={onScroll} role="grid" aria-rowcount={shown.length} aria-label="Logregels">
      <div className="lv-rows">
        {shown.map((r) => (
          <div key={r.n} role="row" aria-selected={r.n === sel} className={`lv-row k-${r.kind}${r.n === sel ? ' sel' : ''}`}
            data-n={r.n} onClick={() => { setSel(r.n); setFollow(false); list.current?.focus(); }}>
            <span className="lv-c lv-time" title={full(r.time)}>{clock(r.time)}</span>
            <span className="lv-c lv-k"><i />{KINDS.find((k) => k.id === r.kind)?.one}</span>
            <span className="lv-c lv-cyc">{r.cycle ?? ''}</span>
            <span className="lv-c lv-msg"><Mark text={t(display(r.kind, r.msg), true)} q={query.trim()} /></span>
          </div>))}
      </div>
      {!shown.length && <div className="lv-empty">{rows.length ? 'Geen regels die passen bij het filter.' : cleared && all.length ? (active ? 'Leeggemaakt. Nieuwe regels verschijnen hier vanzelf.' : 'Leeggemaakt. De run staat stil, dus er komen nu geen nieuwe regels bij.') : error ? 'Logboek niet bereikbaar.' : 'Logboek laden…'}</div>}
    </div>
    <div className="lv-detail">
      {selected ? <>
        <div className="row-in wrap small"><strong>Regel {selected.n}</strong><span className="muted">{full(selected.time)}</span>
          <span className={`lv-kind k-${selected.kind} on`}><i />{KINDS.find((k) => k.id === selected.kind)?.one}</span>
          {selected.cycle != null && <span className="chip idle">cyclus {selected.cycle}</span>}
          <span className="spacer" /><button className="btn small" onClick={() => void copy([selected], 'Regel')}>Regel kopiëren</button></div>
        {KINDS.find((k) => k.id === selected.kind)?.about && <span className="muted small">{KINDS.find((k) => k.id === selected.kind)?.about}</span>}
        <pre data-tx><Mark text={t(display(selected.kind, selected.msg), true)} q={query.trim()} /></pre>
      </> : <span className="muted small">Kies een regel om hem hier volledig te lezen. Pijltjes, Page Up/Down, Home/End · F8 volgende fout · Ctrl+F zoeken · Ctrl+C kopieert de regel.</span>}
    </div>
    <div className="lv-status">
      <span>{shown.length.toLocaleString('nl-NL')} van {rows.length.toLocaleString('nl-NL')} regels</span>
      {old > 0 && <span title="Alleen uit beeld; ze staan nog in het logboek">{old.toLocaleString('nl-NL')} oude uit beeld</span>}
      {errors > 0 && <span className="lv-err">{errors} {errors === 1 ? 'fout' : 'fouten'}</span>}
      {truncated && <span title="Oudere regels staan nog in nightshift.log">alleen het laatste deel van het logboek</span>}
      {note && <span className="lv-note" role="status">{note}</span>}
      <span className="spacer" />
      {error ? <span className="lv-err">Geen verbinding · laatste stand blijft zichtbaar</span>
        : <span>{active ? 'Live' : 'Run staat stil'} · bijgewerkt {updated ? new Date(updated).toLocaleTimeString('nl-NL') : '…'}</span>}
    </div>
  </div>;
}
