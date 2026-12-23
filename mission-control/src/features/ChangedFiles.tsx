import { useEffect, useMemo, useState } from 'react';
import { get } from '../lib/api';

/* 16-12 owner: "dit moet er ook echt uitzien als Explorer, duidelijk welke bestanden zijn aangepast en ook de data ervan".
   Per cycle: every changed file in a details view (naam, map, wijziging, regels +/−, grootte, gewijzigd op), sortable,
   grouped by folder like Verkenner, with filters and the changes of the chosen file below. The running cycle is live. */

interface CF { path: string; name: string; folder: string; status: string; code: string; old: string | null;
  added: number | null; deleted: number | null; binary: boolean; size: number | null; modified: string | null }
interface Res { cycle: number; live: boolean; commit: string | null; committed?: string | null; files: CF[] }
type Key = 'name' | 'folder' | 'status' | 'lines' | 'size' | 'modified';

const STATUS: Record<string, { label: string; cls: string }> = {
  A: { label: 'Nieuw', cls: 'new' }, '?': { label: 'Nieuw', cls: 'new' }, M: { label: 'Gewijzigd', cls: 'mod' },
  D: { label: 'Verwijderd', cls: 'del' }, R: { label: 'Hernoemd', cls: 'ren' }, C: { label: 'Gekopieerd', cls: 'ren' }, T: { label: 'Type gewijzigd', cls: 'mod' },
};
const st = (f: CF) => STATUS[f.code] ?? { label: f.status, cls: 'mod' };
const ICON: [RegExp, string][] = [[/\.(m?[jt]sx?|cjs)$/i, 'JS'], [/\.(css|scss)$/i, 'CSS'], [/\.html?$/i, 'HTML'], [/\.json$/i, '{ }'], [/\.mdx?$/i, 'MD'],
  [/\.(png|jpe?g|gif|webp|svg|ico)$/i, 'IMG'], [/\.(py)$/i, 'PY'], [/\.(gba|bin|rom|wasm)$/i, 'BIN'], [/test/i, 'TST']];
