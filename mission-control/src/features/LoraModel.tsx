import type { LoraFit, NeedsModel } from '../lib/ops';
import { FitChip, gb, many } from './library';

/** "hf.co/org/Repo-GGUF:File.Q4.gguf" -> "File.Q4"; a normal Ollama name stays as it is. */
export const shortModel = (n: string) => (n.startsWith('hf.co/') ? (/\.gguf$/i.test(n) ? n.split(':').pop()!.replace(/\.gguf$/i, '') : n.split('/').pop()!) : n);

/** Models on this PC one LoRA really fits (layer names and sizes compared in the files). */
export function FitList({ fits, main, busy, onTest, onFind }: { fits?: LoraFit[] | null; main?: string; busy: boolean; onTest: (model: string) => void; onFind: () => void }) {
  if (!fits) return <div className="small muted">Ollama antwoordt niet; welke modellen passen is nu niet te controleren.</div>;
  if (!fits.length) return <div className="row-in wrap"><span className="chip warn">Past op geen model op je pc</span><button className="btn small" onClick={onFind}>Welk model hoort hierbij?</button></div>;
  return (
    <div className="fitlist"><span className="faint small">Past op</span>
      {fits.map((f) => (
        <div key={f.model} className="row-in fitrow" title={f.why}>
          <span className="grow break small"><b>{shortModel(f.model)}</b>{f.model === main ? ' (hoofdmodel)' : ''}<br /><span className="faint">{f.relation === 'trained' ? 'hiervoor getraind' : 'lagen passen; effect op kwaliteit onbekend'}</span></span>
          {f.check ? <span className={'chip ' + (f.check === 'ok' ? 'ok' : 'critical')} title={f.check_text ?? ''}>{f.check === 'ok' ? 'Samen getest' : 'Werkt niet samen'}</span> : null}
          {f.check !== 'ok' && f.model !== main && <button className="btn ghost small" disabled={busy} onClick={() => onTest(f.model)}>Test samen</button>}
        </div>))}
    </div>
  );
}

/** Which model a LoRA was made for, whether it is here, and the versions this PC can run. */
export function NeedsPanel({ need, busy, onInstall }: { need?: NeedsModel | null; busy: boolean; onInstall: (repo: string, file: string) => void }) {
  if (!need) return <div className="faint small">Het bijbehorende model is nu niet op te zoeken.</div>;
  const own = need.installed.filter((m) => m.relation === 'trained'); const like = need.installed.filter((m) => m.relation !== 'trained');
  const option = (o: NeedsModel['options'][number]) => (
        <div key={o.id} className="row-in needrow">
          <div className="grow break"><b>{o.id}</b><div className="faint small">{o.quant} · {o.estimated ? '±' : ''}{gb(o.size)} · {many(o.downloads)} downloads{o.exact ? '' : ' · aangepaste versie'}</div></div>
          <FitChip fit={o.fit} /><button className="btn" disabled={busy} onClick={() => { if (confirm(`Model downloaden: ${o.id}\n${o.file}\n${o.estimated ? 'ongeveer ' : ''}${gb(o.size)}\n\nDaarna volgt een laadtest. Doorgaan?`)) onInstall(o.id, o.file); }}>Downloaden</button>
        </div>);
  return (
    <div className="needs">
      <div className="row-in wrap"><b>Hoort bij</b>{need.base ? <a href={`https://huggingface.co/${need.base.id}`} target="_blank" rel="noreferrer noopener">{need.base.id}</a> : <span>de maker vermeldt geen model</span>}
        {own.length > 0 ? <span className="chip ok">Staat op je pc</span> : need.base && <span className="chip warn">Niet op je pc</span>}</div>
      {own.length > 0 && <div className="small">{own.map((m) => shortModel(m.model)).join(', ')}</div>}
      {like.length > 0 && <div className="small muted">Past ook op {like.map((m) => shortModel(m.model)).join(', ')}. Dat model is verder getraind, dus het effect is onbekend.</div>}
      {need.options.length > 0 && <div className="faint small">Downloads die op je pc draaien:</div>}
      {need.options.slice(0, 3).map(option)}
      {need.options.length > 3 && <details className="small"><summary>Nog {need.options.length - 3} andere uitgaven van hetzelfde model</summary>{need.options.slice(3).map(option)}</details>}
      {!own.length && need.too_large != null && <div className="banner warn"><span>Dit model is te groot voor je pc: de kleinste versie is {gb(need.too_large)}.</span></div>}
      {!own.length && need.base && !need.options.length && need.too_large == null && <div className="faint small">Geen versie gevonden die Ollama kan ophalen.</div>}
    </div>
  );
}
