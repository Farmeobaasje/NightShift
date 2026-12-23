import {useEffect, useState} from 'react';
import {get} from '../lib/api';

type Trace = {
  ok?:boolean; cycle?:number; error?:string; qt?:string; entry?:string; sha256?:string;
  before?:string; after?:string; closed?:boolean; process_exit?:number;
  steps?:{target:string; changed:boolean; frames:{sha256:string;ms:number}[]}[];
};

export function QmlCheck({run,cycle,status}:{run:string;cycle?:number;status?:string}) {
  const [trace,setTrace]=useState<Trace>({});
  useEffect(()=>{
    let current=true;
    setTrace({});
    get<Trace>('/v2/runs/'+encodeURIComponent(run)+'/qt-probe')
      .then(t=>{if(current)setTrace(t);}).catch(()=>{if(current)setTrace({});});
    return ()=>{current=false;};
  },[run,cycle,status]);
  if(trace.ok===undefined)return null;
  return <section className="card stack tight" style={{marginBottom:16}}>
    <div className="row-in wrap">
      <strong>QML-proef in Docker · cyclus {trace.cycle}</strong>
      <span className={'chip '+(trace.ok?'ok':'warn')}>{trace.ok?'Uitgevoerd':'Mislukt'}</span>
      <span className="muted">{trace.entry}</span>
    </div>
    {!trace.ok?<span role="alert">{trace.error}</span>:<>
      <div>Qt {trace.qt} · {trace.steps?.length} klikken · {trace.steps?.filter(s=>s.changed).length} beeldwisselingen · {trace.closed && trace.process_exit===0?'Venster en proces afgesloten':'Afsluiten onbevestigd'}</div>
      <div className="row-in wrap" style={{gap:14}}>
        {([['Bij het openen',trace.before],['Na bediening',trace.after]] as const).map(([label,image])=>
          <figure key={label} style={{margin:0,flex:'0 1 320px'}}><img alt={label} src={'data:image/png;base64,'+image} style={{width:'100%',borderRadius:8}}/>
          <figcaption className="small">{label}</figcaption></figure>)}
      </div>
      <details><summary>Bediening en bronbestand</summary>
        {trace.steps?.map((step,i)=><div key={i}>{i+1} · {step.target} · {step.changed?'Beeld gewijzigd':'Geen zichtbare wijziging'} · {new Set(step.frames.map(f=>f.sha256)).size} verschillende beelden</div>)}
        <div className="small" style={{overflowWrap:'anywhere'}}>SHA-256 · {trace.sha256}</div>
      </details>
      <div className="muted">Deze proef meet het gedrag in een apart Qt-venster. Uitvoering op de doelhardware vereist eigen bewijs.</div>
    </>}
  </section>;
}
