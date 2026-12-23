import { useEffect, useState } from 'react';
import { get } from '../lib/api';
import type { ModelsReport } from '../lib/types';
import { fmtInt, fmtSeconds } from './ui';

const PARTS: { key: 'model' | 'tools' | 'workorder' | 'other'; label: string; color: string }[] = [
  { key: 'model', label: 'Model (denken + uitvoer)', color: 'var(--accent)' },
  { key: 'tools', label: 'Tools', color: 'var(--ok)' },
  { key: 'workorder', label: 'Codex-werkorder', color: 'var(--accent-2)' },
  { key: 'other', label: 'QA, review, overhead', color: 'var(--faint)' },
];

export function ModelsView({ run, version }: { run: string; version: number }) {
  const [rep, setRep] = useState<ModelsReport | null>(null);
  const bucket = Math.floor(version / 25);
  useEffect(() => { void get<ModelsReport>(`/v2/runs/${run}/models`).then(setRep); }, [run, bucket]);
  if (!rep) return <div className="empty">Prestaties laden…</div>;
  const cycles = rep.cycles.filter((c) => c.cycle > 0);
  return (
    <div className="stack" style={{ gap: 'var(--gap)' }}>
      <div className="card">
        <h3>Per model en LoRA</h3>
        <table className="t">
          <thead><tr><th>Model / LoRA</th><th className="num">Verzoeken</th><th className="num">Prompt-tokens</th><th className="num">Uitvoer-tokens</th><th className="num">Denktekst</th><th className="num">Tijd</th><th className="num">Gem. tok/s</th><th className="num">Tokens per verzoek</th></tr></thead>
          <tbody>
            {rep.models.map((m) => (
              <tr key={m.model}><td><b>{m.model}</b></td><td className="num">{m.requests}</td><td className="num">{fmtInt(m.prompt_tokens)}</td><td className="num">{fmtInt(m.output_tokens)}</td>
                <td className="num">{fmtInt(m.thinking_chars)}</td><td className="num">{fmtSeconds(m.seconds)}</td><td className="num">{m.avg_tps ?? '—'}</td><td className="num">{fmtInt(Math.round(m.output_tokens / Math.max(1, m.requests)))}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="card">
        <h3>Waar gaat de tijd heen (per cyclus)</h3>
        <div className="legend" style={{ marginBottom: 10 }}>{PARTS.map((p) => <span key={p.key}><i style={{ background: p.color }} />{p.label}</span>)}</div>
        <div className="stack">
          {cycles.map((c) => {
            const vals = PARTS.map((p) => Math.max(0, Number(c[p.key] ?? 0)));
            const total = c.wall ?? vals.reduce((a, b) => a + b, 0);
            return (
              <div key={c.cycle} className="grid" style={{ gridTemplateColumns: '90px 1fr 260px', alignItems: 'center' }}>
                <span>Cyclus {c.cycle}</span>
                <div className="bar" title={PARTS.map((p, i) => `${p.label}: ${fmtSeconds(vals[i])}`).join('\n')}>
                  {vals.map((v, i) => <span key={i} style={{ width: `${total ? (100 * v) / total : 0}%`, background: PARTS[i].color }} />)}
                </div>
                <span className="muted">{fmtSeconds(total)} · {c.requests} verzoeken{c.discarded ? <b style={{ color: 'var(--crit)' }}> · {c.discarded} weggegooid</b> : null}</span>
              </div>
            );
          })}
          {!cycles.length && <div className="faint">Nog geen afgeronde cycli.</div>}
        </div>
        <div className="faint" style={{ marginTop: 10 }}>{rep.note}</div>
      </div>
    </div>
  );
}