const icon = (name: string) => ICON.find(([re]) => re.test(name))?.[1] ?? 'DOC';
const size = (n: number | null) => n == null ? '' : n < 1024 ? `${n} B` : n < 1048576 ? `${Math.ceil(n / 1024).toLocaleString('nl-NL')} kB` : `${(n / 1048576).toLocaleString('nl-NL', { maximumFractionDigits: 1 })} MB`;
const date = (s: string | null) => { const t = s ? Date.parse(s.replace(/([+-]\d\d)(\d\d)$/, '$1:$2')) : NaN;
  return Number.isFinite(t) ? new Date(t).toLocaleString('nl-NL', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' }) : ''; };

function Diff({ run, cycle, file }: { run: string; cycle: number; file: CF }) {
  const [text, setText] = useState<string | null>(null);
  const [err, setErr] = useState('');
  useEffect(() => {
    let live = true; setText(null); setErr('');
    get<{ diff: string; truncated?: boolean }>(`/v2/runs/${run}/cycles/${cycle}/diff?path=${encodeURIComponent(file.path)}`)
      .then((d) => { if (live) setText(d.diff + (d.truncated ? '\n… (ingekort)' : '')); })
      .catch((e) => { if (live) setErr(e instanceof Error ? e.message : String(e)); });
    return () => { live = false; };
  }, [run, cycle, file.path, file.modified]);
  if (err) return <div className="faint">Wijzigingen niet beschikbaar: {err}</div>;
  if (text === null) return <div className="faint">Wijzigingen laden…</div>;
  if (file.binary) return <div className="faint">Binair bestand: de inhoud is niet als tekst te tonen.</div>;
  if (!text.trim()) return <div className="faint">Geen tekstverschil.</div>;
  let a = 0, b = 0;
  const rows = text.split('\n').filter((l) => !/^(diff --git|index |--- |\+\+\+ |similarity|rename |new file|deleted file)/.test(l)).map((l, i) => {
    const h = /^@@ -(\d+)(?:,\d+)? \+(\d+)/.exec(l);
    if (h) { a = +h[1]; b = +h[2]; return <div key={i} className="cf-d hunk"><span /><span />{l}</div>; }
    const kind = l.startsWith('+') ? 'add' : l.startsWith('-') ? 'rem' : '';
    const left = kind === 'add' ? '' : a++; const right = kind === 'rem' ? '' : b++;
    return <div key={i} className={'cf-d ' + kind}><span>{left}</span><span>{right}</span>{l || ' '}</div>;
  });
  return <div className="cf-diff" role="region" aria-label={'Wijzigingen in ' + file.path}>{rows}</div>;
}

export function ChangedFiles({ run, cycle, version, running }: { run: string; cycle: number; version: number; running: boolean }) {
  const [res, setRes] = useState<Res | null>(null);
  const [err, setErr] = useState('');
  const [query, setQuery] = useState('');
  const [hide, setHide] = useState<Set<string>>(new Set());
  const [sort, setSort] = useState<{ key: Key; up: boolean }>({ key: 'folder', up: true });
  const [tree, setTree] = useState(true);
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const [sel, setSel] = useState<string | null>(null);
  useEffect(() => {
    let live = true, timer = 0;
    const load = () => get<Res>(`/v2/runs/${run}/cycles/${cycle}/files`).then((d) => { if (live) { setRes(d); setErr(''); } })
      .catch((e) => { if (live) setErr(e instanceof Error ? e.message : String(e)); })
      .finally(() => { if (live && running) timer = window.setTimeout(load, 5000); });
    void load();
    return () => { live = false; window.clearTimeout(timer); };
  }, [run, cycle, version, running]);
  useEffect(() => { setSel(null); }, [cycle]);

  const files = res?.files ?? [];
  const counts = useMemo(() => { const m = new Map<string, number>(); for (const f of files) m.set(st(f).cls, (m.get(st(f).cls) ?? 0) + 1); return m; }, [files]);
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = files.filter((f) => !hide.has(st(f).cls) && (!q || f.path.toLowerCase().includes(q)));
    const val = (f: CF): string | number => sort.key === 'lines' ? (f.added ?? 0) + (f.deleted ?? 0) : sort.key === 'size' ? f.size ?? -1
      : sort.key === 'modified' ? f.modified ?? '' : sort.key === 'status' ? st(f).label : sort.key === 'folder' ? f.folder + '/' + f.name : f.name.toLowerCase();
    return list.sort((x, y) => { const a = val(x), b = val(y); const r = a < b ? -1 : a > b ? 1 : 0; return sort.up ? r : -r; });
  }, [files, hide, query, sort]);
  const groups = useMemo(() => {
    const m = new Map<string, CF[]>(); for (const f of shown) { const k = f.folder || '(hoofdmap)'; m.set(k, [...(m.get(k) ?? []), f]); }
    return [...m.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [shown]);
  const selected = files.find((f) => f.path === sel) ?? null;
  const plus = files.reduce((s, f) => s + (f.added ?? 0), 0), minus = files.reduce((s, f) => s + (f.deleted ?? 0), 0);
  const head = (key: Key, label: string, cls = '') => <button className={'cf-c ' + cls} onClick={() => setSort((s) => ({ key, up: s.key === key ? !s.up : true }))}>
    {label}{sort.key === key ? (sort.up ? ' ▲' : ' ▼') : ''}</button>;
  const row = (f: CF) => { const s = st(f); const max = Math.max(1, (f.added ?? 0) + (f.deleted ?? 0));
    return <div key={f.path} role="row" aria-selected={f.path === sel} className={'cf-row' + (f.path === sel ? ' sel' : '') + (tree ? ' in' : '')}
      onClick={() => setSel(f.path === sel ? null : f.path)} title={f.old ? `${f.old} → ${f.path}` : f.path}>
      <span className="cf-c name"><i className={'cf-ico ' + s.cls}>{icon(f.name)}</i><b>{f.name}</b>{f.old && <small className="muted"> ← {f.old.split('/').pop()}</small>}</span>
      <span className="cf-c folder muted">{f.folder || '(hoofdmap)'}</span>
      <span className="cf-c"><span className={'cf-st ' + s.cls}>{s.label}</span></span>
      <span className="cf-c lines">{f.binary ? <span className="muted">binair</span> : <>
        <span className="add">+{f.added ?? 0}</span> <span className="rem">−{f.deleted ?? 0}</span>
        <span className="cf-bar"><i className="add" style={{ width: `${((f.added ?? 0) / max) * 100}%` }} /><i className="rem" style={{ width: `${((f.deleted ?? 0) / max) * 100}%` }} /></span></>}</span>
      <span className="cf-c num">{size(f.size)}</span>
      <span className="cf-c num">{date(f.modified)}</span>
    </div>; };

  if (!res) return <div className="faint">{err ? 'Bestanden niet beschikbaar: ' + err : 'Bestanden laden…'}</div>;
  return <div className="cf">
    <div className="cf-bar-top">
      <strong>{files.length} {files.length === 1 ? 'bestand' : 'bestanden'} aangepast</strong>
      <span className="add">+{plus.toLocaleString('nl-NL')}</span><span className="rem">−{minus.toLocaleString('nl-NL')}</span>
      {res.live ? <span className={'chip ' + (running ? 'info' : 'idle')} title="Deze cyclus heeft nog geen eindstand: dit is wat er nu in de werkmap anders is dan na de vorige cyclus">{running ? 'live · werkmap nu' : 'niet afgerond · werkmap nu'}</span> : res.commit && <span className="muted">commit <code>{res.commit.slice(0, 8)}</code>{res.committed && ' · ' + date(res.committed)}</span>}
      <span className="spacer" />
      {[['new', 'Nieuw'], ['mod', 'Gewijzigd'], ['del', 'Verwijderd'], ['ren', 'Hernoemd']].filter(([k]) => counts.get(k)).map(([k, l]) =>
        <button key={k} className={'lv-kind cf-f ' + k + (hide.has(k) ? '' : ' on')} aria-pressed={!hide.has(k)}
          onClick={() => setHide((h) => { const n = new Set(h); if (n.has(k)) n.delete(k); else n.add(k); return n; })}><i />{l}<b>{counts.get(k)}</b></button>)}
      <input type="search" placeholder="Zoek bestand" aria-label="Zoek bestand" value={query} onChange={(e) => setQuery(e.target.value)} />
      <button className={'btn small' + (tree ? ' on' : '')} onClick={() => setTree((v) => !v)} title="Groeperen per map">{tree ? '▦ Per map' : '☰ Lijst'}</button>
    </div>
    {!files.length ? <div className="faint cf-empty">{res.live ? 'Nog geen bestanden aangepast in deze cyclus.' : 'In deze cyclus zijn geen bestanden aangepast.'}</div> : <>
      <div className="cf-head" role="row">{head('name', 'Naam')}{head('folder', 'Map', 'folder')}{head('status', 'Wijziging')}{head('lines', 'Regels')}{head('size', 'Grootte', 'num')}{head('modified', 'Gewijzigd op', 'num')}</div>
      <div className="cf-list" role="grid" aria-label="Aangepaste bestanden">
        {tree ? groups.map(([folder, list]) => <div key={folder}>
          <button className="cf-group" onClick={() => setClosed((c) => { const n = new Set(c); if (n.has(folder)) n.delete(folder); else n.add(folder); return n; })}>
            <span>{closed.has(folder) ? '▸' : '▾'}</span><i className="cf-ico dir">DIR</i>{folder}<small className="muted">{list.length}</small></button>
          {!closed.has(folder) && list.map(row)}
        </div>) : shown.map(row)}
        {!shown.length && <div className="faint cf-empty">Geen bestanden die passen bij het filter.</div>}
      </div>
    </>}
    {selected && <div className="cf-detail">
      <div className="row-in wrap"><i className={'cf-ico ' + st(selected).cls}>{icon(selected.name)}</i><strong>{selected.path}</strong>
        <span className={'cf-st ' + st(selected).cls}>{st(selected).label}</span>
        {!selected.binary && <span><span className="add">+{selected.added ?? 0}</span> <span className="rem">−{selected.deleted ?? 0}</span></span>}
        <span className="muted">{size(selected.size)} · {date(selected.modified)}</span><span className="spacer" />
        <button className="btn small" onClick={() => setSel(null)}>Sluiten</button></div>
      <Diff run={run} cycle={cycle} file={selected} />
    </div>}
  </div>;
}
