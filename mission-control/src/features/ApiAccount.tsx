import { useId, useState } from 'react';
import { post } from '../lib/api';
import type { HelperRow } from '../lib/ops';
import { Field } from './form';

type Answer = { helpers: HelperRow[]; message: string };

/** 18-12 owner: an OpenAI-compatible API as helper. Add one (no row) or change one (row). The key is write-only: the service never returns it. */
export function ApiAccount({ row, onDone, onCancel }: { row?: HelperRow; onDone: (x: Answer) => void; onCancel?: () => void }) {
  const a = row?.api; const text = (v?: number | string | null) => (v == null ? '' : String(v));
  const [f, setF] = useState({ name: '', base_url: a?.base_url ?? '', model: a?.model ?? '', key: '', max_tokens_run: text(a?.max_tokens_run ?? 400000),
    max_cost: text(a?.max_cost), price_in: text(a?.price_in), price_out: text(a?.price_out) });
  const [models, setModels] = useState<string[]>([]);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const list = useId();
  const set = (p: Partial<typeof f>) => setF({ ...f, ...p });
  const work = async (fn: () => Promise<void>) => { setBusy(true); setNote(null); try { await fn(); } catch (e) { setNote(String(e instanceof Error ? e.message : e)); } finally { setBusy(false); } };
  const fetchModels = () => work(async () => {
    const stored = row && !f.key && f.base_url === a?.base_url;
    const x = await post<{ models: string[] }>('/v2/helpers/api/models', stored ? { id: row.id } : { base_url: f.base_url, key: f.key });
    setModels(x.models); setNote(x.models.length ? `${x.models.length} modellen gevonden. Kies er een bij Model.` : 'Deze API geeft geen modellenlijst. Typ de modelnaam zelf.');
  });
  const save = () => work(async () => {
    const num = (v: string) => v.trim().replace(',', '.');
    const api = { base_url: f.base_url, model: f.model, max_tokens_run: f.max_tokens_run.trim(), max_cost: num(f.max_cost), price_in: num(f.price_in), price_out: num(f.price_out) };
    onDone(row ? await post<Answer>('/v2/helpers/api', { id: row.id, api, key: f.key || undefined }) : await post<Answer>('/v2/helpers/add', { kind: 'api', name: f.name, api, key: f.key }));
  });
  return (
    <div className="apiform">
      <div className="grid2">
        {!row && <Field label="Naam"><input value={f.name} maxLength={40} placeholder="Bijv. DeepSeek" onChange={(e) => set({ name: e.target.value })} /></Field>}
        <Field label="Basis-URL" hint="Het adres tot en met /v1, zoals de aanbieder het opgeeft."><input value={f.base_url} placeholder="https://api.openai.com/v1" spellCheck={false} onChange={(e) => set({ base_url: e.target.value })} /></Field>
        <Field label="API-sleutel" hint={row?.key_hint ? `Opgeslagen: ${row.key_hint}. Leeg laten = niet wijzigen.` : 'Blijft op deze pc en wordt daarna niet meer getoond.'}>
          <input type="password" autoComplete="new-password" value={f.key} onChange={(e) => set({ key: e.target.value })} /></Field>
        <Field label="Model" hint="Het model moet tools (function calling) ondersteunen.">
          <span className="row-in"><input list={list} value={f.model} placeholder="Modelnaam" spellCheck={false} onChange={(e) => set({ model: e.target.value })} />
            <button type="button" className="btn ghost" disabled={busy || !f.base_url || (!f.key && !row?.key_hint)} onClick={() => void fetchModels()}>Modellen ophalen</button></span>
          <datalist id={list}>{models.map((m) => <option key={m} value={m} />)}</datalist></Field>
        <Field label="Budget in tokens per run"><input inputMode="numeric" value={f.max_tokens_run} onChange={(e) => set({ max_tokens_run: e.target.value })} /></Field>
        <Field label="Maximaal bedrag in totaal" hint="Optioneel, over alle runs samen. Vul dan ook beide prijzen in."><input inputMode="decimal" value={f.max_cost} placeholder="Geen grens" onChange={(e) => set({ max_cost: e.target.value })} /></Field>
        <Field label="Prijs invoer per 1M tokens"><input inputMode="decimal" value={f.price_in} placeholder="Optioneel" onChange={(e) => set({ price_in: e.target.value })} /></Field>
        <Field label="Prijs uitvoer per 1M tokens"><input inputMode="decimal" value={f.price_out} placeholder="Optioneel" onChange={(e) => set({ price_out: e.target.value })} /></Field>
      </div>
      <div className="row-in">
        <button type="button" className="btn" disabled={busy} onClick={() => void save()}>{busy ? 'Bezig…' : row ? 'API opslaan' : 'Toevoegen'}</button>
        {onCancel && <button type="button" className="btn ghost" onClick={onCancel}>Annuleren</button>}
        {note && <span className="small" role="status">{note}</span>}
      </div>
    </div>
  );
}

/** What an API account used so far, against its own budget. */
export function ApiFacts({ r, repair }: { r: HelperRow; repair: string }) {
  const n = (v: number) => v.toLocaleString('nl-NL'); const a = r.api; const s = r.spent;
  return <div className="facts">
    <small className="acct">{[a?.model, a?.base_url, r.key_hint && `sleutel ${r.key_hint}`].filter(Boolean).join(' · ')}</small>
    <small>Verbruikt: {n(s?.tokens ?? 0)} tokens in {n(s?.requests ?? 0)} verzoeken{a?.price_in != null || a?.price_out != null ? ` · kosten ${(s?.cost ?? 0).toLocaleString('nl-NL', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}${a?.max_cost != null ? ` van ${n(a.max_cost)}` : ''}` : ''}
      {' · '}budget {n(a?.max_tokens_run ?? 0)} tokens per run</small>
    <small>{repair === 'volledig' ? 'Zelfde rechten als Codex en Claude: bestanden en opdrachten op heel deze pc.' : repair === 'projectmap' ? 'Past bestanden in de projectmap aan en draait controles in de sandbox.' : 'Leest alleen de projectmap en geeft advies.'} Wat hij leest, gaat naar deze aanbieder.</small>
  </div>;
}
