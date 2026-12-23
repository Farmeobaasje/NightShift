import { PackageExplorer } from './Explorer';
import { useEffect, useRef, useState } from 'react';
import { get, post } from '../lib/api';
import type { Job } from '../lib/ops';
import { Section } from './form';
import { JobBox, errText, useJob } from './jobs';

interface ReaStep { name: string; ok: boolean; detail: string }
interface ReaCheck { ok: boolean; at: string; seconds: number; steps: ReaStep[]; ghidra: boolean; message: string }
interface ReaVersion { version: string; installed_at?: string; check?: ReaCheck; active: boolean; previous: boolean; present: boolean }
interface ReaState {
  package: string; active: string | null; previous: string | null; versions: ReaVersion[]; folder: string;
  node: { path: string | null; version: string | null };
  latest?: { version: string; node: string }; update?: boolean; major_jump?: boolean; node_ok?: boolean;
  ghidra?: { version: string; dir: string; java_home: string; jdk: string } | null; ghidra_ready?: boolean;
}
interface GhidraPlan { ghidra: { version: string; name: string; size: number }; jdk: { version: string; name: string; size: number } }
const mb = (n: number) => `${Math.round(n / 1024 ** 2)} MB`;

/** One click: stop the service, rebuild Mission Control when its source is here, start again and open a fresh window. */
export function RestartButton({ label = 'Bijwerken en herstarten' }: { label?: string }) {
  const [state, setState] = useState<'idle' | 'busy' | 'gone'>('idle');
  const [err, setErr] = useState('');
  const go = async () => {
    if (!confirm('NightShift-service herstarten?\n\nDe service stopt kort, bouwt Mission Control opnieuw (als de broncode hier staat) en start weer. Er opent een nieuw venster; dit venster kun je daarna sluiten.')) return;
    setErr(''); setState('busy');
    try { await post('/v2/service/restart', { build: true }); setState('gone'); } catch (e) { setErr(errText(e)); setState('idle'); }
  };
  if (state === 'gone') return <div className="banner info"><span>De service herstart. Over ongeveer een halve minuut opent een nieuw Mission Control-venster; sluit dan dit venster.</span></div>;
  return <span className="row-in wrap"><button className="btn" disabled={state === 'busy'} onClick={() => void go()}>{state === 'busy' ? 'Herstarten…' : label}</button>{err && <span className="small crit-text">{err}</span>}</span>;
}

/** Project starten: let REA read one package or folder (nothing is started) and hand the evidence to the plan. One click; installs REA first when needed. */
export function ReaEvidence({ path, onSummary, auto = false }: { path: string; onSummary: (text: string) => void; auto?: boolean }) {
  const [st, setSt] = useState<ReaState | null>(null);
  const [done, setDone] = useState<{ summary: string; message: string; folder: string } | null>(null);
  const [err, setErr] = useState('');
  const asked = useRef('');
  const take = useRef(onSummary); take.current = onSummary;
  const { job, setJob, running } = useJob(['rea-analyze'], (j) => {
    const r = j.result as { summary?: string; message?: string; folder?: string } | null;
    if (j.state === 'done' && r?.summary) { setDone({ summary: r.summary, message: r.message ?? '', folder: r.folder ?? '' }); take.current(r.summary); }
    void get<ReaState>('/v2/rea').then(setSt).catch(() => undefined);
  });
  useEffect(() => { void get<ReaState>('/v2/rea').then(setSt).catch(() => undefined); }, []);
  const go = async () => {
    setErr(''); setDone(null); asked.current = path;
    if (st && !st.active && !confirm('REA is nog niet geïnstalleerd. Nu installeren (ongeveer 220 MB van npm) en daarna onderzoeken?')) return;
    try { setJob(await post<Job>('/v2/rea/analyze', { path })); } catch (e) { setErr(errText(e)); }
  };
  useEffect(() => { if (auto && path && st?.active && asked.current !== path && !running) void go(); }, [auto, path, st?.active]);
  useEffect(() => { if (asked.current && asked.current !== path) { setDone(null); asked.current = ''; } }, [path]);
  return <div className="stack tight">
    <div className="row-in wrap">
      <button className="btn" disabled={!path || running} onClick={() => void go()}>{running ? 'REA onderzoekt…' : st && !st.active ? 'REA installeren en onderzoeken' : done ? 'Opnieuw onderzoeken met REA' : 'Onderzoeken met REA'}</button>
      <span className="faint small grow">REA leest {path ? 'deze bron' : 'de bron'} zonder iets te starten. Het bewijs gaat mee naar het plan.{st?.active && !st.ghidra_ready ? ' Zonder Ghidra: geen leesbare programmacode.' : ''}</span>
    </div>
    {job && job.state !== 'done' && <JobBox key={job.id} job={job} title="REA-onderzoek" onClose={() => setJob(null)} />}
    {err && <div className="banner warn"><span>{err}</span></div>}
    {done && <details><summary className="small">{done.message} Het bewijs staat in het doel.</summary><pre className="joblog" data-tx>{done.summary}</pre></details>}
  </div>;
}

