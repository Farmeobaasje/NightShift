import { useEffect, useState } from 'react';
import { get, post } from '../lib/api';
import type { Job } from '../lib/ops';
import type { RunSummary } from '../lib/types';
import { Modal } from './form';
import { FolderPicker } from './Explorer';

interface Plan {
  run: string; running: boolean; workdir: string; direct_work: boolean; origin: string; ready: boolean; can_copy: boolean; already?: boolean;
  steps: { run: string; status?: string; label?: string; files?: number | null }[]; errors: string[]; warnings: string[];
  adopted?: { at?: string; origin?: string; backup?: string; runs?: string[] } | null;
}

/** Where the run works and where the result goes: work folder, target folder, and "Overnemen in doelmap" (back-up, dry run, apply) with Terugzetten. */
export function FoldersCard({ run, summary, version }: { run: string; summary: RunSummary | null; version: number }) {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [ask, setAsk] = useState<'adopt' | 'restore' | 'copy' | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [pick, setPick] = useState(false);
  const [target, setTarget] = useState('');
  const [sure, setSure] = useState(false);
  const [pv, setPv] = useState<{ available: boolean; which?: string; label?: string; dir?: string; url?: string | null; lan_url?: string | null } | null>(null);
  const [copied, setCopied] = useState(false);
  const status = summary?.status ?? '';
  useEffect(() => { void get<typeof pv>(`/v2/runs/${run}/preview`).then(setPv).catch(() => setPv(null)); }, [run, Math.floor(version / 15)]); // eslint-disable-line react-hooks/exhaustive-deps
  const openPreview = async () => {
    if (!confirm(`Open de ${pv?.label ?? 'build'} in je browser?\n\nDe preview draait op deze pc en is ook bereikbaar vanaf je telefoon op je thuisnetwerk. JavaScript van de website kan internetverzoeken doen. Bekijk alleen vertrouwde kandidaatcode.`)) return;
    try { const r = await post<NonNullable<typeof pv>>(`/v2/runs/${run}/preview`, {}); setPv(r); if (r.url) window.open(r.url, '_blank', 'noopener'); }
    catch (e) { setMsg(String(e instanceof Error ? e.message : e)); }
  };
  const load = () => void get<Plan>(`/v2/runs/${run}/adopt`).then(setPlan).catch((e) => setMsg(String(e instanceof Error ? e.message : e)));
  useEffect(load, [run, status, Math.floor(version / 40)]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!job || job.state !== 'running') return;
    const t = setInterval(async () => { const j = (await get<{ jobs: Job[] }>('/v2/jobs')).jobs.find((x) => x.id === job.id); if (j) { setJob(j); if (j.state !== 'running') load(); } }, 1200);
    return () => clearInterval(t);
  }, [job?.id, job?.state]); // eslint-disable-line react-hooks/exhaustive-deps
  const startJob = async (path: string, body: unknown) => { setMsg(null); setAsk(null); try { setJob(await post<Job>(path, body)); } catch (e) { setMsg(String(e instanceof Error ? e.message : e)); } };
  const openFolder = async (which: 'work' | 'target' | 'run') => { try { await post(`/v2/runs/${run}/open-folder`, { which }); } catch (e) { setMsg(String(e instanceof Error ? e.message : e)); } };

  const workdir = plan?.workdir ?? summary?.workdir ?? '';
  const direct = plan?.direct_work ?? summary?.direct_work;
  const origin = plan?.origin || summary?.project || '';
  const busy = job?.state === 'running';
  const jobLabel: Record<string, string> = { adopt: 'Overnemen', restore: 'Terugzetten', copy: 'Kopiëren' };
  const result = job?.state === 'done' ? (job.result as Record<string, unknown> | null) : null;

  return (
    <div className="card folders">
      <h3>Mappen</h3>
      <div className="fold-row">
        <div><div className="faint small">Werkmap — hier werkt de run {direct ? '(direct in je projectmap)' : '(kopie: je project blijft onaangeroerd)'}</div><div className="mono path">{workdir || '—'}</div></div>
        {workdir && <button className="btn ghost small" onClick={() => void openFolder('work')}>Openen</button>}
      </div>
      {!direct && <div className="fold-row">
        <div><div className="faint small">Doelmap — hier komt het resultaat bij Overnemen</div><div className="mono path">{origin || <span className="faint">geen (run begon zonder bronmap)</span>}</div></div>
        {origin && <button className="btn ghost small" onClick={() => void openFolder('target')}>Openen</button>}
      </div>}
      <div className="fold-row">
        <div><div className="faint small">Live preview — de gebouwde website in je browser</div>
          <div className="small">{pv?.available ? <>{pv.label}{pv.url ? <> · <a href={pv.url} target="_blank" rel="noopener noreferrer" className="mono">{pv.url}</a></> : null}</> : <span className="faint">nog geen geslaagde build</span>}</div></div>
        <button className="btn primary small" disabled={!pv?.available} onClick={() => void openPreview()}>Preview openen</button>
      </div>
      <div className="fold-row">
        <div><div className="faint small">Preview mobiel — open deze link op je telefoon (zelfde wifi)</div>
          <div className="small">{pv?.lan_url ? <><a href={pv.lan_url} target="_blank" rel="noopener noreferrer" className="mono">{pv.lan_url}</a>{copied && <span className="faint"> · gekopieerd</span>}</>
            : <span className="faint">{pv?.available ? (pv.url ? 'geen thuisnetwerk gevonden' : 'nog niet gestart') : 'nog geen geslaagde build'}</span>}</div></div>
        {pv?.available && !pv.url && <button className="btn ghost small" onClick={() => { void post<NonNullable<typeof pv>>(`/v2/runs/${run}/preview`, {}).then(setPv).catch((e) => setMsg(String(e instanceof Error ? e.message : e))); }}>Mobiele link maken</button>}
        {pv?.lan_url && <button className="btn ghost small" onClick={() => { void navigator.clipboard?.writeText(pv.lan_url!).then(() => { setCopied(true); setTimeout(() => setCopied(false), 2000); }); }}>Link kopiëren</button>}
      </div>
      {plan?.adopted && <div className="banner ok"><span>Overgenomen op {plan.adopted.at?.replace('T', ' ').slice(0, 16)} · back-up <span className="mono">{plan.adopted.backup}</span></span></div>}
      {plan && (
        <div className="row-in wrap" style={{ marginTop: 10 }}>
          {!direct && <button className="btn primary" disabled={busy || plan.running || !plan.ready} title={plan.errors.join('\n')} onClick={() => { setSure(false); setAsk('adopt'); }}>Overnemen in doelmap…</button>}
          {plan.adopted && <button className="btn" disabled={busy || plan.running} onClick={() => setAsk('restore')}>Terugzetten…</button>}
          {plan.can_copy && <button className="btn ghost" disabled={busy || plan.running} onClick={() => { setTarget(''); setAsk('copy'); }}>{direct ? 'Projectmap kopiëren naar nieuwe map…' : 'Kopiëren naar nieuwe map…'}</button>}
          {plan.running ? <span className="faint small">Kan zodra de run gestopt of klaar is.</span> : !direct && !plan.ready && plan.errors.length ? <span className="faint small">{plan.errors[0]}</span> : null}
        </div>
      )}
      {job && <div className={'banner ' + (job.state === 'failed' ? 'critical' : job.state === 'done' ? 'ok' : 'info')} style={{ marginTop: 10 }}>
        <b>{jobLabel[job.kind] ?? job.kind}</b>
        <span style={{ whiteSpace: 'pre-wrap' }}>{job.state === 'running' ? job.progress || 'bezig…' : job.state === 'failed' ? (job.error ?? '').replace(/^RuntimeError: /, '')
          : job.kind === 'adopt' ? `Klaar. ${result?.origin} bevat nu het resultaat. Back-up: ${result?.backup}. Volgende stap in die map: npm ci en npm run build.`
          : job.kind === 'restore' ? `Teruggezet uit de back-up. De overgenomen versie staat nog in ${result?.aside}.`
          : `Gekopieerd naar ${result?.target} (${result?.files} bestanden).`}</span></div>}
      {msg && <div className="banner critical" style={{ marginTop: 10 }}><span>{msg}</span></div>}

      {ask === 'adopt' && plan && (
        <Modal title="Overnemen in doelmap" onClose={() => setAsk(null)} wide>
          <p><b>Doelmap:</b> <span className="mono">{plan.origin}</span></p>
          <p>Deze run{plan.steps.length > 1 ? 's worden' : ' wordt'} in volgorde toegepast:</p>
          <ol>{plan.steps.map((s) => <li key={s.run}><span className="mono">{s.run}</span>{s.label ? ` (${s.label})` : ''} — {s.status ?? '?'}{s.files != null ? `, ${s.files} bestanden` : ''}</li>)}</ol>
          <p><b>Wat er gebeurt</b></p>
          <ol>
            <li>Back-up naast de doelmap (<span className="mono">{plan.origin.split(/[\\/]/).pop()}-backup-…</span>), zonder node_modules en dist.</li>
            <li>Eerst een proefrun op een kopie. Past er iets niet, dan verandert er niets.</li>
            <li>De wijzigingen gaan in je doelmap, ook verwijderde bestanden. .git, .env en node_modules blijven onaangeroerd.</li>
          </ol>
          {plan.warnings.length > 0 && <div className="banner warn"><span><b>Let op</b><ul>{plan.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul></span></div>}
          {plan.warnings.length > 0 && <label className="row-in"><input type="checkbox" checked={sure} onChange={(e) => setSure(e.target.checked)} /> Ik heb de waarschuwingen gelezen en wil toch overnemen</label>}
          <div className="row-in" style={{ justifyContent: 'flex-end', marginTop: 12 }}>
            <button className="btn ghost" onClick={() => setAsk(null)}>Annuleren</button>
            <button className="btn primary" disabled={plan.warnings.length > 0 && !sure} onClick={() => void startJob(`/v2/runs/${run}/adopt`, { confirm: true, force: plan.warnings.length > 0 })}>Overnemen</button>
          </div>
        </Modal>
      )}
      {ask === 'restore' && plan?.adopted && (
        <Modal title="Terugzetten" onClose={() => setAsk(null)}>
          <p>De back-up van {plan.adopted.at?.replace('T', ' ').slice(0, 16)} terugzetten in <span className="mono">{plan.adopted.origin}</span>?</p>
          <p className="faint">De huidige map wordt niet verwijderd, maar hernoemd naar …-na-overname-…. Sluit eerst editors en dev-servers die in die map werken.</p>
          <div className="row-in" style={{ justifyContent: 'flex-end' }}><button className="btn ghost" onClick={() => setAsk(null)}>Annuleren</button><button className="btn primary" onClick={() => void startJob(`/v2/runs/${run}/restore`, { confirm: true })}>Terugzetten</button></div>
        </Modal>
      )}
      {ask === 'copy' && (
        <Modal title={direct ? 'Projectmap kopiëren naar nieuwe map' : 'Kandidaat kopiëren naar nieuwe map'} onClose={() => setAsk(null)}>
          <p className="faint">Voor een run zonder bronmap, of als je het resultaat apart wilt bewaren. De map moet nieuw of leeg zijn; er wordt niets overschreven. Zonder .git, node_modules en dist.</p>
          <div className="row-in"><input className="grow mono" value={target} placeholder="bijv. E:\Projecten\mijn-site" onChange={(e) => setTarget(e.target.value)} /><button className="btn" onClick={() => setPick(true)}>Bladeren…</button></div>
          <div className="row-in" style={{ justifyContent: 'flex-end', marginTop: 12 }}><button className="btn ghost" onClick={() => setAsk(null)}>Annuleren</button><button className="btn primary" disabled={!target.trim()} onClick={() => void startJob(`/v2/runs/${run}/copy-to`, { target })}>Kopiëren</button></div>
          {pick && <FolderPicker title="Map voor de kopie kiezen" start={origin} onPick={(p) => { setTarget(p); setPick(false); }} onClose={() => setPick(false)} />}
        </Modal>
      )}
    </div>
  );
}
