import { useEffect, useRef, useState } from 'react';
import { get, post } from '../lib/api';
import type { Job, McpCard, McpServer, McpState, McpTool } from '../lib/ops';
import { McpSearch, editor } from './McpSearch';
import { Field, Modal, Section } from './form';
import { JobBox, errText, useJob } from './jobs';

const TONE = { ok: 'ok', warn: 'warn', failed: 'critical' } as const;
const WORD = { ok: 'Beschikbaar', warn: 'Let op', failed: 'Niet beschikbaar' } as const;

/** When to choose a server: written by Codex or the owner, else the built-in text. */
export function McpWhen({ card }: { card?: McpCard | null }) {
  if (!card?.use_when) return null;
  return <div className="small"><b>Kiezen bij:</b> {card.use_when}{card.avoid && <><br /><b>Niet bij:</b> {card.avoid}</>}</div>;
}
const BY = { codex: 'ingedeeld door Codex', eigenaar: 'ingedeeld door jou', 'night shift': 'standaardindeling' } as const;

/** MCP library: connected servers with their card, and finding and installing new ones. */
function GithubToken({ busy, configured, refresh }: { busy: boolean; configured: boolean; refresh: () => Promise<void> }) {
  const input = useRef<HTMLInputElement>(null);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState('');
  return <form className="field" autoComplete="off" onSubmit={async (event) => {
    event.preventDefault();
    const field = input.current;
    if (!field || saving || busy) return;
    setSaving(true);
    setNotice('');
    try {
      await post('/v2/mcp/github-token', { token: field.value.trim() });
      field.value = '';
      setNotice('Opgeslagen in Windows Referentiebeheer. Toegang tot GitHub is nog niet getest.');
      await refresh();
    } catch (e) { setNotice(errText(e)); }
    finally { setSaving(false); }
  }}>
    <label htmlFor="github-token"><b>Persoonlijk GitHub-token</b></label>
    <div className="row-in">
      <input id="github-token" ref={input} type="password" autoComplete="new-password" spellCheck={false}
        required maxLength={1024} disabled={saving} placeholder={configured ? 'Token vervangen' : 'Plak je token'} onChange={() => setNotice('')} />
      <button className="btn primary" disabled={saving || busy}>{saving ? 'Opslaan…' : 'Opslaan'}</button>
    </div>
    <span className="small muted" role="status">{notice || 'Gebruik alleen leesrechten. Windows Referentiebeheer bewaart je token.'}</span>
  </form>;
}

