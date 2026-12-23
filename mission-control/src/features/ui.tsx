import type { Severity } from '../lib/types';

export const STATUS: Record<string, [string, string]> = {
  RUNNING: ['bezig', 'info'], STARTING: ['start', 'info'], STOPPED: ['gestopt', 'idle'], CANDIDATE_READY: ['kandidaat klaar', 'ok'],
  BLOCKED: ['geblokkeerd', 'warn'], ERROR: ['fout', 'critical'], LIMIT: ['limiet', 'warn'], INTERRUPTED: ['onderbroken', 'warn'],
  AWAITING_APPROVAL: ['wacht op jou', 'warn'], NOT_STARTED: ['niet gestart', 'idle'],
};

export function StatusChip({ status }: { status?: string }) {
  const [label, cls] = STATUS[status ?? ''] ?? [status?.toLowerCase() ?? 'onbekend', 'idle'];
  return <span className={'chip ' + cls}>{label}</span>;
}

export const SEV_LABEL: Record<Severity, string> = { ok: 'operationeel', info: 'opmerking', warn: 'aandacht', critical: 'kritiek' };
export function SeverityChip({ s, label }: { s: Severity; label?: string }) {
  return <span className={'chip ' + s}>{label ?? SEV_LABEL[s]}</span>;
}

export function fmtSeconds(s?: number | null) {
  if (s == null || Number.isNaN(s)) return '—';
  const v = Math.round(s); const h = Math.floor(v / 3600); const m = Math.floor((v % 3600) / 60); const sec = v % 60;
  return h ? `${h}u ${String(m).padStart(2, '0')}m` : m ? `${m}m ${String(sec).padStart(2, '0')}s` : `${sec}s`;
}
export const fmtInt = (n?: number | null) => (n == null ? '—' : n.toLocaleString('nl-NL'));
export const clock = (t?: string) => (t ? t.slice(11, 19) : '');

export function Kpi({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return <div className="card kpi"><div className="label">{label}</div><div className="value">{value}</div>{sub && <div className="sub">{sub}</div>}</div>;
}

/** Which model handles a request, in one line: the same wording as the V1.1 Modelstream header. */
export function whoLine(l: { model?: string; adaptive?: { provider?: string; adapter?: string | null; context?: number } | null; effort?: string | null } | null) {
  if (!l) return '—';
  const r = l.adaptive ?? {};
  let s = (l.model ?? '').toLowerCase() === 'codex' ? 'Codex (alleen lezen)'
    : r.provider === 'llamacpp' ? `basismodel via LoRA-server · ${r.adapter ? 'LoRA ' + r.adapter : 'geen LoRA'}` : `${l.model ?? '?'} (Ollama)`;
  if (l.effort) s += ` · denkstand ${l.effort}`;
  return s;
}
