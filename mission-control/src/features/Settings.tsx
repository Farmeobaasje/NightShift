import { useEffect, useState, type ReactNode } from 'react';
import { get, post } from '../lib/api';
import type { HelperRow, Settings } from '../lib/ops';
import { chooseLang } from '../lib/taal';
import { Field, Section, Toggle } from './form';
import { HelpDetails, HelpLadder } from './codexHelp';

const TH_LABEL: Record<string, string> = {
  feedback_discards: 'Weggegooide modelacties door feedback (per cyclus)', repeat_read: 'Zelfde bestand gelezen zonder wijziging (keer)', identical_actions: 'Identieke acties achter elkaar',
  requests_without_edit: 'Modelverzoeken zonder echte wijziging', same_error: 'Zelfde fout herhaald (keer)', malformed: 'Ongeldige modeluitvoer per cyclus', overthinking: 'Denken vs. antwoord (factor)',
  context_warn_pct: 'Contextgebruik waarschuwing (%)', gpu_min_pct: 'GPU-geheugen bezet waarschuwing (%)', stagnant_minutes: 'Minuten zonder voortgang', regressions: 'Teruggedraaide/mislukte controles',
  live_stale_seconds: 'Live-status verouderd na (s)',
};

type Usage = { windows: { kind: string; remaining: number }[] };

/** A folded card: title and one-line summary; the content opens on click. */
function Fold({ title, sub, children }: { title: string; sub: string; children: ReactNode }) {
  return (
    <details className="card section fold">
      <summary><span><b>{title}</b><span className="faint">{sub}</span></span></summary>
      <div className="stack">{children}</div>
    </details>
  );
}

