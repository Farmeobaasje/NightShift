import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { get, post } from '../lib/api';
import { Modal } from './form';
import { errText } from './jobs';
import type { FsList } from '../lib/ops';

/** A file explorer that behaves like Windows Verkenner: address bar with breadcrumbs, back/forward/up/refresh, quick access,
 *  search in the folder, sortable details view or tiles, and the keyboard (arrows, Enter, Backspace, Alt+arrows, F5, Ctrl+L). */
export interface FsEntry { path: string; name: string; kind: 'dir' | 'file' | 'drive'; size: number | null; mtime: number | null }
interface Place { label: string; path: string; kind: 'place' | 'drive' }
type SortKey = 'name' | 'mtime' | 'type' | 'size';
export interface Filter { id: string; label: string; test: (name: string) => boolean }

const RECENT_KEY = 'ns.explorer.recent';
const VIEW_KEY = 'ns.explorer.view';
const base = (p: string) => p.split(/[\\/]/).filter(Boolean).pop() ?? p;
const typeOf = (e: FsEntry) => e.kind === 'drive' ? 'Station' : e.kind === 'dir' ? 'Bestandsmap'
  : e.name.toLowerCase().endsWith('.nsboot.json') ? 'NightShift-bootstrap' : (e.name.includes('.') ? e.name.split('.').pop()!.toUpperCase() + '-bestand' : 'Bestand');
