import { useEffect, useState } from 'react';
import { get, post } from '../lib/api';
import type { Draft, SessionDef } from '../lib/ops';
import { Toggle } from './form';

export interface Proposal {token:string; sessions:SessionDef[]}
interface Props {
  run:string; plans:Proposal[]; active:boolean; continuation:boolean; waiting:boolean;
  busy:boolean; blocked:boolean; setBusy:(v:boolean)=>void; save:(plans:Proposal[])=>void;
  reload:()=>void; started:(id:string)=>void; message:(s:string)=>void;
}

export function AcceptedSessions({run,plans,active,continuation,waiting,busy,blocked,setBusy,save,reload,started,message}:Props) {
  const [downloads,allow]=useState(false);
  const [error,setError]=useState('');
  const [preview,setPreview]=useState<Draft|null>(null);
  const sessions=plans.flatMap(p=>p.sessions);
  const path='/v2/runs/'+run;
  useEffect(()=>{
    let live=true;
    allow(false);setPreview(null);
    if(continuation) void get<Draft>(path+'/continue').then(d=>{if(live)setPreview(d);}).catch(e=>{if(live)setError(String(e));});
    return ()=>{live=false;};
  },[continuation,path]);

  async function proceed() {
    if(busy || blocked)return;
    setBusy(true);setError('');message('');
    let applied=0;
    try {
      const current=await get<{active:string|null}>('/v2/overview');
      if(current.active && current.active!==run)throw Error('Er loopt een ander project. Je sessies blijven klaarstaan.');
      if((current.active===run)!==active)throw Error('De runstatus is veranderd. Controleer het plan opnieuw.');
      const additions:SessionDef[]=[];
      let draft:Draft|undefined;
      for(const plan of plans) {
        const result=await post<{draft?:Draft;added?:number}>(path+'/sessions/approve-plan',{...plan,approved:true});
        if(result.draft) {
          if(applied)throw Error('De run eindigde tijdens het toevoegen. Controleer de resterende sessies.');
          const ids=new Set(plan.sessions.map(s=>s.id));
          const rows=result.draft.sessions.filter(s=>ids.has(s.id));
          if(rows.length!==ids.size)throw Error('Niet alle voorgestelde sessies zijn teruggevonden.');
          additions.push(...rows);
          draft={...result.draft,sessions:[...result.draft.sessions.filter(s=>!ids.has(s.id)),...additions]};
        } else {
          if(result.added!==plan.sessions.length)throw Error('De service heeft het toevoegen niet bevestigd.');
          applied++;
        }
      }
      if(draft) {
        if(applied || !continuation || !downloads || !preview || draft.project!==preview.project || draft.direct_work!==preview.direct_work || draft.model!==preview.model)
          throw Error('De vervolginstellingen zijn veranderd. Controleer het project opnieuw.');
        const result=await post<{run:string;started:boolean}>('/v2/start',{draft,downloads_ok:downloads,queue_if_busy:false});
        if(!result.started || !result.run)throw Error('Start van de vervolgrun is niet bevestigd.');
        save([]);started(result.run);return;
      }
      if(!active) await post(path+'/resume',{});
      save([]);
      message(sessions.length+' sessie(s) toegevoegd. '+(waiting?'De huidige sessie wacht nog op jouw besluit.':active?'Het project werkt verder in de bestaande run.':'De run is hervat.'));
      started(run);
    } catch(e) {
      if(applied && applied<plans.length)save(plans.slice(applied));
      setError((applied ? 'Er zijn al sessies toegevoegd. Controleer het sessieplan. ':'')+(e instanceof Error?e.message:String(e)));
    } finally {setBusy(false);reload();}
  }

  return <section className="card stack accepted-plan">
    <div className="row-in wrap"><strong>Geaccepteerd · {sessions.length} {sessions.length===1?'sessie':'sessies'}</strong>
      <span className="chip info">Nog niet gestart</span></div>
    <div className="muted">Lokaal bewaard voor dit project. Geef hierboven meer feedback om nog een voorstel toe te voegen.</div>
    <div className="accepted-rows">
      {plans.map(plan=>plan.sessions.map(s=><div key={s.id} className="row-in">
        <details><summary>{s.name} · {s.criteria.length} criteria</summary><p>{s.goal}</p>
          <ol>{s.criteria.map((c,i)=><li key={i}>{c}</li>)}</ol>
          {s.approval && <span>Wacht bij oplevering op goedkeuring</span>}
        </details>
        <button className="btn small ghost" disabled={busy} onClick={()=>{
          if(confirm('“'+s.name+'” uit het vervolgplan halen?'))save(plans.map(p=>({...p,sessions:p.sessions.filter(row=>row.id!==s.id)})).filter(p=>p.sessions.length));
        }}>Uit plan</button>
      </div>))}
    </div>
    {continuation ? <>
      <div>Start één vervolgrun op de laatste projectversie.</div>
      {preview && <div className="muted">
        {preview.direct_work?'Direct in de projectmap':'In een nieuwe werkkopie'} · {preview.project} · {preview.hours} uur · {preview.model}
        {!!preview.sessions.length && <details><summary>Ook meenemen · {preview.sessions.length} openstaande sessie(s)</summary>
          <ol>{preview.sessions.map(s=><li key={s.id}>{s.name}</li>)}</ol></details>}
        <details><summary>Instellingen en rechten</summary>
          <div>{preview.preset} · MCP-tools · {Object.keys(preview.mcp || {}).join(', ') || 'geen'}</div>
          <div>Commando’s {preview.allow_commands?'aan':'uit'} · Netwerk voor commando’s {preview.command_network?'aan':'uit'} · Pakketten {preview.allow_model_packages?'aan':'uit'} · Web {preview.allow_fetch?'aan':'uit'} · Codex {preview.codex.enabled?'aan':'uit'}</div>
        </details>
      </div>}
      <Toggle label="Docker-images en projectafhankelijkheden mogen worden gedownload" checked={downloads} disabled={busy} onChange={allow}/>
    </> : <div>{active?'Voeg deze sessies achteraan toe aan de lopende run.':'Voeg deze sessies toe en hervat de bestaande run. Niet-geverifieerde wijzigingen worden eerst vastgelegd.'} {waiting && 'De huidige sessie wacht nog op jouw besluit.'}</div>}
    {blocked && <div className="muted">Rond eerst het openstaande voorstel af of verwerp het.</div>}
    {error && <div role="alert" className="banner warn">{error}</div>}
    <div><button className="btn primary" disabled={busy || blocked || (continuation && (!preview || !downloads))} onClick={proceed}>{busy?'Bezig…':'Verder met project'}</button></div>
  </section>;
}
