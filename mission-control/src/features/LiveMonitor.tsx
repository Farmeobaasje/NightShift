import { useEffect, useState } from 'react';
import { fileUrl, get } from '../lib/api';
import { Modal } from './form';
import './LiveMonitor.css';
import { LogViewer } from './LogViewer';

type Progress = { started: string; at: string; level?: string; step: string; route?: string; size?: string;
  width?: number; height?: number; done: number; total: number; errors: number; crawl?: boolean; shot?: string; shotAt?: number; approximate?: boolean };
export type Snapshot = { cycle?: number; status?: string; phase?: string; checking?: boolean; qa?: Progress; lines?: string[]; activities?: string[] };

const clock = (ms: number) => new Date(ms).toLocaleTimeString('nl-NL');
const elapsed = (ms: number) => {
  const s = Math.max(0, Math.floor(ms/1000));
  return [Math.floor(s/3600), Math.floor(s/60)%60, s%60].map(n=>String(n).padStart(2,'0')).join(':');
};

export function LiveMonitor({run, log=false, active=true}: {run:string; log?:boolean; active?:boolean}) {
  const [data,setData] = useState<Snapshot>();
  const [error,setError] = useState(false);
  const [now,setNow] = useState(Date.now);
  const [zoom,setZoom] = useState('');
  useEffect(()=>{
    let alive = true, timer = 0;
    async function poll() {
      try {
        const snap = await (get<Snapshot>(`/v2/runs/${run}/live-monitor?log=${log?1:0}`));
        if (alive) { setData(snap); setError(false); }
      } catch { if (alive) setError(true); }
      if (alive && active) timer=window.setTimeout(poll,document.hidden ? 8000 : 2000);
    }
    void poll();
    return ()=>{alive=false;window.clearTimeout(timer);};
  },[run,log,active]);
  useEffect(()=>{
    if (!data?.checking) return;
    const id=window.setInterval(()=>setNow(Date.now()),1000);
    return ()=>window.clearInterval(id);
  },[data?.checking]);
  const q=data?.qa;
  const shot=q?.shot && (fileUrl(run,q.shot)+'&v='+q.shotAt);
  const age=q ? now-Date.parse(q.at) : 0;
  const live=active && data?.checking && !error;
  const pct=q?.total ? Math.min(100,Math.floor(q.done*100/q.total)) : 0;
  return <div className="stack ns-monitor">
    {error && <div role="alert" className="banner warn">Geen nieuwe gegevens. De laatste stand blijft zichtbaar. Opnieuw verbinden…</div>}
    {q && (log || data.checking) ? <section className="card ns-progress">
      <div className="stack">
        <div className="row-in wrap"><h3>Browsercontrole · cyclus {data.cycle} {q.level}</h3>
          <span className={'chip '+(live ? 'info':'idle')}>{live ? q.step : 'Laatste meting'}</span>
          <span className="spacer"/><strong>Verstreken {elapsed((live?now:Date.parse(q.at))-Date.parse(q.started))}</strong>
        </div>
        <div className="row-in wrap"><strong className="ns-route">{q.route || 'Pagina laden…'}</strong>
          <span>{q.size} {q.width && q.height ? ' · '+q.width+' × '+q.height : ''}</span>
          <span className="spacer"/><strong>{q.done} van {q.total} controles · {pct}%</strong>
        </div>
        <progress aria-label="Afgeronde browsercontroles" max={q.total||1} value={q.done}/>
        <div className="row-in wrap muted">
          <span>{q.approximate ? 'Laatste waarneming' : 'Laatste stap'} om {clock(Date.parse(q.at))}</span>
          {q.errors>0 && <span className="chip warn">{q.errors} {q.errors===1?'fout':'fouten'}</span>}
          {live && age>60000 && <span className="chip warn">Al {Math.floor(age/1000)} s geen nieuwe stap</span>}
        </div>
        <small className="muted">Eén controle per pagina en schermformaat. {q.crawl && 'Het totaal kan groeien als de browser meer pagina’s vindt.'} {q.approximate && 'Deze run meldt alleen afgeronde pagina’s en opgeslagen beelden. De huidige stap kan verder zijn.'}</small>
      </div>
      {log && (shot ? <button className="ns-shot" onClick={()=>setZoom(shot)} aria-label="Laatste screenshot vergroten">
        <img src={shot} alt="Laatste screenshot"/><span>Laatste screenshot · {clock(q.shotAt!)}</span>
      </button> : <div className="muted">Nog geen screenshot</div>)}
    </section> : log && <div className="muted">{data ? 'Momenteel geen browsercontrole.' : 'Gegevens laden…'}</div>}
    {log && <LogViewer run={run} active={active} />}
    {zoom && <Modal wide title="Screenshot" onClose={()=>setZoom('')}><img style={{maxWidth:'100%',margin:'auto'}} src={zoom} alt="Vergrote screenshot"/></Modal>}
  </div>;
}