import { useEffect, useRef, useState } from 'react';
import { get, post } from '../lib/api';
import type { Draft, SessionDef } from '../lib/ops';
import type { RunSummary } from '../lib/types';
import { Modal } from './form';
import type { Proposal } from './AcceptedSessions';
import { FollowUp } from './FollowUp';
import { SessionEditor } from './NewRun';
import { FoldersCard } from './Target';

import { SessionReview, type SView } from './SessionReview';
import { clock } from './ui';
import type { RunEvent } from '../lib/types';
type ApprovalPolicy = {mode:'off'|'night'|'run';until?:string};
const labels = {approve:'Goedkeuren',reject:'Afwijzen',park:'In de wacht zetten',accept:'Sessie afronden',view:'Sessiedetails'};
const receipts = {approve:'Goedkeuring ontvangen',reject:'Afwijzing ontvangen',park:'Verzoek om te parkeren ontvangen',accept:'Verzoek om af te ronden ontvangen'};
const S_LABEL: Record<string, [string, string]> = { done: ['klaar', 'ok'], active: ['bezig', 'info'], pending: ['wacht', 'idle'], awaiting_approval: ['wacht op jou', 'warn'], blocked: ['geblokkeerd', 'critical'], parked: ['geparkeerd, komt terug', 'warn'], skipped: ['overgeslagen', 'idle'] };
function lastDecisionLine(events:RunEvent[]) {
  return events.filter(e=>['approval','session_start','session_done','approval_wait'].includes(e.type)).at(-1)?._line;
}
const TERMINAL = ['CANDIDATE_READY', 'BLOCKED', 'ERROR', 'STOPPED', 'LIMIT'];