export function PackagePicker({ value, onChange }: { value: string; onChange: (p: string) => void }) {
  const [open, setOpen] = useState(false);
  return <div className="row-in wrap">
    <button className="btn primary" onClick={() => setOpen(true)}>{value ? 'Ander pakket kiezen…' : 'Pakket kiezen op deze pc…'}</button>
    {value && <code className="path">{value}</code>}
    {open && <PackageExplorer onClose={() => setOpen(false)} onPick={(p) => { setOpen(false); onChange(p); }} />}
  </div>;
}

/** REA as NightShift's own analysis engine: install, check, update and roll back. No MCP, no `rea setup`. */
export function ReaView() {
  const [st, setSt] = useState<ReaState | null>(null);
  const [msg, setMsg] = useState<{ tone: string; text: string } | null>(null);
  const [looking, setLooking] = useState(false);
  const first = useRef(true);
  const fail = (e: unknown) => setMsg({ tone: 'critical', text: errText(e) });
  const load = () => get<ReaState>('/v2/rea').then((s) => { setSt((old) => ({ ...s, latest: old?.latest, update: old?.update, major_jump: old?.major_jump, node_ok: old?.node_ok })); return s; });
  const lookup = async () => { setLooking(true); setMsg(null); try { setSt(await post<ReaState>('/v2/rea/latest', {})); } catch (e) { fail(e); } finally { setLooking(false); } };
  const { job, setJob, running } = useJob(['rea-install', 'rea-check', 'rea-ghidra'], () => void lookup());
  const ghidra = async () => {
    setMsg(null);
    try {
      const p = await post<GhidraPlan>('/v2/rea/ghidra/plan', {});
      if (!confirm(`Ghidra ${p.ghidra.version} en Java ${p.jdk.version} installeren?\n\nDownloads (officiële bronnen, SHA-256 gecontroleerd):\n• ${p.jdk.name} — ${mb(p.jdk.size)} van Adoptium (GitHub)\n• ${p.ghidra.name} — ${mb(p.ghidra.size)} van de NSA (GitHub)\n\nUitgepakt ongeveer 1,5 GB in de NightShift-bibliotheek. Windows-instellingen blijven ongewijzigd; alleen REA gebruikt deze Java en Ghidra.`)) return;
      setJob(await post<Job>('/v2/rea/ghidra/install', {}));
    } catch (e) { fail(e); }
  };
  useEffect(() => { if (first.current) { first.current = false; void load().then(() => lookup()).catch(fail); } }, []);
  const start = async (path: string, body: object) => { setMsg(null); try { setJob(await post<Job>(path, body)); } catch (e) { fail(e); } };

  const install = (version: string) => {
    if (!st) return;
    const major = !!st.active && version.split('.')[0] !== st.active.split('.')[0];
    const text = st.active
      ? `REA bijwerken van ${st.active} naar ${version}?\n\nDe nieuwe versie komt naast de huidige en wordt pas actief als de controle slaagt. ${st.active} blijft bewaard om terug te zetten.`
      : `REA ${version} installeren?\n\nOngeveer 220 MB van npm, zonder installatiescripts en zonder Frida. NightShift past de instellingen van Claude Code en Codex niet aan.`;
    if (!confirm(text)) return;
    if (major && !confirm(`Let op: ${version} is een nieuwe hoofdversie (nu ${st.active}).\n\nDe uitvoer van REA kan veranderd zijn. De controle test de onderdelen die NightShift gebruikt, maar niet alles. Toch doorgaan?`)) return;
    void start('/v2/rea/install', { version, confirm_major: major });
  };
  const rollback = async () => {
    if (!st?.previous || !confirm(`Terug naar REA ${st.previous}? ${st.active} blijft staan.`)) return;
    try { setSt(await post<ReaState>('/v2/rea/rollback', {})); setMsg({ tone: 'ok', text: `REA ${st.previous} is weer actief.` }); } catch (e) { fail(e); }
  };
  const remove = async (version: string) => {
    if (!confirm(`REA ${version} verwijderen uit de bibliotheek? De map wordt gewist; je kunt hem later opnieuw installeren.`)) return;
    try { setSt(await post<ReaState>('/v2/rea/remove', { version })); setMsg({ tone: 'ok', text: `REA ${version} is verwijderd.` }); } catch (e) { fail(e); }
  };

  if (!st) return <div className="faint">{msg ? msg.text : 'Laden…'}</div>;
  const active = st.versions.find((v) => v.active);
  const newest = st.latest?.version;
  return (
    <div className="stack">
      {msg && <div className={'banner ' + msg.tone}><span className="grow">{msg.text}</span><button className="btn ghost" onClick={() => setMsg(null)}>Sluiten</button></div>}
      {job && <JobBox key={job.id} job={job} title={job.kind === 'rea-check' ? 'REA controleren' : job.kind === 'rea-ghidra' ? 'Ghidra installeren' : 'REA installeren'} onClose={() => setJob(null)} />}

      <Section title="REA · Reverse Engineer Anything" sub="Onderzoekt programma's, apps en websites zonder broncode en geeft bij elke conclusie het bewijs. NightShift gebruikt REA zelf via de opdrachtregel; het is geen MCP-koppeling."
        right={<button className="btn" disabled={looking || running} onClick={() => void lookup()}>{looking ? 'Zoeken…' : 'Zoeken naar update'}</button>}>
        <div className="libchips">
          {active ? <span className={'chip ' + (active.check?.ok ? 'ok' : 'warn')}>Actief: {active.version}</span> : <span className="chip idle">Niet geïnstalleerd</span>}
          {newest && <span className={'chip ' + (st.update ? 'info' : 'idle')}>{st.update ? `Nieuw: ${newest}` : `Nieuwste: ${newest}`}</span>}
          <span className={'chip ' + (st.node.version && st.node_ok !== false ? 'ok' : 'warn')}>Node.js {st.node.version ?? 'ontbreekt'}</span>
          {active?.check && <span className={'chip ' + (active.check.ghidra ? 'ok' : 'idle')}>{active.check.ghidra ? 'Ghidra gevonden' : 'Zonder Ghidra'}</span>}
        </div>
        {st.node_ok === false && st.latest && <div className="banner warn"><span>REA {st.latest.version} vraagt Node.js {st.latest.node}. Werk Node.js bij en start de service opnieuw.</span></div>}
        <div className="row-in wrap">
          {!active && newest && <button className="btn primary" disabled={running || st.node_ok === false} onClick={() => install(newest)}>REA {newest} installeren</button>}
          {active && st.update && newest && <button className="btn primary" disabled={running || st.node_ok === false} onClick={() => install(newest)}>Bijwerken naar {newest}{st.major_jump ? ' (nieuwe hoofdversie)' : ''}</button>}
          {active && <button className="btn" disabled={running} onClick={() => void start('/v2/rea/check', {})}>Opnieuw controleren</button>}
          {st.previous && <button className="btn" disabled={running} onClick={() => void rollback()}>Terugzetten naar {st.previous}</button>}
        </div>
        {active?.check && <details open={!active.check.ok}>
          <summary className="small">Laatste controle: {active.check.message} <span className="faint">({active.check.at.slice(0, 16).replace('T', ' ')}, {active.check.seconds} s)</span></summary>
          <ul className="small">{active.check.steps.map((s) => <li key={s.name} className={s.ok ? '' : 'crit-text'}>{s.ok ? '✓' : '✗'} <b>{s.name}</b>: {s.detail}</li>)}</ul>
        </details>}
      </Section>

      <Section title="Ghidra · leesbare programmacode" sub="Zonder Ghidra herkent REA bestanden, Windows-imports, .NET, JavaScript/Electron en APK-gegevens. Met Ghidra kan REA ook code uit gecompileerde programma's leesbaar maken.">
        <div className="libchips">
          {st.ghidra ? <span className={'chip ' + (active?.check?.ghidra ? 'ok' : 'warn')}>Ghidra {st.ghidra.version} · Java {st.ghidra.jdk}</span> : <span className="chip idle">Niet geïnstalleerd</span>}
          {st.ghidra && active?.check && <span className={'chip ' + (active.check.ghidra ? 'ok' : 'warn')}>{active.check.ghidra ? 'REA ziet Ghidra' : 'REA ziet Ghidra nog niet'}</span>}
        </div>
        <div className="row-in wrap">
          <button className={'btn ' + (st.ghidra ? '' : 'primary')} disabled={running} onClick={() => void ghidra()}>{st.ghidra ? 'Ghidra bijwerken of herstellen' : 'Ghidra en Java installeren'}</button>
          <span className="faint small">Ongeveer 700 MB downloaden. Kan worden gepauzeerd en later hervat.</span>
        </div>
      </Section>

      <Section title="NightShift bijwerken" sub="Na een update van NightShift zelf: service stoppen, Mission Control opnieuw bouwen en starten. Kan niet tijdens een run.">
        <RestartButton />
      </Section>

      {st.versions.length > 0 && <Section title="Geïnstalleerde versies" sub={st.folder}>
        <div className="stack tight">{st.versions.map((v) => (
          <div key={v.version} className="row-in wrap">
            <b>{v.version}</b>
            {v.active && <span className="chip ok">actief</span>}
            {v.previous && <span className="chip idle">vorige</span>}
            {v.check && !v.check.ok && <span className="chip critical">controle mislukt</span>}
            {!v.present && <span className="chip warn">map ontbreekt</span>}
            <span className="faint small grow">{v.installed_at ? `geïnstalleerd ${v.installed_at.slice(0, 10)}` : ''}</span>
            {!v.active && <button className="btn ghost small" disabled={running} onClick={() => void remove(v.version)}>Verwijderen</button>}
          </div>))}</div>
      </Section>}

      <div className="faint small">Gebruik REA alleen op eigen software, of op software waarvan de licentie onderzoek toestaat. Installeer en controleer niet tijdens een run.</div>
    </div>
  );
}
