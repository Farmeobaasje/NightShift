import { useEffect, useState } from 'react';
import { HubView } from './Hub';
import { get, post } from '../lib/api';
import type { Job, ModelFile, ModelProfile, ModelRepo, ModelResult, ModelState } from '../lib/ops';
import { Section } from './form';
import { JobBox, errText, useJob } from './jobs';
import { CardDetails, FitChip, gb, ResultCard, SizeChip, Specials, Used } from './library';

const THREE_D = 'https://huggingface.co/ccore/Inkling-2-Mini-3D-Coder';
const QUICK: Record<'model' | 'vision', string[][]> = {
  model: [['3D-Coder', '3d-coder'], ['Programmeren', 'coder gguf'], ['Agent en tools', 'agentic gguf'], ['MiMo', 'MiMo-V2.6-Distill'], ['Inkling 2 Mini', 'Inkling-2-Mini']],
  vision: [['Beeld begrijpen', 'vision instruct'], ['Screenshots en UI', 'ui screenshot vl'], ['Qwen VL', 'Qwen VL'], ['Gemma', 'gemma gguf'], ['MiMo', 'MiMo-V2.6-Distill']],
};
const KINDS = [['model', 'Model'], ['vision', 'Vision'], ['lora', 'LoRA']] as const;

/** Local models: who does what, what is installed, and downloading what fits this PC. */
export function ModelLibrary() {
  const [st, setSt] = useState<ModelState | null>(null);
  const [tab, setTab] = useState<'local' | 'search'>('local');
  const [err, setErr] = useState<string | null>(null);
  const [seed, setSeed] = useState('');
  const load = () => void get<ModelState>('/v2/library/models').then(setSt).catch((e) => setErr(errText(e)));
  useEffect(load, []);
  const { job, setJob, running } = useJob(['model-install', 'model-check', 'model-repair'], load);
  const save = async (b: object) => { setErr(null); try { setSt(await post<ModelState>('/v2/library/models/update', b)); } catch (e) { setErr(errText(e)); } };
  const start = async (path: string, b: object) => { setErr(null); try { setJob(await post<Job>(path, b)); } catch (e) { setErr(errText(e)); } };
  if (!st) return err ? <div className="banner critical"><span>{err}</span></div> : <div className="faint">Modellen laden…</div>;
  const hw = st.hardware; const others = st.models.some((m) => !m.main && m.enabled && m.check !== 'failed');
  return (
    <div className="stack">
      <div className="row-in wrap">
        <div className="seg" role="tablist">
          <button role="tab" aria-selected={tab === 'local'} className={tab === 'local' ? 'on' : ''} onClick={() => setTab('local')}>Geïnstalleerd ({st.models.length})</button>
          <button role="tab" aria-selected={tab === 'search'} className={tab === 'search' ? 'on' : ''} onClick={() => setTab('search')}>Zoeken en downloaden</button>
        </div>
        <span className="faint small">{hw.gpu ?? 'Geen NVIDIA-videokaart gevonden'}{hw.vram ? ` · ${Math.round(hw.vram / 1024 ** 3)} GB videogeheugen` : ''} · {Math.round(hw.ram / 1024 ** 3)} GB RAM · {Math.round(hw.disk_free / 1e9)} GB vrij op de modellenschijf</span>
      </div>
      {st.error && <div className="banner warn"><span>{st.error}</span></div>}
      {err && <div className="banner critical"><span>{err}</span></div>}
      {job && <JobBox key={job.id} job={job} title={job.kind === 'model-check' ? 'Modelkeuring' : job.kind === 'model-repair' ? 'Model repareren' : 'Model installeren'} onClose={() => setJob(null)} />}
      <div hidden={tab !== 'search'}><Search key={seed} initial={seed} running={running} onInstall={(repo, file) => void start('/v2/library/models/install', { repo, file })} refresh={job?.state === 'done' ? job.id : ''} /></div>
      {tab === 'local' && <>
        <Section title="Wie doet wat" sub="Codex kiest per cyclus zelf het model, de LoRA en de MCP-tools. Deze tabel is het advies aan Codex en beslist alleen als Codex geen keuze maakt.">
          <table className="t"><thead><tr><th>Taak</th><th>Specialist</th><th>Nu beschikbaar</th><th>Als Codex niet kiest</th></tr></thead>
            <tbody>{st.routes.map((r) => (
              <tr key={r.key}>
                <td><b>{r.label}</b></td><td>{r.target}</td>
                <td>{r.now ?? (r.off
                  ? <span className="row-in wrap"><span className="chip warn" title={r.missing ?? ''}>Staat uit</span><button className="btn small primary" onClick={() => void save({ name: r.off, enabled: true })}>Aanzetten</button></span>
                  : <span className="row-in wrap"><span className="chip warn" title={r.missing ?? ''}>Ontbreekt</span>{r.key === '3d' && <button className="btn small primary" onClick={() => { setSeed(THREE_D); setTab('search'); }}>3D-Coder bekijken</button>}</span>)}</td>
                <td>{r.choice === 'fixed' ? <span className="faint">vast</span> : (
                  <select aria-label={`Keuze voor ${r.label}`} value={r.choice} onChange={(e) => void save({ route: { task: r.key, target: e.target.value } })}>
                    <option value="auto">Automatisch</option><option value="main">Hoofdmodel</option>
                    {st.models.filter((m) => m.enabled && !m.main).map((m) => <option key={m.name} value={'model:' + m.name}>{m.name}</option>)}
                    {st.adapters.map((a) => <option key={a} value={'lora:' + a}>LoRA {a}</option>)}
                  </select>)}</td>
              </tr>))}</tbody></table>
        </Section>
        <div className="modelgrid">{st.models.map((m) => (
          <div key={m.name} className={'card modelcard' + ((m.main ? m.builds : m.enabled) ? '' : ' off')}>
            <div className="row-in"><b className="grow break">{m.name.replace(/^hf\.co\//, '')}</b>{m.main ? <><span className="chip info">Hoofdmodel</span><label className="check"><input type="checkbox" checked={m.builds} disabled={m.builds && !others} title={m.builds && !others ? 'Zet eerst een ander model aan' : undefined} onChange={(e) => void save({ main: { name: m.name, enabled: e.target.checked } })} /> Bouwt mee</label></>
              : <label className="check"><input type="checkbox" checked={m.enabled} disabled={!m.enabled && m.check === 'failed'} title={!m.enabled && m.check === 'failed' ? 'Kan pas aan als de laadtest slaagt' : undefined} onChange={(e) => void save({ name: m.name, enabled: e.target.checked })} /> Codex mag kiezen</label>}</div>
            {m.main && !m.builds && <div className="small">{others ? 'Uit: alleen de andere ingeschakelde modellen bouwen, met een LoRA die daarop past. Dit model controleert en beoordeelt nog wel.' : 'Uit, maar er staat geen ander model aan. Daarom bouwt dit model toch.'}</div>}
            <div className="libdoes">{m.does ?? 'Nog geen specialisme gekozen.'}</div>
            <div className="libchips"><FitChip fit={m.fit} />{m.capabilities.includes('vision') && <span className="chip plain idle">Ziet afbeeldingen</span>}{m.check && !m.profile && <span className={'chip ' + (m.check === 'ok' ? 'ok' : 'critical')} title={m.check_text ?? ''}>{m.check === 'ok' ? 'Laadtest geslaagd' : 'Laadtest mislukt'}</span>}{m.repaired_from && <span className="chip plain idle" title={'Gerepareerde variant van ' + m.repaired_from}>Gerepareerd</span>}</div>{m.check === 'failed' && !m.profile && <div className="small">{m.check_text}. Codex mag dit model pas kiezen als de keuring slaagt.</div>}
            <Keuring p={m.profile} running={running} onRepair={() => void start('/v2/library/models/repair', { name: m.name })} />
            <div className="faint small">{gb(m.size)}{m.parameters ? ` · ${m.parameters} parameters` : ''}{m.quant ? ` · ${m.quant}` : ''}</div>
            {!!m.loras?.length && <details className="small"><summary>{m.loras.length} LoRA{m.loras.length === 1 ? ' past' : "'s passen"} op dit model</summary>{m.loras.map((l) => <div key={l.label}>{l.label} <span className="faint">· {l.relation === 'trained' ? 'hiervoor getraind' : 'effect onbekend'}{l.check === 'ok' ? ' · samen getest' : l.check === 'failed' ? ' · werkt niet samen' : ''}{l.enabled ? '' : ' · staat uit'}</span></div>)}</details>}
            <Used u={m.used} />
            <div className="row-in">
              <select aria-label={`Specialisme van ${m.name}`} value={m.specialism} onChange={(e) => void save({ name: m.name, specialism: e.target.value })}><option value="">Algemeen</option>{st.specialisms.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}</select>
              <button className="btn ghost small" disabled={running} title="Laadt het model en meet template, stopwoorden, tekst, JSON, schema, thinking, tools, vision en exacte wijzigingen (1–3 minuten, gebruikt de videokaart)" onClick={() => void start('/v2/library/models/check', { name: m.name })}>{m.profile ? 'Opnieuw keuren' : 'Keuren'}</button>
            </div>
          </div>))}</div>
      </>}
    </div>
  );
}

const CAPS: [string, string][] = [['json_output', 'JSON'], ['json_schema', 'Schema'], ['exact_edits', 'Exacte wijzigingen'], ['anchor_edits', 'Regelankers'], ['thinking', 'Thinking'], ['tool_calling', 'Tools'], ['vision', 'Vision']];
const VERDICT = { ok: ['ok', 'Gekeurd'], warn: ['warn', 'Gekeurd met beperkingen'], failed: ['critical', 'Afgekeurd'] } as const;

/** What the model qualification measured: a capability only counts when it was tested here. */
function Keuring({ p, running, onRepair }: { p?: ModelProfile | null; running: boolean; onRepair: () => void }) {
  if (!p) return <div className="small faint">Nog niet gekeurd: NightShift weet niet of JSON, thinking, tools en vision echt werken.</div>;
  const [cls, word] = VERDICT[p.verdict] ?? ['warn', p.verdict];
  return (
    <div className="stack" style={{ gap: 6 }}>
      <div className="libchips"><span className={'chip ' + cls} title={'Gekeurd op ' + p.when.replace('T', ' ')}>{word}</span>
        {CAPS.map(([k, label]) => p.capabilities[k] === null || p.capabilities[k] === undefined ? null
          : <span key={k} className={'chip ' + (p.capabilities[k] ? 'plain idle' : 'warn')}>{p.capabilities[k] ? '✓' : '✗'} {label}</span>)}
        {p.performance.gen_tps ? <span className="chip plain idle">{p.performance.gen_tps} tokens/s</span> : null}</div>
      {p.repair && <div className="banner warn"><span>Stopwoord {p.repair.remove_stops.map((s) => `"${s}"`).join(', ')} breekt het antwoord af zodra het model gaat redeneren.</span>
        <button className="btn small primary" disabled={running} onClick={onRepair}>Repareren</button></div>}
      <details className="small"><summary>Keuring ({p.steps.length} stappen{p.issues.length ? `, ${p.issues.length} probleem${p.issues.length === 1 ? '' : 'en'}` : ''})</summary>
        {p.steps.map((s) => <div key={s.key}>{s.ok === true ? '✓' : s.ok === false ? '✗' : '–'} <b>{s.label}</b> <span className="faint">{s.detail} · {s.seconds} s</span></div>)}
        <div className="faint">In runs: think {p.execution.think ? 'aan' : 'uit'}{p.execution.num_ctx ? ` · max. context ${p.execution.num_ctx}` : ''}{` · bewerken met ${p.execution.edit_format === 'anchors' ? 'regelankers' : 'old/new-tekst'}`}{p.repair ? ' · gebruik de gerepareerde variant' : ''}</div></details>
    </div>
  );
}

function Search(props: { initial: string; running: boolean; onInstall: (repo: string, file: string) => void; refresh: string }) {
  const [kind, setKind] = useState<'model' | 'vision' | 'lora'>('model');
  return (
    <div className="stack">
      <div className="seg" role="tablist" aria-label="Wat zoek je">
        {KINDS.map(([k, l]) => <button key={k} role="tab" aria-selected={kind === k} className={kind === k ? 'on' : ''} onClick={() => setKind(k)}>{l}</button>)}
      </div>
      {kind === 'lora' ? <HubView onInstalled={() => undefined} /> : <ModelSearch key={kind} kind={kind} {...props} initial={kind === 'model' ? props.initial : ''} />}
    </div>
  );
}

function ModelSearch({ kind, initial, running, onInstall, refresh }: { kind: 'model' | 'vision'; initial: string; running: boolean; onInstall: (repo: string, file: string) => void; refresh: string }) {
  const [q, setQ] = useState(initial || (kind === 'vision' ? 'vision instruct' : '3d-coder'));
  const [results, setResults] = useState<ModelResult[] | null>(null);
  const [fits, setFits] = useState(true);
  const [spec, setSpec] = useState('');
  const [repo, setRepo] = useState<ModelRepo | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const open = async (id: string) => {
    setErr(null); setBusy(id);
    try { setRepo(await get<ModelRepo>(`/v2/library/models/repo?id=${encodeURIComponent(id)}`)); } catch (e) { setErr(errText(e)); } finally { setBusy(null); }
  };
  const search = async (words = q) => {
    setQ(words); setErr(null); setBusy('search'); setRepo(null); setSpec('');
    try {
      const r = await get<{ results: ModelResult[]; open: string | null }>(`/v2/library/models/search?kind=${kind}&q=${encodeURIComponent(words)}`);
      setResults(r.results); if (r.open) void open(r.open);
    } catch (e) { setErr(errText(e)); } finally { setBusy((b) => (b === 'search' ? null : b)); }
  };
  useEffect(() => { void search(initial || q); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (refresh && repo) void open(repo.id); }, [refresh]); // eslint-disable-line react-hooks/exhaustive-deps
  const install = (f: ModelFile) => {
    if (!repo || !confirm(`${repo.id}\n${f.quant} · ${gb(f.size)} · ${f.fit.text}\nLicentie: ${repo.license ?? 'niet vermeld'}\n\nOllama downloadt het model en controleert de SHA-256. Daarna volgt een laadtest; alleen als die slaagt mag Codex het kiezen. Downloaden?`)) return;
    onInstall(repo.id, f.name);
  };
  const fitting = (results ?? []).filter((r) => !fits || r.fit.level !== 'no');
  const specs = [...new Map(fitting.flatMap((r) => r.specialisms).map((s) => [s.key, s])).values()];
  const shown = fitting.filter((r) => !spec || r.specialisms.some((s) => s.key === spec));
  const best = repo?.files.find((f) => f.name === repo.recommended);
  const button = (f: ModelFile, main = false) => (f.installed ? <span className="chip ok">Geïnstalleerd</span> : <button className={'btn' + (main ? ' primary' : '')} disabled={running || repo!.gated || f.fit.level === 'no'} onClick={() => install(f)}>Downloaden</button>);
  return (
    <div className="stack">
      <Section title={kind === 'vision' ? 'Vision-modellen zoeken op Hugging Face' : 'Modellen zoeken op Hugging Face'} sub={kind === 'vision' ? 'Alleen modellen met een vision-projector (mmproj): die kunnen screenshots en afbeeldingen bekijken.' : 'Taalmodellen, zonder LoRA-adapters. Zoek op onderwerp of plak een link. Night Shift schat per versie of hij op jouw pc past.'}>
        <form className="row-in" onSubmit={(e) => { e.preventDefault(); void search(); }}>
          <input aria-label="Zoekwoorden of link" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Onderwerp of https://huggingface.co/…" />
          <button className="btn primary" disabled={busy === 'search' || q.trim().length < 2}>{busy === 'search' ? 'Zoeken…' : 'Zoeken'}</button>
        </form>
        <div className="row-in wrap">{QUICK[kind].map(([l, w]) => <button key={w} className="btn ghost small" disabled={busy === 'search'} onClick={() => void search(w)}>{l}</button>)}</div>
        {err && <div className="banner critical"><span>{err}</span></div>}
      </Section>
      {results && <div className="libgrid">
        <div className="stack">
          <div className="row-in wrap libfilter">
            <b>{shown.length} model{shown.length === 1 ? '' : 'len'}</b>
            <label className="check"><input type="checkbox" checked={fits} onChange={(e) => setFits(e.target.checked)} /> Verberg te grote modellen</label>
            <select aria-label="Specialisme" value={spec} onChange={(e) => setSpec(e.target.value)}><option value="">Alle specialismen</option>{specs.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}</select>
          </div>
          <div className="liblist">
            {shown.map((r) => <ResultCard key={r.id} r={r} selected={repo?.id === r.id} onOpen={() => void open(r.id)} chips={<><FitChip fit={r.fit} /><SizeChip n={r.parameters} />{r.vision && <span className="chip ok">Ziet beeld</span>}</>} foot={`${r.versions} versies`} />)}
            {!shown.length && <div className="faint">Niets gevonden dat past. Probeer een ander onderwerp.</div>}
          </div>
        </div>
        <div className="card libdetail">
          {!repo && <div className="faint">{busy && busy !== 'search' ? `${busy} ophalen…` : 'Kies een model om te zien wat het doet en welke versie past.'}</div>}
          {repo && <>
            <div><h3>{repo.name}</h3><a className="faint small" href={`https://huggingface.co/${repo.id}`} target="_blank" rel="noreferrer noopener">{repo.id} op Hugging Face</a></div>
            <p className="libdoes big">{repo.does ?? 'Doel niet vermeld door de maker.'}</p>
            <div className="libchips"><Specials items={repo.specialisms} />{repo.vision && <span className="chip plain idle">Ziet afbeeldingen</span>}</div>
            {best ? <div className="libinstall"><div className="grow"><b>Aanbevolen voor jouw pc: {best.quant}</b><div className="faint small">{gb(best.size)} · {repo.why}</div><FitChip fit={best.fit} /></div>{button(best, true)}</div> : <div className="banner warn"><span>Geen enkele versie van dit model past op jouw pc.</span></div>}
            {!!repo.other.length && <div className="stack tight"><b className="small">Hetzelfde model, kleiner gemaakt zodat hij volledig op je videokaart past:</b>{repo.other.map((o) => <button key={o.id} className="btn small libother" onClick={() => void open(o.id)}>{o.id} · {o.quant} · ±{gb(o.size)}</button>)}</div>}
            {repo.gated && <div className="faint">Deze repository is afgeschermd; Night Shift logt niet in bij Hugging Face.</div>}
            <CardDetails card={repo.card} name={repo.name} />
            <dl className="libfacts">
              <dt>Basismodel</dt><dd>{repo.base_models.join(', ') || 'niet vermeld'}</dd>
              <dt>Licentie</dt><dd>{repo.license ?? 'niet vermeld'}</dd>
              {repo.parameters && <><dt>Grootte</dt><dd>{(repo.parameters / 1e9).toFixed(1)} miljard parameters</dd></>}
              {repo.context && <><dt>Context</dt><dd>tot {repo.context.toLocaleString('nl-NL')} tokens volgens het bestand</dd></>}
              {!!repo.datasets.length && <><dt>Trainingsdata</dt><dd>{repo.datasets.join(', ')}</dd></>}
            </dl>
            <details><summary>Alle versies ({repo.files.length})</summary>{repo.files.map((f) => <div key={f.name} className={'hubfile' + (f.fit.level === 'no' ? ' dim' : '')}><div className="grow"><b>{f.quant}</b> <span className="faint small">{gb(f.size)}</span> <FitChip fit={f.fit} /></div>{button(f)}</div>)}</details>
          </>}
        </div>
      </div>}
    </div>
  );
}
