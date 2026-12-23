import { useCallback, useEffect, useRef, useState } from 'react';
import { get, post } from '../lib/api';
import { t } from '../lib/taal';
import type { Bootstrap, CheckResult, Draft, HelperRow, Job, OllamaModel, Preset, SessionDef, Settings } from '../lib/ops';
import { SourceAnalysis, reportDraft, type SourceMode } from './SourceAnalysis';
import { ReaEvidence } from './Rea';
import { ProjectTemplates } from './ProjectTemplates';
import { BootstrapDialog } from './Bootstraps';
import { McpPicker } from './Mcp';
import { ErrorList, Field, Modal, Section, Toggle } from './form';
import { HelpDetails, HelpLadder } from './codexHelp';
import { FolderPicker } from './Explorer';

const CTX = [16384, 32768, 49152, 65536, 98304, 131072];
const newId = () => Math.random().toString(16).slice(2, 10);

type Mode = SourceMode | 'device' | 'draft' | 'build' | 'analyse';
function freshProject(base: Draft, mode: Mode): Draft {
  if (mode === 'draft') return base;
  if(mode==='package'||mode==='website')return reportDraft(base,mode);
  const analyse = mode === 'analyse';
  const goal = t('Breng het bestaande project in kaart. Beschrijf de architectuur, de belangrijkste gebruikersstromen en hoe je het project lokaal controleert. Onderbouw conclusies met bestandsnamen. Benoem onzekerheden en stel kleine vervolgsessies voor.');
  const sessions: SessionDef[] = analyse ? [{
    id:newId(), name:t('Projectanalyse'), kind:'diagnostic',
    goal:t('Analyseer de inhoud en schrijf uitsluitend PROJECTANALYSE.md in de werkkopie. Laat broncode en tests intact. Neem geen geheimen over. Gebruik de koppen Architectuur, Werking, Controles en Vervolg.'),
    criteria:['contains PROJECTANALYSE.md :: Architectuur','contains PROJECTANALYSE.md :: Werking','contains PROJECTANALYSE.md :: Controles','contains PROJECTANALYSE.md :: Vervolg',
      t('model: Het verslag koppelt het gedrag aan concrete bestanden en onderscheidt waarnemingen van aannames.')]
  }] : [];
  return {...base, project:'', direct_work:false, bootstrap:null, profile_overrides:{}, packages:'', routes:'/',
    goal:analyse ? goal : '', sessions, preset:'static-site'};
}

const REA_MARK='\n\n--- REA-bewijs ---\n';
/** Put REA's evidence under the owner's goal, replacing an earlier block. */
function withEvidence(goal:string, text:string){ return goal.split(REA_MARK)[0].trimEnd()+REA_MARK+text; }