export function McpView() {
  const [st, setSt] = useState<McpState | null>(null);
  const [tab, setTab] = useState<'mine' | 'find'>('mine');
  const [checking, setChecking] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ tone: string; text: string } | null>(null);
  const [edit, setEdit] = useState<McpServer | 'new' | null>(null);
  const first = useRef(true);
  const fail = (e: unknown) => setMsg({ tone: 'critical', text: errText(e) });
  const load = () => get<McpState>('/v2/mcp').then((s) => { setSt(s); return s; });
  const check = async (name?: string) => {
    setChecking(name ?? '*');
    try { setSt(await post<McpState>('/v2/mcp/check', name ? { name } : {})); } catch (e) { fail(e); } finally { setChecking(null); }
  };
  const { job, setJob, running } = useJob(['mcp-install', 'mcp-classify'], (j) => void load().then((s) => {
    const r = j.result as { name?: string; choose_tools?: boolean } | null | undefined;
    const fresh = j.state === 'done' && r?.choose_tools ? s.servers.find((x) => x.name === r.name) : undefined;
    if (fresh) { setTab('mine'); setEdit(fresh); }
  }).catch(fail));
  useEffect(() => {
    if (!first.current) return;
    first.current = false;
    void load().then((s) => { if (s.servers.some((x) => !x.check)) void check(); }).catch(fail);
  }, []);
  const start = async (path: string, body: object) => { setMsg(null); try { setJob(await post<Job>(path, body)); } catch (e) { fail(e); } };
  const install = (key: string, title: string, again: boolean) => {
    if (!confirm(`${title} ${again ? 'opnieuw ' : ''}installeren en koppelen?\n\nNight Shift haalt het pakket op in de eigen bibliotheekmap en test de verbinding.${again ? '' : ' Daarna deelt Codex hem in; dat kost één Codex-vraag.'}`)) return;
    void start('/v2/mcp/install', { key });
  };
  const enableScenes = async (s: McpServer) => {
    setChecking(s.name); setMsg(null);
    try {
      const tools = ['create_project', 'inspect_project', 'apply_scene_changes', 'check_project'];
      setSt(await post<McpState>('/v2/mcp/save', { name: s.name, tools }));
      setMsg({ tone: 'ok', text: 'Vier scènetools toegestaan. Bij een nieuwe run kun je ze selecteren.' });
    } catch (e) { fail(e); } finally { setChecking(null); }
  };
  const disconnect = async (name: string) => {
    if (!confirm(`${name} ontkoppelen? Runs kunnen deze tools dan niet meer gebruiken, ook een run die nu loopt. De bestanden blijven staan.`)) return;
    try { setSt(await post<McpState>('/v2/mcp/disconnect', { name })); setMsg({ tone: 'ok', text: `${name} is ontkoppeld.` }); } catch (e) { fail(e); }
  };
  if (!st) return <div className="faint">{msg ? msg.text : 'Koppelingen laden…'}</div>;
  const good = st.servers.filter((s) => s.check?.state === 'ok').length;
  const phase = (k?: string | null) => (k ? st.phases?.[k] ?? k : null);
  const fresh = st.catalog.filter((x) => x.state !== 'installed');
  return (
    <div className="stack">
      <div className="seg" role="tablist">
        <button role="tab" aria-selected={tab === 'mine'} className={tab === 'mine' ? 'on' : ''} onClick={() => setTab('mine')}>Mijn koppelingen ({st.servers.length})</button>
        <button role="tab" aria-selected={tab === 'find'} className={tab === 'find' ? 'on' : ''} onClick={() => setTab('find')}>Zoeken en installeren</button>
      </div>
      {msg && <div className={'banner ' + msg.tone}><span className="grow">{msg.text}</span><button className="btn ghost" onClick={() => setMsg(null)}>Sluiten</button></div>}
      {job && <JobBox key={job.id} job={job} title={job.kind === 'mcp-classify' ? 'Indelen door Codex' : 'MCP installeren'} onClose={() => setJob(null)} />}

      {tab === 'mine' && <>
        <Section title="Mijn koppelingen" sub="Bij Nieuwe run kies je welke koppelingen een run mag gebruiken. Codex opent daaruit per cyclus alleen wat die cyclus nodig heeft en leest daarvoor de indeling hieronder."
          right={<div className="row-in wrap"><button className="btn" disabled={!!checking || !st.servers.length} title="Start elke server en vraagt de tools op; er wordt geen tool uitgevoerd" onClick={() => void check()}>{checking === '*' ? 'Controleren…' : 'Alles controleren'}</button><button className="btn" onClick={() => setEdit('new')}>Eigen koppeling…</button></div>}>
          {!!st.unfiled && <div className="row-in wrap">
            <button className="btn" disabled={running} onClick={() => void start('/v2/mcp/classify', {})}>Door Codex indelen ({st.unfiled})</button>
            <span className="faint small">Codex leest de tools en de uitleg van de maker en legt vast wanneer een koppeling past. Koppelingen zonder vaste indeling deelt hij na installatie in. Dit gebruikt je Codex-tegoed: één vraag per vier koppelingen.</span>
          </div>}
          {st.servers.length > 0 && !checking && <div className="faint">{good} van {st.servers.length} beschikbaar</div>}
          {!st.servers.length && <div className="faint">Nog niets gekoppeld. Ga naar Zoeken en installeren.</div>}
        </Section>
        <div className="modelgrid">{st.servers.map((s) => { const bad = s.check?.state === 'failed'; return (
          <div key={s.name} className="card modelcard">
            <div className="row-in"><b className="grow break">{s.name}</b><span className="faint small">{s.version ?? ''}</span></div>
            <div className="libdoes">{s.card?.does ?? 'Nog niet ingedeeld; Codex ziet nu alleen de namen van de tools.'}</div>
            <div className="libchips">
              {checking === '*' || checking === s.name ? <span className="chip info">Controleren…</span> : s.check ? <span className={'chip ' + TONE[s.check.state]}>{WORD[s.check.state]}</span> : <span className="chip idle">Niet gecontroleerd</span>}
              {phase(s.card?.phase) && <span className="chip idle">{phase(s.card?.phase)}</span>}
            </div>
            <McpWhen card={s.card} />
            {s.registry === editor.registry && s.version === editor.version && !s.tools.length && !bad && <>
              <div className="small">Scènes maken, bekijken, wijzigen en controleren in de eigen werkmap van de editor.</div>
              <button className="btn primary" disabled={!!checking || running} onClick={() => void enableScenes(s)}>Deze 4 scènetools toestaan</button>
              <button className="btn" onClick={() => setEdit(s)}>Zelf tools kiezen</button>
            </>}
            {s.name === 'github' && s.package === 'github' && <GithubToken configured={!!st.catalog.find((x) => x.key === 'github')?.needs?.some((n) => n.text === 'GitHub-token' && n.ok)} busy={running || !!checking} refresh={() => check('github')} />}
            {s.check && s.check.state !== 'ok' && <div className={'small' + (bad ? ' crit-text' : '')}>{s.check.message}</div>}
            <div className="small muted">Toegestane tools: {s.tools.join(', ') || 'geen'}</div>
            <div className="faint small">{s.card ? BY[s.card.by] : 'nog geen indeling'}{s.check ? ` · gecontroleerd ${s.check.at.slice(11, 16)}` : ''}</div>
            <div className="row-in wrap">
              <button className="btn ghost small" onClick={() => setEdit(s)}>Tools en uitleg…</button>
              <button className="btn ghost small" disabled={running} title="Gebruikt één Codex-vraag" onClick={() => void start('/v2/mcp/classify', { names: [s.name] })}>{s.card?.by === 'codex' ? 'Opnieuw indelen' : 'Door Codex indelen'}</button>
              <button className="btn ghost small" disabled={!!checking} onClick={() => void check(s.name)}>Controleren</button>
              {st.catalog.some((x) => x.key === s.name && x.state === 'installed') && <button className={'btn small ' + (bad ? 'primary' : 'ghost')} disabled={running} onClick={() => install(s.name, s.name, true)}>Opnieuw installeren</button>}
              <button className="btn ghost small" disabled={running} onClick={() => void disconnect(s.name)}>Ontkoppelen</button>
            </div>
          </div>); })}</div>
      </>}

      {tab === 'find' && <>
        {!st.servers.some((s) => s.registry === editor.registry) && <Section title="Three.js Editor" sub="Maak en controleer 3D-scènes in een aparte map per run. De grafische editor wordt niet in Night Shift geopend.">
          <div className="row-in wrap">
            <span className="small muted grow">creativedswork · npm {editor.version} · Node.js 22.19 of hoger. Draait op je pc. De werkmap en verbinding worden automatisch ingesteld.</span>
            <button className="btn primary" disabled={running} onClick={() => void start('/v2/mcp/install', editor)}>Three.js Editor installeren en koppelen</button>
          </div>
        </Section>}
        {!!fresh.length && <Section title="Aanbevolen" sub="Vaste versies die Night Shift kent. Eén klik installeert, test en koppelt; daarna deelt Codex hem in.">
          <div className="mcpgrid">{fresh.map((x) => (
            <div key={x.key} className="mcpcard">
              <b>{x.title}</b><div className="small">{x.description}</div>
              <McpWhen card={x.card} />
              {x.note && <div className="faint small">{x.note}</div>}
              <div className="libchips">{phase(x.card?.phase) && <span className="chip idle">{phase(x.card?.phase)}</span>}{x.needs?.map((n) => <span key={n.text} className={'chip ' + (n.ok ? 'ok' : 'warn')}>{n.ok ? n.text : `Nodig: ${n.text}`}</span>)}</div>
              <div className="row-in"><span className="faint small">Versie {x.version}</span><span className="spacer" />
                {x.state === 'name_taken' ? <span className="chip warn">Naam in gebruik</span> : <button className="btn primary" disabled={running} onClick={() => install(x.key, x.title, false)}>Installeren en koppelen</button>}</div>
            </div>))}</div>
        </Section>}
        <McpSearch running={running} onInstall={(b) => void start('/v2/mcp/install', b)} />
      </>}
      {edit && <ServerDialog server={edit === 'new' ? null : edit} onClose={() => setEdit(null)} onSaved={(s, text) => { setSt(s); setEdit(null); setMsg({ tone: 'ok', text }); }} />}
    </div>
  );
}

