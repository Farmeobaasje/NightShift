import { useCallback, useEffect, useRef, useState } from 'react';
import { get } from '../lib/api';

type Limit = { kind: string; remaining: number; minutes: number | null; reset: number | null; label?: string };
type Usage = { windows: Limit[]; checked: number; blocked: boolean; balance: string | null; source?: string };
type Account = { id: string; label: string; kind: string; state: string; enabled: boolean; limits?: Usage | null; same_as?: string; spent?: { tokens: number } };
type View = { helpers: Account[]; codex_now: string | null; switch_at: number | null };

function period(row: Limit) {
  if (row.label) return row.label;
  const m = row.minutes;
  if (!m) return row.kind === 'primary' ? 'Sessie' : 'Extra limiet';
  if (m === 10080) return 'Week';
  if (m === 300) return 'Sessie · 5 uur';
  return m % 60 === 0 ? (m / 60) + ' uur' : m + ' min';
}

function localTime(seconds: number, date = false) {
  return new Date(seconds * 1000).toLocaleString('nl-NL', {
    ...(date ? { day: 'numeric', month: 'short' } as const : {}),
    hour: '2-digit', minute: '2-digit',
  });
}

function Bars({ usage, floor }: { usage: Usage; floor: number | null }) {
  return <>
    {usage.blocked && <strong style={{ color: 'var(--crit)' }}>Gebruiksblokkade gemeld.</strong>}
    {usage.windows.map(row => {
      const expired = !!row.reset && row.reset * 1000 <= Date.now();
      const low = floor != null && row.remaining <= floor;
      const color = row.remaining <= 0 ? 'var(--crit)' : low || row.remaining <= 20 ? 'var(--warn)' : 'var(--accent)';
      return <div key={row.kind} style={{ marginTop: 6 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', color: 'var(--text)' }}>
          {period(row)}<b>{expired ? 'Onbekend' : row.remaining.toLocaleString('nl-NL') + '%'}</b>
        </div>
        <div style={{ background: 'var(--line)', borderRadius: 3, margin: '4px 0' }}>
          <div style={{ height: 4, width: (expired ? 0 : row.remaining) + '%', background: color, borderRadius: 3 }} />
        </div>
        {row.reset && !expired && <div>Reset op {localTime(row.reset, true)}</div>}
      </div>;
    })}
    {usage.balance && <div>Extra credits · {usage.balance}</div>}
  </>;
}

/** 16-12 owner: "laat wel alle codex limieten zien en alle andere indien er zijn". One block per signed-in account. */
export function CodexUsage() {
  const [data, setData] = useState<View | null>(null);
  const [busy, setBusy] = useState(false);
  const active = useRef(false);
  const update = useCallback(async (refresh = false) => {
    if (active.current) return;
    active.current = true;
    setBusy(true);
    try { setData(await get<View>('/v2/helpers' + (refresh ? '?refresh=1' : ''))); }
    catch { setData(null); }
    finally { active.current = false; setBusy(false); }
  }, []);
  useEffect(() => {
    void update();
    const visible = () => { if (!document.hidden) void update(); };
    const id = window.setInterval(visible, 300000);
    document.addEventListener('visibilitychange', visible);
    return () => { clearInterval(id); document.removeEventListener('visibilitychange', visible); };
  }, [update]);
  const accounts = (data?.helpers ?? []).filter(a => a.state === 'verbonden' && !a.same_as);
  useEffect(() => {
    const resets = accounts.flatMap(a => a.limits?.windows ?? []).map(w => w.reset ?? Infinity).filter(t => t > Date.now() / 1000);
    const next = Math.min(...resets);
    if (!isFinite(next) || next * 1000 - Date.now() > 300000) return;
    const id = setTimeout(() => void update(true), next * 1000 - Date.now() + 1500);
    return () => clearTimeout(id);
  }, [data, update]);   // eslint-disable-line react-hooks/exhaustive-deps
  const checked = Math.max(0, ...accounts.map(a => a.limits?.checked ?? 0));

  return <section className="side-foot" aria-label="Tegoed per account" style={{ color: 'var(--muted)', maxHeight: '55vh', overflowY: 'auto' }}>
    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
      <strong style={{ color: 'var(--text)' }}>Tegoed over</strong>
      <button className="btn ghost" style={{ fontSize: 12, padding: '3px 4px' }}
        title="Limieten van alle accounts ophalen zonder modelvraag" disabled={busy} onClick={() => void update(true)}>
        {busy ? 'Ophalen…' : 'Verversen'}
      </button>
    </div>
    <div aria-live="polite">
      {!accounts.length && !busy && <div>Geen ingelogde accounts gevonden.</div>}
      {accounts.map(a => {
        const now = a.kind === 'codex' && data?.codex_now === a.id;
        return <div key={a.id} style={{ marginTop: 10, paddingTop: 8, borderTop: '1px solid var(--line)' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', color: 'var(--text)' }}>
            <span>{a.label}</span>
            {now && <span title="Night Shift gebruikt deze login nu voor Codex" style={{ fontSize: 11, color: 'var(--accent)' }}>in gebruik</span>}
          </div>
          {a.limits?.windows?.length
            ? <Bars usage={a.limits} floor={a.kind === 'codex' ? data?.switch_at ?? null : null} />
            : <div style={{ marginTop: 4 }}>{a.kind === 'api' ? `Verbruikt: ${(a.spent?.tokens ?? 0).toLocaleString('nl-NL')} tokens` : a.kind === 'codex' ? 'Limieten onbekend.' : 'Nog geen limieten bekend (verschijnen na gebruik).'}</div>}
        </div>;
      })}
      {data?.switch_at != null && accounts.some(a => a.kind === 'codex') &&
        <div style={{ marginTop: 8 }}>Codex wisselt van account bij {data.switch_at}% over.</div>}
      {checked > 0 && <div style={{ marginTop: 6 }}>Bijgewerkt om {localTime(checked)}</div>}
    </div>
  </section>;
}
