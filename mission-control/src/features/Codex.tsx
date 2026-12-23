import { useEffect, useState } from 'react';
import { get } from '../lib/api';
import { Modal } from './form';
import { fmtInt } from './ui';

type Kind = 'werkorder' | 'herstel' | 'documentatie' | 'ontwerpbrief' | 'vraag';
interface CodexStep { kind: string; text: string; rc?: number | null }
interface Item {
  kind: Kind; t?: string; cycle?: number | null; session?: string | null; ok?: boolean; seconds?: number; rc?: number; summary: string; error?: string | null;
  steps?: string[]; ranges?: Record<string, [number, number][]>; chars?: number; adapter?: string | null; adapter_why?: string | null; adapters?: string[]; model?: string | null; model_why?: string | null; models?: string[]; mcp?: { server: string; tool: string; use: string }[] | null;
  changed?: string[]; reverted?: string[]; placeholders?: string[]; usage?: Record<string, number>; run_no?: number;
  verified?: { status: string; verification?: { qa_ok?: boolean; errors?: string[]; changed_paths?: string[] } } | null;
  codex_steps?: CodexStep[]; doc_kind?: string; written?: string[]; target?: string;
  files: Partial<Record<'sent' | 'answer' | 'local_prompt' | 'stream' | 'stderr', string>>;
}
interface View {
  role?: { model?: string; ok?: boolean; version?: string; error?: string } | null; items: Item[]; files: { path: string; bytes: number; linked: boolean }[];
  config: { per_session?: boolean; enabled: boolean; workorder: boolean; proactive: boolean; docs: boolean; max_runs?: number; workorder_max?: number; docs_max?: number };
  used: { herstel?: number | null; werkorder?: number | null; documentatie?: number | null }; note: string;
}
const GROUPS: { id: 'all' | Kind | 'files'; label: string }[] = [
  { id: 'all', label: 'Alles' }, { id: 'werkorder', label: 'Werkorders' }, { id: 'herstel', label: 'Hersteladvies' },
  { id: 'documentatie', label: 'Documentatie & ontwerpbrief' }, { id: 'vraag', label: 'Vragen' }, { id: 'files', label: 'Bestanden' },
];
const KIND_LABEL: Record<Kind, string> = { werkorder: 'Werkorder', herstel: 'Hersteladvies', documentatie: 'Documentatie', ontwerpbrief: 'Ontwerpbrief', vraag: 'Vraag aan Codex' };
const FILE_LABEL: Record<string, string> = { sent: 'Verstuurd naar Codex', answer: 'Antwoord van Codex', local_prompt: 'Prompt voor lokaal model', stream: 'Codex-stappen (ruw)', stderr: 'Foutuitvoer' };
const time = (t?: string) => (t ? t.slice(11, 16) : '');

