import { useEffect, useMemo, useState } from 'react';
import { post } from '../lib/api';
import type { BootCheck, BootStep, Bootstrap, Draft } from '../lib/ops';
import { Explorer, TextFileExplorer } from './Explorer';
import { Field, Modal, Toggle } from './form';
import { errText } from './jobs';

type View = 'kiezen' | 'voorbeeld' | 'plakken' | 'bestand';
const VIEWS: [View, string][] = [['kiezen', 'Kiezen'], ['voorbeeld', 'Voorbeeld'], ['plakken', 'Plakken'], ['bestand', 'Bestand']];
const GROUPS: [NonNullable<Bootstrap['group']>, string][] = [['eigen', 'Door jou toegevoegd'], ['voorbeeld', 'Nieuw project beginnen'], ['project', 'Verder met een bestaand project']];
const hoursText = (h?: number) => (h == null ? '' : `${String(h).replace('.', ',')} uur`);
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

async function copyText(text: string) {
  try { await navigator.clipboard.writeText(text); return; } catch { /* older browser or no permission: copy through a selection */ }
  const t = document.createElement('textarea'); t.value = text; t.style.position = 'fixed'; t.style.opacity = '0'; document.body.append(t); t.select();
  const ok = document.execCommand('copy'); t.remove(); if (!ok) throw new Error('Kopiëren lukt niet. Selecteer de tekst en gebruik Ctrl+C.');
}

function CopyButton({ text, label, primary, disabled }: { text: string; label: string; primary?: boolean; disabled?: boolean }) {
  const [state, setState] = useState<string | null>(null);
  useEffect(() => { if (!state) return; const t = setTimeout(() => setState(null), 2500); return () => clearTimeout(t); }, [state]);
  return <button className={'btn' + (primary ? ' primary' : '')} disabled={disabled} onClick={() => void copyText(text).then(() => setState('Gekopieerd')).catch((e) => setState(errText(e)))}><span aria-live="polite">{state ?? label}</span></button>;
}

function Steps({ steps }: { steps?: BootStep[] }) {
  if (!steps?.length) return null;
  return <ol className="bootsteps small">{steps.map((s, i) => <li key={i}>{s.name.replace(/^\d+\s*[·.:-]\s*/, '')} <span className="faint">{plural(s.criteria, 'criterium', 'criteria')}{s.approval ? ', wacht op jouw goedkeuring' : ''}</span></li>)}</ol>;
}

