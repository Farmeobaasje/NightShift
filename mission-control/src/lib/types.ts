export type Severity = 'ok' | 'info' | 'warn' | 'critical';

export interface RunSummary {
  source_host?: string; first_session?: string;
  repair_recheck?: boolean; open_issues?: string[]; qa_remaining?: number; can_recover_start?: boolean; empty_start?: boolean; retry_id?: string | null;
  id: string; status?: string; phase?: string; message?: string; cycle?: number; step?: number; actions_per_cycle?: number; nie_degraded?: string | null;
  project?: string; workdir?: string; direct_work?: boolean; adopted?: { at?: string; backup?: string } | null; idea?: string; started?: string; active_seconds?: number; last_good?: string; model?: string;
  session?: { number?: number; total?: number; passed?: number; criteria?: number; name?: string; stagnant?: number } | null;
  adaptive_decision?: { provider?: string; adapter?: string | null; reason?: string } | null;
  runtime_context?: number; runtime_size?: number; runtime_vram?: number;
  tokens?: { prompt?: number; output?: number; requests?: number } | null;
}

export interface Overview { service: { pid: number; version: string; uptime: number }; active: string | null; queue: { id: string; label: string; added: string }[]; runs: RunSummary[] }

export interface EvidenceRef { line?: number; event_id?: string; type?: string; cycle?: number; step?: number; t?: string }
export interface Finding { latest?: EvidenceRef | null; rule: string; area: string; area_label: string; severity: Severity; title: string; explanation: string; value?: unknown; threshold?: unknown; evidence: EvidenceRef[]; evidence_count: number; action?: string }
export interface Health { run: string; status?: string; overall: Severity; summary: string; areas: Record<string, { label: string; status: Severity; findings: number }>; findings: Finding[]; note: string }

export interface TraceAction { kind?: string; path?: string; ok?: boolean; reasoning?: string; result?: string; seconds?: number; edit?: boolean }
export interface TraceRequest { id: string; cycle: number; step?: number; purpose?: string; model?: string; adapter?: string | null; route_reason?: string; prompt_tokens?: number; output_tokens?: number; thinking_chars?: number; seconds?: number; tokens_per_second?: number; action?: TraceAction | null; feedback: string[] }
export interface TraceCycle {
  cycle: number; session?: string; seconds?: number; commit?: string | null; changed: string[]; screenshots: string[];
  workorder?: { ok?: boolean; seconds?: number; summary?: string; steps: string[]; adapter?: string; adapter_why?: string; files: string[] } | null;
  criteria?: { passed?: number; total?: number; failing: string[] } | null; qa?: { ok?: boolean } | null;
  requests: TraceRequest[]; feedback: { step?: number; message?: string }[];
  summary: { requests: number; edits: number; discarded: number; output_tokens: number; kept: boolean };
}
export interface Trace { run: string; cycles: TraceCycle[]; feedback: { id: string; label: string; text: string; cycle?: number; step?: number; state: string; closed: boolean }[] }

export interface ModelsReport {
  models: { model: string; requests: number; prompt_tokens: number; output_tokens: number; thinking_chars: number; seconds: number; avg_tps: number | null }[];
  cycles: { cycle: number; wall: number | null; model: number; tools: number; workorder: number; other: number | null; discarded: number; requests: number }[];
  note: string;
}

export interface Live {
  active?: boolean; phase?: string; purpose?: string; request_started?: string; thinking?: string; content?: string; chunks?: number; tps?: number | null;
  elapsed?: number; model?: string; effort?: string | null; waiting_for_first_token?: boolean;
  adaptive?: { provider?: string; adapter?: string | null; reason?: string; context?: number } | null;
}
export type LiveMsg = { kind: 'reset'; live: Live } | { kind: 'delta'; thinking?: string; content?: string; meta: Live };

export interface SideCard { id: string; session: string; name: string; goal: string; criteria: string[]; waiting: boolean; tests: { file: string; find: string; replace: string; why: string }[] }
export interface ChatRow { side?: SideCard; side_done?: string; t: string; role: 'owner' | 'nightshift' | 'codex'; text: string; kind?: string; feedback?: string; image?: string; suggest?: string; failed?: boolean; seconds?: number }
export interface RunEvent { _line: number; type: string; t?: string; cycle?: number; step?: number; [k: string]: unknown }
