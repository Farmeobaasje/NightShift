import { useState } from 'react';
import { get, post } from '../lib/api';
import type { HubFile, HubRepo, HubResult, Job } from '../lib/ops';
import { Section } from './form';
import { NeedsPanel } from './LoraModel';
import { JobBox, errText, useJob } from './jobs';
import { CardDetails, gb, MatchChip, ResultCard, Specials } from './library';

const QUICK = [['Three.js en 3D', 'inkling threejs'], ['Programmeren', 'inkling code lora'], ['Agent en tools', 'inkling agent lora'], ['Niet vastlopen', 'inkling antiloop'], ['Alles voor Inkling 2 Mini', 'Inkling-2-Mini lora']];

/** Search Hugging Face: see at once what a LoRA does and whether it fits, then install it in one click. */
export function HubView({ onInstalled }: { onInstalled: () => void }) {
  const [q, setQ] = useState('Inkling-2-Mini lora');
  const [results, setResults] = useState<HubResult[] | null>(null);
  const [base, setBase] = useState('');
  const [fits, setFits] = useState(true);
  const [spec, setSpec] = useState('');
  const [sort, setSort] = useState<'fit' | 'downloads' | 'updated'>('fit');
  const [repo, setRepo] = useState<HubRepo | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const reload = async (id: string, rev: string) => { try { setRepo(await get<HubRepo>(`/v2/hub/repo?id=${encodeURIComponent(id)}&rev=${rev}`)); } catch { /* the old list stays */ } };
  const { job, setJob, running } = useJob(['lora-install', 'model-install'], () => { onInstalled(); if (repo) void reload(repo.id, repo.revision); });

  const open = async (id: string) => {
    setErr(null); setBusy(id); setRepo(null);
    try { setRepo(await get<HubRepo>(`/v2/hub/repo?id=${encodeURIComponent(id)}`)); } catch (e) { setErr(errText(e)); } finally { setBusy(null); }
  };
  const search = async (words = q) => {
    setQ(words); setErr(null); setBusy('search'); setRepo(null); setSpec('');
    try {
      const r = await get<{ results: HubResult[]; base: string; open: string | null }>(`/v2/hub/search?q=${encodeURIComponent(words)}`);
      setResults(r.results); setBase(r.base); if (r.open) { setFits(false); void open(r.open); }
    } catch (e) { setErr(errText(e)); } finally { setBusy((b) => (b === 'search' ? null : b)); }
  };
  const install = async (f: HubFile) => {
    if (!repo) return;
    const steps = f.action === 'convert' ? 'Night Shift controleert eerst of hij op je basismodel past, downloadt hem, zet hem om naar GGUF en doet een laadtest.' : 'Night Shift downloadt hem, controleert de SHA-256 en doet een laadtest.';
    const warn = repo.model && !repo.model.installed.length && repo.base_match !== 'yes' ? `LET OP: het bijbehorende model (${repo.model.base?.id ?? 'onbekend'}) staat niet op je pc. Download dat eerst, anders blijft deze LoRA uit.\n\n` : '';
    if (!confirm(`${repo.id}\n${f.name}\n${gb(f.size)} · licentie: ${repo.license ?? 'niet vermeld'}\n\n${warn}${steps} Alleen bij een geslaagde laadtest gaat hij aan. Installeren?`)) return;
    setErr(null);
    try { setJob(await post<Job>('/v2/loras/install', { repo: repo.id, revision: repo.revision, file: f.name })); } catch (e) { setErr(errText(e)); }
  };
  const loras = (results ?? []).filter((r) => r.lora || r.ready || r.convertible);
  const fitting = loras.filter((r) => !fits || r.base_match !== 'no' || !!r.fits?.length);
  const specs = [...new Map(fitting.flatMap((r) => r.specialisms).map((s) => [s.key, s])).values()];
  const order = { yes: 0, unknown: 1, no: 2 };
  const shown = fitting.filter((r) => !spec || r.specialisms.some((s) => s.key === spec))
    .sort((a, b) => (sort === 'updated' ? b.updated.localeCompare(a.updated) : (sort === 'fit' ? order[a.base_match] - order[b.base_match] : 0) || b.downloads - a.downloads));
  const best = repo?.files.find((f) => f.name === repo.recommended);
  // converting reads the layer names of the model itself, so that has to be here first
  const first = (f: HubFile) => f.action === 'convert' && !!repo?.model?.base && !repo.model.installed.length && repo.base_match !== 'yes';
  const button = (f: HubFile, main = false) => (f.installed ? <span className="chip ok">Geïnstalleerd</span>
    : f.action !== 'no' && <button className={'btn' + (main ? ' primary' : '')} disabled={running || repo!.gated || first(f)} title={first(f) ? 'Download eerst het model dat hierbij hoort' : undefined} onClick={() => void install(f)}>{f.action === 'convert' ? 'Omzetten en installeren' : 'Installeren'}</button>);
  return (
    <div className="stack">
      <Section title="Zoeken op Hugging Face" sub="Zoek op onderwerp of plak een link. Er wordt nooit code uit een repository uitgevoerd.">
        <form className="row-in" onSubmit={(e) => { e.preventDefault(); void search(); }}>
          <input aria-label="Zoekwoorden of link" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Onderwerp of https://huggingface.co/…" />
          <button className="btn primary" disabled={busy === 'search' || q.trim().length < 2}>{busy === 'search' ? 'Zoeken…' : 'Zoeken'}</button>
        </form>
        <div className="row-in wrap">{QUICK.map(([l, w]) => <button key={w} className="btn ghost small" disabled={busy === 'search'} onClick={() => void search(w)}>{l}</button>)}</div>
        {err && <div className="banner critical"><span>{err}</span></div>}
        {job && <JobBox key={job.id} job={job} title={job.kind === 'model-install' ? 'Model downloaden' : 'LoRA installeren'} onClose={() => setJob(null)} />}
      </Section>
      {results && (
        <div className="libgrid">
          <div className="stack">
            <div className="row-in wrap libfilter">
              <b>{shown.length} LoRA{shown.length === 1 ? '' : "'s"}</b>
              <label className="check"><input type="checkbox" checked={fits} onChange={(e) => setFits(e.target.checked)} /> Alleen voor modellen op mijn pc</label>
              <select aria-label="Specialisme" value={spec} onChange={(e) => setSpec(e.target.value)}><option value="">Alle specialismen</option>{specs.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}</select>
              <select aria-label="Sorteren" value={sort} onChange={(e) => setSort(e.target.value as typeof sort)}><option value="fit">Beste match eerst</option><option value="downloads">Meest gedownload</option><option value="updated">Nieuwste</option></select>
            </div>
            <div className="liblist">
              {shown.map((r) => <ResultCard key={r.id} r={r} selected={repo?.id === r.id} onOpen={() => void open(r.id)} chips={<MatchChip m={r.base_match} base={base} fits={r.fits} />} foot={r.ready ? 'direct bruikbaar' : r.convertible ? 'wordt omgezet' : 'geen bruikbaar bestand gezien'} />)}
              {!shown.length && <div className="faint">Niets gevonden. Probeer een ander onderwerp of zet "Alleen voor modellen op mijn pc" uit.</div>}
            </div>
          </div>
          <div className="card libdetail">
            {!repo && <div className="faint">{busy && busy !== 'search' ? `${busy} ophalen…` : 'Kies een LoRA om te zien wat hij doet en hem te installeren.'}</div>}
            {repo && <>
              <div><h3>{repo.name}</h3><a className="faint small" href={`https://huggingface.co/${repo.id}`} target="_blank" rel="noreferrer noopener">{repo.id} op Hugging Face</a></div>
              <p className="libdoes big">{repo.does ?? 'Doel niet vermeld door de maker.'}</p>
              <div className="libchips"><MatchChip m={repo.base_match} base={repo.base} fits={repo.model?.installed} /><Specials items={repo.specialisms} /></div>
              {best && <div className="libinstall"><div className="grow"><b>{best.action === 'convert' ? 'Omzetten en installeren' : 'Aanbevolen bestand'}</b><div className="faint small">{best.name} · {gb(best.size)}</div>{first(best) && <div className="small">Download eerst het model hieronder; daarna kan deze LoRA erbij.</div>}</div>{button(best, true)}</div>}
              <NeedsPanel need={repo.model} busy={running} onInstall={async (r, file) => { setErr(null); try { setJob(await post<Job>('/v2/library/models/install', { repo: r, file })); } catch (e) { setErr(errText(e)); } }} />
              {repo.gated && <div className="faint">Deze repository is afgeschermd; Night Shift logt niet in bij Hugging Face.</div>}
              <CardDetails card={repo.card} name={repo.name} />
              <dl className="libfacts">
                <dt>Basismodel</dt><dd>{repo.base_models.join(', ') || 'niet vermeld'}</dd>
                <dt>Licentie</dt><dd>{repo.license ?? 'niet vermeld'}</dd>
                {!!repo.datasets.length && <><dt>Trainingsdata</dt><dd>{repo.datasets.join(', ')}</dd></>}
                {repo.tech.rank != null && <><dt>Sterkte</dt><dd>rank {repo.tech.rank}{repo.tech.alpha != null ? `, alpha ${repo.tech.alpha}` : ''}</dd></>}
                <dt>Versie</dt><dd className="mono">{repo.revision.slice(0, 12)}</dd>
              </dl>
              <details><summary>Alle bestanden ({repo.files.length})</summary>
                {repo.files.map((f) => <div key={f.name} className={'hubfile' + (f.action === 'no' ? ' dim' : '')}><div className="grow"><b>{f.name}</b><div className="faint small">{gb(f.size)} · {f.note}</div></div>{button(f)}</div>)}
                {!repo.files.length && <div className="faint">Deze repository heeft geen .gguf- of .safetensors-bestanden.</div>}
              </details>
            </>}
          </div>
        </div>
      )}
    </div>
  );
}