/** Codex: every decision Codex made in this run (work orders, repair advice, documentation, questions) and the exact text that went to and came from Codex. */
export function CodexView({ run, version }: { run: string; version: number }) {
  const [data, setData] = useState<View | null>(null);
  const [err, setErr] = useState('');
  const [group, setGroup] = useState<(typeof GROUPS)[number]['id']>('all');
  const [open, setOpen] = useState<number | null>(null);
  const [doc, setDoc] = useState<{ title: string; text: string } | null>(null);
  useEffect(() => { void get<View>(`/v2/runs/${run}/codex`).then((d) => { setData(d); setErr(''); setOpen((o) => o ?? (d.items.length ? d.items.length - 1 : null)); }).catch((e: Error) => setErr(e.message)); }, [run, Math.floor(version / 20)]);
  const show = async (path: string, title: string) => {
    try { const f = await get<{ text: string; truncated: boolean }>(`/v2/runs/${run}/codex/file?path=${encodeURIComponent(path)}`); setDoc({ title: `${title} · ${path}`, text: f.text + (f.truncated ? '\n\n… (ingekort)' : '') }); }
    catch (e) { setDoc({ title, text: `Kon het bestand niet lezen: ${(e as Error).message}` }); }
  };
  if (err) return <div className="card"><span className="chip critical">Fout</span> {err}</div>;
  if (!data) return <div className="faint">Codex-gegevens laden…</div>;
  const items = data.items.map((x, i) => ({ ...x, i })).filter((x) => group === 'all' || x.kind === group || (group === 'documentatie' && x.kind === 'ontwerpbrief')).reverse();
  const count = (k: Kind) => data.items.filter((x) => x.kind === k).length;
  const sel = open != null ? data.items[open] : null;
  return (
    <div className="stack">
      <div className="card codexhead">
        <div><b>Codex</b> {data.role ? <span className={'chip ' + (data.role.ok ? 'ok' : 'critical')}>{data.role.ok ? data.role.version ?? 'verbonden' : data.role.error ?? 'niet beschikbaar'}</span> : <span className="chip idle">niet gebruikt in deze run</span>}</div>
        <div className="faint small">
          Werkorders {data.config.workorder ? 'aan' : 'uit'} · {data.used.werkorder ?? 0}/{data.config.workorder_max} &nbsp;·&nbsp;
          {data.config.per_session && 'Huidige sessie · '}Hersteladvies (reserve) {data.config.enabled ? 'aan' : 'uit'} · {data.used.herstel ?? 0}/{data.config.max_runs ?? '—'}{data.config.proactive ? ' · ook vooraf' : ''} &nbsp;·&nbsp;
          Documentatie {data.config.docs ? 'aan' : 'uit'} · {data.used.documentatie ?? 0}/{data.config.docs_max}
        </div>
      </div>
      <div className="seg">{GROUPS.map((g) => <button key={g.id} className={g.id === group ? 'on' : ''} onClick={() => setGroup(g.id)}>{g.label}{g.id !== 'all' && g.id !== 'files' ? ` (${g.id === 'documentatie' ? count('documentatie') + count('ontwerpbrief') : count(g.id)})` : g.id === 'files' ? ` (${data.files.length})` : ''}</button>)}</div>

      {group === 'files' ? (
        <div className="card">
          {!data.files.length && <div className="faint">Geen Codex-bestanden in deze run.</div>}
          <table className="t"><thead><tr><th>Bestand</th><th>Grootte</th><th></th></tr></thead>
            <tbody>{data.files.map((f) => <tr key={f.path} className="click" onClick={() => void show(f.path, 'Bestand')}><td className="mono">{f.path}</td><td>{fmtInt(f.bytes)} B</td><td>{f.linked ? '' : <span className="faint small">los</span>}</td></tr>)}</tbody></table>
          <div className="faint small" style={{ marginTop: 8 }}>{data.note}</div>
        </div>
      ) : !items.length ? <div className="card faint">Geen Codex-beslissingen van dit soort in deze run.</div> : (
        <div className="grid2 codexgrid">
          <div className="card">
            <table className="t"><thead><tr><th>Tijd</th><th>Soort</th><th>Cyclus</th><th>Uitkomst</th></tr></thead>
              <tbody>{items.map((x) => (
                <tr key={x.i} className={'click' + (x.i === open ? ' sel' : '')} onClick={() => setOpen(x.i)}>
                  <td>{time(x.t)}</td><td>{KIND_LABEL[x.kind]}{x.doc_kind ? ` · ${x.doc_kind}` : ''}</td><td>{x.cycle ?? '—'}</td>
                  <td><span className={'chip ' + (x.ok ? 'ok' : 'critical')}>{x.ok ? 'ontvangen' : 'mislukt'}</span>{x.verified ? <span className={'chip ' + (x.verified.verification?.qa_ok ? 'ok' : 'warn')}> geverifieerd</span> : null}</td>
                </tr>))}</tbody></table>
          </div>
          <div className="card">{sel ? <Detail x={sel} show={show} /> : <div className="faint">Kies een beslissing.</div>}</div>
        </div>
      )}
      {doc && <Modal title={doc.title} onClose={() => setDoc(null)} wide><pre className="logpre">{doc.text}</pre></Modal>}
    </div>
  );
}