/** Sessions, approvals, documents and run actions (V1.1: Verdergaan, Vervolg, sessies, verwijderen, overdracht, log). */
export function ManageView({ overview, openManage, run, summary, version, events, started, onContinue, onDeleted }: { overview: boolean; openManage: () => void; run: string; summary: RunSummary | null; version: number; events: RunEvent[]; started:(id:string)=>void; onContinue: (d: Draft) => void; onDeleted: () => void }) {
  const [plans,setPlans]=useState<Proposal[]>(()=>{
    try {return JSON.parse(localStorage.getItem('nightshift.followup.'+run+'.accepted')||'[]');} catch{return [];}
  });
  const readyCount=plans.reduce((n,p)=>n+p.sessions.length,0);
  const [filter,setFilter] = useState('all');
  const feedback = useRef<HTMLDivElement>(null);
  const plan = useRef<HTMLDivElement>(null);
  const [bootPick,setBootPick] = useState(0);   // 16-12 owner: opens the bootstrap picker of the follow-up card
  const jump = (target:'feedback'|'plan') => {
    if (overview) openManage();
    requestAnimationFrame(() => {
      const node = target==='feedback' ? feedback.current : plan.current;
      node?.scrollIntoView({block:'start'});
      node?.querySelector<HTMLElement>(target==='feedback' ? 'textarea:not(:disabled)' : 'button')?.focus({preventScroll:true});
    });
  };
  const [approvalMenu,setApprovalMenu]=useState(false);
  const [policyBusy,setPolicyBusy]=useState(false);
  const [policyError,setPolicyError]=useState('');
  const [sv, setSv] = useState<{ auto_approval?:ApprovalPolicy; sessions: SView[]; defs: SessionDef[]; active_run: string | null } | null>(null);
  const [doc, setDoc] = useState<{ title: string; text: string } | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [edit, setEdit] = useState<SessionDef | null>(null);
  const [decide, setDecide] = useState<{ s: SView; action: keyof typeof labels } | null>(null);
  const [saving,setSaving] = useState(false);
  const [issue,setIssue] = useState('');
  const [sent,setSent] = useState<{id:string;action:keyof typeof receipts;time:string;cycles?:number}|null>(null);
  const [note, setNote] = useState('');
  const load = () => void get<typeof sv>(`/v2/runs/${run}/sessions`).then(setSv).catch((e) => { setMsg('Sessies konden niet worden gelezen: ' + (e instanceof Error ? e.message : String(e))); });
  useEffect(load, [run, Math.floor(version / 20), summary?.status, summary?.session?.name, lastDecisionLine(events)]); // eslint-disable-line react-hooks/exhaustive-deps
  const current = sv?.sessions.find(s => s.status==='active' || s.status==='awaiting_approval');
  const next = sv?.sessions.find(s => s.status==='pending');
  const lastApproval = events.filter(e=>e.type==='approval').at(-1);
  const lastSession = sv?.sessions.find(s=>s.id===lastApproval?.session);
  const selected = sv?.sessions.find(s=>s.id===decide?.s.id) ?? decide?.s;
  const receipt = selected?.decision ? {action:selected.decision.action,time:clock(selected.decision.time)} :
    sent && sent.id===selected?.id ? sent : null;
  const submitted = (s:SView) => !!s.decision || (sent?.id===s.id && s.status==='awaiting_approval' && ['approve','reject'].includes(sent.action));
  const asked = !!sv?.sessions.some(s => s.asked || s.status==='awaiting_approval' || (sent?.id===s.id && s.status==='active'));
  useEffect(()=>{
    if (sent && !decide && !sv?.sessions.some(s=>s.id===sent.id && s.status==='awaiting_approval' && sent.cycles===s.cycles && !s.decision)) setSent(null);
  },[decide,sent,sv]);
  useEffect(()=>{setIssue('');},[decide]);
  const sendDecision = async () => {
    if (!decide || decide.action==='view' || saving) return;
    setIssue('');setSaving(true);
    try {
      const result = await post<{ok:boolean}>(`/v2/runs/${run}/sessions/${decide.s.id}/${decide.action}`,{note});
      if (!result.ok) throw new Error('Night Shift heeft de keuze niet bevestigd.');
      setSent({id:decide.s.id,cycles:decide.s.cycles,action:decide.action,time:new Date().toLocaleTimeString('nl-NL')});
      load();
    } catch (e) {setIssue(e instanceof Error ? e.message : String(e));}
    finally {setSaving(false);}
  };
  useEffect(() => { if (!asked) return; const t = setInterval(load, 2000); return () => clearInterval(t); }, [asked, run]); // eslint-disable-line react-hooks/exhaustive-deps

  const act = async (label: string, fn: () => Promise<unknown>) => { setMsg(null); try { await fn(); setMsg(label); load(); } catch (e) { setMsg(String(e instanceof Error ? e.message : e)); } };
  const sessions = sv?.sessions ?? [];
  const completed = sessions.filter(s=>s.status==='done');
  const focus = sessions.find(s=>s.status==='awaiting_approval') ?? current ?? next ??
    sessions.find(s=>['blocked','parked'].includes(s.status));
  const groups = [
    {key:'all',name:'Alle',items:sessions},
    {key:'open',name:'Open',items:sessions.filter(s=>!['done','skipped'].includes(s.status))},
    {key:'attention',name:'Aandacht',items:sessions.filter(s=>['blocked','parked','awaiting_approval'].includes(s.status))},
    {key:'done',name:'Afgerond',items:completed},
  ];
  const visible = groups.find(g=>g.key===filter)!.items;
  const status = summary?.status ?? '';
  const isActive = sv?.active_run === run;
  const policy=sv?.auto_approval;
  const automatic=policy?.mode==='run' || policy?.mode==='night';
  useEffect(()=>{
    if(!policy?.until || policy.mode!=='night')return;
    const timer=window.setTimeout(()=>setSv(prev=>prev && prev.auto_approval?.until===policy.until
      ? {...prev,auto_approval:{mode:'off'}} : prev),Math.max(0,Date.parse(policy.until)-Date.now()));
    return ()=>window.clearTimeout(timer);
  },[policy?.mode,policy?.until]);
  const changeApproval=async(mode:ApprovalPolicy['mode'])=>{
    setPolicyBusy(true);setPolicyError('');
    try {
      const updated=await post<ApprovalPolicy>('/v2/runs/'+run+'/auto-approval',{mode});
      setSv(prev=>prev && {...prev,auto_approval:updated});
      setApprovalMenu(false);
    } catch(e){setPolicyError(e instanceof Error?e.message:String(e));}
    finally{setPolicyBusy(false);}
  };
  const interrupted = !summary?.qa_remaining && ['RUNNING', 'STARTING', 'STOPPED', 'ERROR'].includes(status) && !!sv && !isActive;
  const open = async (which: 'report' | 'handoff' | 'log', title: string) => {
    const r = await get<{ text: string; exists: boolean }>(`/v2/runs/${run}/${which}`); setDoc({ title, text: r.exists ? r.text : 'Nog niet aanwezig.' });
  };

  return (
    <div className="stack">
      {msg && <div className="banner info"><span>{msg}</span></div>}
      {sv && <section className="card stack project-plan">
        <div className="row-in wrap">
          <h3>Sessieplan</h3>
          <span className="muted">{completed.length} van {sessions.length} afgerond</span>
          <span className="spacer"/>
          {isActive && !!sessions.length && <button className="btn small" disabled={policyBusy} onClick={()=>{setPolicyError('');setApprovalMenu(true);}}>
            {automatic?'Automatische goedkeuring wijzigen…':'Automatisch goedkeuren…'}
          </button>}
          {overview && TERMINAL.includes(status) && <button className="btn small" onClick={()=>open('report','Ochtendrapport')}>Ochtendrapport</button>}
          {overview && <button className="btn small"  onClick={()=>{setFilter('all');jump('plan');}}>Alle sessies</button>}
          <button className="btn primary" onClick={()=>jump('feedback')}>{readyCount ? 'Vervolgplan bekijken · '+readyCount : '+ Vervolgsessie met Codex'}</button>
          <button className="btn primary" onClick={()=>{jump('feedback');setBootPick(n=>n+1);}}>+ Vervolgsessie uit bootstrap</button>
        </div>
        {isActive && automatic && <div className="banner info row-in wrap" role="status">
          <strong>Automatische goedkeuring aan · {policy?.mode==='night' && policy.until ? 'tot '+new Date(policy.until).toLocaleString('nl-NL',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'}) : 'deze run'}</strong>
          <span>Alleen na geslaagde controles.</span>
          <button className="btn small" disabled={policyBusy} onClick={()=>changeApproval('off')}>Uitzetten</button>
        </div>}
        {!approvalMenu && policyError && <p role="alert">{policyError}</p>}
        {isActive && approvalMenu && <Modal title="Sessies automatisch goedkeuren" onClose={()=>{if(!policyBusy)setApprovalMenu(false);}}>
          <p>Dit geldt voor de huidige en volgende sessies van deze run, ook als er nu een sessie op je wacht. Alleen sessies die alle criteria halen worden goedgekeurd.</p>
          <p>De beheerservice moet blijven draaien. Je kunt het venster sluiten. De looptijd, toolrechten en eindbeslissing over het overnemen van het project blijven hetzelfde.</p>
          {sessions.some(s=>s.acceptance && s.status!=='done') && <p>Goedgekeurde acceptatietests worden ook automatisch vergrendeld.</p>}
          {policyError && <p role="alert">{policyError}</p>}
          <div className="row-in wrap">
            <button className="btn primary" disabled={policyBusy} onClick={()=>changeApproval('night')}>Tot 08.00 uur</button>
            <button className="btn" disabled={policyBusy} onClick={()=>changeApproval('run')}>Rest van deze run</button>
            <button className="btn ghost" disabled={policyBusy} onClick={()=>setApprovalMenu(false)}>Annuleren</button>
          </div>
        </Modal>}
        {!!sessions.length && <div className="plan-track">{sessions.map(s=>
          <button key={s.id} className={s.status} title={s.name+' · '+(S_LABEL[s.status]?.[0] ?? s.status)}
            aria-label={'Bekijk '+s.name} onClick={()=>setDecide({s,action:'view'})}/>
        )}</div>}
        {focus ? <div className="row-in wrap">
          <div className="plan-focus">
            <span className={'chip '+(S_LABEL[focus.status]?.[1] ?? 'idle')}>
              {focus.status==='active' && !isActive ? 'onderbroken' : S_LABEL[focus.status]?.[0] ?? focus.status}
            </span> <b>{focus.name}</b>
            <div className="muted clamp" translate="no">{focus.goal}</div>
            <span className="small">{focus.passed ?? 0} / {focus.total ?? focus.criteria?.length ?? 0} criteria gehaald</span>
          </div>
          <button className="btn" onClick={()=>setDecide({s:focus,action:'view'})}>
            {focus.status==='awaiting_approval' && !submitted(focus) ? 'Sessie beoordelen' : 'Sessie bekijken'}
          </button>
        </div> : <strong>{sessions.length ? 'Geen open sessies meer.' : 'Nog geen sessies gepland.'}</strong>}
        {next && next!==focus && <div className="muted">Hierna · {next.name}</div>}
        {lastApproval && lastSession && <div className="row-in wrap">
          <span className={'chip '+(lastApproval.decision==='approve'?'ok':'warn')}>{lastApproval.decision==='approve'?(String(lastApproval.note || '').startsWith('Automatisch goedgekeurd')?'Automatisch goedgekeurd':'Goedgekeurd'):'Afgewezen'} · {clock(lastApproval.t)}</span>
          <span>{lastSession.name}</span>
          <button className="btn small" onClick={()=>setDecide({s:lastSession,action:'view'})}>Besluit bekijken</button>
        </div>}
        {interrupted && <div className="muted">De run staat stil. Een opgeslagen besluit wordt bij hervatten verwerkt.</div>}
      </section>}
      {!overview && <>
      <div ref={feedback}>{sv && <FollowUp bootPick={bootPick} plans={plans} setPlans={setPlans} run={run} active={isActive} continuation={!isActive && (['LIMIT','CANDIDATE_READY','BLOCKED'].includes(status) || !sv.defs.length || !!summary?.message?.startsWith('Maximale'))} waiting={sv.sessions.some(s => s.status === 'awaiting_approval')} reload={()=>{setFilter('all');load();}} started={started} />}</div>

      <div className="card" ref={plan}>
        <div className="sec-head wrap"><h3>Sessies</h3>{isActive && <button className="btn" onClick={() => setEdit({ id: '', name: 'Nieuwe sessie', goal: '', criteria: ['qa'] })}>Sessie toevoegen aan deze run…</button>}</div>
        {sv && !sv.sessions.length && <div className="faint">Deze run heeft geen sessieplan.</div>}
        {!!sessions.length && <div className="row-in wrap plan-filters">{groups.map(g=>
          <button key={g.key} className="btn small" aria-pressed={filter===g.key} onClick={()=>setFilter(g.key)}>{g.name} · {g.items.length}</button>
        )}</div>}
        {!!sessions.length && !visible.length && <div className="muted">Geen sessies in deze selectie.</div>}
        <ol className="sessions">{visible.map((s) => {
          const [lbl, cls] = S_LABEL[s.status] ?? [s.status, 'idle'];
          const def = sv?.defs.find((x) => x.id === s.id);
          return (
            <li key={s.id} className="session-click" onClick={e=>{if (!(e.target as HTMLElement).closest('button')) setDecide({s,action:'view'});}}>
              <div><span className={'chip ' + cls}>{lbl}</span> {s.side && <span className="chip plain" title="Toegevoegd vanuit de chat">zijsessie</span>} <b>{s.name}</b> <span className="faint">· {s.passed ?? 0}/{s.total ?? s.criteria?.length ?? 0} criteria{s.cycles ? ` · ${s.cycles} cycli` : ''}</span>
                <div className="faint small clamp" translate="no">{s.goal}</div></div>
              <div className="row-in">
                <button className="btn small" onClick={()=>setDecide({s,action:'view'})}>Details</button>
                {s.decision ? <span role="status" className="chip info">{receipts[s.decision.action]} · {clock(s.decision.time)}</span> : submitted(s) && sent && <span role="status" className="chip info">{receipts[sent.action]} · {sent.time}</span>}
                {isActive && !submitted(s) && (s.status === 'active' || s.status === 'awaiting_approval') && (s.asked ? <span className="chip info" role="status">{s.asked === 'park' ? 'Gaat in de wacht…' : 'Wordt afgerond…'}</span> : <>
                  {sv.sessions.some((x) => x.id !== s.id && x.status !== 'done') && <button className="btn" onClick={() => { setNote(''); setDecide({ s, action: 'park' }); }}>In de wacht</button>}
                  <button className="btn" onClick={() => { setNote(''); setDecide({ s, action: 'accept' }); }}>Sessie afronden</button></>)}
                {s.status === 'awaiting_approval' && !submitted(s) && !s.asked && <><button className="btn primary" onClick={() => { setNote(''); setDecide({ s, action: 'approve' }); }}>Goedkeuren…</button><button className="btn" onClick={() => { setNote(''); setDecide({ s, action: 'reject' }); }}>Afwijzen…</button></>}
                {isActive && s.status === 'pending' && def && <><button className="btn ghost" onClick={() => setEdit(def)}>Bewerken</button>
                  <button className="btn ghost" onClick={() => confirm(`Wachtende sessie "${s.name}" verwijderen?`) && act('Sessie verwijderd.', () => post(`/v2/runs/${run}/sessions/${s.id}/delete`, {}))}>Verwijderen</button></>}
              </div>
            </li>);
        })}</ol>
      </div>

      <FoldersCard run={run} summary={summary} version={version} />
      <div className="card row-in wrap">
        {interrupted && <button className="btn primary" onClick={() => confirm(`Run ${run} hervatten? Niet-geverifieerde wijzigingen van de onderbroken cyclus worden eerst vastgelegd.`) && act('Hervat.', () => post(`/v2/runs/${run}/resume`, {}))}>Verdergaan met deze run</button>}
        {!readyCount && TERMINAL.includes(status) && <button className={interrupted ? 'btn' : 'btn primary'} onClick={() => act('Vervolg voorbereid.', async () => onContinue(await get<Draft>(`/v2/runs/${run}/continue`)))}>Vervolg op deze kandidaat…</button>}
        <button className="btn" onClick={() => open('report', 'Ochtendrapport')}>Ochtendrapport</button>
        <button className="btn" onClick={() => open('handoff', 'Overdracht')}>Overdracht</button>
        <button className="btn" onClick={() => open('log', 'Log')}>Log</button>
        <span className="spacer" />
        {!isActive && <button className="btn danger" onClick={() => confirm(`Run ${run} uit het overzicht verwijderen?\n\nDe runmap gaat naar DeletedRuns (terug te vinden). Een externe projectmap blijft behouden.`) && post(`/v2/runs/${run}/delete`, {}).then(onDeleted).catch(e=>setMsg(e instanceof Error?e.message:String(e)))}>Run verwijderen…</button>}
      </div>
      </>}
      {doc && <Modal title={doc.title} onClose={() => setDoc(null)} wide><pre className="logpre">{doc.text}</pre></Modal>}
      {edit && <SessionEditor value={edit} onClose={() => setEdit(null)} onSave={(s) => {
        setEdit(null);
        void act(edit.id ? 'Sessie bijgewerkt.' : 'Sessie toegevoegd.', () => (edit.id ? post(`/v2/runs/${run}/sessions/${edit.id}/update`, s) : post(`/v2/runs/${run}/sessions/add`, { ...s, id: undefined })));
      }} />}
      {decide && selected && (
        <Modal wide title={labels[decide.action]} onClose={() => {if(!saving)setDecide(null);}}>
          <SessionReview run={run} s={selected} events={events}/>
          <div className="review-actions stack">
            {receipt ? <div role="status" className="stack">
              <strong className="review-success">✓ {receipts[receipt.action]} · {receipt.time}</strong>
              <span>{selected.status==='done' ? 'Sessie afgerond.' : selected.status==='parked' ? 'Sessie geparkeerd.' : !isActive ? 'Hervat de run om je besluit te laten verwerken.' : receipt.action==='reject' && selected.status==='active' ? 'Night Shift werkt verder met je feedback.' : 'Night Shift verwerkt je keuze…'}</span>
              {current && current.id!==selected.id && <span>Huidige sessie · {current.name}</span>}
              {next && <span className="muted">In de wachtrij · {next.name}</span>}
            </div> : decide.action==='view' ? <div className="row-in wrap">
              {isActive && !submitted(selected) && !selected.asked && ['active','awaiting_approval'].includes(selected.status) &&
                <button className="btn" onClick={()=>{setNote('');setDecide({s:selected,action:'accept'});}}>Sessie afronden</button>}
              {selected.status==='awaiting_approval' && !submitted(selected) && !selected.asked && <>
                <button className="btn primary" onClick={()=>{setNote('');setDecide({s:selected,action:'approve'});}}>Goedkeuren…</button>
                <button className="btn" onClick={()=>{setNote('');setDecide({s:selected,action:'reject'});}}>Afwijzen…</button>
              </>}
            </div> : <>
              <div>{decide.action==='accept' ? 'Je sluit de sessie ook als niet alle criteria zijn gehaald. De laatst gecontroleerde versie telt.' :
                decide.action==='park' ? 'Night Shift gaat door en komt op deze sessie terug.' :
                decide.action==='approve' ? (isActive ? 'Na goedkeuring kan Night Shift deze sessie afronden en verdergaan.' : 'Je goedkeuring wordt opgeslagen. De run blijft gestopt totdat je hem hervat.') :
                'Wat moet beter? Het model krijgt je feedback in de volgende cyclus.'}</div>
              <textarea rows={2} maxLength={2000} disabled={saving} value={note} onChange={e=>setNote(e.target.value)} placeholder={decide.action==='reject'?'Wat moet beter (verplicht)':'Notitie (optioneel)'}/>
              {issue && <div role="alert" className="banner critical">{issue}</div>}
            </>}
            <div className="row-in wrap"><span className="spacer"/>
              <button className="btn" disabled={saving} onClick={()=>setDecide(null)}>{receipt || decide.action==='view'?'Terug naar sessies':'Annuleren'}</button>
              {!receipt && decide.action!=='view' && <button className="btn primary" disabled={saving || (decide.action==='reject' && note.trim().length<3)} onClick={sendDecision}>{saving?'Bezig met opslaan…':labels[decide.action]+' bevestigen'}</button>}
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}
