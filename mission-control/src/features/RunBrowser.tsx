import { get } from '../lib/api';
import { projectKey, projectLabel, type RunLibrary } from '../lib/runLibrary';
import { RunMenu, type MenuTarget } from './RunMenu';
import { useState, type MouseEvent } from 'react';
import type { RunSummary } from '../lib/types';
import { STATUS, StatusChip } from './ui';

type Props = {
  library:RunLibrary; deleted:(ids:string[])=>void;
  runs: RunSummary[];
  selected: string | null;
  active: string | null;
  loaded: boolean;
  onSelect: (id: string) => void;
};

const normalize = (path: string) => path.replace(/[\\/]+/g, '/').replace(/\/$/, '').toLowerCase();
const months = 'jan feb mrt apr mei jun jul aug sep okt nov dec'.split(' ');
function timestamp(id: string) {
  const match = /^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)/.exec(id);
  if (!match) return id;
  const [, year, month, day, hour, minute] = match;
  return day + ' ' + months[Number(month) - 1] + (Number(year) === new Date().getFullYear() ? '' : ' ' + year) + ' · ' + hour + ':' + minute;
}

type Folder = { path: string; name: string; items: RunSummary[] };

export function RunBrowser({ library, deleted, runs, selected, active, loaded, onSelect }: Props) {
  const [archive,setArchive]=useState(false);
  const [loadingAll,loadAll]=useState(false);
  async function deleteAll() {
    loadAll(true);
    try {
      const result=await get<{ids:string[];active:string|null}>('/v2/run-ids');
      if(!result.ids.length){alert('Geen verwijderbare runs gevonden.');return;}
      setMenu({x:0,y:0,archive:false,all:true,ids:result.ids,title:'Alle runs verwijderen · '+result.ids.length});
    } catch(e) {alert(e instanceof Error?e.message:String(e));}
    finally {loadAll(false);}
  }
  const [menu,setMenu]=useState<MenuTarget|null>(null);
  function show(e:MouseEvent<HTMLButtonElement>,title:string,items:RunSummary[],folder?:string) {
    e.preventDefault();
    const rect=e.currentTarget.getBoundingClientRect();
    setMenu({x:e.clientX || rect.left+20,y:e.clientY || rect.bottom,title,folder,archive,ids:items.map(r=>r.id).sort().reverse()});
  }
  const archivedCount=runs.filter(library.archived).length;
  const [visible, setVisible] = useState(true);
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState('');
  const [alpha, setAlpha] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [filtered, setFiltered] = useState<Record<string, boolean>>({});
  const needle = normalize(query.trim());
  const filtering = !!(needle || status);
  const choices = filtering ? filtered : expanded;
  const change = filtering ? setFiltered : setExpanded;
  const folders = new Map<string, Folder>();
  const names = new Map<string, number>();
  const counts = new Map<string, number>();
  let total = 0;
  // Candidate directories are per-run copies. Keep them under their original project.
  for (const r of runs) {
    const path = r.project || r.source_host || r.id;
    if(library.archived(r)!==archive)continue;
    const key = projectKey(r);
    let folder = folders.get(key);
    if (!folder) {
      const name = library.options[key]?.name || projectLabel(r);
      folder = { path, name, items: [] };
      folders.set(key, folder);
      const label = name.toLowerCase();
      names.set(label, (names.get(label) ?? 0) + 1);
    }
    if (needle && ![folder.name, path, r.first_session, r.source_host, r.workdir, r.id, r.idea, r.session?.name, timestamp(r.id)].some(v => v && normalize(v).includes(needle))) continue;
    const state = r.status || 'UNKNOWN';
    counts.set(state, (counts.get(state) ?? 0) + 1);
    if (status && state !== status) continue;
    folder.items.push(r);
    total++;
  }
  const contains = (f: Folder, id: string | null) => f.items.some(r => r.id === id);
  const groups = [...folders].filter(([, f]) => f.items.length);
  for (const [, f] of groups) f.items.sort((a, b) => Number(library.pins.includes(b.id))-Number(library.pins.includes(a.id)) || b.id.localeCompare(a.id));
  groups.sort(([ka, a], [kb, b]) => Number(library.projects.includes(kb))-Number(library.projects.includes(ka)) || Number(contains(b, active)) - Number(contains(a, active)) ||
    (alpha ? a.name.localeCompare(b.name, 'nl', { numeric: true }) : newest(b).localeCompare(newest(a))));
  function newest(f:Folder){ return f.items.reduce((id,r)=>r.id>id?r.id:id,''); }
  const open = (key: string, f: Folder) => choices[key] ?? (filtering || contains(f, active) || contains(f, selected));
  const allOpen = groups.every(([k, f]) => open(k, f));
  const reset = () => { setQuery(''); setStatus(''); setFiltered({}); };

  return <section className={'run-browser' + (visible ? ' expanded' : '')} aria-label="Runs">
    <div className="rb-heading">
      <button aria-expanded={visible} onClick={() => setVisible(!visible)}>
        <i /> Runs <span aria-live="polite">{total}</span>
      </button>
      {visible && groups.length > 0 && <button onClick={() => change(Object.fromEntries(groups.map(([key]) => [key, !allOpen])))}>
        {allOpen ? 'Alles inklappen' : 'Alles uitklappen'}
      </button>}
    </div>
    {visible && <>
      <div className="rb-controls">
        <div className="rb-switch">
          <button aria-pressed={!archive} onClick={()=>{setArchive(false);reset();}}>Runs · {runs.length-archivedCount}</button>
          <button aria-pressed={archive} onClick={()=>{setArchive(true);reset();}}>Archief · {archivedCount}</button>
        </div>
        <input type="search" aria-label="Runs zoeken" placeholder="Zoek map, sessie of run-ID" value={query}
          onChange={e => { setQuery(e.target.value); setFiltered({}); }} />
        <select aria-label="Filter op status" value={status} onChange={e => { setStatus(e.target.value); setFiltered({}); }}>
          <option value="">Alle statussen</option>
          {[...new Set([...counts.keys(), ...(status ? [status] : [])])].map(s =>
            <option key={s} value={s}>{STATUS[s]?.[0] ?? (s === 'UNKNOWN' ? 'onbekend' : s)} ({counts.get(s) ?? 0})</option>)}
        </select>
        <select aria-label="Mappen sorteren" value={alpha ? 'az' : 'new'} onChange={e => setAlpha(e.target.value === 'az')}>
          <option value="new">Recent</option><option value="az">A–Z</option>
        </select>
        {filtering && <button onClick={reset}>Filters wissen</button>}
      </div>
      <div className="rb-list">
        {groups.map(([key, f]) => {
          const shown = open(key, f);
          return <div className="rb-group" key={key}>
            <button className="rb-folder" title={f.path+' · Rechtermuisknop voor opties'} onContextMenu={e=>show(e,f.path || f.name,f.items,key)} aria-expanded={shown} onClick={() => change({ ...choices, [key]: !shown })}>
              <i /><span>{library.projects.includes(key) && <em aria-label="Vastgezet">★ </em>}{f.name}</span>
              {contains(f, active) && <b>actief</b>}<small>{f.items.length}</small>
              {names.get(f.name.toLowerCase())! > 1 && <sub>{f.items[0].project || f.items[0].id}</sub>}
            </button>
            {shown && f.items.map(r => <button key={r.id} className="rb-entry" onContextMenu={e=>show(e,r.id,[r])} aria-current={r.id === selected}
              title={[r.id, r.workdir, r.session?.name || r.first_session].filter(Boolean).join('\n')} aria-label={r.id + ' ' + (STATUS[r.status ?? '']?.[0] ?? r.status ?? '')}
              onClick={() => onSelect(r.id)}>
              <span>{library.pins.includes(r.id) && <em aria-label="Vastgezet">★ </em>}{timestamp(r.id)}</span><StatusChip status={r.status} />
              <span className="rb-session">{r.session?.name || r.first_session || r.id}</span>
            </button>)}
          </div>;
        })}
        {!total && loaded && <div className="faint">{filtering ? 'Geen runs gevonden.' : archive?'Het archief is leeg.':'Nog geen runs.'}</div>}
      </div>
      {!!runs.length && <button className="rb-delete-all" disabled={loadingAll} onClick={deleteAll}>
        {loadingAll?'Runs ophalen…':'Alle runs verwijderen…'}
      </button>}
    </>}
    {menu && <RunMenu target={menu} library={library} active={active} close={()=>setMenu(null)} deleted={deleted}/>}
  </section>;
}