function ServerDialog({ server, onClose, onSaved }: { server: McpServer | null; onClose: () => void; onSaved: (s: McpState, text: string) => void }) {
  const [name, setName] = useState(server?.name ?? '');
  const [exe, setExe] = useState(server?.command[0] ?? '');
  const [args, setArgs] = useState((server?.command.slice(1) ?? []).join('\n'));
  const [tools, setTools] = useState<McpTool[] | null>(null);
  const [when, setWhen] = useState(server?.card?.use_when ?? '');
  const [avoid, setAvoid] = useState(server?.card?.avoid ?? '');
  const [chosen, setChosen] = useState<string[]>(server?.tools ?? []);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const command = server ? server.command : [exe.trim(), ...args.split('\n').filter((x) => x.trim())];
  const probe = async () => {
    setErr(null); setBusy(true); setTools(null);
    try { const t = (await post<{ tools: McpTool[] }>('/v2/mcp/probe', server ? { name: server.name } : { command })).tools; setTools(t); setChosen((c) => c.filter((x) => t.some((y) => y.name === x))); } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  const once = useRef(false);
  useEffect(() => { if (server && !once.current) { once.current = true; void probe(); } }, []);
  const save = async () => {
    setErr(null); setBusy(true);
    try { onSaved(await post<McpState>('/v2/mcp/save', server ? { name: server.name, tools: chosen, card: { use_when: when, avoid } } : { name: name.trim(), tools: chosen, command, create: true }), `${name.trim()} opgeslagen met ${chosen.length} tool(s).`); } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  return (
    <Modal title={server ? `Tools en uitleg van ${server.name}` : 'Eigen koppeling toevoegen'} onClose={onClose}>
      {!server && <>
        <Field label="Naam" wide><input value={name} placeholder="mijn-project" onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="Programma dat de lokale server start" hint="Volledig pad naar een .exe; dit programma draait op je pc" wide><input value={exe} placeholder="C:\Program Files\nodejs\node.exe" onChange={(e) => { setExe(e.target.value); setTools(null); }} /></Field>
        <Field label="Startargumenten, één per regel" wide><textarea rows={3} value={args} onChange={(e) => { setArgs(e.target.value); setTools(null); }} /></Field>
        <button className="btn" disabled={busy || !exe.trim()} onClick={() => void probe()}>{busy ? 'Bezig…' : 'Tools ophalen'}</button>
      </>}
      {err && <div className="banner critical"><span>{err}</span></div>}
      {server && busy && !tools && <div className="faint">Tools ophalen…</div>}
      {tools?.some((t) => t.advised) && <div className="row-in wrap"><button className="btn" onClick={() => setChosen(tools.filter((t) => t.advised).map((t) => t.name))}>Aanbevolen tools selecteren ({tools.filter((t) => t.advised).length})</button><span className="faint small">Controleer je keuze en klik op Opslaan.</span></div>}
      {tools && <div className="toolpick">{tools.map((t) => (
        <label key={t.name} className="check"><input type="checkbox" checked={chosen.includes(t.name)} onChange={(e) => setChosen((c) => (e.target.checked ? [...c, t.name] : c.filter((x) => x !== t.name)))} /><span><b>{t.name}</b> {t.advised && <span className="chip info">Codex raadt aan</span>} {t.read_only === false && <span className="chip warn" title="Volgens de maker leest deze tool niet alleen">Kan iets uitvoeren</span>} <span className="faint small">{t.description}</span></span></label>))}
        {!tools.length && <div className="faint">De server biedt geen ondersteunde tools aan.</div>}</div>}
      {server && <><Field label="Kiezen bij" hint="Codex leest dit als hij per cyclus koppelingen kiest" wide><input value={when} onChange={(e) => setWhen(e.target.value)} /></Field>
        <Field label="Niet bij" wide><input value={avoid} onChange={(e) => setAvoid(e.target.value)} /></Field></>}
      <div className="row-in"><span className="spacer" /><button className="btn ghost" onClick={onClose}>Annuleren</button><button className="btn primary" disabled={busy || !tools || !name.trim()} onClick={() => void save()}>Opslaan</button></div>
    </Modal>
  );
}

/** Tool choice for one run (V1.1: Tools kiezen voor project). */
export function McpPicker({ value, onChange }: { value: Record<string, string[]>; onChange: (v: Record<string, string[]>) => void }) {
  const [st, setSt] = useState<McpState | null>(null);
  useEffect(() => { void get<McpState>('/v2/mcp').then(setSt).catch(() => undefined); }, []);
  const set = (server: string, tools: string[]) => { const m = { ...value }; if (tools.length) m[server] = tools; else delete m[server]; onChange(m); };
  const gone = st ? Object.keys(value).filter((k) => !st.servers.some((s) => s.name === k)) : [];
  const servers = (st?.servers ?? []).filter((s) => s.tools.length);
  return (
    <div className="stack tight">
      {gone.map((k) => <div key={k} className="banner warn"><span className="grow">{k} is gekozen maar niet meer gekoppeld.</span><button className="btn" onClick={() => set(k, [])}>Verwijderen</button></div>)}
      {st && !servers.length && <div className="faint">Nog geen MCP-servers gekoppeld. Zoek en installeer ze via MCP in het menu.</div>}
      {servers.map((s) => { const on = value[s.name] ?? []; return (
        <details key={s.name} className="mcppick">
          <summary><label className="check" onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={on.length > 0} ref={(el) => { if (el) el.indeterminate = on.length > 0 && on.length < s.tools.length; }} onChange={(e) => set(s.name, e.target.checked ? s.tools : [])} /><b>{s.name}</b></label>
            <span className="faint small">{on.length} van {s.tools.length} tools</span>{s.check && s.check.state !== 'ok' && <span className={'chip ' + TONE[s.check.state]}>{WORD[s.check.state]}</span>}</summary>
          <McpWhen card={s.card} />
          <div className="toolpick">{s.tools.map((t) => <label key={t} className="check"><input type="checkbox" checked={on.includes(t)} onChange={(e) => set(s.name, e.target.checked ? [...on, t] : on.filter((x) => x !== t))} /><span>{t}</span></label>)}</div>
        </details>); })}
    </div>
  );
}