const sizeText = (n: number | null) => n == null ? '' : n < 1024 ? `${n} B` : n < 1048576 ? `${Math.ceil(n / 1024).toLocaleString('nl-NL')} kB` : `${(n / 1048576).toLocaleString('nl-NL', { maximumFractionDigits: 1 })} MB`;
const dateText = (t: number | null) => t == null ? '' : new Date(t * 1000).toLocaleString('nl-NL', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
function crumbs(path: string): { label: string; path: string }[] {
  if (!path) return [];
  const parts = path.split(/[\\/]/).filter(Boolean); const out: { label: string; path: string }[] = []; let acc = '';
  parts.forEach((p, i) => { acc = i === 0 ? (p.endsWith(':') ? p + '\\' : p) : acc.replace(/\\?$/, '\\') + p; out.push({ label: p, path: acc }); });
  return out;
}
const driveRoot = (p: string) => (/^[A-Za-z]:$/.test(p) ? p + '\\' : p);   // 'E:' alone means the current folder on that drive, not its root
function recentList(): string[] { try { const r = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]'); return Array.isArray(r) ? [...new Set(r.filter((x) => typeof x === 'string').map(driveRoot))].slice(0, 8) : []; } catch { return []; } }
export function rememberFolder(file: string) {
  const dir = driveRoot(file.replace(/[\\/][^\\/]*$/, ''));
  try { localStorage.setItem(RECENT_KEY, JSON.stringify([dir, ...recentList().filter((x) => x.toLowerCase() !== dir.toLowerCase())].slice(0, 8))); } catch { /* private mode */ }
}

const NO_FILTERS: Filter[] = [];
/** `folder`: choose a folder instead of a file (project folder, target folder), with "Nieuwe map". */
export function Explorer({ files = '', filters = NO_FILTERS, onPick, start, hint, folder = false }: { files?: string; filters?: Filter[]; onPick: (path: string) => void; start?: string; hint?: string; folder?: boolean }) {
  const [newName, setNewName] = useState<string | null>(null);
  const [ls, setLs] = useState<FsList | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [hist, setHist] = useState<{ list: string[]; at: number }>({ list: [], at: -1 });
  const [places, setPlaces] = useState<Place[]>([]);
  const [editing, setEditing] = useState(false);
  const [addr, setAddr] = useState('');
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: 'name', desc: false });
  const [view, setView] = useState<'details' | 'tiles'>(() => (localStorage.getItem(VIEW_KEY) === 'tiles' ? 'tiles' : 'details'));
  const [filter, setFilter] = useState(filters[0]?.id ?? '');
  const [sel, setSel] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const addrRef = useRef<HTMLInputElement>(null);
  const reqId = useRef(0);

  const load = useCallback(async (p: string, push = true) => {
    const id = ++reqId.current; setBusy(true);
    try {
      const r = await get<FsList>(`/v2/fs?files=${encodeURIComponent(files)}&path=${encodeURIComponent(p)}`);
      if (id !== reqId.current) return true;
      setLs(r); setErr(null); setSel(null); setQuery(''); setEditing(false);
      if (push) setHist((h) => { const list = [...h.list.slice(0, h.at + 1), r.path]; return { list, at: list.length - 1 }; });
      return true;
    } catch (e) { if (id === reqId.current) setErr(errText(e)); return false; }
    finally { if (id === reqId.current) setBusy(false); }
  }, [files]);

  useEffect(() => { void load(start || recentList()[0] || '').then((ok) => { if (!ok) void load(''); }); get<{ places: Place[] }>('/v2/fs/places').then((r) => setPlaces(r.places)).catch(() => setPlaces([])); }, [load, start]);
  useEffect(() => { try { localStorage.setItem(VIEW_KEY, view); } catch { /* ignore */ } }, [view]);

  const entries: FsEntry[] = useMemo(() => {
    if (!ls) return [];
    const raw: FsEntry[] = ls.entries ?? [...ls.dirs.map((d) => ({ path: d, name: ls.path ? base(d) : d, kind: 'dir' as const, size: null, mtime: null })),
      ...(ls.files ?? []).map((f) => ({ path: f, name: base(f), kind: 'file' as const, size: null, mtime: null }))];
    const rows = ls.path ? raw : raw.map((e) => ({ ...e, kind: 'drive' as const, name: e.path }));
    const f = filters.find((x) => x.id === filter);
    const q = query.trim().toLowerCase();
    const shown = rows.filter((e) => (e.kind !== 'file' || !f || f.test(e.name)) && (!q || e.name.toLowerCase().includes(q)));
    const val = (e: FsEntry) => sort.key === 'name' ? e.name.toLowerCase() : sort.key === 'type' ? typeOf(e) : sort.key === 'size' ? (e.size ?? -1) : (e.mtime ?? 0);
    return shown.sort((a, b) => {
      const da = a.kind === 'file' ? 1 : 0, db = b.kind === 'file' ? 1 : 0; if (da !== db) return da - db;   // folders first, like Verkenner
      const x = val(a), y = val(b); const c = typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y), 'nl', { numeric: true });
      return sort.desc ? -c : c;
    });
  }, [ls, filters, filter, query, sort]);

  const openEntry = (e: FsEntry) => { if (e.kind === 'file') { rememberFolder(e.path); onPick(e.path); } else void load(e.path); };
  const go = (d: -1 | 1) => { const at = hist.at + d; if (at < 0 || at >= hist.list.length) return; setHist((h) => ({ ...h, at })); void load(hist.list[at], false); };
  const up = () => { if (ls?.parent != null) void load(ls.parent); };
  const selected = entries.find((e) => e.path === sel) ?? null;
  const target = selected?.path ?? ls?.path ?? '';
  const pickFolder = () => { if (target) { rememberFolder(target); onPick(target); } };
  const mkdir = async () => {
    if (!ls?.path || !newName?.trim()) return;
    try { const r = await post<{ path: string }>('/v2/fs/mkdir', { parent: ls.path, name: newName.trim() }); setNewName(null); rememberFolder(r.path); onPick(r.path); } catch (e) { setErr(errText(e)); }
  };

  const onKey = (ev: React.KeyboardEvent) => {
    if (ev.target instanceof HTMLInputElement || ev.target instanceof HTMLSelectElement) return;
    const i = entries.findIndex((e) => e.path === sel);
    const move = (n: number) => { const e = entries[Math.max(0, Math.min(entries.length - 1, n))]; if (e) { setSel(e.path); listRef.current?.querySelector(`[data-path="${CSS.escape(e.path)}"]`)?.scrollIntoView({ block: 'nearest' }); } };
    if (ev.key === 'ArrowDown') { ev.preventDefault(); move(i + 1); }
    else if (ev.key === 'ArrowUp') { ev.preventDefault(); move(i - 1); }
    else if (ev.key === 'Home') { ev.preventDefault(); move(0); }
    else if (ev.key === 'End') { ev.preventDefault(); move(entries.length - 1); }
    else if (ev.key === 'Enter' && selected) { ev.preventDefault(); openEntry(selected); }
    else if (ev.key === 'Backspace' || (ev.altKey && ev.key === 'ArrowUp')) { ev.preventDefault(); up(); }
    else if (ev.altKey && ev.key === 'ArrowLeft') { ev.preventDefault(); go(-1); }
    else if (ev.altKey && ev.key === 'ArrowRight') { ev.preventDefault(); go(1); }
    else if (ev.key === 'F5') { ev.preventDefault(); if (ls) void load(ls.path, false); }
    else if ((ev.ctrlKey && ev.key.toLowerCase() === 'l') || ev.key === 'F4') { ev.preventDefault(); setAddr(ls?.path ?? ''); setEditing(true); setTimeout(() => addrRef.current?.select(), 0); }
    else if (ev.key.length === 1 && /\S/.test(ev.key) && !ev.ctrlKey && !ev.altKey) {   // type-ahead: jump to the next name with that letter
      const k = ev.key.toLowerCase(); const from = i + 1; const hit = [...entries.slice(from), ...entries.slice(0, from)].find((e) => e.name.toLowerCase().startsWith(k));
      if (hit) move(entries.indexOf(hit));
    }
  };

  const head = (key: SortKey, label: string, cls = '') => (
    <button className={'xh ' + cls} onClick={() => setSort((s) => ({ key, desc: s.key === key ? !s.desc : false }))} aria-sort={sort.key === key ? (sort.desc ? 'descending' : 'ascending') : 'none'}>
      {label}{sort.key === key ? (sort.desc ? ' ▾' : ' ▴') : ''}</button>);
  const icon = (e: FsEntry) => e.kind === 'drive' ? '🖴' : e.kind === 'dir' ? '📁' : e.name.toLowerCase().endsWith('.nsboot.json') ? '🌙' : files === 'package' ? '📦' : '📄';
  const recent = recentList();

  return (
    <div className="xp" onKeyDown={onKey}>
      <div className="xp-bar">
        <button className="xb" title="Terug (Alt+←)" disabled={hist.at <= 0} onClick={() => go(-1)}>←</button>
        <button className="xb" title="Vooruit (Alt+→)" disabled={hist.at >= hist.list.length - 1} onClick={() => go(1)}>→</button>
        <button className="xb" title="Omhoog (Backspace)" disabled={ls?.parent == null} onClick={up}>↑</button>
        <button className="xb" title="Vernieuwen (F5)" onClick={() => ls && void load(ls.path, false)}>⟳</button>
        {editing
          ? <input ref={addrRef} className="xp-addr" autoFocus value={addr} placeholder="Typ een pad, bijv. E:\Projecten" onChange={(e) => setAddr(e.target.value)}
              onBlur={() => setEditing(false)} onKeyDown={(e) => { if (e.key === 'Enter') void load(addr.trim()); if (e.key === 'Escape') setEditing(false); }} aria-label="Adres" />
          : <div className="xp-addr crumbs" title="Klik om een pad te typen (Ctrl+L)" onClick={() => { setAddr(ls?.path ?? ''); setEditing(true); }}>
              <button className="crumb" onClick={(e) => { e.stopPropagation(); void load(''); }}>Deze pc</button>
              {crumbs(ls?.path ?? '').map((c) => <span key={c.path}><span className="sep">›</span><button className="crumb" onClick={(e) => { e.stopPropagation(); void load(c.path); }}>{c.label}</button></span>)}
            </div>}
        <input className="xp-search" placeholder={`Zoeken in ${ls?.path ? base(ls.path) : 'Deze pc'}`} value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Zoeken in deze map" />
      </div>
      <div className="xp-body">
        <nav className="xp-nav" aria-label="Snelle toegang">
          <div className="xp-group">Snelle toegang</div>
          {places.filter((p) => p.kind === 'place').map((p) => <button key={p.path} className={'xn' + (ls?.path === p.path ? ' on' : '')} onClick={() => void load(p.path)}>⭐ {p.label}</button>)}
          {recent.length > 0 && <div className="xp-group">Recent gebruikt</div>}
          {recent.map((p) => <button key={p} className={'xn' + (ls?.path === p ? ' on' : '')} title={p} onClick={() => void load(p)}>🕘 {base(p)}</button>)}
          <div className="xp-group">Deze pc</div>
          {places.filter((p) => p.kind === 'drive').map((p) => <button key={p.path} className={'xn' + (ls?.path === p.path ? ' on' : '')} onClick={() => void load(p.path)}>🖴 {p.label}</button>)}
        </nav>
        <div className="xp-main">
          {err && <div className="banner critical"><span>{err}</span></div>}
          {view === 'details' && <div className="xp-row xp-heads">{head('name', 'Naam')}{head('mtime', 'Gewijzigd op')}{head('type', 'Type')}{head('size', 'Grootte', 'num')}</div>}
          <div ref={listRef} className={'xp-list ' + view + (busy ? ' busy' : '')} role="listbox" tabIndex={0} aria-label="Inhoud van de map">
            {entries.map((e) => (
              <div key={e.path} data-path={e.path} role="option" aria-selected={sel === e.path} className={'xp-row item' + (sel === e.path ? ' sel' : '') + (e.kind === 'file' && e.name.toLowerCase().endsWith('.nsboot.json') ? ' boot' : '')}
                onClick={() => setSel(e.path)} onDoubleClick={() => openEntry(e)} title={e.path}>
                <span className="nm"><span className="ic">{icon(e)}</span>{e.name}</span>
                {view === 'details' && <><span className="faint">{dateText(e.mtime)}</span><span className="faint">{typeOf(e)}</span><span className="faint num">{sizeText(e.size)}</span></>}
              </div>))}
            {!busy && ls && entries.length === 0 && <div className="faint small xp-empty">{query ? `Niets gevonden voor "${query}".` : folder ? 'Geen submappen. Je kunt deze map wel kiezen.' : 'Deze map is leeg (voor dit filter).'}</div>}
          </div>
        </div>
      </div>
      <div className="xp-foot">
        <span className="faint small">{entries.length} {entries.length === 1 ? 'item' : 'items'}{selected ? ` · 1 geselecteerd${selected.size != null ? ' · ' + sizeText(selected.size) : ''}` : ''}{folder && ls?.project_marks?.length ? ` · projectkenmerken: ${ls.project_marks.join(', ')}` : ''}{hint ? ` · ${hint}` : ''}</span>
        <div className="seg" role="group" aria-label="Weergave">
          <button className={view === 'details' ? 'on' : ''} onClick={() => setView('details')} title="Details">☰</button>
          <button className={view === 'tiles' ? 'on' : ''} onClick={() => setView('tiles')} title="Tegels">▦</button>
        </div>
      </div>
      {folder ? <div className="xp-pick">
        {newName == null
          ? <><label className="grow">Map <input readOnly value={target} placeholder="Open een station of map" /></label>
              <button className="btn" disabled={!ls?.path} onClick={() => setNewName('')}>Nieuwe map…</button>
              <button className="btn primary" disabled={!target} onClick={pickFolder}>{selected ? 'Map kiezen' : 'Deze map kiezen'}</button></>
          : <><label className="grow">Naam van de nieuwe map in {ls?.path} <input autoFocus value={newName} onChange={(e) => setNewName(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') void mkdir(); if (e.key === 'Escape') setNewName(null); }} /></label>
              <button className="btn" onClick={() => setNewName(null)}>Annuleren</button>
              <button className="btn primary" disabled={!newName.trim()} onClick={() => void mkdir()}>Aanmaken en kiezen</button></>}
      </div> : <div className="xp-pick">
        <label className="grow">Bestandsnaam <input readOnly value={selected?.kind === 'file' ? selected.name : ''} placeholder="Kies een bestand" /></label>
        <select value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Bestandstype">{filters.map((f) => <option key={f.id} value={f.id}>{f.label}</option>)}</select>
        <button className="btn primary" disabled={!selected} onClick={() => selected && openEntry(selected)}>{selected?.kind === 'file' || !selected ? 'Openen' : 'Map openen'}</button>
      </div>}
    </div>
  );
}

/** 18-12 owner: "bij andere functies missen we dit". The same explorer everywhere a file or folder is chosen. */
export function ExplorerModal({ title, onClose, ...rest }: { title: string; onClose: () => void } & Parameters<typeof Explorer>[0]) {
  return <Modal title={title} onClose={onClose} wide><Explorer {...rest} /></Modal>;
}

export function FolderPicker({ start, title = 'Projectmap kiezen', onPick, onClose }: { start?: string; title?: string; onPick: (p: string) => void; onClose: () => void }) {
  return <ExplorerModal title={title} folder start={start} onPick={onPick} onClose={onClose} hint="dubbelklik om een map te openen" />;
}

const ext = (...list: string[]) => (n: string) => list.some((x) => n.toLowerCase().endsWith(x));
const PACKAGE_FILTERS: Filter[] = [
  { id: 'all', label: 'Alle pakketten', test: () => true },
  { id: 'android', label: 'Android (*.apk, *.aab)', test: ext('.apk', '.aab') },
  { id: 'ios', label: 'iOS (*.ipa)', test: ext('.ipa') },
  { id: 'windows', label: 'Windows (*.exe, *.dll, *.msix, *.appx, *.msi)', test: ext('.exe', '.dll', '.msix', '.appx', '.msi') },
  { id: 'java', label: 'Java en Electron (*.jar, *.asar)', test: ext('.jar', '.asar') },
];
export function PackageExplorer({ onPick, onClose }: { onPick: (p: string) => void; onClose: () => void }) {
  return <ExplorerModal title="Applicatiepakket kiezen" files="package" filters={PACKAGE_FILTERS} onPick={onPick} onClose={onClose} hint="het bestand blijft waar het staat en wordt niet uitgevoerd" />;
}

const JSON_FILTERS: Filter[] = [{ id: 'json', label: 'JSON-bestanden (*.json)', test: ext('.json') }];
const TEXT_FILTERS: Filter[] = [{ id: 'all', label: 'Tekst en JSON (*.json, *.md, *.txt)', test: () => true }, ...JSON_FILTERS];
/** Chooses a small text file and hands over its content. */
export function TextFileExplorer({ title, json, onText, onClose }: { title: string; json?: boolean; onText: (text: string) => void; onClose: () => void }) {
  const [err, setErr] = useState('');
  const pick = async (p: string) => { try { onText((await get<{ text: string }>(`/v2/fs/text?path=${encodeURIComponent(p)}`)).text); onClose(); } catch (e) { setErr(errText(e)); } };
  return <Modal title={title} onClose={onClose} wide>{err && <div className="banner critical"><span>{err}</span></div>}<Explorer files="text" filters={json ? JSON_FILTERS : TEXT_FILTERS} onPick={(p) => void pick(p)} /></Modal>;
}
