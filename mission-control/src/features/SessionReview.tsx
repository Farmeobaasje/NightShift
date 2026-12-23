import { useEffect, useState } from 'react';
import { fileUrl, get } from '../lib/api';
import type { RunEvent } from '../lib/types';
import { clock } from './ui';

export interface SView {
  decision?: {action:'approve'|'reject';time?:string};
  id: string; name: string; status: string; goal?: string; criteria?: string[]; passed?: number; total?: number;
  cycles?: number; side?: boolean; approval?: boolean; acceptance?: boolean; asked?: 'park' | 'accept' | null;
  started?: string; finished?: string; done_commit?: string;
  results?: {text:string;ok:boolean|null;kind?:string;evidence?:unknown}[];
}
interface Shot { cycle:number; file:string; page:string; viewport:string; name:string }
export function SessionReview({run,s,events}:{run:string;s:SView;events:RunEvent[]}) {
  const [images,setImages] = useState<Shot[] | null>(null);
  const [zoom,setZoom] = useState<Shot | null>(null);
  const [failed,setFailed] = useState(false);
  const cycles = events.filter(e=>e.type==='cycle' && e.session===s.id);
  const last = cycles.at(-1)?.cycle;
  const paths = new Set<string>();
  for (const e of cycles) {
    const diff = e.diff as {paths?:string[]} | undefined;
    if (Array.isArray(diff?.paths)) for (const path of diff.paths) paths.add(String(path).replace(/ \(\+\d+\/-\d+\)$/,''));
  }
  const tests = [...paths].filter(path=>/(^|[\\/])(__tests__|tests?|specs?)[\\/]|\.(test|spec)\./i.test(path));
  useEffect(()=>{
    if (last == null) return;
    let live = true;
    setFailed(false);
    void get<{shots:Shot[]}>('/v2/runs/'+run+'/screenshots').then(data=>{
      if (live) setImages(data.shots.filter(x=>x.cycle===last));
    }).catch(()=>{if(live) setFailed(true);});
    return ()=>{live=false;};
  },[run,last]);
  const rows = s.results?.length ? s.results : (s.criteria ?? []).map(text=>({text,ok:null,evidence:null,kind:''}));
  const total = s.total || rows.length;
  const decision = events.filter(e=>e.session===s.id && e.type==='approval').at(-1);
  return <div className="review-body stack">
    <strong className="review-name">{s.name}</strong>
    <div className="row-in wrap">
      <span className="chip info">{s.passed ?? 0} / {total} criteria gehaald</span>
      <span>{s.cycles ?? 0} cycli</span>
      {s.finished && <span>Afgerond om {clock(s.finished)}</span>}
      {s.done_commit && <code title={s.done_commit}>{s.done_commit.slice(0,8)}</code>}
    </div>
    {!!total && <progress aria-label="Criteria gehaald" max={total} value={s.passed ?? 0}/>}
    {decision && <div className="muted">Laatste besluit om {clock(decision.t)} · {decision.decision==='approve'?'Goedgekeurd':'Afgewezen'} {decision.note ? '· '+String(decision.note) : ''}</div>}
    {!!tests.length && <div className="banner warn"><strong>Testbestanden gewijzigd in deze sessie</strong><span>{tests.join(' · ')}</span></div>}
    <div className="review-goal">{s.goal}</div>
    {last != null && <details>
      <summary>Screenshots bekijken · cyclus {last}</summary>
      {failed ? <span>Beelden konden niet worden geladen.</span> : !images ? <span>Beelden laden…</span> : !images.length ? <span className="muted">Geen screenshots voor deze cyclus.</span> :
        <div className="review-images">{images.map(x=><button type="button" className="shot" key={x.file} onClick={()=>setZoom(x)}>
          <img loading="lazy" src={fileUrl(run,x.file)} alt={x.name}/><div>{x.viewport} · {x.page}</div>
        </button>)}</div>}
    </details>}
    {zoom && <button className="lightbox" aria-label="Afbeelding sluiten" onClick={()=>setZoom(null)}><img src={fileUrl(run,zoom.file)} alt={zoom.name}/></button>}
    <h3>Acceptatiecriteria</h3>
    {rows.map((r,i)=><div className="review-check" key={i}>
      <span className={'chip '+(r.ok===true?'ok':r.ok===false?'warn':'idle')}>{r.ok===true?'Gehaald':r.ok===false?'Niet gehaald':'Open'}</span>
      <div><div>{r.text}</div>{r.evidence!=null && <div className="muted small">{r.kind==='model'?'Modeloordeel · ':''}{typeof r.evidence==='string'?r.evidence:JSON.stringify(r.evidence)}</div>}</div>
    </div>)}
    <details><summary>Gemelde bestandswijzigingen ({paths.size})</summary>
      {[...paths].map(p=><div key={p} className="mono">{p}</div>)}
      {!paths.size && <span className="muted">Geen bestandsnamen in de geladen gebeurtenissen.</span>}
    </details>
  </div>;
}
