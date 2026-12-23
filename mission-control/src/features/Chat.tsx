import { useEffect, useRef, useState, type ClipboardEvent } from 'react';
import { ApiError, fileUrl, post } from '../lib/api';
import type { ChatRow } from '../lib/types';
import { clock } from './ui';

const plain = (t: string) => t.replace(/\[([^\]]+)\]\([^)]+\)/g, '$1').replace(/\*\*(.+?)\*\*/g, '$1').replace(/`([^`\n]+)`/g, '$1');

function guess(text: string): 'question' | 'feedback' {
  const t = text.trim().toLowerCase();
  if (t.endsWith('?')) return 'question';
  return /^(wat|waarom|hoe|wanneer|waar|wie|welke|hoeveel|leg|vertel|klopt)\b/.test(t) && !/(maak|maken|verander|voeg|verwijder|groter|kleiner|aanpas)/.test(t) ? 'question' : 'feedback';
}

/** Image path stored in a chat row -> URL inside the run (only feedback/ paths are served). */
function rowImage(run: string, path?: string) {
  if (!path) return null;
  const i = path.replace(/\\/g, '/').indexOf('/feedback/');
  return i >= 0 ? fileUrl(run, path.replace(/\\/g, '/').slice(i + 1)) : null;
}

export function ChatView({ run, rows, busy, setBusy }: { run: string; rows: ChatRow[]; busy: boolean; setBusy: (b: boolean) => void }) {
  const [text, setText] = useState('');
  const [mode, setMode] = useState<'auto' | 'feedback' | 'question' | 'side'>('auto');
  const [priority, setPriority] = useState<'normaal' | 'kritiek' | 'info'>('normaal');
  const [image, setImage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<Set<string>>(new Set());
  const [working, setWorking] = useState<'vraag' | 'sessie'>('vraag');
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => { list.current?.scrollTo({ top: list.current.scrollHeight }); }, [rows.length, busy]);

  const route = text.startsWith('/') ? 'opdracht' : mode === 'side' ? 'Codex maakt er een sessie van en voegt die toe aan de run' : (mode === 'auto' ? guess(text) : mode) === 'question' ? 'vraag aan Codex' : 'feedbackpunt voor de run';
  const forwarded = new Set(rows.filter((r) => r.role === 'owner' && r.kind === 'feedback').map((r) => r.text.trim()));

  const settled = new Set(rows.map((r) => r.side_done).filter(Boolean));
  const moved = new Set(rows.filter((r) => r.kind === 'side').map((r) => /^(F\d+) als sessie/.exec(r.text)?.[1]));

  const send = async (body: { text: string; mode: string; image?: string | null; priority?: string; feedback?: string; draft?: string }) => {
    setError(null);
    try {
      const r = await post<{ route: string; busy?: boolean }>(`/v2/runs/${run}/chat`, body);
      if (r.busy) { setWorking(r.route === 'side' ? 'sessie' : 'vraag'); setBusy(true); }
      return true;
    } catch (e) { setError(e instanceof ApiError ? e.message : String(e)); return false; }
  };
  const submit = async () => {
    if (!text.trim() && !image) return;
    if (await send({ text: text.trim(), mode, image, priority })) { setText(''); setImage(null); setPriority('normaal'); }
  };
  const onPaste = (e: ClipboardEvent) => {
    const item = Array.from(e.clipboardData.items).find((i) => i.type === 'image/png' || i.type === 'image/jpeg');
    if (!item) return;
    e.preventDefault();
    const f = item.getAsFile(); if (!f) return;
    if (f.size > 10 * 1024 * 1024) { setError('Afbeelding groter dan 10 MiB.'); return; }
    const rd = new FileReader(); rd.onload = () => setImage(String(rd.result)); rd.readAsDataURL(f);
  };

  return (
    <div className="chat">
      <div className="card msgs" ref={list}>
        {!rows.length && <div className="empty">Stel een vraag (Codex leest de run en antwoordt), geef feedback voor de run, of kies Toevoegen aan run: dan maakt Codex van je wens een eigen sessie. Plak een screenshot met Ctrl+V.</div>}
        {rows.map((r, i) => {
          const img = rowImage(run, r.image);
          return (
            <div key={i} className={'msg ' + r.role + (r.failed ? ' failed' : '')} data-role={r.role}>
              <div className="h">{r.role === 'owner' ? 'JIJ' : r.role === 'codex' ? 'CODEX' : 'NIGHT SHIFT'} · {clock(r.t)}{r.kind === 'question' ? ' · vraag aan Codex' : r.kind === 'side' ? ' · toevoegen aan run' : r.feedback ? ` · feedback ${r.feedback}` : ''}{r.seconds != null ? ` · ${r.seconds}s` : ''}</div>
              {r.role === 'owner' || (r.role === 'codex' && !r.failed) ? <span translate="no">{r.role === 'codex' ? plain(r.text) : r.text}</span> : r.text}
              {img && <img src={img} alt="bijlage" />}
              {r.role === 'owner' && r.kind === 'feedback' && r.feedback && !moved.has(r.feedback) && (
                <div style={{ marginTop: 8 }}><button className="btn small" disabled={busy} title="Codex maakt van dit punt een eigen sessie. Het punt verdwijnt dan uit het feedbackgeheugen." onClick={() => void send({ text: '', mode: 'side', feedback: r.feedback })}>Toevoegen aan run</button></div>)}
              {r.side && (
                <div className="sidecard">
                  <div><span className="chip info plain">nieuwe sessie</span> <b>{r.side.name}</b></div>
                  <details><summary>Opdracht en {r.side.criteria.length} doelen</summary><p>{r.side.goal}</p><ul>{r.side.criteria.map((c, n) => <li key={n}><code>{c}</code></li>)}</ul></details>
                  {r.side.tests.length > 0 && <div className="stack">
                    <div>Je wens botst met {r.side.tests.length === 1 ? 'een vergrendelde test' : `${r.side.tests.length} vergrendelde tests`}. Codex stelt deze wijziging voor:</div>
                    {r.side.tests.map((t, n) => <div key={n}><div><code>{t.file}</code> {t.why}</div><pre className="diff"><span className="del">{t.find}</span>{'\n'}<span className="add">{t.replace || '(tekst vervalt)'}</span></pre></div>)}
                    {r.side.waiting && !settled.has(r.side.id) && <div className="row">
                      <button className="btn primary" onClick={() => void send({ text: '', mode: 'side-yes', draft: r.side!.id })}>Test aanpassen en toevoegen</button>
                      <button className="btn" onClick={() => void send({ text: '', mode: 'side-no', draft: r.side!.id })}>Niet toevoegen</button>
                    </div>}
                  </div>}
                </div>
              )}
              {r.suggest && (
                <div className="suggest">
                  Voorstel voor Night Shift: {plain(r.suggest)}
                  <div style={{ marginTop: 6 }}>
                    {forwarded.has(r.suggest.trim()) || sent.has(r.suggest) ? <span className="chip ok plain">doorgestuurd als feedback</span>
                      : <button className="btn" onClick={async () => { if (await send({ text: r.suggest!, mode: 'feedback' })) setSent(new Set(sent).add(r.suggest!)); }}>Als feedback versturen</button>}
                  </div>
                </div>
              )}
            </div>
          );
        })}
        {busy && <div className="thinking">{working === 'sessie' ? 'Codex leest de code, het plan en de tests en stelt de sessie op. Dit duurt meestal een paar minuten…' : 'Codex leest de run en schrijft een antwoord…'}</div>}
      </div>
      <div className="stack">
        {image && <div className="row"><img src={image} alt="bijlage" style={{ maxHeight: 80, borderRadius: 6 }} /><span className="muted">Bijlage gaat mee met je bericht</span><button className="btn" onClick={() => setImage(null)}>Weghalen</button></div>}
        <div className="composer">
          <textarea value={text} onChange={(e) => setText(e.target.value)} onPaste={onPaste} placeholder="Vraag of feedback… (Enter = versturen, Shift+Enter = nieuwe regel)"
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void submit(); } }} />
          <div className="stack">
            <select value={mode} onChange={(e) => setMode(e.target.value as typeof mode)}>
              <option value="auto">Automatisch</option><option value="feedback">Feedback voor de run</option><option value="question">Vraag aan Codex</option><option value="side">Toevoegen aan run</option>
            </select>
            {route === 'feedbackpunt voor de run' && <select value={priority} onChange={(e) => setPriority(e.target.value as typeof priority)} title="Kritiek: de lopende cyclus stopt na de huidige actie. Normaal: bij de volgende stap. Info: vanaf de volgende cyclus, zonder te onderbreken.">
              <option value="normaal">Normaal</option><option value="kritiek">Kritiek — nu ingrijpen</option><option value="info">Info — volgende cyclus</option>
            </select>}
            <button className={'btn ' + (priority === 'kritiek' && route === 'feedbackpunt voor de run' ? 'danger' : 'primary')} onClick={() => void submit()} disabled={!text.trim() && !image}>Versturen</button>
          </div>
        </div>
        <div className="row"><span className="faint">{text.trim() ? `→ ${route}` : 'Tip: /status, /feedback, /klaar F2, /heropen F2 tekst'}</span>{error && <span style={{ color: 'var(--crit)' }}>{error}</span>}</div>
      </div>
    </div>
  );
}