export function BootstrapDialog({ boots, reload, draft, onApplied, onQueued, onClose }: { boots: Bootstrap[]; reload: () => Promise<Bootstrap[]>; draft: Draft; onApplied: (d: Draft) => void; onQueued: (n: number) => void; onClose: () => void }) {
  const [view, setView] = useState<View>('kiezen');
  const [sel, setSel] = useState<Bootstrap | null>(null);
  const [find, setFind] = useState('');
  const [paste, setPaste] = useState('');
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { void reload().catch(() => undefined); }, []); // eslint-disable-line react-hooks/exhaustive-deps -- files may have been added since the page opened
  const go = (v: View) => { setErr(null); setView(v); };
  const show = async (path: string) => { const b = (await reload()).find((x) => x.path.toLowerCase() === path.toLowerCase()); setFind(''); setSel(b ?? null); go('kiezen'); };
  const add = async (body: { path?: string; text?: string }) => { setErr(null); try { const r = await post<{ path: string }>('/v2/bootstraps/import', body); if (body.text) setPaste(''); await show(r.path); } catch (e) { setErr(errText(e)); } };
  const words = find.toLowerCase().split(/\s+/).filter(Boolean);
  const hits = useMemo(() => boots.filter((b) => words.every((w) => `${b.name} ${b.description ?? ''} ${b.path}`.toLowerCase().includes(w))).sort((a, b) => (b.added ?? 0) - (a.added ?? 0)), [boots, find]); // eslint-disable-line react-hooks/exhaustive-deps
  const recent = (b: Bootstrap) => (b.added ?? 0) * 1000 > Date.now() - 2 * 864e5;
  const many = boots.filter(recent).length * 2 > boots.length; // right after an installation everything is recent
  const isNew = (b: Bootstrap) => recent(b) && !many;
  const groupOf = (b: Bootstrap) => b.group ?? (b.origin && b.origin !== 'release' ? 'eigen' : 'project');
  return (
    <Modal title="Bootstrap laden" onClose={onClose} wide>
      <div className="boothead">
        <div className="seg" role="group" aria-label="Manier van laden">{VIEWS.map(([v, label]) => <button key={v} className={view === v ? 'on' : ''} aria-pressed={view === v} onClick={() => go(v)}>{label}</button>)}</div>
        {view === 'kiezen' && <input type="search" aria-label="Zoek een bootstrap" placeholder="Zoek op naam of onderwerp" value={find} onChange={(e) => setFind(e.target.value)} />}
      </div>
      {err && <div className="banner critical" style={{ whiteSpace: 'pre-wrap' }}><span>{err}</span></div>}
      {view === 'kiezen' && (
        <div className="boot-grid">
          <div className="bootlist">
            {GROUPS.map(([g, label]) => { const rows = hits.filter((b) => groupOf(b) === g); return rows.length ? [<div key={g} className="bootgroup">{label} ({rows.length})</div>, ...rows.map((b) => (
              <button key={b.path} className={'dir' + (sel?.path === b.path ? ' on' : '')} aria-pressed={sel?.path === b.path} onClick={() => { setErr(null); setSel(b); }}>
                <span className="row-in"><b className="grow">{b.name}</b>{b.error ? <span className="chip critical">Fout</span> : isNew(b) ? <span className="chip ok">Nieuw</span> : null}</span>
                <span className="faint small">{b.error ?? [plural(b.sessions ?? 0, 'sessie', 'sessies'), hoursText(b.hours), (b.variants?.length ?? 1) > 1 ? plural(b.variants!.length - 1, 'variant', 'varianten') : ''].filter(Boolean).join(' · ')}</span>
              </button>))] : null; })}
            {!hits.length && <div className="faint">Niets gevonden voor “{find}”.</div>}
          </div>
          {sel ? <Details key={sel.path} boot={sel} draft={draft} onApplied={onApplied} onQueued={onQueued} onRemoved={async () => { setSel(null); await reload(); }} />
            : <div className="bootways">
              <div><b>Kies een bootstrap uit de lijst</b><span className="small muted">Je ziet dan eerst wat erin zit. Er start nog niets.</span></div>
              <div><b>Zelf een bootstrap laten maken</b><span className="small muted">Kopieer de uitleg met een volledig voorbeeld, geef die aan een LLM en plak het antwoord terug.</span><button className="btn" onClick={() => go('voorbeeld')}>Voorbeeld voor een LLM</button></div>
            </div>}
        </div>
      )}
      {view === 'voorbeeld' && <LlmExample project={draft.project} onPaste={() => go('plakken')} onOpen={(path) => void show(path)} />}
      {view === 'plakken' && <PasteView text={paste} setText={setPaste} onAdd={() => void add({ text: paste })} onExample={() => go('voorbeeld')} />}
      {view === 'bestand' && <BootFilePicker onPick={(p) => void add({ path: p })} />}
    </Modal>
  );
}

function Details({ boot, draft, onApplied, onQueued, onRemoved }: { boot: Bootstrap; draft: Draft; onApplied: (d: Draft) => void; onQueued: (n: number) => void; onRemoved: () => Promise<void> }) {
  const variants = boot.variants ?? ['Basis'];
  const [variant, setVariant] = useState('Basis');
  const [picks, setPicks] = useState(variants.filter((v) => v !== 'Basis'));
  const [keep, setKeep] = useState(!boot.fresh);
  const [err, setErr] = useState<string | null>(null);
  const run = async (f: () => Promise<void>) => { setErr(null); try { await f(); } catch (e) { setErr(errText(e)); } };
  const own = boot.origin === 'eigen'; const imported = boot.origin === 'geïmporteerd';
  return (
    <div>
      <h3 style={{ margin: 0 }}>{boot.name}</h3>
      {boot.error ? <div className="banner critical" style={{ whiteSpace: 'pre-wrap' }}><span>{boot.error}</span></div> : (<>
        <p className="small">{boot.description}</p>
        <div className="small muted">{[hoursText(boot.hours), boot.preset, boot.codex ? 'gebruikt Codex (jij geeft toestemming)' : ''].filter(Boolean).join(' · ')}</div>
        <Steps steps={boot.steps} />
        {variants.length > 1 && <Field label="Variant"><select value={variant} onChange={(e) => setVariant(e.target.value)}>{variants.map((v) => <option key={v}>{v}</option>)}</select></Field>}
        {draft.project ? <Toggle label={`Werken in de huidige projectmap: ${draft.project}`} checked={keep} onChange={setKeep} /> : null}
        <div className="faint small">{!boot.fresh ? (keep && draft.project ? 'De map uit de bootstrap wordt niet gebruikt.' : 'De map uit de bootstrap wordt ingevuld.') : keep && draft.project ? 'Let op: deze bootstrap hoort in een lege map te beginnen.' : 'Begint in een nieuwe, lege map.'}</div>
        <button className="btn primary" style={{ marginTop: 10 }} onClick={() => void run(async () => onApplied(await post<Draft>('/v2/bootstraps/apply', { path: boot.path, variant, keep_project: keep })))}>In het formulier laden</button>
        {variants.length > 1 && <details style={{ marginTop: 12 }}><summary>Meerdere varianten na elkaar uitvoeren</summary>
          <div className="faint small">Elke variant wordt een eigen run. Model, context, uren en acties komen uit het huidige formulier.</div>
          {variants.map((v) => <Toggle key={v} label={v} checked={picks.includes(v)} onChange={(on) => setPicks((p) => (on ? [...p, v] : p.filter((x) => x !== v)))} />)}
          <button className="btn" disabled={!picks.length} onClick={() => void run(async () => onQueued((await post<{ queued: number }>('/v2/bootstraps/enqueue', { path: boot.path, variants: picks, draft })).queued))}>{plural(picks.length, 'variant', 'varianten')} in de wachtrij</button>
        </details>}
      </>)}
      {err && <div className="banner critical" style={{ whiteSpace: 'pre-wrap' }}><span>{err}</span></div>}
      <div className="boot-own"><span className="faint small mono break">{boot.path}</span>
        {(own || imported) && <button className="btn ghost small" onClick={() => { if (imported || confirm(`“${boot.name}” uit de lijst halen?\nHet bestand gaat naar de map bootstraps\\verwijderd.`)) void run(async () => { await post('/v2/bootstraps/forget', { path: boot.path }); await onRemoved(); }); }}>{imported ? 'Uit de lijst halen (bestand blijft)' : 'Verwijderen'}</button>}</div>
    </div>
  );
}