function Detail({ x, show }: { x: Item; show: (p: string, t: string) => void }) {
  return (
    <div className="codexdetail">
      <h3>{KIND_LABEL[x.kind]}{x.cycle != null ? ` — cyclus ${x.cycle}` : ''}{x.session ? ` · ${x.session}` : ''}</h3>
      <div className="faint small">{x.t?.replace('T', ' ').slice(0, 19)}{x.seconds != null ? ` · ${x.seconds} s` : ''}{x.run_no ? ` · inzet ${x.run_no}` : ''}{x.chars ? ` · ${fmtInt(x.chars)} tekens code meegegeven` : ''}{x.usage?.input_tokens ? ` · ${fmtInt(x.usage.input_tokens)} in / ${fmtInt(x.usage.output_tokens ?? 0)} uit tokens` : ''}</div>
      <div className="row wrap" style={{ margin: '10px 0' }}>
        {(['sent', 'answer', 'local_prompt', 'stream', 'stderr'] as const).map((k) => x.files[k] ? <button key={k} className={'btn small' + (k === 'sent' || k === 'answer' ? '' : ' ghost')} onClick={() => show(x.files[k]!, FILE_LABEL[k])}>{FILE_LABEL[k]}</button> : null)}
        {!x.files.sent && x.kind !== 'ontwerpbrief' && <span className="faint small">Verstuurde tekst niet bewaard (oudere run).</span>}
      </div>
      {x.error && <div className="chip critical plain" style={{ whiteSpace: 'normal' }}>{x.error}</div>}
      {x.kind === 'werkorder' && x.ok && x.models?.length ? <p><b>Model voor deze cyclus:</b> {!x.model ? 'geen keuze van Codex; de vaste tabel besliste' : x.model === 'main' ? 'hoofdmodel' : x.model}{x.model_why ? ` — ${x.model_why}` : ''}</p> : null}
      {x.kind === 'werkorder' && x.ok && x.mcp ? <p><b>MCP voor deze cyclus:</b> {x.mcp.length ? x.mcp.map((m) => `${m.server}/${m.tool}${m.use ? ` (${m.use})` : ''}`).join(' · ') : 'geen nodig'}</p> : null}
      {x.kind === 'werkorder' && x.ok && x.adapters?.length ? <p><b>LoRA voor deze cyclus:</b> {x.adapter || 'geen (basismodel / automatische keuze)'}{x.adapter_why ? ` — ${x.adapter_why}` : ''}<br /><span className="faint small">Beschikbaar: {x.adapters.join(', ')}</span></p> : null}
      {x.summary && <pre className="logpre codexsum">{x.summary}</pre>}
      {x.steps?.length ? <><h4>Stappen</h4><ol>{x.steps.map((s, i) => <li key={i}>{s}</li>)}</ol></> : null}
      {x.ranges && Object.keys(x.ranges).length ? <><h4>Meegegeven regels (echt van schijf)</h4><ul>{Object.entries(x.ranges).map(([p, r]) => <li key={p}><span className="mono">{p}</span>: {r.map(([a, b]) => `${a}–${b}`).join(', ')}</li>)}</ul></> : null}
      {x.kind === 'herstel' && <><h4>Gewijzigde bestanden</h4>{x.changed?.length ? <ul>{x.changed.map((f) => <li key={f} className="mono">{f}</li>)}</ul> : <div className="faint">Geen (Codex adviseert; het lokale model voert uit)</div>}</>}
      {x.reverted?.length ? <><h4>Teruggedraaid (buiten beleid)</h4><ul>{x.reverted.map((f) => <li key={f} className="mono">{f}</li>)}</ul></> : null}
      {x.verified ? <p><b>Verificatie:</b> {x.verified.status} · QA {x.verified.verification?.qa_ok ? 'OK' : 'niet OK'}{x.verified.verification?.changed_paths?.length ? ` · ${x.verified.verification.changed_paths.join(', ')}` : ''}</p> : null}
      {x.written?.length ? <p><b>Geschreven:</b> {x.written.join(', ')}</p> : null}
      {x.target && <p className="mono small">{x.target}</p>}
      {x.codex_steps?.length ? <><h4>Wat Codex deed ({x.codex_steps.length})</h4><ol className="codexsteps">{x.codex_steps.map((s, i) => <li key={i}><span className="chip plain idle">{s.kind}</span> <span className={s.kind === 'commando' ? 'mono small' : 'small'}>{s.text.length > 400 ? s.text.slice(0, 400) + '…' : s.text}</span></li>)}</ol></> : null}
    </div>
  );
}
