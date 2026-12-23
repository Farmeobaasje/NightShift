import { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react';
import { projectKey, projectLabel, useProjectLabels, useRunLibrary } from './lib/runLibrary';
import { RunBrowser } from './features/RunBrowser';
import { CodexUsage } from './features/CodexUsage';
import { ApiError, get, post, postOnClose } from './lib/api';
import { appendCapped, useRunStream } from './lib/stream';
import type { ChatRow, Health, Live, LiveMsg, Overview, RunEvent, RunSummary } from './lib/types';
import { LiveMonitor } from './features/LiveMonitor';
import { Modal } from './features/form';
import { QmlCheck } from './features/QmlCheck';
import { OverviewView } from './features/Overview';
import { useHealthFilters } from './lib/health';
import { HealthView } from './features/Health';
import { McpDiagnostics } from './features/McpDiagnostics';
import { TraceView } from './features/Trace';
import { ModelsView } from './features/Models';
import { ModelstreamView, type LiveSink } from './features/Modelstream';
import { ChatView } from './features/Chat';
import { StatusChip, SeverityChip } from './features/ui';
import { QualityView } from './features/Quality';
import { ShotsView } from './features/Shots';
import { ManageView } from './features/Manage';
import { ProjectStart } from './features/ProjectStart';
import { NewRunView } from './features/NewRun';
import { LoraView } from './features/Lora';
import { McpView } from './features/Mcp';
import { ReaView } from './features/Rea';
import { ModelLibrary } from './features/ModelLibrary';
import { SettingsView } from './features/Settings';
import { CodexView } from './features/Codex';
import { MicrotasksView } from './features/Microtasks';
import type { Draft } from './lib/ops';
const IntelligenceView = lazy(() => import('./features/Intelligence').then((m) => ({ default: m.IntelligenceView })));

type Tab = 'overview' | 'log' | 'health' | 'quality' | 'shots' | 'codex' | 'micro' | 'mcpDiagnostics' | 'trace' | 'models' | 'stream' | 'chat' | 'manage';
// 16-12 owner: the diagnose menu became an Explorer-style side panel in the "Live logboek" tab, next to Chat.
const SIDE: { id: Tab; label: string; icon: string; group: 'Live' | 'Diagnose' }[] = [
  { id: 'log', label: 'Live logboek', icon: '≡', group: 'Live' }, { id: 'stream', label: 'Modelstream', icon: '⇢', group: 'Live' },
  { id: 'health', label: 'Health', icon: '♥', group: 'Diagnose' }, { id: 'codex', label: 'Codex', icon: '◆', group: 'Diagnose' },
  { id: 'micro', label: 'Microtaken', icon: '▦', group: 'Diagnose' },
  { id: 'mcpDiagnostics', label: 'MCP-diagnose', icon: '⚙', group: 'Diagnose' }, { id: 'trace', label: 'Trace', icon: '⌁', group: 'Diagnose' },
  { id: 'models', label: 'Modellen & prestaties', icon: '▤', group: 'Diagnose' },
];
const TABS: { id: Tab; label: string }[] = [
  { id: 'overview', label: 'Overzicht' }, { id: 'health', label: 'Health' }, { id: 'quality', label: 'Kwaliteit' }, { id: 'shots', label: 'Screenshots' }, { id: 'codex', label: 'Codex' }, { id: 'micro', label: 'Microtaken' },
  { id: 'mcpDiagnostics', label: 'MCP-diagnose' }, { id: 'trace', label: 'Trace' }, { id: 'models', label: 'Modellen & prestaties' }, { id: 'stream', label: 'Modelstream' }, { id: 'chat', label: 'Chat' },
  { id: 'manage', label: 'Sessies & beheer' }, { id: 'log', label: 'Live logboek' },
];
type Page = 'start' | 'run' | 'new' | 'models' | 'lora' | 'mcp' | 'rea' | 'intelligence' | 'settings';

export function App() {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [run, setRun] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>('overview');
  const [summary, setSummary] = useState<RunSummary | null>(null);
  const [cycleHistory,setCycleHistory] = useState<RunEvent[]>([]);
  const [mcpHistory, setMcpHistory] = useState<RunEvent[]>([]);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [rawHealth, setHealth] = useState<Health | null>(null);
  const filters = useHealthFilters(run,rawHealth);
  const { health } = filters;
  const allMuted = !!filters.hidden.length && !health?.findings.length;
  const [live, setLive] = useState<Live | null>(null);
  const [chat, setChat] = useState<ChatRow[]>([]);
  const [chatBusy, setChatBusy] = useState(false);
  const [sink, setSink] = useState<LiveSink | null>(null);
  const [page, setPage] = useState<Page>('run');
  const [mode, setMode] = useState<'analyse'|'build'|'draft'|'package'|'website'|'device'>('draft');
  const [savedPlans,setSavedPlans] = useState<Partial<Record<'analyse'|'build'|'draft'|'package'|'website'|'device', Draft>>>({});
  const [contDraft, setContDraft] = useState<Draft | null>(null);
  const [outdated, setOutdated] = useState(false);
  useEffect(() => { void get<{ api_level?: number }>('/v2/session').then((x) => setOutdated((x.api_level ?? 1) < 18)).catch(() => undefined); }, []);

  const removed = useRef(new Set<string>());
  const [deletionNotice,showDeletion] = useState('');
  useEffect(()=>{
    if(!deletionNotice)return;
    const timer=window.setTimeout(()=>showDeletion(''),5500);
    return ()=>window.clearTimeout(timer);
  },[deletionNotice]);
  const loadOverview = useCallback(async () => {
    try {
      const snapshot = await get<Overview>('/v2/overview');
      // A poll started before a successful deletion can finish after the refresh.
      const o = {...snapshot,runs:snapshot.runs.filter(r=>!removed.current.has(r.id)),
        active:snapshot.active && !removed.current.has(snapshot.active)?snapshot.active:null};
      setOverview(o); setError(null);
      setRun((cur) => cur ?? o.active ?? o.runs[0]?.id ?? null);
    } catch (e) { setError(e instanceof ApiError ? e.message : String(e)); }
  }, []);
  useEffect(() => { void loadOverview(); const t = setInterval(loadOverview, 10000); return () => clearInterval(t); }, [loadOverview]);
  // 16-12 owner: the service knows which windows are open; closing the last one closes NightShift (run, helpers, service).
  // While a run is going, closing first asks the browser's "leave this page?" question.
  const activeRun = useRef<string | null>(null);
  useEffect(() => {
    const id = Math.random().toString(36).slice(2) + Date.now().toString(36);
    const ping = () => void post<{ active: string | null }>('/v2/client/ping', { id }).then((r) => { activeRun.current = r.active; }).catch(() => undefined);
    ping(); const timer = window.setInterval(ping, 5000);
    const ask = (e: BeforeUnloadEvent) => { if (activeRun.current) { e.preventDefault(); e.returnValue = 'Er loopt nog een run. Sluiten stopt de run en NightShift.'; } };
    const bye = () => postOnClose('/v2/client/bye', { id });
    window.addEventListener('beforeunload', ask); window.addEventListener('pagehide', bye);
    return () => { window.clearInterval(timer); window.removeEventListener('beforeunload', ask); window.removeEventListener('pagehide', bye); };
  }, []);
  useEffect(() => { activeRun.current = overview?.active ?? null; }, [overview?.active]);

  useEffect(() => {  // run switched: fresh state, initial snapshots (the stream adds from there)
    setSummary(null); setEvents([]); setCycleHistory([]); setMcpHistory([]); setHealth(null); setLive(null); setChat([]); setChatBusy(false);
    if (!run) return;
    let current=true;
    void get<RunSummary>(`/v2/runs/${run}`).then(s=>{if(current)setSummary(s);}).catch(() => undefined);
    void get<Health>(`/v2/runs/${run}/health`).then(h=>{if(current)setHealth(h);}).catch(() => undefined);
    void get<{ rows: ChatRow[]; busy: boolean }>(`/v2/runs/${run}/chat`).then((d) => { if(current){setChat(d.rows); setChatBusy(d.busy);} }).catch(() => undefined);
    return ()=>{current=false;};
  }, [run]);

  const onLive = useCallback((m: LiveMsg) => {
    setLive((prev) => (m.kind === 'reset' ? m.live : { ...(prev ?? {}), ...m.meta, thinking: (prev?.thinking ?? '') + (m.thinking ?? ''), content: (prev?.content ?? '') + (m.content ?? '') }));
    sink?.(m);
  }, [sink]);

  const connected = useRunStream(run, {
    onEvents: (ev) => {
      setEvents(p => appendCapped(p, ev));
      // Keep compact cycle evidence even after the rolling event window fills.
      const evidence = ev.filter(e=>e.cycle!=null && ['cycle_start','cycle','qa','criteria','review','action','mcp'].includes(e.type))
        .map(({_line,type,t,cycle,session_name,seconds,changed,diff,note,action,ok,path,commit,server,tool})=>
          ({_line,type,t,cycle,session_name,seconds,changed,diff,note,action,ok,path,commit,server,tool}));
      if (evidence.length) setCycleHistory(prev=>prev.concat(evidence));
      // Retain MCP history independently of the 6,000-event model log window.
      const checks = ev.filter(e => ['mcp_selection','mcp','mcp_skipped','mcp_discovery','run'].includes(e.type) || (e.type==='workorder' && Array.isArray(e.mcp)));
      if (checks.length) setMcpHistory(prev => prev.concat(checks));
    },
    onLive,
    onState: setSummary,
    onHealth: setHealth,
    onChat: (rows, busy) => { setChat((p) => p.concat(rows)); setChatBusy(busy); },
  });

  const stop = async () => {
    if (!run || !confirm('Deze run stoppen? Hij rondt de huidige stap af en kan daarna worden hervat of vervolgd.')) return;
    try { await post(`/v2/runs/${run}/stop`, {}); } catch (e) { alert(String(e)); }
  };

  const [resuming, setResuming] = useState<string | null>(null);
  const [dialogRun, setDialogRun] = useState<string | null>(null);
  const [recovering, setRecovering] = useState(false);
  const [recoveryError, setRecoveryError] = useState('');
  useEffect(() => { setDialogRun(null); setRecoveryError(''); }, [run, page]);
  const openRetry = (id: string) => {
    setDialogRun(null); setTab('overview'); setRun(id); void loadOverview();
  };
  const recover = async () => {
    if (!run || dialogRun !== run || recovering) return;
    setRecovering(true); setRecoveryError('');
    try {
      const result = await post<{ id: string }>('/v2/runs/' + run + '/recover-start', { confirm: true });
      openRetry(result.id);
    } catch (e) { setRecoveryError(e instanceof Error ? e.message : String(e)); }
    finally { setRecovering(false); }
  };
  const resumeQA = async () => {
    if (!run || summary?.id !== run || (!summary.repair_recheck && dialogRun !== run) || recovering || resuming === run) return;
    setRecovering(true); setRecoveryError('');
    try {
      await post('/v2/runs/' + run + '/resume-qa', { confirm: true, retry_repair: !!summary.repair_recheck });
      setResuming(run); setDialogRun(null); setTab('overview'); void loadOverview();
    } catch (e) { setRecoveryError(e instanceof Error ? e.message : String(e)); }
    finally { setRecovering(false); }
  };
  const resume = async () => {
    if (!run || !confirm('Verdergaan met deze run? Afgeronde sessies, cycli en de resterende looptijd blijven behouden. Wijzigingen van de afgebroken cyclus worden eerst vastgelegd en daarna gecontroleerd.')) return;
    setResuming(run);
    try { await post(`/v2/runs/${run}/resume`, {}); void loadOverview(); } catch (e) { setResuming(null); alert(String(e instanceof Error ? e.message : e)); }
  };

  const runs = useProjectLabels(overview?.runs ?? []);
  const selectedProject = runs.find(r=>r.id===run) ?? (summary?.id===run ? summary : null);
  const library=useRunLibrary(overview?.active);
  function openProject(id:string) {
    const item=runs.find(r=>r.id===id);
    setRun(id);
    setTab((item && library.options[projectKey(item)]?.tab) || 'overview');
    setPage('run');
  }
  function runsDeleted(ids:string[]) {
    for(const id of ids)removed.current.add(id);
    setOverview(prev=>prev && {...prev,runs:prev.runs.filter(r=>!ids.includes(r.id)),
      active:prev.active && ids.includes(prev.active)?null:prev.active});
    const next = [overview?.active, ...runs.filter(r=>!library.archived(r)).map(r=>r.id), ...runs.map(r=>r.id)]
      .find(id=>id && !removed.current.has(id)) ?? null;
    setRun(cur=>cur && ids.includes(cur)?next:cur);
    showDeletion(ids.length===1 ? 'Run '+ids[0]+' verplaatst naar DeletedRuns.' : ids.length+' runs verplaatst naar DeletedRuns.');
    void loadOverview();
  }
  const delQueue = async (id: string) => { if (confirm('Uit de wachtrij verwijderen?')) { await post(`/v2/queue/${id}/delete`, {}).catch((e) => alert(String(e))); void loadOverview(); } };
  const nextQueue = async () => { try { const r = await post<{ started: string | null }>('/v2/queue/next', {}); if (r.started) { setRun(r.started); setPage('run'); } void loadOverview(); } catch (e) { alert(e instanceof Error ? e.message : String(e)); } };
  useEffect(()=>{ document.querySelector('.main > .content')?.scrollTo(0,0); },[page,tab,run]);
  const isLive = summary?.status === 'RUNNING' || summary?.status === 'STARTING';
  useEffect(() => {
    if (!resuming) return;
    if (resuming !== run || isLive) { setResuming(null); return; }
    const timer = window.setTimeout(async () => {
      try {
        const latest = await get<RunSummary>('/v2/runs/' + resuming);
        if (!cancelled) {
          setSummary(latest);
          if (!['RUNNING','STARTING'].includes(latest.status ?? ''))
            setRecoveryError('Hervatten niet bevestigd. ' + (latest.message || 'Controleer het logboek.'));
        }
      } catch { if (!cancelled) setRecoveryError('Geen verbinding met de service. Controleer het logboek.'); }
      finally { if (!cancelled) setResuming(null); }
    }, 15000);
    let cancelled = false;
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [isLive, resuming, run]);
  return (
    <div className="shell">
      {deletionNotice && <div className="deletion-notice" role="status">{deletionNotice}
        <button aria-label="Melding sluiten" onClick={()=>showDeletion('')}>×</button></div>}
      <aside className="side">
        <div className="brand"><img src="/brand.png" alt="" /><div className="words"><b>NIGHTSHIFT</b><span>V2 · Mission Control</span></div></div>
        <nav className="mainnav">
          <button className={page === 'start' || page === 'new' ? 'on' : ''} onClick={() => setPage('start')}>＋ Project starten</button>
          <button className={page === 'models' ? 'on' : ''} onClick={() => setPage('models')}>Modellen</button>
          <button className={page === 'lora' ? 'on' : ''} onClick={() => setPage('lora')}>LoRA</button>
          <button className={page === 'mcp' ? 'on' : ''} onClick={() => setPage('mcp')}>MCP</button>
          <button className={page === 'rea' ? 'on' : ''} onClick={() => setPage('rea')}>Analyse-engine</button>
          <button className={page === 'intelligence' ? 'on' : ''} onClick={() => setPage('intelligence')}>Intelligence</button>
          <button className={page === 'settings' ? 'on' : ''} onClick={() => setPage('settings')}>Instellingen</button>
        </nav>
        {overview && overview.queue.length > 0 && (<><h4>Wachtrij <button className="btn ghost small" disabled={!!overview.active} title={overview.active ? 'Er loopt al een run' : ''} onClick={nextQueue}>Volgende nu starten</button></h4>
          <div className="runs">{overview.queue.map((q) => <div key={q.id} className="run-item"><span className="name">{q.label}</span><span className="row"><span className="id">{q.added}</span><button className="x" title="Verwijderen uit wachtrij" onClick={() => delQueue(q.id)}>×</button></span></div>)}</div></>)}
        <RunBrowser runs={runs} library={library} deleted={runsDeleted} selected={page === 'run' ? run : null} active={overview?.active ?? null}
          loaded={!!overview && !error} onSelect={openProject} />
        {overview && !outdated && <CodexUsage />}
        <div className="side-foot">{overview ? `Service ${overview.service.version} · pid ${overview.service.pid}` : 'Verbinden…'}</div>
      </aside>
      <main className="main">
        {outdated && <div className="banner warn" style={{ margin: '10px 16px 0' }}><b>De NightShift-service draait een oudere versie</b><span>Dit venster is nieuwer dan de service. Stop de service (of herstart de pc) en open Mission Control opnieuw via de snelkoppeling; tot dan werken de nieuwste onderdelen (LoRA zoeken en installeren, MCP, bootstrap importeren) niet.</span></div>}
        {page !== 'run' && (
          <section className="content page">
            {error && <div className="banner critical"><b>Geen verbinding met de service</b><span>{error}</span></div>}
            {page === 'start' && run && <button className="btn ghost" onClick={()=>setPage('run')}>← Vorige</button>}
            {page === 'start' && <ProjectStart runs={runs} library={library} deleted={runsDeleted} active={overview?.active} open={openProject}
              launch={draft=>{setContDraft(null);setMode('device');setSavedPlans(old=>({...old,device:old.device?.bootstrap?.path===draft.bootstrap?.path ? old.device : draft}));setPage('new');}}
              choose={choice=>{setContDraft(null);setMode(choice);setPage('new');}} />}
            {page === 'new' && <NewRunView mode={contDraft ? 'draft' : mode} key={contDraft ? 'cont' : 'new'} initial={contDraft ?? savedPlans[mode]} previous={plan=>{
              if(contDraft){setPage('run');setTab('manage');return;}
              if(plan) setSavedPlans(old=>({...old,[mode]:plan}));
              setPage('start');
            }} title={contDraft ? 'Vervolg op kandidaat' : 'Nieuwe run'} onStarted={(r) => { if(!contDraft)setSavedPlans(old=>({...old,[mode]:undefined}));void loadOverview(); if (r) { setRun(r); setTab('overview'); setPage('run'); } }} />}
            {page === 'lora' && <><h2>LoRA-bibliotheek</h2><LoraView /></>}
            {page === 'models' && <><h2>Modellen</h2><ModelLibrary /></>}
            {page === 'mcp' && <><h2>MCP-koppelingen</h2><McpView /></>}
            {page === 'rea' && <><h2>Analyse-engine</h2><ReaView /></>}
            {page === 'intelligence' && <><h2>Intelligence</h2><Suspense fallback={<div className="faint">Laden…</div>}><IntelligenceView /></Suspense></>}
            {page === 'settings' && <><h2>Instellingen</h2><SettingsView /></>}
          </section>
        )}
        {page === 'run' && <>
        <div className="top">
          <div>
            <div className="crumb">{run ?? 'Geen run geselecteerd'}</div>
            <h1 title={selectedProject?.project}>{selectedProject ? library.options[projectKey(selectedProject)]?.name || projectLabel(selectedProject) : 'NightShift'}</h1>
          </div>
          {summary && <StatusChip status={summary.status} />}
          {allMuted ? <span className="chip idle">Health gedempt</span> : health && <SeverityChip s={health.overall} label={'Health: ' + ({ ok: 'gezond', info: 'opmerkingen', warn: 'aandacht', critical: 'ingrijpen' } as const)[health.overall]} />}
          <span className="spacer" />
          {run && <span className={'chip ' + (connected === 'live' ? 'ok' : 'warn')}>{connected === 'live' ? 'live verbonden' : connected === 'connecting' ? 'verbinden…' : 'opnieuw verbinden…'}</span>}
          {run && <button className={'btn' + (tab === 'log' ? ' on' : '')} onClick={()=>setTab('log')}>Live logboek</button>}

          {isLive && <button className="btn danger" onClick={stop}>Run stoppen</button>}
          {!isLive && run && summary && !summary.qa_remaining && ['STOPPED', 'ERROR', 'INTERRUPTED', 'RUNNING', 'STARTING'].includes(summary.status ?? '') && <button className="btn primary" disabled={resuming === run} onClick={resume}>{resuming === run ? 'Wordt hervat…' : 'Verdergaan met deze run'}</button>}
        </div>
        <nav className="tabs">
          {(['overview','manage','quality','chat','log'] as const).map(id=>
            <button key={id} className={'tab'+(tab===id || (id==='quality' && tab==='shots') || (id==='log' && SIDE.some(s=>s.id===tab))?' on':'')}
              onClick={()=>setTab(id)}>{id==='quality'?'Resultaten':TABS.find(t=>t.id===id)?.label}
              {id==='log' && isLive && <i className="tab-live" aria-label="live" />}</button>)}
        </nav>
        <section className="content">
          {error && <div className="banner critical"><b>Geen verbinding met de service</b><span>{error}</span></div>}
          {run && summary?.id === run && (summary.status === 'BLOCKED' || !!summary.qa_remaining) && (
            <div className="banner critical">
              <div style={{ flex: '1 1 340px', overflowWrap: 'anywhere' }}>
                <b>{summary.message?.startsWith('Bewijs ontbreekt.') ? 'Bewijs niet bevestigd' : summary.repair_recheck ? 'Herstelbudget uitgeput' : summary.qa_remaining ? (summary.status === 'STOPPED' ? 'Gestopt tijdens de browsercontrole' : 'De browsercontrole duurde te lang') : summary.can_recover_start ? 'Start geblokkeerd door ontbrekende projectbestanden' : 'Run geblokkeerd'}</b>
                <div>{summary.message?.startsWith('Bewijs ontbreekt.') ? <>
                  <p role="alert">{summary.message}</p>
                  <p>Sessie {summary.session?.number} blijft open. Automatische goedkeuring is geblokkeerd. Controleer de meetbron en de vereiste bediening. Bij een nieuwe controle verzamelt NightShift zelf het bewijs en beoordeelt Codex de meting.</p>
                  {recoveryError && <p role="alert">{recoveryError}</p>}
                </> : summary.repair_recheck ? <>
                  {!!summary.open_issues?.length && <details>
                    <summary>Open punten ({summary.open_issues.length})</summary>
                    {summary.open_issues.map((issue,i)=><p key={i}>{issue}</p>)}
                  </details>}
                  {summary.qa_remaining ? <p>Hervat sessie {summary.session?.number} in cyclus {(summary.cycle ?? 0)+1} met nog {Math.floor(summary.qa_remaining/3600)} uur en {Math.floor(summary.qa_remaining/60)%60} minuten.
                    {' '}Het model krijgt direct een herstelopdracht. Heb je zelf iets gewijzigd? Dan legt NightShift die wijzigingen eerst vast in Git en controleert ze.
                    {' '}Je werkt {summary.direct_work ? 'rechtstreeks in' : 'in de werkkopie'} <strong>{summary.workdir}</strong>. De bestaande rechten en Codex-limieten blijven gelden.</p> : summary.message}
                  {recoveryError && <p role="alert"><strong>{recoveryError}</strong></p>}
                </> : summary.qa_remaining ? 'De wijzigingen zijn opgeslagen. Controleer ze opnieuw en ga daarna verder in dezelfde run.' : summary.can_recover_start
                  ? summary.empty_start ? 'De projectmap was leeg. NightShift kan de npm-startbestanden aanmaken en je sessieplan opnieuw starten.' : 'De map bevat alleen mediabestanden. De bootstrap heeft package.json nog niet aangemaakt. Het GPU-advies staat hier los van.'
                  : summary.message}</div>
              </div>
              {!!summary.qa_remaining && summary.repair_recheck && (
                <button className="btn primary" disabled={recovering || resuming===run} onClick={resumeQA}>
                  <span aria-live="polite">{recovering ? 'Werkmap controleren…' : resuming===run ? 'Controle wordt gestart…' : summary.message?.startsWith('Bewijs ontbreekt.') ? 'Bewijs opnieuw controleren' : 'Herstel starten en doorgaan'}</span>
                </button>
              )}
              {!!summary.qa_remaining && !summary.repair_recheck && <>
                <button className="btn primary" disabled={resuming === run || recovering} onClick={() => { setRecoveryError(''); setDialogRun(run); }}>
                  {resuming === run ? 'Wordt hervat…' : 'Verdergaan met deze run'}
                </button>
                {dialogRun === run && <Modal title="Browsercontrole opnieuw uitvoeren?" onClose={() => { if (!recovering) setDialogRun(null); }}>
                  <p>Night Shift hervat sessie {summary.session?.number} in cyclus {summary.cycle}. Er is nog <b>{Math.floor(summary.qa_remaining / 3600)} uur en {Math.floor(summary.qa_remaining / 60) % 60} minuten</b> werktijd over.</p>

                  <p>Night Shift bewaart de eerdere controlebestanden en voert de build, tests en browsercontrole opnieuw uit. De eerdere stappen van deze cyclus worden niet herhaald.</p>
                  <p>Daarna gaat het model automatisch verder. {summary.direct_work ? 'Wijzigingen komen rechtstreeks in je projectmap' : 'Wijzigingen komen in de werkkopie'} <strong>{summary.workdir}</strong>. De ingestelde rechten en Codex-limieten blijven gelden.</p>
                  {recoveryError && <p role="alert">{recoveryError}</p>}
                  <div className="row">
                    <button className="btn" disabled={recovering} onClick={() => setDialogRun(null)}>Annuleren</button>
                    <button className="btn primary" disabled={recovering} onClick={resumeQA}>{recovering ? 'Hervatten…' : 'Controleren en doorgaan'}</button>
                  </div>
                </Modal>}
              </>}
              {summary.retry_id ? <button className="btn" onClick={() => openRetry(summary.retry_id!)}>Open nieuwe run</button>
                : summary.can_recover_start && <button className="btn primary" onClick={() => { setRecoveryError(''); setDialogRun(run); }}>{summary.empty_start ? 'Project voorbereiden en opnieuw starten…' : 'Hef blokkade op'}</button>}
              {dialogRun === run && summary.can_recover_start && <Modal title="Blokkade opheffen?" onClose={() => { if (!recovering) setDialogRun(null); }}>
                {summary.empty_start ? <>
                  <p>NightShift controleert of <strong>{summary.project}</strong> nog leeg is en maakt de npm-startbestanden aan {summary.direct_work ? 'in deze projectmap' : 'in een aparte werkkopie'}.</p>
                  <p>De nieuwe run gebruikt hetzelfde sessieplan en dezelfde rechten. De geblokkeerde run blijft bewaard. Downloads en Codex-gebruik kunnen opnieuw starten.</p>
                </> : <>
                <p>Night Shift start een nieuwe run met dezelfde instellingen in een nieuwe werkkopie van <strong>{summary.project}</strong>. De bronmap blijft intact. De oude run blijft bewaard als geblokkeerd.</p>
                <p>De bootstrap maakt in Docker de startbestanden aan, waaronder package.json. Bestaande media blijven behouden. Pakketten kunnen worden gedownload en Codex kan tegoed gebruiken als je dat hebt toegestaan.</p>
                <p>Alle controles en toolrechten blijven gelden. Het GPU-advies kan terugkomen en houdt de start niet tegen.</p></>}
                {recoveryError && <p role="alert">{recoveryError}</p>}
                <div className="row">
                  <button className="btn" disabled={recovering} onClick={() => setDialogRun(null)}>Annuleren</button>
                  <button className="btn primary" disabled={recovering} onClick={recover}>{recovering ? 'Starten…' : 'Nieuwe run starten'}</button>
                </div>
              </Modal>}
            </div>
          )}
          {run && isLive && summary?.phase === 'qa' && tab === 'overview' && <LiveMonitor key={`monitor:${run}`} run={run} />}
          {run && tab==='overview' && summary?.id===run && <QmlCheck run={run} cycle={summary.cycle} status={summary.status}/>}
          {run && (tab === 'manage' || tab === 'overview') && <ManageView started={id=>{setRun(id);void loadOverview();}} overview={tab === 'overview'} openManage={() => setTab('manage')} key={`manage:${run}`} run={run} events={events} summary={summary} version={events.length} onContinue={(d) => { setContDraft(d); setPage('new'); }} onDeleted={()=>runsDeleted([run])} />}
          {run && tab === 'overview' && <OverviewView run={run} summary={summary} events={events} health={health} allMuted={allMuted} live={live} openHealth={() => setTab('health')} />}
          {run && SIDE.some(s=>s.id===tab) && <div className="xsplit">
            <nav className="xnav" aria-label="Live en diagnose">
              {(['Live','Diagnose'] as const).map(group=><div key={group} className="xnav-group">
                <div className="xnav-head">{group}</div>
                {SIDE.filter(s=>s.group===group).map(s=><button key={s.id} className={'xnav-item'+(tab===s.id?' on':'')} aria-current={tab===s.id?'page':undefined} onClick={()=>setTab(s.id)}>
                  <i className={'xnav-ico '+s.id}>{s.icon}</i><span>{s.label}</span>
                  {s.id==='log' && isLive && <em className="xnav-live">live</em>}
                  {s.id==='health' && !!health?.findings.length && <b className="xnav-count">{health.findings.length}</b>}
                </button>)}
              </div>)}
            </nav>
            <div className="xmain">
              {tab === 'log' && <LiveMonitor key={`log:${run}`} run={run} log active={isLive} />}
              {tab === 'health' && <HealthView key={`health:${run}`} filters={filters} events={events} />}
              {tab === 'codex' && <CodexView run={run} version={events.length} />}
              {tab === 'micro' && <MicrotasksView run={run} version={events.length} />}
              {tab === 'mcpDiagnostics' && <McpDiagnostics key={`mcp:${run}`} run={run} events={mcpHistory} />}
              {tab === 'trace' && <TraceView run={run} version={events.length} />}
              {tab === 'models' && <ModelsView run={run} version={events.length} />}
              {tab === 'stream' && <ModelstreamView live={live} register={setSink} />}
            </div>
          </div>}
          {run && tab === 'chat' && <ChatView run={run} rows={chat} busy={chatBusy} setBusy={setChatBusy} />}
          {run && (tab==='quality' || tab==='shots') && <div className="row-in plan-filters">
            <button className="btn small" aria-pressed={tab==='quality'} onClick={()=>setTab('quality')}>Kwaliteitscontroles</button>
            <button className="btn small" aria-pressed={tab==='shots'} onClick={()=>setTab('shots')}>Screenshots</button>
          </div>}
          {run && tab === 'quality' && <QualityView key={`quality:${run}`} run={run} events={cycleHistory} />}
          {run && tab === 'shots' && <ShotsView key={`shots:${run}`} run={run} events={cycleHistory} />}
          {!run && !error && <div className="card"><h3>Nog geen run</h3><p><button className="btn primary" onClick={()=>setPage('start')}>Project starten</button></p></div>}
        </section>
        </>}
      </main>
    </div>
  );
}