function LlmExample({ project, onPaste, onOpen }: { project?: string; onPaste: () => void; onOpen: (path: string) => void }) {
  const [idea, setIdea] = useState('');
  const [existing, setExisting] = useState(false);
  const [g, setG] = useState<{ text: string; example: string; example_path: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [only, setOnly] = useState(false);
  useEffect(() => { let off = false; const t = setTimeout(() => void post<{ text: string; example: string; example_path: string }>('/v2/bootstraps/guide', { idea, project: existing ? project : '' }).then((r) => { if (!off) { setG(r); setErr(null); } }).catch((e) => { if (!off) setErr(errText(e)); }), 250); return () => { off = true; clearTimeout(t); }; }, [idea, existing, project]);
  const text = only ? g?.example ?? '' : g?.text ?? '';
  const save = () => { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([text], { type: 'text/plain' })); a.download = only ? 'voorbeeld-urenbriefje.nsboot.json' : 'bootstrap-uitleg-voor-llm.md'; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000); };
  return (
    <div className="stack">
      <Field label="Wat wil je laten maken?" wide hint="Mag kort. Voor wie is het, wat moet je ermee kunnen, en wat moet er zeker in of juist niet?"><textarea rows={3} value={idea} onChange={(e) => setIdea(e.target.value)} placeholder="Bijvoorbeeld: een quiz over vogels voor kinderen, met plaatjes en een score" /></Field>
      {project && <Toggle label={`Verder met mijn huidige project. Het pad ${project} komt dan in de tekst.`} checked={existing} onChange={setExisting} />}
      <div className="row-in wrap"><CopyButton primary label="Kopieer voor een LLM" text={g?.text ?? ''} disabled={!g} /><button className="btn" onClick={onPaste}>Antwoord plakken</button></div>
      <div className="small muted">De tekst legt een LLM zoals ChatGPT, Claude of Gemini uit hoe een bootstrap werkt, met alle velden, alle criteria en een volledig voorbeeld. Night Shift verstuurt zelf niets.</div>
      {err && <div className="banner critical"><span>{err}</span></div>}
      <div className="row-in wrap"><div className="seg" role="group" aria-label="Wat je ziet"><button className={only ? '' : 'on'} aria-pressed={!only} onClick={() => setOnly(false)}>Uitleg en voorbeeld</button><button className={only ? 'on' : ''} aria-pressed={only} onClick={() => setOnly(true)}>Alleen het voorbeeld</button></div>
        <span className="spacer" /><button className="btn ghost small" disabled={!g} onClick={save}>Opslaan als bestand</button><button className="btn ghost small" disabled={!g} onClick={() => g && onOpen(g.example_path)}>Voorbeeld zelf laden</button></div>
      <textarea className="mono llmtext" readOnly aria-label="Tekst voor de LLM" value={text} />
    </div>
  );
}

