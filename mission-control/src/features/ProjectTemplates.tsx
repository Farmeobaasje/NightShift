import { useState } from 'react';
import type { Draft, Preset } from '../lib/ops';
import { TextFileExplorer } from './Explorer';
import catalog from '../lib/projectTemplates.json';

interface Template {
  version:number; mode:string; name:string; tag:string; goal:string; preset?:string;
  stages:{name:string;goal:string;criteria:string[];approval:boolean}[];
}

function readPlan(text:string, mode:string):Template {
  const t=JSON.parse(text);
  const valid=(v:unknown)=>typeof v==='string' && v.trim().length>0;
  if(t?.version!==1 || t.mode!==mode || !valid(t.name) || !valid(t.goal) ||
    (mode==='build' && !valid(t.preset)) || !Array.isArray(t.stages) || !t.stages.length ||
    !t.stages.every((s:Template['stages'][number])=>valid(s?.name) && typeof s.goal==='string' &&
      typeof s.approval==='boolean' && Array.isArray(s.criteria) && s.criteria.length && s.criteria.every(valid)))
    throw Error('Kies een NightShift-template voor '+(mode==='build'?'bouwen':'analyse')+'.');
  return t;
}

function download(d:Draft, mode:string) {
  // Only portable plan fields. Never serialize the whole draft or local permissions.
  const plan:Template={version:1,mode,name:d.sessions[0].name,tag:'Eigen template',goal:d.goal,
    preset:mode==='build'?d.preset:undefined,
    stages:d.sessions.map(s=>({name:s.name,goal:s.goal || '',criteria:s.criteria,approval:!!s.approval}))};
  const link=document.createElement('a');
  link.href=URL.createObjectURL(new Blob([JSON.stringify(plan,null,2)],{type:'application/json'}));
  link.download='nightshift-'+mode+'.template.json';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}

export function ProjectTemplates({analysis,apply,draft,presets}: {
  analysis:boolean;apply:(patch:Partial<Draft>)=>boolean;draft:Draft;presets:Preset[]
}) {
  const mode=analysis?'analyse':'build';
  const [selected,select] = useState<Template|null>(null);
  const [error,setError] = useState('');
  const [approval,setApproval] = useState<boolean|null>(null);
  const available=!selected?.preset || presets.some(p=>p.name===selected.preset);
  const choose=(t:Template|null)=>{select(t);setError('');setApproval(null);};
  const portable=draft.sessions.length>0 && !!draft.goal.trim() && draft.sessions.every(s=>
    !s.references?.length && !s.visual_workflow && !s.acceptance && (s.kind==='diagnostic')===analysis && s.criteria.length>0);
  const [picking,setPicking]=useState(false);
  function upload(text:string) {
    try { choose(readPlan(text,mode)); } catch(e) {choose(null);setError(e instanceof SyntaxError?'Dit bestand bevat geen geldige JSON.':String(e));}
  }
  function load(t:Template) {
    const sessions=t.stages.map(({name,goal,criteria,approval:original})=>({
      id:crypto.randomUUID().slice(0,8),name,goal,criteria:[...criteria],kind:analysis?'diagnostic' as const:'delivery' as const,
      approval:!analysis && (approval ?? original)
    }));
    if(apply({goal:t.goal,sessions,...(!analysis?{preset:t.preset,profile_overrides:{},packages:'',routes:'/'}:{})})) choose(null);
  }
  return <section className="card template-picker">
    <h3>{analysis?'Wat wil je onderzoeken?':'Kies een projecttemplate'}</h3>
    <p className="muted">{analysis?'Kies een onderzoeksvraag voor je rapport. Het profiel volgt uit je map.':'Bekijk een voorbeeldplan of schrijf zelf je doel. Je kunt alles aanpassen.'}</p>
    <div className="template-options">{catalog[mode].map(t=>
      <button key={t.name} aria-pressed={selected===t} onClick={()=>choose(t===selected?null:t)}>
        <strong>{t.name}</strong><span>{t.tag}</span>
      </button>)}</div>
    {selected && <div className="template-preview stack">
      <div className="row-in wrap"><strong>{selected.name}</strong><span className="muted">{analysis?'PROJECTANALYSE.md':selected.preset} · {selected.stages.length===1?'1 sessie':selected.stages.length+' sessies'}</span></div>
      <div>{selected.goal}</div>
      {selected.stages.map(({name,goal,criteria},i)=><details key={i}>
        <summary>{i+1} · {name} · {criteria.length} criteria</summary>
        <p>{goal}</p><ul>{criteria.map((c,j)=><li key={j}>{c}</li>)}</ul>
      </details>)}
      {!analysis && <label className="row-in"><input type="checkbox" checked={approval ?? selected.stages.every(s=>s.approval)} onChange={e=>setApproval(e.target.checked)}/>Na elke sessie op mijn goedkeuring wachten</label>}
      {!available && <div role="alert">Het profiel {selected.preset} is lokaal niet beschikbaar.</div>}
      <div className="row-in wrap"><button className="btn primary" disabled={!available} onClick={()=>load(selected)}>Template toepassen</button>
        <button className="btn ghost" onClick={()=>choose(null)}>Sluiten</button></div>
    </div>}
    <details className="template-files"><summary>Eigen template laden of opslaan</summary>
      <p className="muted small">Deel doel, sessies, criteria en goedkeuringen als JSON. Bij bouwen gaat ook de profielnaam mee. Mappen, modellen, pakketten, profielaanpassingen en rechten blijven lokaal. Controleer je eigen teksten op privégegevens.</p>
      <div className="row-in wrap"><button type="button" className="btn small" onClick={()=>setPicking(true)}>Template kiezen op deze pc…</button>
      {picking && <TextFileExplorer title="Template kiezen" json onText={upload} onClose={()=>setPicking(false)}/>}
      <button className="btn small" disabled={!portable} onClick={()=>download(draft,mode)}>Plan opslaan als template</button></div>
      {!portable && <div className="muted small">Vul een doel en sessies met criteria in. Gebruik voor gemengde plannen, referenties en eindacceptatie een bootstrap.</div>}
      {error && <div role="alert">{error}</div>}
    </details>
  </section>;
}