/** Settings: first what happens when a session is stuck, then the rest folded away. */
export function SettingsView() {
  const [s, setS] = useState<Settings | null>(null);
  const [rows, setRows] = useState<HelperRow[]>([]);
  const [th, setTh] = useState<Record<string, number>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const [usage, setUsage] = useState<string | null>(null);
  const [codexTest, setCodexTest] = useState<string | null>(null);
  const take = (x: Settings) => { setS(x); setTh(x.health_thresholds); setRows(x.helpers ?? []); setDirty(false); };
  const load = () => void get<Settings>('/v2/settings').then(take);
  useEffect(load, []);
  useEffect(() => { void post<Usage>('/v2/codex/usage', { refresh: false }).then((u) => { const w = u.windows?.[0]; setUsage(w ? `${Math.round(w.remaining)}% over (5 uur)` : null); }).catch(() => setUsage(null)); }, []);
  const save = async (body: Partial<Settings>, ok = 'Opgeslagen.') => { setMsg(null); try { take(await post<Settings>('/v2/settings', body)); setMsg(ok); } catch (e) { setMsg(String(e instanceof Error ? e.message : e)); } };
  if (!s) return <div className="faint">Instellingen laden…</div>;
  const codex = (c: Settings['codex']) => { setS({ ...s, codex: c }); setDirty(true); };
  const models = s.codex_models;

  return (
    <div className="stack narrow">
      {msg && <div className="banner info"><span>{msg}</span></div>}

      <Section title="Als een sessie vastzit" sub="Standaard voor nieuwe runs. Per run aan te passen bij Project starten."
        right={<button className="btn ghost" onClick={load}>Vernieuwen</button>}>
        <HelpLadder scope="standaard" codex={s.codex} onChange={codex} rows={rows} onRows={setRows} usage={usage} />
        <div className="row-in">
          <button className="btn primary" onClick={() => save({ codex: s.codex }, 'Opgeslagen. Geldt voor de volgende run die je start.')}>Opslaan</button>
          {dirty && <span className="small muted">Niet opgeslagen wijzigingen</span>}
        </div>
      </Section>

      {s.taal && <Section title="Taal">
        <Toggle label="Menu en scherm in het Engels" checked={s.taal.scherm === 'en'} hint="Menu, knoppen, meldingen en logboek. Je eigen teksten en je project blijven zoals ze zijn."
          onChange={async (v) => { const scherm = v ? 'en' : 'nl'; try { await post('/v2/settings', { taal: { scherm } }); chooseLang(scherm); } catch (e) { setMsg(String(e instanceof Error ? e.message : e)); } }} />
        <Field label="Taal naar het model" hint="Alles wat NightShift tegen het lokale model, Codex, Claude of een API zegt. Geldt direct, ook voor een lopende run vanaf de volgende cyclus.">
          <select value={s.taal.model} onChange={(e) => void save({ taal: { ...s.taal!, model: e.target.value as 'en' | 'nl' } }, 'Taal naar het model opgeslagen.')}>
            <option value="en">Engels</option><option value="nl">Nederlands</option></select>
        </Field>
        {s.taal.model === 'en' && <Toggle label="Mijn opdracht ook vertalen" checked={s.taal.opdracht} onChange={(v) => save({ taal: { ...s.taal!, opdracht: v } }, 'Taal naar het model opgeslagen.')}
          hint="Je doel en sessies worden één keer per run vertaald en gecontroleerd. Je eigen tekst blijft bewaard en blijft zichtbaar op je scherm." />}
      </Section>}

      <Section title="Runs">
        <Toggle label="Onderbroken run automatisch hervatten zodra NightShift start (wacht op Docker en Ollama)" checked={s.auto_resume} onChange={(v) => save({ auto_resume: v })} />
        <Toggle label="Snelle controle na elke wijziging van het model (syntax, en geen grote stukken code weggooien)" checked={s.quick_check !== false} onChange={(v) => save({ quick_check: v })} />
        <div className="faint small">Gegevensmap: <code>{s.home}</code></div>
      </Section>

      <Fold title="Meer over de hulp" sub="Beurten, werkorders, Codex-tegoed, modellen en pad">
        <HelpDetails codex={s.codex} onChange={codex} />
        {models && <>
          <Toggle label="Zuinig met Codex" checked={!!models.economy} onChange={(v) => setS({ ...s, codex_models: { ...models, economy: v } })}
            hint="Voortgangsverslagen lokaal; hersteladvies samen met de werkorder. Opdracht, referentiebeelden en eindcontroles blijven." />
          <Toggle label="Een deel van mijn Codex-tegoed bewaren" checked={!!models.reserve}
            onChange={(v) => save({ codex_models: { ...models, reserve: v ? 10 : 0 } }, v ? 'Codex-limiet staat aan.' : 'Codex-limiet staat uit.')} />
          {!!models.reserve && <Field label="Bewaar minstens (% van je tegoed)" hint="Is er in je 5-uurs- of weeklimiet zoveel of minder over, dan vraagt Night Shift Codex niets meer en gaat de volgende hulp of het lokale model verder.">
            <input type="number" min={1} max={90} value={models.reserve} onChange={(e) => setS({ ...s, codex_models: { ...models, reserve: Math.max(1, Math.min(90, Math.round(Number(e.target.value)) || 1)) } })} />
          </Field>}
          <div className="grid2">
            <Field label={models.economy ? 'Codex-standaardmodel' : 'Eerste Codex-model'} hint="Voor werkorders, MCP, LoRA, chat en zijsessies.">
              <input list="codex-models" value={models.primary} onChange={(e) => setS({ ...s, codex_models: { ...models, primary: e.target.value } })} />
            </Field>
            <Field label={models.economy ? 'Codex-model voor complex werk' : 'Tweede Codex-model'} hint="Voor ontwerp en hulp bij vastlopen; ook de reserve bij modelweigering.">
              <input list="codex-models" placeholder="Geen tweede poging" value={models.fallback} onChange={(e) => setS({ ...s, codex_models: { ...models, fallback: e.target.value } })} />
            </Field>
          </div>
          <datalist id="codex-models">{s.codex_choices.map((m) => <option key={m} value={m} />)}</datalist>
        </>}
        <Field label="Pad naar codex(.cmd)" wide hint={s.codex.found ? `Gevonden: ${s.codex.found}` : 'Niet gevonden'}>
          <div className="row-in"><input value={s.codex.command ?? ''} onChange={(e) => codex({ ...s.codex, command: e.target.value })} />
            <button className="btn" onClick={async () => { const r = await post<{ ok: boolean; message: string }>('/v2/codex/test', { command: s.codex.command }); setCodexTest((r.ok ? '✓ ' : '✗ ') + r.message); }}>Versie controleren</button></div>
        </Field>
        {codexTest && <div className="faint">{codexTest}</div>}
        <div className="row-in"><button className="btn primary" onClick={() => save({ codex: s.codex, codex_models: s.codex_models }, 'Opgeslagen.')}>Opslaan</button></div>
      </Fold>

      <Fold title="NightShift Intelligence (NIE)" sub={s.nie === 'helpen' ? 'Meekijken en helpen staat aan voor nieuwe runs' : s.nie === 'meekijken' ? 'Meekijken staat aan voor nieuwe runs' : 'Uit'}>
        <p className="faint">Geldt voor nieuwe runs die je hier start. Meekijken legt vast wat er gebeurt (zie de pagina Intelligence) en stuurt het model niet. Helpen geeft het model elke cyclus ook de code die bij de open fouten hoort, en wat eerdere runs van dit project leerden. Modelkeuze blijft uit.</p>
        <label>NIE <select value={s.nie ?? 'uit'} onChange={(e) => void save({ nie: e.target.value as Settings['nie'] }, 'NIE-stand opgeslagen.')}>
          <option value="uit">Uit</option><option value="meekijken">Alleen meekijken (telemetrie en opslag)</option><option value="helpen">Meekijken en helpen (code en geheugen per cyclus)</option></select></label>
      </Fold>
      <Fold title="Health-drempels" sub="Wanneer de Health Engine een patroon meldt">
        <div className="grid2">{Object.keys(s.health_defaults).map((k) => (
          <Field key={k} label={TH_LABEL[k] ?? k} hint={`standaard ${s.health_defaults[k]}`}>
            <input type="number" value={th[k] ?? s.health_defaults[k]} onChange={(e) => setTh({ ...th, [k]: Number(e.target.value) })} />
          </Field>))}</div>
        <div className="row-in"><button className="btn ghost" onClick={() => save({ health_thresholds: {} }, 'Standaarddrempels hersteld.')}>Standaard herstellen</button>
          <button className="btn primary" onClick={() => save({ health_thresholds: th }, 'Drempels opgeslagen; Health gebruikt ze direct.')}>Opslaan</button></div>
      </Fold>

      <Fold title="Lokale API en service" sub="Voor scripts en nsctl, en de service zelf">
        <div className="row-in"><Toggle label="API aan (V1.1-app, geldt bij de volgende start)" checked={s.api_enabled} onChange={(v) => save({ api_enabled: v })} />
          <Field label="Poort"><input type="number" value={s.api_port} onChange={(e) => setS({ ...s, api_port: e.target.value })} onBlur={() => save({ api_port: s.api_port })} /></Field></div>
        <div className="small muted">De service levert dit venster en start runs uit de wachtrij. Lopende runs draaien door als je hem stopt.</div>
        <div><button className="btn danger" onClick={async () => {
          if (!confirm('Service stoppen? Dit venster verliest de verbinding. Lopende runs gaan gewoon door; de V1.1-app neemt de wachtrij over.')) return;
          const r = await post<{ note: string }>('/v2/service/stop', {}); setMsg(r.note);
        }}>Service stoppen</button></div>
      </Fold>
    </div>
  );
}