function PasteView({ text, setText, onAdd, onExample }: { text: string; setText: (t: string) => void; onAdd: () => void; onExample: () => void }) {
  const [res, setRes] = useState<BootCheck | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  useEffect(() => { setRes(null); setErr(null); if (!text.trim()) return; let off = false; const t = setTimeout(() => void post<BootCheck>('/v2/bootstraps/check', { text }).then((r) => { if (!off) setRes(r); }).catch((e) => { if (!off) setErr(errText(e)); }), 350); return () => { off = true; clearTimeout(t); }; }, [text]);
  const read = (f?: File | null) => { if (f) void f.text().then(setText); };
  const fix = res ? `Night Shift kan de bootstrap niet gebruiken. Verbeter deze punten en geef daarna het hele JSON-object opnieuw, in één codeblok en zonder weglatingen:\n${[...res.errors, ...res.warnings].map((e) => `- ${e}`).join('\n')}` : '';
  return (
    <div className="boot-grid">
      <div className="stack">
        <textarea className="mono" rows={20} aria-label="Bootstrap-tekst" value={text} placeholder="Plak hier het antwoord van de LLM, of sleep een .nsboot.json hierheen." onChange={(e) => setText(e.target.value)} onDragOver={(e) => e.preventDefault()} onDrop={(e) => { const f = e.dataTransfer.files[0]; if (f) { e.preventDefault(); read(f); } }} />
        <div className="row-in wrap"><button className="btn ghost small" onClick={() => setPicking(true)}>Tekst uit bestand lezen</button>{text && <button className="btn ghost small" onClick={() => setText('')}>Leegmaken</button>}</div>
        {picking && <TextFileExplorer title="Tekst uit bestand lezen" onText={setText} onClose={() => setPicking(false)} />}
      </div>
      <div aria-live="polite">
        {!text.trim() && <div className="bootways"><div><b>Plak het hele antwoord</b><span className="small muted">Tekst om de JSON heen mag blijven staan. Night Shift controleert direct en laat zien wat erin zit.</span></div><div><b>Nog geen bootstrap?</b><button className="btn" onClick={onExample}>Voorbeeld voor een LLM</button></div></div>}
        {text.trim() && !res && !err && <div className="faint">Controleren…</div>}
        {err && <div className="banner critical"><span>{err}</span></div>}
        {res && !res.ok && <div className="stack"><div className="banner critical"><div><b>{res.errors.length === 1 ? 'Eén punt klopt niet' : `${res.errors.length} punten kloppen niet`}</b><ul>{res.errors.map((e) => <li key={e} className="break">{e}</li>)}</ul></div></div><div><CopyButton primary label="Kopieer fouten voor de LLM" text={fix} /></div></div>}
        {res?.ok && <div><span className="chip ok">Klaar om toe te voegen</span><h3 style={{ margin: '10px 0 0' }}>{res.name}</h3><p className="small">{res.description}</p>
          <div className="small muted">{[hoursText(res.hours), res.preset, (res.variants?.length ?? 1) > 1 ? plural(res.variants!.length - 1, 'variant', 'varianten') : ''].filter(Boolean).join(' · ')}</div><Steps steps={res.steps} />
          {res.notes.map((n) => <div key={n} className="faint small">{n}</div>)}
          {res.warnings.length > 0 && <div className="stack"><div className="banner warn"><div><b>Kan wel, maar let op</b><ul>{res.warnings.map((w) => <li key={w} className="break">{w}</li>)}</ul></div></div></div>}
          <div className="row-in wrap" style={{ marginTop: 10 }}><button className="btn primary" onClick={onAdd}>Toevoegen</button>{res.warnings.length > 0 && <CopyButton label="Kopieer punten voor de LLM" text={fix} />}</div></div>}
      </div>
    </div>
  );
}

/** File browser for .json bootstraps (the file stays where it is, so relative goal_file / project paths keep working).
 *  16-12: a Verkenner-like explorer (owner: "moet beter en meer functies en voelen als windows explorer"). */
const BOOT_FILTERS = [
  { id: 'boot', label: 'NightShift-bootstraps (*.nsboot.json)', test: (n: string) => n.toLowerCase().endsWith('.nsboot.json') },
  { id: 'json', label: 'Alle JSON-bestanden (*.json)', test: (n: string) => n.toLowerCase().endsWith('.json') },
];
export function BootFilePicker({ onPick }: { onPick: (p: string) => void }) {
  return <Explorer files="bootstrap" filters={BOOT_FILTERS} onPick={onPick} hint="dubbelklik of Enter om te openen; het bestand blijft waar het staat" />;
}