/** Project + run setup: everything the V1.1 Night Shift steps 1–4 offer. The draft is the same file V1.1 uses. */
export function NewRunView({ mode, initial, onStarted, title, previous }: { previous:(plan:Draft|null)=>void; mode: Mode; initial?: Draft | null; onStarted: (run: string | null) => void; title?: string }) {
  const [d, setD] = useState<Draft | null>(initial ?? null);
  const [helperRows, setHelperRows] = useState<HelperRow[]>([]);
  useEffect(() => { void get<Settings>('/v2/settings').then((x) => setHelperRows(x.helpers ?? [])).catch(() => setHelperRows([])); }, []);
  const [models, setModels] = useState<OllamaModel[]>([]);
  const [ollamaErr, setOllamaErr] = useState<string | null>(null);
  const [presets, setPresets] = useState<Preset[]>([]);
  const [boots, setBoots] = useState<Bootstrap[]>([]);
  const [recent, setRecent] = useState<string[]>([]);
  const [check, setCheck] = useState<CheckResult | null>(null);
  const [downloads, setDownloads] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [picker, setPicker] = useState(false);
  const [editSession, setEditSession] = useState<number | null>(null);
  const [bootDlg, setBootDlg] = useState(false);
  const [profileDlg, setProfileDlg] = useState(false);
  const saveT = useRef<number | undefined>(undefined);

  useEffect(() => {
    if (!initial) void get<Draft>('/v2/draft').then(base=>setD(freshProject(base,mode))).catch(e=>setMsg(String(e)));
    void get<{ ok: boolean; models: OllamaModel[]; error?: string }>('/v2/models').then((m) => { setModels(m.models); setOllamaErr(m.ok ? null : m.error ?? 'Ollama niet bereikbaar'); });
    void get<{ presets: Preset[] }>('/v2/presets').then((p) => setPresets(p.presets));
    void get<{ bootstraps: Bootstrap[] }>('/v2/bootstraps').then((b) => setBoots(b.bootstraps));
    void get<{ projects: string[] }>('/v2/projects/recent').then((p) => setRecent(p.projects));
  }, [initial,mode]);

  const sourceTrigger=useRef<HTMLButtonElement>(null);
  const [planInfo,setPlanInfo]=useState('');
  const [proposal,setProposal]=useState<SessionDef[] | null>(null);
  const [planning,setPlanning]=useState(false);
  const requestId=useRef(0);
  const jobId=useRef('');
  useEffect(()=>()=>{requestId.current++;},[]);
  const checkId = useRef(0);
  const executionDraft = useCallback((draft:Draft) => ({
    ...draft, new_project:mode==='build' && !draft.bootstrap, new_workspace: mode==='build' && !draft.project.trim() && !draft.direct_work && !draft.bootstrap
  }),[mode]);
  const runCheck = useCallback(async (draft: Draft) => {
    const id = ++checkId.current;
    try {
      const result = await post<CheckResult>('/v2/draft/check', executionDraft(draft));
      if (id === checkId.current) setCheck(result);
    } catch (e) {
      if (id === checkId.current) setCheck({ ok: false, errors: [String(e)], plan: [] });
    }
  }, [executionDraft]);
  const update = (patch: Partial<Draft>) => {
    if(proposal){setProposal(null);setPlanInfo('Invoer gewijzigd. Maak zo nodig een nieuw voorstel.');}
    if(planning) {requestId.current++;setPlanning(false);setPlanInfo('Invoer gewijzigd. Maak het plan opnieuw.');}
    else if(patch.sessions) setPlanInfo('');
    ++checkId.current; setCheck(null);
    setD((cur) => {
    if (!cur) return cur;
    const next = { ...cur, ...patch };
    window.clearTimeout(saveT.current);
    saveT.current = window.setTimeout(() => { if (mode==='draft') void post('/v2/draft', next).catch(() => undefined); void runCheck(next); }, 600);
    return next;
    });
  };
  useEffect(() => { if (d) void runCheck(d); /* first check once loaded */ }, [d === null]); // eslint-disable-line react-hooks/exhaustive-deps

  const [bootstrapLoaded,setBootstrapLoaded] = useState(!!initial?.bootstrap);
  const [templateNote,setTemplateNote] = useState('');
  const [undo,setUndo] = useState<Partial<Draft>|null>(null);
  const original = useRef<Draft|null>(null);
  if (d && !original.current) original.current=d;
  const source = mode==='package'||mode==='website' ? mode : null;
  const analysis = mode==='analyse' && !bootstrapLoaded;
  const detectId = useRef(0);
  if (!d) return <><button className="btn" onClick={()=>previous(null)}>← Vorige</button><div className="faint">{msg || 'Instellingen laden…'}</div></>;
  const applyTemplate = (patch:Partial<Draft>)=>{
    const snapshot = Object.fromEntries(Object.keys(patch).map(k=>[k,d[k as keyof Draft]]));
    const changed = initial || Object.keys(patch).some(k=>d[k as keyof Draft]!==original.current?.[k as keyof Draft]);
    if(changed && !confirm('Het bestaande doel en de sessies'+(analysis?'':' en de profielinstellingen')+' vervangen? De projectmap blijft behouden.')) return false;
    if(!analysis) ++detectId.current;
    setUndo(snapshot);
    setDownloads(false);
    setTemplateNote('Plan geladen · '+patch.sessions?.map(x=>x.name).join(' → '));
    setMsg(null);
    update(patch);
    return true;
  };
  const reserve = d.models.escalation === 'codex' ? 'codex' : d.models.escalation ? 'model' : '';
  const setSessions = (sessions: SessionDef[]) => update({ sessions });
  const move = (i: number, dir: -1 | 1) => { const s = [...d.sessions]; const j = i + dir; if (j < 0 || j >= s.length) return; [s[i], s[j]] = [s[j], s[i]]; setSessions(s); };

  const detect = async (path:string) => {
    const id = ++detectId.current;
    if (!path) return;
    try {
      const r = await get<{ preset: string; why: string }>('/v2/detect?path='+encodeURIComponent(path));
      if (id!==detectId.current) return;
      update({ preset:r.preset });
      setMsg('Profiel gedetecteerd · '+r.preset+' ('+r.why+')');
    } catch (e) { if(id===detectId.current) setMsg(String(e)); }
  };
  const pick = (path:string) => {
    ++detectId.current;
    update({project:path});
    if (analysis) void detect(path);
  };
  const urlAsProject = !source && ['static-site','node-app','node-lib'].includes(d.preset) &&
    /^\s*(analyseer|onderzoek|bekijk)\s+(de\s+)?(website|site|pagina)?\s*https?:\/\//i.test(d.goal);
  const makePlan=async (goal:string)=>{
    if(planning || proposal || !goal.trim() || (mode!=='build' && d.sessions.length))return;
    const id=++requestId.current;
    setPlanning(true);setPlanInfo('Codex wordt gecontroleerd…');
    try {
      let job=await post<Job>('/v2/draft/plan',{goal,mode,preset:d.preset,model:d.model,mcp:d.mcp ?? {},allow_fetch:d.allow_fetch});
      jobId.current=job.id;
      while(job.state==='running'){
        if(id!==requestId.current)return;
        setPlanInfo(job.progress || 'Plan wordt gemaakt…');
        await new Promise(resolve=>window.setTimeout(resolve,900));
        if(id!==requestId.current)return;
        const jobs=await get<{jobs:Job[]}>('/v2/jobs');
        const next=jobs.jobs.find(j=>j.id===job.id);
        if(!next)throw Error('De planningstaak is niet meer beschikbaar.');
        job=next;
      }
      if(id!==requestId.current)return;
      if(job.state!=='done')throw Error(job.error || 'Geen geldig plan ontvangen.');
      const result=job.result as {provider:string;model?:string;reason?:string;sessions:SessionDef[]};
      if(!result.sessions?.length)throw Error('Geen sessies ontvangen.');
      if(d.sessions.length) setProposal(result.sessions);
      else update({goal,sessions:result.sessions});
      setPlanInfo([result.reason,'Plan van '+result.provider+(result.model?' · '+result.model:''),'Controleer de sessies voor je start.'].filter(Boolean).join(' '));
    } catch(e) {if(id===requestId.current)setPlanInfo(e instanceof Error?e.message:String(e));}
    finally {if(id===requestId.current){setPlanning(false);jobId.current='';}}
  };
  const preparePlan=()=>{
    if(!source || (d.goal.includes('Schrijf PAKKETANALYSE.md') && source==='package' && !sourceTrigger.current))return void makePlan(d.goal);
    if(!sourceTrigger.current || sourceTrigger.current.disabled)setPlanInfo(source==='website'?'Vul eerst het websiteadres in.':'Kies eerst een pakket.');
    else sourceTrigger.current.click();
  };
  const cancelPlan=()=>{
    requestId.current++;setPlanning(false);setPlanInfo('Planning geannuleerd.');
    if(jobId.current) void post('/v2/jobs/cancel',{id:jobId.current}).catch(()=>undefined);
  };
  const automatic = executionDraft(d).new_workspace;
  const needsFolder = !d.project.trim() && (analysis || d.direct_work);
  const blocked = needsFolder || planning || !!proposal || !d.sessions.length || urlAsProject || (!!source && (!d.sessions.length || !d.goal.trim() || (source==='website' && !d.allow_fetch)));
  const start = async (queue: boolean) => {
    setBusy(queue ? 'queue' : 'start'); setMsg(null);
    try {
      const r = await post<{ run: string | null; started: boolean; queue_position: number | null }>('/v2/start', { draft: executionDraft(d), downloads_ok: downloads, queue_if_busy: queue });
      setMsg(r.started ? `Gestart: ${r.run}` : `In de wachtrij gezet (positie ${r.queue_position}).`); onStarted(r.run);
    } catch (e) { setMsg(String(e instanceof Error ? e.message : e)); } finally { setBusy(null); }
  };
  const preset = presets.find((p) => p.name === d.preset);

  return (
    <div className="setup">
      <div className="setup-head">
        <button className="btn" disabled={!!busy} onClick={()=>previous(d)}>← Vorige</button>
        <div><h2>{mode==='device' && d.bootstrap ? d.bootstrap.name : source==='package'?'Applicatiepakket analyseren':source==='website'?'Online website analyseren':bootstrapLoaded || mode==='draft' ? title : analysis ? 'Bestaande map analyseren' : 'Nieuw project bouwen'}</h2>
          <div className="muted">{mode==='draft' ? 'Wijzigingen worden automatisch bewaard.' : 'Met Vorige blijft je plan in dit venster bewaard. Controleer het voordat je start.'}
            {d.bootstrap && ' · '+d.bootstrap.name}</div></div>
        <span className="spacer" />
        {!source && <button className="btn" onClick={() => setBootDlg(true)}>Bootstrap laden / importeren…</button>}
      </div>

      <div className="setup-grid">
        <div className="col">
          {source ? <SourceAnalysis mode={source} planning={planning} trigger={sourceTrigger} plan={makePlan} draft={d} update={patch=>{setDownloads(false);update(patch);}}/> : <Section title="1 · Project" sub={analysis ? 'Kies een vertrouwde map. NightShift detecteert het profiel en werkt in een kopie.' : mode==='build' ? 'Laat de map leeg om in een nieuwe werkmap te beginnen. Via Bladeren kun je zelf een projectmap kiezen.' : 'Night Shift werkt in een aparte kopie, tenzij je direct in de map laat werken.'}>
            <Field label={mode==='build' && !d.direct_work ? 'Projectmap (optioneel)' : 'Projectmap'} wide>
              <div className="row-in"><input value={d.project} onChange={(e) => {++detectId.current;update({project:e.target.value});}} onBlur={e=>{if(analysis) void detect(e.target.value);}} placeholder={automatic ? 'Automatisch een nieuwe werkmap aanmaken' : 'Kies een lokale projectmap'} /><button className="btn" onClick={() => setPicker(true)}>Bladeren…</button></div>
            </Field>
            {recent.length > 0 && <details><summary>Recente mappen</summary><div className="pills">{recent.map((p) => <button key={p} className={'pill' + (p === d.project ? ' on' : '')} onClick={() => pick(p)}>{p.split(/[\\/]/).pop()}</button>)}</div></details>}
            {analysis && <div className="muted">Het plan vraagt om PROJECTANALYSE.md in de werkkopie. Het profiel kan builds en tests uitvoeren.</div>}
            {analysis && d.project.trim() && <ReaEvidence path={d.project.trim()} onSummary={(t)=>update({goal:withEvidence(d.goal,t)})} />}
            {!analysis && <Toggle label="Direct in deze projectmap werken" hint="Geen kopie: wijzigingen staan meteen in je map (git-commits per geslaagde stap)." checked={d.direct_work} onChange={(v) => update({ direct_work: v })} />}
              <Field label="Profiel" hint={preset?.description}>
                <div className="row-in"><select value={d.preset} onChange={(e) => {++detectId.current;update({ preset:e.target.value,profile_overrides:{} });}}>{presets.map((p) => <option key={p.name} value={p.name}>{p.label}</option>)}</select><button className="btn" onClick={()=>void detect(d.project)}>Detecteren</button></div>
              </Field>
            <details open={!!d.packages || Object.keys(d.profile_overrides ?? {}).length>0}><summary>Routes, packages en profielaanpassingen</summary>
            <div className="grid2">
              <Field label="Routes (browsercontrole)" hint="Komma-gescheiden, bijv. /, /over/"><input value={d.routes} onChange={(e) => update({ routes: e.target.value })} /></Field>
              <Field label="Packages vooraf installeren"><input value={d.packages} onChange={(e) => update({ packages: e.target.value })} placeholder="three, vite" /></Field>
              <Field label="Profielaanpassingen"><button className="btn" onClick={() => setProfileDlg(true)}>{Object.keys(d.profile_overrides ?? {}).length ? `${Object.keys(d.profile_overrides).length} aanpassing(en) bewerken…` : 'Profiel bewerken…'}</button></Field>
            </div></details>
          </Section>}

          <Section title="2 · Doel" sub="De context voor alle sessies.">
            {analysis && <details><summary>Extra onderzoeksvragen</summary><div className="pills">{['Reconstrueer de gegevensstroom van invoer tot uitvoer.', 'Beschrijf de architectuur en modulegrenzen.', 'Inventariseer bestaande beveiligingstests en documenteer de testdekking.'].map(t=>
              <button key={t} className="pill" disabled={d.goal.includes(t)} onClick={()=>update({goal:d.goal+'\n'+t})}>＋ {t}</button>)}</div></details>}
            <textarea placeholder={analysis?'Welke vraag over het project moet het rapport beantwoorden?':'Wat wil je maken, voor wie en wat moet als eerste werken?'} className="goal" value={d.goal} onChange={(e) => update({ goal: e.target.value })} rows={5} />
            <div className="faint small">{d.goal.length.toLocaleString('nl-NL')} tekens</div>
          </Section>

          <Section title="3 · Sessieplan" sub="Elke sessie heeft een eigen doel en acceptatiecriteria." right={<div className="row-in">
            <button className="btn" onClick={() => { setSessions([...d.sessions, { id: newId(), name: 'Nieuwe sessie', goal: '', criteria: ['qa'] }]); setEditSession(d.sessions.length); }}>＋ Sessie</button>
            {d.sessions.length > 0 && <button className="btn ghost" onClick={() => confirm('Hele sessieplan leegmaken?') && setSessions([])}>Leegmaken</button>}
          </div>}>
            {!proposal && (mode==='build' || !d.sessions.length) && <div className="stack tight">
              <div className="muted">Codex maakt op basis van je doel de sessies, acceptatiecriteria en toolkeuzes. Bij uitval neemt het lokale model het over. {mode==='build' && !!d.sessions.length && 'Je huidige sessies blijven staan totdat je het voorstel toepast.'}</div>
              <div>{planning ? <button className="btn" onClick={cancelPlan}>Planning annuleren</button> :
                <button className="btn primary" disabled={urlAsProject || (!source && !d.goal.trim()) || !!busy} onClick={preparePlan}>{mode==='build' ? (d.sessions.length ? 'Nieuw voorstel maken met Codex / lokaal' : 'Sessieplan maken met Codex / lokaal') : 'Sessieplan maken'}</button>}</div>
            </div>}
            {planInfo && <div role="status" className="banner info">{planInfo}</div>}
            {proposal && <div className="card stack tight">
              <strong>Voorstel voor je project · {proposal.length} {proposal.length===1?'sessie':'sessies'}</strong>
              {proposal.map(s=><details key={s.id}>
                <summary>{s.name} · {s.criteria.length} criteria</summary>
                <p>{s.goal}</p>
                <ul>{s.criteria.map((c,i)=><li key={i}>{c}</li>)}</ul>
                {s.tool_plan?.map((t,i)=><div key={i}><b>{t.server || 'Ingebouwd'} / {t.tool}</b> — {t.use}</div>)}
              </details>)}
              <div className="row-in wrap">
                <button className="btn primary" onClick={()=>setSessions(proposal)}>Huidig plan vervangen</button>
                <button className="btn" onClick={()=>setSessions([...d.sessions,...proposal])}>Toevoegen aan plan</button>
                <button className="btn ghost" onClick={()=>{setProposal(null);setPlanInfo('Voorstel verworpen. Je sessies zijn behouden.');}}>Verwerpen</button>
              </div>
              <strong>Huidig plan</strong>
            </div>}
            <ol className="sessions">
              {d.sessions.map((s, i) => (
                <li key={s.id}>
                  <div><b>{s.name}</b> <span className="faint">· {s.criteria.length} criteria{s.kind === 'diagnostic' ? ' · nulmeting' : ''}{s.approval ? ' · goedkeuring' : ''}{s.acceptance ? ' · acceptatietests' : ''}</span>
                    <div className="faint small clamp">{s.goal}</div>
                    {!!s.tool_plan?.length && <div className="stack tight" style={{marginTop:8,overflowWrap:'anywhere'}}>
                      <b className="small">Geplande tools · {s.tool_plan.some(t=>t.server) ? 'met MCP' : 'alleen ingebouwd'}</b>
                      {s.tool_plan.map(({server,tool,use},n)=><div key={n} className="small">
                        <strong>{server ? 'MCP · '+server+' / '+tool : 'Ingebouwd · '+tool}</strong>
                        {((server && !d.mcp?.[server]?.includes(tool)) || (tool==='fetch' && !d.allow_fetch)) && <span className="chip warn">Uitgeschakeld</span>}
                        <span className="muted"> — {use}</span>
                      </div>)}
                    </div>}</div>
                  <div className="row-in"><button className="btn ghost" onClick={() => move(i, -1)}>↑</button><button className="btn ghost" onClick={() => move(i, 1)}>↓</button>
                    <button className="btn" onClick={() => setEditSession(i)}>Bewerken</button>
                    <button className="btn ghost" onClick={() => setSessions(d.sessions.filter((_, j) => j !== i))}>Verwijderen</button></div>
                </li>
              ))}
            </ol>
          </Section>
        </div>

        <div className="col">
          {!source && mode!=='draft' && !bootstrapLoaded && <ProjectTemplates draft={d} presets={presets} analysis={analysis} apply={applyTemplate}/>}
          {undo && <div role="status" className="banner info row-in wrap"><span>{templateNote}</span>
            <button className="btn small" onClick={()=>{
              if(!confirm('Het vorige plan terugzetten? Aanpassingen aan het geladen plan vervallen.'))return;
              update(undo);setUndo(null);setDownloads(false);
            }}>Ongedaan maken</button></div>}
          <details className="tech-details" open={!d.model || !!ollamaErr}>
          <summary title={d.model}>Model, tools en rechten · {!d.model ? 'Kies een model' : d.model.length>38 ? d.model.slice(0,30)+'…' : d.model}</summary>
          <Section title="A · Hoofdmodel" sub={source?'Schrijft het rapport (Ollama).':'Schrijft de code (Ollama).'}>
            {ollamaErr && <div className="banner warn"><span>{ollamaErr}</span></div>}
            <div className="grid2">
              <Field label="Model"><select value={d.model} onChange={(e) => update({ model: e.target.value })}>{!models.some((m) => m.name === d.model) && <option value={d.model}>{d.model}</option>}{models.map((m) => <option key={m.name} value={m.name}>{m.name}{m.parameters ? ` · ${m.parameters}` : ''}</option>)}</select></Field>
              <Field label="Context"><select value={String(d.num_ctx)} onChange={(e) => update({ num_ctx: Number(e.target.value) })}>{[...new Set([...CTX, Number(d.num_ctx)])].sort((a, b) => a - b).map((c) => <option key={c} value={c}>{c.toLocaleString('nl-NL')}</option>)}</select></Field>
            </div>
            <Toggle label="Context automatisch verlagen als het niet in het VRAM past" checked={d.perf.auto_ctx} onChange={(v) => update({ perf: { auto_ctx: v } })} />
            <Toggle label="Caveman · korte modeltoelichting" checked={d.compact_output} onChange={(v) => update({ compact_output: v })} />
            <Toggle label="Denkstappen (think)" checked={d.think} onChange={(v) => update({ think: v })} />
            <Toggle label="Visuele review van screenshots" checked={d.visual_review} onChange={(v) => update({ visual_review: v })} />
            {(() => {
              const main = models.find((m) => m.name === d.model); const seeing = models.filter((m) => m.vision && m.name !== d.model);
              const value = d.models.vision && d.models.vision !== d.model ? d.models.vision : '';
              return <Field label="Vision-model (bekijkt screenshots en afbeeldingen)">
                <select value={value} onChange={(e) => update({ models: { ...d.models, vision: e.target.value } })}>
                  <option value="">{main?.vision ? 'Hoofdmodel zelf (kan afbeeldingen zien)' : 'Geen (hoofdmodel kan geen afbeeldingen zien)'}</option>
                  {value && !seeing.some((m) => m.name === value) && <option value={value}>{value} (niet gevonden)</option>}
                  {seeing.map((m) => <option key={m.name} value={m.name}>{m.name}</option>)}
                </select>
              </Field>;
            })()}
          </Section>

          <Section title="B · LoRA" sub="Alleen adapters voor het gekozen hoofdmodel komen in aanmerking. Specialisten worden apart gecontroleerd.">
            <div className="faint">{check ? check.plan.find((p) => p.startsWith('LoRA')) ?? 'Geen controle beschikbaar' : 'Compatibiliteit controleren…'}</div>
          </Section>

          <Section title="C · MCP-tools" sub="De planner kiest zelf uit de toegestane tools. De verbinding wordt bij de start gecontroleerd.">
            <McpPicker value={d.mcp ?? {}} onChange={(mcp) => update({ mcp })} />
          </Section>

          <Section title="D · Hulp bij vastlopen" sub="Reserve als een sessie vastzit.">
            <div className="grid2">
              <Field label="Reserve">
                <select value={reserve} onChange={(e) => {
                  const v = e.target.value;
                  update({ models: { ...d.models, escalation: v === 'codex' ? 'codex' : v === 'model' ? (models.find((m) => m.name !== d.model)?.name ?? '') : '' }, codex: { ...d.codex, enabled: v === 'codex' ? d.codex.enabled : false } });
                }}><option value="">Geen</option><option value="codex">Hulp van buitenaf (Codex, Claude Code)</option><option value="model">Ander lokaal model</option></select>
              </Field>
              {reserve === 'model' && <Field label="Reservemodel"><select value={d.models.escalation} onChange={(e) => update({ models: { ...d.models, escalation: e.target.value } })}>{models.filter((m) => m.name !== d.model).map((m) => <option key={m.name}>{m.name}</option>)}</select></Field>}
              {reserve && <Field label="Na hoeveel vastgelopen cycli"><input type="number" min={1} max={50} value={d.models.escalation_after} onChange={(e) => update({ models: { ...d.models, escalation_after: e.target.value } })} /></Field>}
            </div>
            {reserve === 'codex' && (<>
              <HelpLadder scope="run" codex={d.codex} onChange={(c) => update({ codex: c })} rows={helperRows} onRows={setHelperRows} />
              {d.codex.enabled && <details className="fold-inline"><summary>Meer over de hulp</summary><HelpDetails codex={d.codex} onChange={(c) => update({ codex: c })} /></details>}
            </>)}
          </Section>

          <Section title="Looptijd en rechten">
            <div className="grid3">
              <Field label={d.night_mode ? 'Uren in Nachtmodus' : 'Max. uren'} hint={d.night_mode ? 'Zo lang werkt de run door en keurt hij sessies zelf goed.' : undefined}>{d.night_mode
                ? <input type="number" step="0.5" min={0.5} max={72} value={d.night_hours ?? 8} onChange={(e) => update({ night_hours: e.target.value })} />
                : <input type="number" step="0.5" min={0.1} value={d.hours} onChange={(e) => update({ hours: e.target.value })} />}</Field>
              <Field label="Max. cycli (0 = geen)"><input type="number" min={0} disabled={d.night_mode} value={d.night_mode ? 0 : d.cycles} onChange={(e) => update({ cycles: e.target.value })} /></Field>
              <Field label="Acties per cyclus"><input type="number" min={5} value={d.actions} onChange={(e) => update({ actions: e.target.value })} /></Field>
              <Field label="Auto-compact (%)" hint="0 = uit, anders 30–95"><input type="number" min={0} max={95} value={d.auto_compact} onChange={(e) => update({ auto_compact: e.target.value })} /></Field>
              <Field label="Parkeren na (cycli)" hint={d.night_mode ? 'Nachtmodus gebruikt 3 bij 0' : '0 = uit'}><input type="number" min={0} max={50} value={d.night_mode && !Number(d.park_cycles) ? 3 : d.park_cycles ?? 3} onChange={(e) => update({ park_cycles: e.target.value })} /></Field>
            </div>
            <Toggle label="Model mag commando’s draaien in zijn sandbox" checked={d.allow_commands} onChange={(v) => update({ allow_commands: v })} />
            <Toggle label="… met internet (packages, documentatie)" checked={d.command_network} disabled={!d.allow_commands} onChange={(v) => update({ command_network: v })} />
            <Toggle label="Model mag packages installeren" checked={d.allow_model_packages} onChange={(v) => update({ allow_model_packages: v })} />
            <Toggle label="Model mag documentatie op het web lezen" checked={d.allow_fetch} onChange={(v) => update({ allow_fetch: v })} />
            <Toggle label="Plugins laden" checked={d.plugins} onChange={(v) => update({ plugins: v })} />
          </Section>

          </details>
          <Section title="4 · Controleren en starten">
            <label className="row"><input type="checkbox" checked={!!d.night_mode} onChange={e=>update({night_mode:e.target.checked})} />
              <strong>Nachtmodus · {String(d.night_hours ?? 8).replace('.', ',')} uur</strong></label>
            <p className="muted">Alleen voor deze run. Vanaf de start worden sessies 8 uur lang automatisch goedgekeurd als alle criteria zijn gehaald. Vastgelopen sessies kunnen tijdelijk worden geparkeerd. Bekijk daarna het ochtendrapport in Overzicht.</p>
            <div className="muted">{source ? 'Nieuwe rapportmap' : automatic ? 'Nieuwe werkmap in deze run' : d.direct_work ? 'Direct in de projectmap' : 'In een werkkopie'} · {d.sessions.length} {d.sessions.length===1?'sessie':'sessies'} · {d.night_mode ? 8 : d.hours} uur{!d.night_mode && Number(d.cycles)>0?' · '+d.cycles+' cycli':''}</div>
            {urlAsProject ? <div role="alert" className="banner warn">Kies via Vorige de optie Online website analyseren voor een URL zonder lokaal npm-project.</div> :
             source && blocked ? <span className="muted">Bereid eerst de rapportsessie voor.{source==='website' && !d.allow_fetch && ' Zet webtoegang aan.'}</span> :
             needsFolder ? <button className="btn" onClick={()=>setPicker(true)}>Projectmap kiezen…</button> :
             proposal ? <span role="status">Voeg het voorstel toe, vervang je plan of verwerp het voorstel bij stap 3.</span> :
             automatic && <div className="muted">NightShift maakt de map bij de start. Kopieer het resultaat via Sessies en beheer voordat je de run verwijdert.</div>}
            {check ? <ErrorList errors={check.errors} /> : <span role="status">Instellingen controleren…</span>}
            {check?.structure && <div className="stack tight">
              <strong>{check.structure.create ? 'Wordt aangemaakt en gecontroleerd' : 'Bestaande projectstructuur herkend'}</strong>
              <div className="pills">{check.structure.files.map(file=><code className="pill" key={file}>{file}</code>)}</div>
              <span className="muted small">{check.structure.create ? 'Bij de start maakt NightShift deze bestanden aan. Daarna volgen de installatie en de controles van het profiel.' : 'NightShift gebruikt de bestaande bestanden als basis en controleert de structuur opnieuw bij de start.'}</span>
            </div>}
            {check && <details><summary>Volledig uitvoeringsplan</summary><ul className="plan">{check.plan.map((p, i) => <li key={i}>{p}</li>)}</ul></details>}
            {!d.sessions.length && <div className="muted small">Codex of het lokale model kiest de tools per sessie. {source==='package' ? 'Pakketinventaris zonder MCP.' : Object.keys(d.mcp ?? {}).length ? 'Toegestane MCP-servers voor het plan · '+Object.keys(d.mcp).filter(k=>source!=='website'||d.mcp[k].includes('fetch')).join(', ') : 'Geen MCP geselecteerd. De planner gebruikt ingebouwde tools.'}</div>}
            {!!d.sessions.some(s=>s.tool_plan?.length) && <div className="muted small">Bekijk de geplande tools bij elke sessie. Werkelijke aanroepen zie je tijdens de run in MCP-diagnose.</div>}
            {!d.sessions.length && <div className="row-in wrap">{planning ? <span role="status">{planInfo}</span> :
              <button className="btn primary" disabled={urlAsProject || (!source && !d.goal.trim())} onClick={preparePlan}>Eerst sessieplan maken</button>}</div>}
            <Toggle label="Docker-images en project-dependencies mogen gedownload worden (geen AI-modellen)" checked={downloads} onChange={setDownloads} />
            <div className="row-in wrap start-row">
              <button className="btn primary big" disabled={blocked || !check?.ok || !downloads || !!busy || !!check?.active} onClick={() => start(false)}>{busy === 'start' ? 'Starten…' : 'START NIGHT SHIFT'}</button>
              <button className="btn" disabled={blocked || !check?.ok || !downloads || !!busy} onClick={() => start(true)}>{check?.active ? 'In de wachtrij (na de actieve run)' : 'In de wachtrij zetten'}</button>
            </div>
            {check?.active && <div className="faint small">Er loopt al een run ({check.active}); Kies de wachtrij om dit project daarna te starten.</div>}
            {msg && <div className="banner info"><span>{msg}</span></div>}
          </Section>
        </div>
      </div>

      {picker && <FolderPicker start={d.project} onClose={() => setPicker(false)} onPick={(p) => { pick(p); setPicker(false); }} />}
      {editSession !== null && d.sessions[editSession] && (
        <SessionEditor value={d.sessions[editSession]} onClose={() => setEditSession(null)}
          onSave={(s) => { setSessions(d.sessions.map((x, j) => (j === editSession ? s : x))); setEditSession(null); }} />
      )}
      {bootDlg && <BootstrapDialog boots={boots} reload={async () => { const b = await get<{ bootstraps: Bootstrap[] }>('/v2/bootstraps'); setBoots(b.bootstraps); return b.bootstraps; }} draft={d} onClose={() => setBootDlg(false)} onApplied={(nd) => { ++detectId.current;setUndo(null);setDownloads(false);setBootstrapLoaded(true);window.clearTimeout(saveT.current); setCheck(null); setD(nd); if(mode==='draft') void post('/v2/draft', nd).catch(() => undefined); void runCheck(nd); setBootDlg(false); setMsg(`Bootstrap geladen: ${nd.bootstrap?.name}`); }} onQueued={(n) => { setBootDlg(false); setMsg(`${n} variant(en) in de wachtrij gezet.`); }} />}
      {profileDlg && <ProfileDialog value={d.profile_overrides} onClose={() => setProfileDlg(false)} onSave={(v) => { update({ profile_overrides: v }); setProfileDlg(false); }} />}
    </div>
  );
}

