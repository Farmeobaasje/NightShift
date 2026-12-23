import { useEffect, useMemo, useRef, useState } from 'react';
import { fileUrl, get } from '../lib/api';

import { indexCycles, activityText } from '../lib/cycleActivity';
import type { RunEvent } from '../lib/types';
import { clock, fmtSeconds } from './ui';

interface Shot { cycle: number; file: string; name: string; page: string; viewport: string; bytes: number }
interface Index { shots: Shot[]; pages: string[]; viewports: string[]; cycles: number[] }

/** Screenshot Studio: every browser-QA screenshot, per page and viewport, and two cycles side by side. */
export function ShotsView({ run, events }: { run: string; events: RunEvent[] }) {
  const {history,version} = useMemo(()=>indexCycles(events),[events]);
  const list = useRef<HTMLDivElement>(null);
  const [all,setAll] = useState(true);
  const [error,setError] = useState('');
  const [idx, setIdx] = useState<Index | null>(null);
  const [page, setPage] = useState('');
  const [vp, setVp] = useState('desktop');
  const [mode, setMode] = useState<'grid' | 'compare'>('grid');
  const [a, setA] = useState<number | null>(null);
  const [b, setB] = useState<number | null>(null);
  const [zoom, setZoom] = useState<Shot | null>(null);
  const [slider, setSlider] = useState(50);
  useEffect(() => {
    let live=true;
    void get<Index>(`/v2/runs/${run}/screenshots`).then((d) => {
      if (!live) return;
      setError(''); setIdx(d); setPage((p) => p || d.pages[0] || ''); setVp((v) => (d.viewports.includes(v) ? v : d.viewports[0] ?? ''));
    }).catch(()=>{if(live)setError('Screenshots konden niet worden vernieuwd.');});
    return ()=>{live=false;};
  }, [run, version]);
  useEffect(()=>{list.current?.scrollTo(0,0);setA(null);setB(null);},[page,vp,all]);
  const pick = useMemo(() => (cy: number | null) => idx?.shots.find((s) => s.cycle === cy && s.page === page && s.viewport === vp), [idx, page, vp]);
  if (!idx) return <div className="faint">{error || 'Screenshots laden…'}</div>;
  if (!idx.shots.length) return <div className="card faint">Nog geen screenshots van de browsercontrole in deze run.</div>;
  const rows = idx.shots.filter(s=>s.page===page && ((mode==='grid' && all) || s.viewport===vp));
  const cycles = [...new Set(rows.map(s=>s.cycle))].sort((x,y)=>y-x);
  const left = a ?? cycles.at(-1) ?? null;
  const right = b ?? cycles[0] ?? null;
  const sa = pick(left); const sb = pick(right);
  return (
    <div className="stack">
      {error && <div role="alert">{error}</div>}
      <div className="card row-in wrap">
        <div className="seg">{idx.pages.map((p) => <button key={p} className={p === page ? 'on' : ''} onClick={() => setPage(p)}>{p}</button>)}</div>
        <div className="seg">{mode==='grid' && <button className={all?'on':''} onClick={()=>setAll(true)}>Alle formaten</button>}
          {idx.viewports.map((v) => <button key={v} className={v === vp && (!all || mode==='compare') ? 'on' : ''} onClick={() => {setVp(v);setAll(false);}}>{v}</button>)}</div>
        <span className="spacer" />
        <div className="seg"><button className={mode === 'grid' ? 'on' : ''} onClick={() => setMode('grid')}>Per cyclus</button><button className={mode === 'compare' ? 'on' : ''} onClick={() => setMode('compare')}>Vergelijken</button></div>
      </div>
      {mode === 'grid' && (
        <>
        <div className="row-in wrap"><b>{cycles.length} cycli met beeld</b><span className="muted">Nieuwste bovenaan · klik om te vergroten</span><span className="spacer"/>
          {!!cycles.length && <button className="btn small" onClick={()=>list.current?.scrollTo(0,0)}>Naar nieuwste · {cycles[0]}</button>}
        </div>
        <div className="shot-grid" ref={list} role="region" aria-label="Screenshotgeschiedenis" tabIndex={0}>{cycles.map(cy=>{
          const item = history.get(cy);
          return <div key={cy} className="card stack">
            <div className="row-in wrap"><strong>Cyclus {cy}</strong>
              <span>{item?.name || (cy===0?'Nulmeting':'')}</span><span className="spacer"/>
              <span className="muted small">{clock(item?.start)} {typeof item?.end?.seconds==='number' && ' · '+fmtSeconds(item.end.seconds)}</span>
            </div>
            <div className="muted small">{activityText(cy,item)}</div>
            <div className="shot-row">{rows.filter((s) => s.cycle === cy).map((s) => (
              <figure key={s.file} onClick={() => setZoom(s)}><img loading="lazy" src={fileUrl(run, s.file)} alt={`${s.page} ${s.viewport} cyclus ${cy}`} /><figcaption>{s.viewport}</figcaption></figure>))}
            </div>
          </div>;
        })}</div>
        </>
      )}
      {mode === 'compare' && (
        <div className="card">
          <div className="row-in"><label>Links: <select value={left ?? ''} onChange={(e) => setA(Number(e.target.value))}>{cycles.map((c) => <option key={c} value={c}>cyclus {c}</option>)}</select></label>
            <label>Rechts: <select value={right ?? ''} onChange={(e) => setB(Number(e.target.value))}>{cycles.map((c) => <option key={c} value={c}>cyclus {c}</option>)}</select></label>
            <span className="faint small">Sleep de schuif om voor/na te vergelijken.</span></div>
          {sa && sb ? (<>
            <input type="range" className="cmp-range" min={0} max={100} value={slider} onChange={(e) => setSlider(Number(e.target.value))} />
            <div className="compare-scroll"><div className="compare">
              <img src={fileUrl(run, sb.file)} alt="rechts" />
              <img className="overlay" style={{ clipPath: `inset(0 ${100 - slider}% 0 0)` }} src={fileUrl(run, sa.file)} alt="links" />
              <div className="divider" style={{ left: `${slider}%` }} />
            </div></div>
          </>) : <div className="faint">Een van beide cycli heeft geen beeld voor {page} · {vp}.</div>}
        </div>
      )}
      {zoom && <div className="lightbox" onClick={() => setZoom(null)}><img src={fileUrl(run, zoom.file)} alt={zoom.name} /><div className="cap">Cyclus {zoom.cycle} · {zoom.page} · {zoom.viewport}</div></div>}
    </div>
  );
}
