import { useEffect, useState } from 'react';
import { get, post } from '../lib/api';
import type { Job, SessionDef } from '../lib/ops';
import { Field, Modal, Toggle } from './form';
import { BootFilePicker } from './Bootstraps';

import { AcceptedSessions, type Proposal } from './AcceptedSessions';
interface FromBoot { name: string; path: string; variant: string }
interface Saved { feedback: string; job?: string; proposal?: Proposal & { bootstrap?: FromBoot }; question?: string; variants?: string[] }
interface Props {
  plans:Proposal[]; setPlans:(plans:Proposal[])=>void; run: string; active: boolean; continuation:boolean; waiting: boolean;
  reload: () => void; started:(id:string)=>void; bootPick?: number;
}

export function FollowUp({plans,setPlans,run,active,continuation,waiting,reload,started,bootPick=0}: Props) {
  const key = 'nightshift.followup.'+run;
  const save=(next:Proposal[])=>{
    try {
      const storage=key+'.accepted';
      if(next.length)localStorage.setItem(storage,JSON.stringify(next));else localStorage.removeItem(storage);
    } catch {setStorageError(true);}
    setPlans(next);
  };
  const [data,setData] = useState<Saved>(() => {
    try { return JSON.parse(localStorage.getItem(key) || 'null') || {feedback:''}; }
    catch { return {feedback:''}; }
  });
  useEffect(() => {
    let live = true;
    void get<Proposal & {recovered_feedback?:string}>('/v2/runs/'+run+'/sessions/recovered').then(result => {
      if (!live || plans.some(p=>p.token===result.token) || !result.recovered_feedback || localStorage.getItem(key+'.dismissed') === result.token) return;
      const original = result.recovered_feedback;
      setData(d => d.job || d.proposal || d.question || (d.feedback.trim() && d.feedback.trim() !== original) ? d :
        {feedback:original,proposal:{token:result.token,sessions:result.sessions}});
    }).catch(() => undefined);
    return () => {live=false;};
  },[run,key,plans]);
  const [editing,setEditing] = useState('');
  const [busy,setBusy] = useState(false);
  const [message,setMessage] = useState('');
  const [error,setError] = useState('');
  const [storageError,setStorageError] = useState(false);
  const [picking,setPicking] = useState(false);
  useEffect(() => { if (bootPick) setPicking(true); }, [bootPick]);
  // 16-12 owner: follow-up sessions from a new bootstrap file. Same proposal as Codex makes: review, edit, accept.
  const fromBootstrap = async (path:string, variant?:string) => {
    setPicking(false);setBusy(true);setError('');setMessage('');
    try {
      const r = await post<Proposal & {bootstrap:FromBoot; variants:string[]}>(base+'from-bootstrap',{path,variant});
      setData(d => ({feedback:d.feedback,proposal:{token:r.token,sessions:r.sessions,bootstrap:r.bootstrap},variants:r.variants}));
    } catch (e) { setError(e instanceof Error ? e.message.replace(/^ValueError: /,'') : String(e)); }
    finally { setBusy(false); }
  };
  const {feedback,proposal,job} = data;
  const rows = proposal?.sessions ?? [];
  const deliveries = rows.filter(s=>s.kind!=='diagnostic' && s.visual_workflow!=='prototype');
  const base = '/v2/runs/'+run+'/sessions/';

  useEffect(() => {
    try {
      if (data.feedback || data.job || data.proposal) localStorage.setItem(key,JSON.stringify(data));
      else localStorage.removeItem(key);
      setStorageError(false);
    } catch { setStorageError(true); }
  },[key,data]);
  useEffect(() => {
    if (!job) return;
    let live = true;
    const poll = async () => {
      try {
        const {jobs} = await get<{jobs:Job[]}>('/v2/jobs');
        if (!live) return;
        const task = jobs.find(x => x.id === job && x.kind === 'followup' && x.label === run);
        if (!task || task.state === 'failed') {
          setMessage('');
          setError(task?.error?.replace(/^ValueError: /,'') || 'Taak niet meer beschikbaar. Maak opnieuw een voorstel.');
          setData(d => ({...d,job:undefined}));
        } else if (task.state === 'done') {
          setMessage('');
          const result = task.result as Proposal & {question?:string};
          setError('');
          setData(d => ({feedback:d.feedback,question:result.question,proposal:result.question ? undefined : result}));
        } else { setError(''); setMessage(task.progress || 'Codex maakt een voorstel…'); }
      } catch { if (live) setError('Geen verbinding. Night Shift probeert het opnieuw.'); }
    };
    void poll();
    const timer = window.setInterval(poll,1300);
    return () => {live=false;window.clearInterval(timer);};
  },[job,run]);
  const request = async (approve:boolean) => {
    setBusy(true);setError('');setMessage('');
    try {
      if (!approve) {
        const task = await post<Job>(base+'propose',{feedback});
        setData(d => ({...d,job:task.id,question:undefined}));
      } else if (proposal) {
        const sessions=rows.map(s=>({...s,criteria:s.criteria.map(c=>c.trim()).filter(Boolean)}));
        if(sessions.some(s=>!s.name.trim() || !s.goal?.trim() || !s.criteria.length))throw Error('Geef iedere sessie een naam, doel en criteria.');
        const result=await post<{errors:Record<string,string[]>}>('/v2/sessions/validate',{sessions});
        const errors=Object.values(result.errors).flat();
        if(errors.length)throw Error(errors.join(' · '));
        save([...plans.filter(p=>p.token!==proposal.token),{token:proposal.token,sessions}]);
        try {localStorage.setItem(key+'.dismissed',proposal.token);} catch {setStorageError(true);}
        setData({feedback:''});setEditing('');
        setMessage('Geaccepteerd. Voeg nog een voorstel toe of kies Verder met project.');
      }
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  };
  const update = (sessions:SessionDef[]) => {
    if (proposal) setData({...data,proposal:{...proposal,sessions}});
    setError('');
  };
  const move = (from:number,to:number) => {
    const next = rows.slice();
    next.splice(to,0,...next.splice(from,1));
    update(next);
  };
  return <section className="card stack">
    <div className="sec-head"><h3>Projectfeedback · vervolgsessies</h3>
      {proposal && <span className="chip info">Concept · nog niet toegevoegd</span>}
    </div>
    <Field label="Wat wil je in de volgende sessie verbeteren?" hint="Codex leest de projectcode en maakt zelf de sessies, doelen en acceptatiecriteria. Je kunt direct goedkeuren of eerst iets aanpassen.">
      <textarea rows={3} maxLength={16000} placeholder="Bijvoorbeeld: op mobiel valt het menu over de titel. Maak ook de verzendknop duidelijker." value={feedback}
        disabled={busy || !!job || !!proposal} onChange={e => {setMessage('');setData({...data,feedback:e.target.value});}} />
    </Field>
    {data.question && <div className="banner info">Codex vraagt om verduidelijking. {data.question}</div>}
    {job ? <div className="row-in wrap"><span role="status">{message || 'Codex maakt een voorstel…'}</span>
      <button className="btn small" onClick={() => void post('/v2/jobs/cancel',{id:job}).catch(e => setError(String(e)))}>Annuleren</button></div>
      : !proposal && <div className="row-in wrap"><button className="btn primary" disabled={!feedback.trim() || busy} onClick={() => request(false)}>Laat Codex vervolgsessies maken</button>
        <span className="faint small">of</span>
        <button className="btn" disabled={busy} title="Gebruik de sessies uit een .nsboot.json als vervolgsessies" onClick={() => setPicking(true)}>Vervolgsessies uit bootstrap…</button>
        {message && <span role="status">{message}</span>}</div>}
    {!!plans.length && <AcceptedSessions run={run} plans={plans} active={active} continuation={continuation}
      waiting={waiting} busy={busy} blocked={!!job || !!proposal} setBusy={setBusy} save={save}
      reload={reload} started={started} message={setMessage}/>}
    {proposal && <fieldset disabled={busy} className="followup-plan stack">
      <strong>Controleer het voorstel ({rows.length})</strong>
      {proposal.bootstrap && <div className="row-in wrap small"><span className="chip info">Uit bootstrap</span><span>{proposal.bootstrap.name}</span>
        {(data.variants?.length ?? 0) > 1 && <select value={proposal.bootstrap.variant} onChange={e => void fromBootstrap(proposal.bootstrap!.path, e.target.value)}>
          {data.variants!.map(v => <option key={v} value={v}>{v}</option>)}</select>}
        <span className="faint">Alleen de sessies worden gebruikt; doel en instellingen van deze run blijven.</span></div>}
      {!!deliveries.length && <Toggle label="Na elke oplevering op mijn goedkeuring wachten"
        hint="Geldt alleen voor dit voorstel. Bij Bewerken kun je dit per sessie instellen."
        checked={deliveries.every(s=>!!s.approval)} onChange={approval=>update(rows.map(s=>deliveries.includes(s) ? {...s,approval} : s))}/>}
      {rows.map((s,i) => {
        const patch = (change:Partial<SessionDef>) => update(rows.map(row => row.id===s.id ? {...row,...change}:row));
        return <article className="card stack" key={s.id}>
          <div className="row-in wrap"><strong>Vervolgsessie {i+1}</strong><span className="spacer"/>
            <button className="btn small" onClick={() => setEditing(editing===s.id ? '' : s.id)}>{editing===s.id ? 'Klaar met bewerken' : 'Bewerken'}</button>
            <button className="btn small" disabled={!i} onClick={() => move(i,i-1)}>↑ Omhoog</button>
            <button className="btn small" disabled={i===rows.length-1} onClick={() => move(i,i+1)}>↓ Omlaag</button>
            <button className="btn small" disabled={rows.length===1} onClick={() => update(rows.filter(x=>x.id!==s.id))}>Verwijderen</button>
          </div>
          {editing !== s.id ? <div>
            <strong>{s.name}</strong>
            <p style={{whiteSpace:'pre-wrap'}}>{s.goal}</p>
            <b>Acceptatiecriteria</b>
            <ol>{s.criteria.map((line,n)=><li className="muted" key={n}>{line}</li>)}</ol>
            {s.approval && <span className="chip info">Goedkeuring bij oplevering</span>}
          </div> : <>
          <Field label="Naam"><input value={s.name} onChange={e=>patch({name:e.target.value})}/></Field>
          <Field label="Doel"><textarea rows={4} value={s.goal} onChange={e=>patch({goal:e.target.value})}/></Field>
          <Field label="Acceptatiecriteria · één per regel"><textarea className="mono" rows={Math.min(10,s.criteria.length+1)} value={s.criteria.join('\n')} onChange={e=>patch({criteria:e.target.value.split('\n')})}/></Field>
          {deliveries.includes(s) && <Toggle label="Bij oplevering op mijn goedkeuring wachten" checked={!!s.approval} onChange={approval=>patch({approval})}/>}
          </>}
        </article>;
      })}
      <div className="muted">Accepteren bewaart dit voorstel in je vervolgplan. Alleen Verder met project geeft het vrij voor uitvoering.</div>
      <div className="row-in wrap">
        <button className="btn primary" onClick={() => request(true)}>{busy ? 'Voorstel wordt opgeslagen…' : 'Accepteren en toevoegen aan vervolgplan'}</button>
        <button className="btn" onClick={() => {if (confirm('Concept en bewerkingen verwijderen? Je feedback blijft staan.')) {try {localStorage.setItem(key+'.dismissed',proposal.token);} catch {setStorageError(true);} setData({feedback});setError('');setMessage('');}}}>Voorstel verwerpen</button>
      </div>
    </fieldset>}
    {picking && <Modal title="Vervolgsessies uit bootstrap" onClose={() => setPicking(false)} wide><BootFilePicker onPick={p => void fromBootstrap(p)} /></Modal>}
    {error && <div role="alert" className="banner warn">{error}</div>}
    {storageError && <div role="alert">Het concept kan niet lokaal worden bewaard. Houd dit scherm open.</div>}
  </section>;
}
