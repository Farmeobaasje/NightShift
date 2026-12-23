import { get, post } from '../lib/api';
import type { Bootstrap, Draft } from '../lib/ops';
import { useEffect, useState } from 'react';
import type { RunSummary } from '../lib/types';
import { RunMenu, type MenuTarget } from './RunMenu';
import { projectKey, projectLabel, type RunLibrary } from '../lib/runLibrary';
import { StatusChip } from './ui';

const PLANS_SHOWN=3;

export function ProjectStart({runs, library, deleted, active, open, choose, launch}: {
  launch:(draft:Draft)=>void;
  library:RunLibrary; deleted:(ids:string[])=>void; runs: RunSummary[]; active?: string | null; open: (id:string)=>void;
  choose: (mode:'analyse'|'build'|'draft'|'package'|'website')=>void;
}) {
  const [plans,setPlans]=useState<Bootstrap[]>([]);
  const [allPlans,setAllPlans]=useState(false);
  const [loading,setLoading]=useState(false);
  const [failure,setFailure]=useState('');
  useEffect(()=>{
    void get<{bootstraps:Bootstrap[]}>('/v2/bootstraps').then(r=>setPlans(r.bootstraps.filter(b=>b.group==='eigen' && !b.error).sort((a,b)=>(b.added ?? 0)-(a.added ?? 0)))).catch(()=>setFailure('Je startplannen konden niet worden opgehaald.'));
  },[]);
  async function loadPlan(boot:Bootstrap) {
    setFailure(''); setLoading(true);
    try { launch(await post<Draft>('/v2/bootstraps/apply',{path:boot.path,keep_project:false})); }
    catch(e){setFailure(String(e));}finally{setLoading(false);}
  }
  const [menu,setMenu]=useState<MenuTarget|null>(null);
  const [archive,setArchive]=useState(false);
  const pinned=library.projects;
  const [query,setQuery] = useState('');
  const projects = new Map<string,RunSummary>();
  const ordered = runs.filter(r=>library.archived(r)===archive).sort((a,b)=>Number(pinned.includes(projectKey(b)))-Number(pinned.includes(projectKey(a))) || Number(b.id===active)-Number(a.id===active) || b.id.localeCompare(a.id));
  for (const r of ordered) {
    const path = [projectLabel(r,true),r.first_session,r.session?.name,r.workdir].join(' ');
    const key=projectKey(r);
    if (!projects.has(key) && (path+' '+(library.options[key]?.name || '')+' '+r.id).toLowerCase().includes(query.trim().toLowerCase())) projects.set(key,r);
  }
  return <div className="start-project">
    <h2>Waar wil je aan werken?</h2>
    <p className="muted">Kies een startpunt. Je controleert het plan voordat NightShift begint.</p>
    {failure && <p role="alert">{failure}</p>}
    <div className="start-options">
      <button className="card" onClick={()=>choose('analyse')}>
        <strong>Bestaande map analyseren →</strong>
        <span>Breng de werking, bestanden en afhankelijkheden in kaart. Begin met een analyse in een werkkopie.</span>
      </button>
      <button className="card" onClick={()=>choose('build')}>
        <strong>Nieuw project bouwen →</strong>
        <span>Begin met een idee voor een website, app, bibliotheek of hulpmiddel. Kies een lege map en een profiel.</span>
      </button>
      <button className="card" onClick={()=>choose('package')}>
        <strong>Applicatiepakket analyseren →</strong>
        <span>Bekijk de structuur van Android-, iOS- en Windows-pakketten. Sla de lokale inventaris op of maak een rapportsessie.</span>
      </button>
      <button className="card" onClick={()=>choose('website')}>
        <strong>Online website analyseren →</strong>
        <span>Onderzoek inhoud en navigatie aan de hand van één openbare HTTPS-pagina. Geen lokale projectmap nodig.</span>
      </button>
    </div>
    <button className="btn" onClick={()=>choose('draft')}>Laatste instellingen of bootstrap openen…</button>
    {!!plans.length && <section>
      <div className="row-in wrap"><h3>Eigen startplannen</h3><span className="spacer"/>
        {plans.length>PLANS_SHOWN && <button className="btn small" aria-expanded={allPlans} onClick={()=>setAllPlans(!allPlans)}>{allPlans?'Minder tonen':`Alle ${plans.length} tonen`}</button>}
      </div>
      <div className="muted">De nieuwste plannen die je zelf hebt geïmporteerd of bewaard.</div>
      <div className="start-options">
        {(allPlans?plans:plans.slice(0,PLANS_SHOWN)).map(boot=><button key={boot.path} className="card" disabled={loading} onClick={()=>void loadPlan(boot)}>
          <strong>{boot.name} →</strong>
          <span>{[boot.sessions && `${boot.sessions} ${boot.sessions===1?'sessie':'sessies'}`,boot.hours && `maximaal ${boot.hours} uur`,boot.preset].filter(Boolean).join(' · ')}</span>
          {boot.description && <span className="plan-text">{boot.description}</span>}
        </button>)}
      </div>
    </section>}
    <section className="card stack">
      <div className="row-in wrap"><h3>Verder met een project</h3><span className="spacer"/>
        <button className="btn small" aria-pressed={archive} onClick={()=>setArchive(!archive)}>{archive?'Terug naar projecten':'Archief'}</button>
        <input type="search" placeholder="Zoek map of run-ID" aria-label="Zoek bestaand project" value={query} onChange={e=>setQuery(e.target.value)}/>
      </div>
      <div className="muted">Klik om te openen. Rechtsklik voor projectinstellingen en runbeheer.</div>
      {[...projects].map(([key,r])=><button key={key} className="project-link row-in" onClick={()=>open(r.id)}
        onContextMenu={e=>{
          e.preventDefault();
          const rect=e.currentTarget.getBoundingClientRect();
          setMenu({x:e.clientX || rect.left+30,y:e.clientY || rect.bottom,folder:key,title:projectLabel(r,true),
            ids:ordered.filter(item=>projectKey(item)===key).map(item=>item.id).sort().reverse(),archive});
        }}>
        <span><b>{pinned.includes(key) && '★ '}{library.options[key]?.name || projectLabel(r,true)}</b><small>{library.options[key]?.name && projectLabel(r,true)+' · '}{r.session?.name || r.first_session || r.id}</small></span>
        <StatusChip status={r.status}/> <b aria-hidden>→</b>
      </button>)}
      {menu && <RunMenu target={menu} library={library} active={active ?? null} close={()=>setMenu(null)} deleted={deleted}/>}
      {!projects.size && <p className="muted">{query ? 'Geen project gevonden.' : archive?'Het archief is leeg.':'Hier verschijnen je projecten zodra je begint.'}</p>}
    </section>
  </div>;
}
