import { useEffect, useState } from 'react';
import { get, post } from '../lib/api';
import type { Job, LoraState, NeedsModel } from '../lib/ops';
import { HubView } from './Hub';
import { JobBox } from './jobs';
import { FitList, NeedsPanel } from './LoraModel';
import { Specials, Used } from './library';
import { Field, Modal, Section, Toggle } from './form';

/** LoRA library and adaptive engine (V1.1: Intelligence → Geïnstalleerd + Runtime-instellingen + Keuzes en bewijs). */
export function LoraView() {
  const [st, setSt] = useState<LoraState | null>(null);
  const [tab, setTab] = useState<'installed' | 'search'>('installed');
  const [msg, setMsg] = useState<string | null>(null);
  const [tasks, setTasks] = useState<{ id: string; name: string; value: string; guess: string } | null>(null);
  const [rt, setRt] = useState<{ executable: string; model_path: string; adapter_path: string; context: number; mode: string } | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [need, setNeed] = useState<{ name: string; data: NeedsModel | null; busy: boolean } | null>(null);
  const [main, setMain] = useState('');
  useEffect(() => { void get<{ model?: string }>('/v2/draft').then((d) => setMain(d.model ?? '')).catch(() => undefined); }, []);
  const say = (e: unknown) => setMsg(String(e instanceof Error ? e.message : e));
  const start = async (path: string, b: object) => { setMsg(null); try { setJob(await post<Job>(path, b)); } catch (e) { say(e); } };
  const find = async (id: string, name: string) => { setNeed({ name, data: null, busy: true }); try { setNeed({ name, data: await get<NeedsModel>(`/v2/loras/model?id=${encodeURIComponent(id)}`), busy: false }); } catch (e) { setNeed(null); say(e); } };
  const load = () => void get<LoraState>('/v2/loras').then((s) => { setSt(s); setRt({ executable: s.runtime.executable ?? '', model_path: s.runtime.model_path ?? '', adapter_path: s.runtime.adapter_path ?? '', context: s.runtime.context ?? 65536, mode: s.mode }); });
  useEffect(load, []);
  useEffect(() => {
    if (!job || job.state !== 'running') return;
    const t = setInterval(async () => { const j = (await get<{ jobs: Job[] }>('/v2/jobs')).jobs.find((x) => x.id === job.id); if (j) { setJob(j); if (j.state !== 'running') load(); } }, 1500);
    return () => clearInterval(t);
  }, [job]);
  const call = async (fn: () => Promise<LoraState>, ok: string) => { setMsg(null); try { setSt(await fn()); setMsg(ok); } catch (e) { setMsg(String(e instanceof Error ? e.message : e)); } };
  if (!st || !rt) return <div className="faint">LoRA-bibliotheek laden…</div>;
  return (
    <div className="stack">
      <div className="seg" role="tablist">
        <button role="tab" aria-selected={tab === 'installed'} className={tab === 'installed' ? 'on' : ''} onClick={() => setTab('installed')}>Geïnstalleerd ({st.items.length})</button>
        <button role="tab" aria-selected={tab === 'search'} className={tab === 'search' ? 'on' : ''} onClick={() => setTab('search')}>Zoeken en installeren</button>
      </div>
      <div hidden={tab !== 'search'}><HubView onInstalled={load} /></div>
      {tab === 'installed' && <>
      <Section title="LoRA-gebruik" sub="Bij Automatisch kiest Codex per cyclus de LoRA uit de ingeschakelde lijst, en alleen een die past op het gekozen model. Zonder werkorder van Codex kiest Night Shift op trefwoorden.">
        <div className="row-in wrap">
          <div className="seg">
            <button className={rt.mode === 'manual' ? 'on' : ''} onClick={() => call(() => post('/v2/lora-runtime', { ...rt, mode: 'manual' }), 'LoRA-gebruik uit; volgende runs gebruiken alleen het hoofdmodel.')}>Uit</button>
            <button className={rt.mode === 'automatic' ? 'on' : ''} onClick={() => call(() => post('/v2/lora-runtime', { ...rt, mode: 'automatic' }), 'Automatisch: volgende runs kiezen per taak.')}>Automatisch</button>
          </div>
          <span className="faint">{st.mode === 'automatic' ? `${st.active.length} ingeschakeld: ${st.active.join(', ') || '—'}` : 'Alleen het hoofdmodel (Ollama).'}</span>
        </div>
        {st.items.some((l) => !l.profile) && <div className="row-in wrap">
          <button className="btn" disabled={job?.state === 'running'} onClick={() => void start('/v2/loras/classify', {})}>Door Codex indelen ({st.items.filter((l) => !l.profile).length})</button>
          <span className="faint small">Codex leest de beschrijving van de maker en legt vast wanneer een LoRA past. Nieuwe LoRA's deelt hij vanzelf in na het installeren. Dit gebruikt je Codex-tegoed: één vraag per zes LoRA's.</span>
        </div>}
        {msg && <div className="banner info"><span>{msg}</span></div>}
        {job && <JobBox key={job.id} job={job} title={job.kind === 'model-install' ? 'Model downloaden' : job.kind === 'lora-classify' ? 'Indelen door Codex' : 'Laadtest'} onClose={() => setJob(null)} />}
      </Section>

      <div className="modelgrid">{st.items.map((l) => (
        <div key={l.id} className={'card modelcard' + (l.enabled ? '' : ' off')}>
          <div className="row-in"><b className="grow break">{l.repo.split('/').pop() || l.name}</b>
            <label className="check"><input type="checkbox" checked={l.enabled} disabled={!l.enabled && l.format !== 'gguf'} onChange={(e) => call(() => post('/v2/loras/update', { id: l.id, enabled: e.target.checked }), `${l.name} ${e.target.checked ? 'ingeschakeld' : 'uitgeschakeld'} voor volgende runs.`)} /> Codex mag kiezen</label></div>
          <div className="libdoes">{l.profile?.does ?? l.specialisms?.[0]?.does ?? 'Doel onbekend; vul zelf in waar hij goed in is.'}</div>
          <div className="libchips"><Specials items={l.specialisms} /><span className={'chip ' + (l.load_check === 'ok' ? 'ok' : l.load_check === 'failed' || !l.ok ? 'critical' : 'idle')}>{l.status}</span></div>
          <FitList fits={l.fits} main={main} busy={!!job && job.state === 'running'} onTest={(model) => void start('/v2/loras/loadcheck', { id: l.id, model })} onFind={() => void find(l.id, l.repo.split('/').pop() || l.name)} />
          {l.profile && <div className="small"><b>Kiezen bij:</b> {l.profile.use_when}{l.profile.avoid && <><br /><b>Niet bij:</b> {l.profile.avoid}</>}</div>}
          <div className="small muted">Trefwoorden: {l.describe}{l.tasks ? ' (van jou)' : l.profile ? ' (van Codex)' : ' (uit de naam geraden)'}</div>
          <Used u={l.used} />
          <div className="faint small">{l.repo || l.name} · {l.size_mib} MiB{l.license ? ` · licentie ${l.license}` : ''}</div>
          <div className="row-in">
            <button className="btn ghost small" onClick={() => setTasks({ id: l.id, name: l.name, value: l.tasks, guess: l.describe })}>Trefwoorden…</button>
            <button className="btn ghost small" disabled={job?.state === 'running'} title="Gebruikt één Codex-vraag" onClick={() => void start('/v2/loras/classify', { ids: [l.id] })}>{l.profile ? 'Opnieuw indelen' : 'Indelen'}</button>
            <button className="btn ghost small" disabled={!!job && job.state === 'running'} onClick={async () => { try { setJob(await post<Job>('/v2/loras/loadcheck', { id: l.id })); } catch (e) { setMsg(String(e instanceof Error ? e.message : e)); } }}>Laadtest</button>
            <button className="btn ghost small" onClick={() => void post('/v2/loras/open-folder', { id: l.id }).catch((e) => setMsg(String(e instanceof Error ? e.message : e)))}>Map</button>
          </div>
        </div>))}
        {!st.items.length && <div className="faint">Nog geen LoRA's geïnstalleerd. Ga naar Zoeken en installeren.</div>}
      </div>

      <Section title="LoRA-server (llama.cpp)" sub="Voor volgende runs; tijdens een actieve run niet te wijzigen.">
        <Field label="llama-server programma" wide><input value={rt.executable} onChange={(e) => setRt({ ...rt, executable: e.target.value })} /></Field>
        <Field label="Basismodel (.gguf)" wide><input value={rt.model_path} onChange={(e) => setRt({ ...rt, model_path: e.target.value })} /></Field>
        <Field label="Extra LoRA-adapter (optioneel, .gguf)" wide><input value={rt.adapter_path} onChange={(e) => setRt({ ...rt, adapter_path: e.target.value })} /></Field>
        <Field label="Context voor de LoRA-server" hint="Night Shift-prompts zijn ±30–50k tokens">
          <select value={rt.context} onChange={(e) => setRt({ ...rt, context: Number(e.target.value) })}>{[16384, 32768, 65536, 98304, 131072].map((c) => <option key={c} value={c}>{c.toLocaleString('nl-NL')}</option>)}</select>
        </Field>
        <button className="btn primary" onClick={() => call(() => post('/v2/lora-runtime', rt), 'Gecontroleerd en opgeslagen voor volgende runs.')}>Controleren en opslaan</button>
      </Section>

      <Section title="Keuzes en bewijs" sub="Recente routeringsbeslissingen van de adaptieve engine.">
        <table className="t"><thead><tr><th>Wanneer</th><th>Run</th><th>LoRA</th><th>Reden</th></tr></thead>
          <tbody>{st.decisions.map((d, i) => <tr key={i}><td>{d.at?.slice(0, 19).replace('T', ' ')}</td><td className="mono small">{d.run}</td><td>{d.adapter ?? 'basismodel'}</td><td className="small">{d.reason}</td></tr>)}</tbody></table>
        {!st.decisions.length && <div className="faint">Nog geen beslissingen vastgelegd.</div>}
      </Section>
      </>}

      {need && (
        <Modal title={`Model voor ${need.name}`} onClose={() => setNeed(null)}>
          {need.busy ? <div className="faint">Opzoeken op Hugging Face…</div> : <NeedsPanel need={need.data} busy={!!job && job.state === 'running'} onInstall={(repo, file) => { setNeed(null); void start('/v2/library/models/install', { repo, file }); }} />}
        </Modal>
      )}

      {tasks && (
        <Modal title={`Waar is ${tasks.name} goed in?`} onClose={() => setTasks(null)}>
          <p className="faint">Categorieën: code, security, writing, agent — plus eigen woorden, komma-gescheiden. Leeg = uit de naam raden (nu: {tasks.guess}).</p>
          <input value={tasks.value} onChange={(e) => setTasks({ ...tasks, value: e.target.value })} />
          <div className="row-in"><span className="spacer" /><button className="btn ghost" onClick={() => setTasks(null)}>Annuleren</button>
            <button className="btn primary" onClick={() => { const t = tasks; setTasks(null); void call(() => post('/v2/loras/update', { id: t.id, tasks: t.value }), 'Taken opgeslagen.'); }}>Opslaan</button></div>
        </Modal>
      )}
    </div>
  );
}

export { Toggle };