const BASIC = ['qa', 'test', 'route /', 'http GET / 200', 'contains src/** :: tekst', 'notcontains src/** :: (?i)todo', 'model: '];
export function SessionEditor({ value, onSave, onClose }: { value: SessionDef; onSave: (s: SessionDef) => void; onClose: () => void }) {
  const [s, setS] = useState<SessionDef>(value);
  const [crit, setCrit] = useState(value.criteria.join('\n'));
  const [errs, setErrs] = useState<string[]>([]);
  const [files, setFiles] = useState((value.files ?? []).join('\n'));
  const [context, setContext] = useState((value.context ?? []).join('\n'));
  const [groups, setGroups] = useState<string[]>([]);
  useEffect(() => { void post<{ groups: string[] }>('/v2/sessions/richness', {}).then((r) => setGroups(r.groups)); }, []);
  const addGroup = async (group: string) => {
    const r = await post<{ lines: string[] }>('/v2/sessions/richness', { group, existing: crit.split('\n') });
    if (r.lines.length) setCrit((c) => (c.trim() ? c.trimEnd() + '\n' : '') + r.lines.join('\n'));
  };
  const save = async () => {
    const list = (t: string) => t.split(/[\n,]/).map((x) => x.trim()).filter(Boolean);
    const out: SessionDef = { ...s, criteria: crit.split('\n').map((x) => x.trim()).filter(Boolean), files: list(files), context: list(context) };
    if (!out.files?.length) delete out.files; if (!out.context?.length) delete out.context; if (!out.max_lines) delete out.max_lines;
    if (out.kind === 'diagnostic') { out.approval = false; out.acceptance = false; }
    const r = await post<{ errors: Record<string, string[]> }>('/v2/sessions/validate', { sessions: [out] });
    const e = Object.values(r.errors).flat(); setErrs(e); if (!e.length) onSave(out);
  };
  return (
    <Modal title="Sessie bewerken" onClose={onClose} wide>
      <Field label="Naam" wide><input value={s.name} onChange={(e) => setS({ ...s, name: e.target.value })} /></Field>
      <Field label="Sessiedoel" wide><textarea rows={8} value={s.goal ?? ''} onChange={(e) => setS({ ...s, goal: e.target.value })} /></Field>
      <Field label="Acceptatiecriteria (één per regel)" wide hint="Bijv. qa · test · build · route /over/ · contains src/** :: tekst · notcontains src/** :: (?i)regex">
        <textarea rows={8} className="mono" value={crit} onChange={(e) => setCrit(e.target.value)} />
      </Field>
      <div className="pills">{BASIC.map((r) => <button key={r} className="pill" onClick={() => setCrit((c) => (c.trim() ? c.trimEnd() + '\n' : '') + r)}>＋ {r}</button>)}</div>
      <div className="grid2">
        <Field label="Bestanden van deze sessie (één per regel)" hint="Wat deze sessie maakt of wijzigt, bijv. src/path.mjs"><textarea rows={3} className="mono" value={files} onChange={(e) => setFiles(e.target.value)} /></Field>
        <Field label="Context: elke beurt meegeven (één per regel)" hint="Bestanden uit eerdere sessies die het model nodig heeft; dan hoeft het niet te zoeken"><textarea rows={3} className="mono" value={context} onChange={(e) => setContext(e.target.value)} /></Field>
      </div>
      <Field label="Maximaal aantal regels per codebestand" hint="Leeg = geen grens. Meestal 250 tot 300: grote bestanden worden dan modules."><input type="number" min={50} max={5000} value={s.max_lines ?? ''} onChange={(e) => setS({ ...s, max_lines: e.target.value ? Number(e.target.value) : undefined })} /></Field>
      <div className="pills"><span className="faint small">Rijkheidscriteria:</span>{groups.map((g) => <button key={g} className="pill" onClick={() => addGroup(g)}>＋ {g}</button>)}</div>
      <Toggle label="Nulmeting: bestaande fouten vastleggen (geen oplevering)" checked={s.kind === 'diagnostic'} onChange={(v) => setS({ ...s, kind: v ? 'diagnostic' : 'delivery' })} />
      <Toggle label="Goedkeuring door mij vereist voordat de sessie sluit" checked={!!s.approval} disabled={s.kind === 'diagnostic'} onChange={(v) => setS({ ...s, approval: v })} />
      <Toggle label="Deze sessie schrijft de acceptatietests (na goedkeuring vergrendeld)" checked={!!s.acceptance} disabled={s.kind === 'diagnostic'} onChange={(v) => setS({ ...s, acceptance: v })} />
      <ErrorList errors={errs} />
      <div className="row-in"><span className="spacer" /><button className="btn ghost" onClick={onClose}>Annuleren</button><button className="btn primary" onClick={save}>Opslaan</button></div>
    </Modal>
  );
}

