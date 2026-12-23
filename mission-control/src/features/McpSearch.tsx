import { useState } from 'react';
import { get, post } from '../lib/api';
import type { McpDetail, McpFound } from '../lib/ops';
import { Field, Section } from './form';
import { errText } from './jobs';

type SearchResult = { results: McpFound[]; more: boolean; repo?: string; warning?: string };
export const editor = { registry: 'github:creativedswork/threejs-editor-mcp', version: '0.2.0', values: { expectedPackage: 'threejs-editor-mcp' } };
const QUICK = [['Three.js', 'threejs'], ['Figma', 'figma'], ['Afbeeldingen', 'image'], ['SVG en iconen', 'svg'], ['Toegankelijkheid', 'a11y'], ['Databases', 'postgres'], ['Lighthouse', 'lighthouse']];
const many = (n: number) => n.toLocaleString('nl-NL');

/** Search the official MCP registry. The detail pane shows who made a server and what it asks for before anything is installed. */
export function McpSearch({ running, onInstall }: { running: boolean; onInstall: (b: object) => void }) {
  const [q, setQ] = useState('');
  const [found, setFound] = useState<SearchResult | null>(null);
  const [all, setAll] = useState(false);
  const [sel, setSel] = useState<{ row: McpFound; more: McpDetail | null } | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const search = async (words = q) => {
    if (busy) return;
    const clean = words.trim().split(/[?#]/)[0];
    setQ(clean); setErr(null); setBusy(true); setSel(null); setFound(null); setAll(false);
    try {
      const result = await post<SearchResult>('/v2/mcp/search', { q: clean });
      setFound(result);
      const exact = result.results.find((x) => x.exact);
      if (exact) { setAll(!exact.installable); void open(exact); }
      else if (!result.results.some((x) => x.installable)) setAll(true);
    } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  const open = async (row: McpFound) => {
    setValues({}); setErr(null); setSel({ row, more: null });
    try { const more = await get<McpDetail>(`/v2/mcp/detail?name=${encodeURIComponent(row.name)}&version=${encodeURIComponent(row.version)}`); setSel((s) => (s?.row.name === row.name ? { row, more } : s)); } catch (e) { setErr(errText(e)); }
  };
  const shown = (found?.results ?? []).filter((r) => all || r.installable);
  const hidden = (found?.results.length ?? 0) - shown.length;
  const r = sel?.row; const d = sel?.more;
  const direct = r?.name.startsWith('github:');
  const matched = found?.results.some((x) => x.exact);
  const ask = r?.needs.filter((n) => n.kind === 'value') ?? []; const keys = r?.needs.filter((n) => n.kind === 'secret') ?? [];
  const isEditor = r?.name === editor.registry && r.version === editor.version && r.package === editor.values.expectedPackage;
  const install = () => {
    if (isEditor) { onInstall(editor); return; }
    if (!r || !confirm(`${r.title} installeren?\n\n${r.package} ${r.package_version} (${r.kind === 'npm' ? 'npm' : 'PyPI'}) van ${r.publisher}${direct ? '\nGevonden via GitHub en npm, buiten het MCP-register. De koppeling is nog niet getest.' : ''}\n\nDit programma draait daarna op je eigen pc en kan daar wat jij ook kunt. Installeer het alleen als je de maker vertrouwt. Night Shift staat nog geen enkele tool toe; die kies je na de installatie. Codex deelt hem daarna in; dat kost één Codex-vraag.`)) return;
    onInstall({ registry: r.name, version: r.version, values: direct ? { expectedPackage: r.package } : values });
  };
  return (
    <>
      <Section title="MCP-server zoeken" sub="Zoek in het officiële MCP-register of plak een openbare GitHub-link. Bij een link vergelijkt Night Shift ook het project met npm. Controleer de maker voor installatie.">
        <form className="row-in" onSubmit={(e) => { e.preventDefault(); void search(); }}>
          <input aria-label="Zoek een MCP-server" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Naam, onderwerp of github.com/eigenaar/project" disabled={busy} />
          <button className="btn primary" disabled={busy || q.trim().length < 2}>{busy ? 'Zoeken…' : 'Zoeken'}</button>
        </form>
        <div className="row-in wrap">{QUICK.map(([l, w]) => <button key={w} className="btn ghost small" disabled={busy} onClick={() => void search(w)}>{l}</button>)}</div>
        {err && <div className="banner critical"><span>{err}</span></div>}
      </Section>
      {found?.repo && <div className={'banner ' + (matched ? 'info' : 'warn')}>
        <div className="grow">
          <b>{matched ? 'Project gevonden' : 'Geen exacte match'} · {found.repo}</b>
          <div className="small">{found.warning} {!matched && 'Andere resultaten horen bij andere projecten.'}</div>
        </div>
        <a className="btn" href={'https://github.com/' + found.repo} target="_blank" rel="noopener noreferrer">Open GitHub ↗</a>
      </div>}
      {found && <div className="libgrid">
        <div className="stack">
          <div className="row-in wrap libfilter"><b>{shown.length} {shown.length === 1 ? 'resultaat' : 'resultaten'}</b>
            {(hidden > 0 || all) && <label className="check"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> Toon ook wat Night Shift niet kan koppelen{hidden > 0 ? ` (${hidden})` : ''}</label>}</div>
          <div className="liblist">
            {shown.map((x) => (
              <button key={x.name} className={'libcard' + (r?.name === x.name ? ' sel' : '')} aria-pressed={r?.name === x.name} onClick={() => void open(x)}>
                <span className="libhead"><b>{x.title}</b><span className="faint small">{x.publisher}</span></span>
                <span className="libsum">{x.description || 'Geen beschrijving'}</span>
                <span className="libchips">{found.repo && <span className={'chip ' + (x.exact ? 'info' : 'idle')}>{x.exact ? 'Zelfde GitHub-project' : 'Ander project'}</span>}{x.name.startsWith('github:') && <span className="chip warn">Via npm</span>}{x.installed && <span className="chip ok">Gekoppeld</span>}{!x.installable && <span className="chip idle">Niet te koppelen</span>}{x.needs.some((n) => n.kind === 'secret' && n.required) && <span className="chip warn">Sleutel nodig</span>}</span>
                <span className="faint small">{x.kind === 'npm' ? 'npm' : x.kind === 'pypi' ? 'Python' : 'online'} · versie {x.version}{x.updated ? ` · ${x.updated}` : ''}</span>
              </button>))}
            {!shown.length && <div className="faint">Geen resultaten. {found.repo ? 'Controleer de eigenaar en projectnaam op GitHub.' : 'Probeer een korter zoekwoord of plak de GitHub-link.'}</div>}
            {found.more && <div className="faint small">Er zijn er meer. Zoek preciezer om de rest te zien.</div>}
          </div>
        </div>
        <div className="card libdetail">
          {!r && <div className="faint">Kies een server om te zien wie hem maakt en wat hij nodig heeft.</div>}
          {r && <>
            <div><h3>{r.title}</h3>{r.repo ? <a className="faint small" href={r.repo} target="_blank" rel="noreferrer noopener">{r.repo.replace('https://', '')}</a> : <span className="faint small">Geen broncode vermeld</span>}</div>
            {isEditor && <div className="banner info"><span>Night Shift stelt de werkmap per run automatisch in en test de verbinding. Dit npm-programma draait op je pc. Jij kiest daarna de tools.</span></div>}
            {direct && !isEditor && <div className="banner warn"><span>Via GitHub en npm, buiten het MCP-register. Naam, versie en project komen overeen. Of de server werkt, blijkt pas bij het koppelen.</span></div>}
            {found.repo && !r.exact && <div className="banner warn"><span>Dit is een ander project dan de geplakte link.</span></div>}
            <p className="libquote">{r.description || 'Geen beschrijving'}</p>
            <dl className="libfacts">
              <dt>{direct ? 'GitHub-eigenaar' : 'Uitgever'}</dt><dd className="break">{r.publisher}</dd>
              {r.package && <><dt>Pakket</dt><dd className="mono break">{r.package} {r.package_version}</dd></>}
              <dt>Gebruik</dt><dd>{!d ? 'Opzoeken…' : d.downloads != null ? `${many(d.downloads)} downloads afgelopen week` : 'downloads onbekend'}{d?.stars != null ? ` · ${many(d.stars)} sterren op GitHub` : ''}</dd>
              <dt>Licentie</dt><dd>{d ? d.license ?? 'niet vermeld' : '…'}</dd>
            </dl>
            {d?.downloads != null && d.downloads < 500 && <div className="banner warn"><span>Deze server wordt weinig gebruikt. Bekijk eerst de broncode of kies een bekendere.</span></div>}
            {!!d?.scripts?.length && <div className="small">Dit pakket wil een installatiescript uitvoeren. Night Shift slaat dat over; daardoor kan de server mogelijk niet starten.</div>}
            {!r.installable && <div className="banner info"><span>Niet te koppelen: {r.why}.</span></div>}
            {!!keys.length && <div className="small"><b>Krijgt deze Windows-variabelen te zien als ze bestaan:</b>{keys.map((k) => <div key={k.id}><span className="mono">{k.name}</span>{k.required ? ' (verplicht)' : ''} <span className="faint">{k.label}</span></div>)}<div className="faint">Stel een sleutel zelf in bij Windows. Night Shift toont en bewaart hem niet.</div></div>}
            {ask.map((n) => <Field key={n.id} label={n.name} hint={n.label} wide><input value={values[n.id] ?? ''} onChange={(e) => setValues({ ...values, [n.id]: e.target.value })} /></Field>)}
            {r.installable && <button className="btn primary" disabled={running || (direct && !isEditor && !d) || ask.some((n) => n.required && !values[n.id]?.trim())} onClick={install}>{r.installed ? 'Opnieuw installeren' : direct ? 'Via npm installeren en koppelen' : 'Installeren en koppelen'}</button>}
          </>}
        </div>
      </div>}
    </>
  );
}
