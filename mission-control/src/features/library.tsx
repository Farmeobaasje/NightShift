import type { CardText, Fit, HubInfo, LoraFit, Match, Specialism, Usage } from '../lib/ops';

export const gb = (n: number) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(n / 1e6))} MB`);
export const many = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)} mln` : n >= 1e4 ? `${Math.round(n / 1000)}k` : n.toLocaleString('nl-NL'));

export function FitChip({ fit }: { fit: Fit }) {
  const cls = { gpu: 'ok', partial: 'warn', no: 'critical', unknown: 'idle' }[fit.level];
  return <span className={'chip ' + cls} title={fit.text}>{{ gpu: 'Past op je videokaart', partial: `Deels in RAM${fit.pct ? ` (±${fit.pct}%)` : ''}`, no: 'Te groot', unknown: 'Grootte onbekend' }[fit.level]}</span>;
}
/** A rule of thumb from the parameter count, not a measurement. */
export function SizeChip({ n }: { n?: number | null }) {
  if (!n) return null;
  const s = n < 7e9 ? 'Klein' : n < 20e9 ? 'Middelgroot' : 'Groot';
  return <span className="chip plain" title="Vuistregel: een klein model is snel maar maakt meer fouten bij lastig werk; een groot model kan meer en is trager.">{s} ({(n / 1e9).toFixed(1).replace('.', ',')} mld)</span>;
}
export function MatchChip({ m, base, fits }: { m: Match; base?: string; fits?: LoraFit[] }) {
  if (fits?.length) return <span className={'chip ' + (fits[0].relation === 'trained' ? 'ok' : 'warn')} title={fits.map((f) => f.model).join('\n')}>{fits[0].relation === 'trained' ? 'Past op je pc' : 'Past op een verder getraind model'}</span>;
  return <span className={'chip ' + { yes: 'ok', no: 'critical', unknown: 'idle' }[m]} title={base ? `Jouw basismodel: ${base}` : undefined}>{{ yes: 'Past op jouw model', no: 'Model niet op je pc', unknown: 'Basismodel onbekend' }[m]}</span>;
}
export const Specials = ({ items }: { items?: Specialism[] }) => <>{(items ?? []).map((s) => <span key={s.key} className={'chip plain spec spec-' + s.key} title={s.does}>{s.label}</span>)}</>;

/** Measured by Night Shift itself, in contrast to what a maker claims. */
export function Used({ u }: { u?: Usage | null }) {
  if (!u?.requests) return <span className="faint small">Nog niet gebruikt in een run</span>;
  return <span className="small">{u.requests.toLocaleString('nl-NL')} verzoeken in {u.runs} run{u.runs === 1 ? '' : 's'}{u.gen_tps ? ` · ${u.gen_tps} tokens/s` : ''}{u.invalid_rate != null ? ` · ${u.invalid_rate}% ongeldig antwoord` : ''}</span>;
}

/** One search result: what it does first, numbers last. */
export function ResultCard({ r, selected, onOpen, chips, foot }: { r: HubInfo; selected: boolean; onOpen: () => void; chips: React.ReactNode; foot?: string }) {
  return (
    <button className={'libcard' + (selected ? ' sel' : '')} aria-pressed={selected} onClick={onOpen}>
      <span className="libhead"><b>{r.name}</b><span className="faint small">{r.author}</span></span>
      <span className="libdoes">{r.does ?? 'Doel niet vermeld'}</span>
      {r.summary && <span className="libsum">{r.summary}</span>}
      {r.original && <span className="faint small">Omgezette versie van <b>{r.original}</b>; de uitleg komt van het origineel</span>}
      <span className="libchips">{chips}<Specials items={r.specialisms} /></span>
      <span className="faint small">{many(r.downloads)} downloads · {r.likes} likes · {r.updated}{r.has_results ? ' · met testresultaten' : ''}{r.gated ? ' · afgeschermd' : ''}{foot ? ` · ${foot}` : ''}</span>
    </button>
  );
}

/** The maker's own words, always shown as plain text and labelled as a claim. */
export function CardDetails({ card, name }: { card: CardText; name: string }) {
  const rows: [string, string | undefined][] = [['Wat het doet', card.does], ['Resultaten', card.results], ['Beperkingen', card.limits], ['Getraind met', card.training], ['Gebruik', card.usage]];
  return (
    <div className="libcarddetails">
      {card.summary ? <p className="libquote">{card.summary}</p> : <p className="faint">De maker van {name} geeft geen leesbare beschrijving.</p>}
      {rows.filter(([, t]) => t).map(([t, text], i) => <details key={t} open={i < 2}><summary>{t}</summary><div className="libtext">{text}</div></details>)}
      <div className="faint small">Tekst en cijfers komen van de maker; Night Shift heeft ze niet nagemeten.</div>
    </div>
  );
}