function ProfileDialog({ value, onSave, onClose }: { value: Record<string, unknown>; onSave: (v: Record<string, unknown>) => void; onClose: () => void }) {
  const [text, setText] = useState(JSON.stringify(value ?? {}, null, 2));
  const [err, setErr] = useState<string | null>(null);
  const save = () => { try { const v = JSON.parse(text || '{}'); if (typeof v !== 'object' || Array.isArray(v) || v === null) throw new Error('JSON-object verwacht'); onSave(v); } catch (e) { setErr(String(e instanceof Error ? e.message : e)); } };
  return (
    <Modal title="Profiel bewerken — alleen wat afwijkt van het basisprofiel" onClose={onClose} wide>
      <div className="faint small">Sleutels: runtime{'{image,env}'} · deps{'{kind,preinstall}'} · build{'{command,output}'} · typecheck · tests[{'{id,command,kind,timeout}'}] · server{'{start,port,ready,timeout}'} · qa{'{mode,routes,html_checks,crawl,viewports}'} · http[…]</div>
      <textarea className="mono" rows={18} value={text} onChange={(e) => setText(e.target.value)} />
      {err && <div className="banner critical"><span>{err}</span></div>}
      <div className="row-in"><button className="btn ghost" onClick={() => setText('{}')}>Leegmaken (basisprofiel)</button><span className="spacer" /><button className="btn ghost" onClick={onClose}>Annuleren</button><button className="btn primary" onClick={save}>Opslaan</button></div>
    </Modal>
  );
}
