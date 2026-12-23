// Types for project / run setup, LoRA and settings (backend: nightshift_v2ops.py).
export interface SessionDef { tool_plan?: {server:string;tool:string;use:string}[]; id: string; name: string; goal?: string; criteria: string[]; kind?: 'delivery' | 'diagnostic'; approval?: boolean; acceptance?: boolean; visual_workflow?: string | null; references?: unknown[]; files?: string[]; context?: string[]; max_lines?: number }
export interface Draft {
  direct_work: boolean; compact_output: boolean; mcp: Record<string, string[]>; goal: string; bootstrap: { name: string; path: string } | null; sessions: SessionDef[];
  model: string; num_ctx: number | string; actions: number | string; packages: string; allow_model_packages: boolean; auto_compact: number | string;
  allow_commands: boolean; command_network: boolean; allow_fetch: boolean; hours: number | string; cycles: number | string; project: string; routes: string;
  preset: string; profile_overrides: Record<string, unknown>; plugins: boolean; think: boolean; visual_review: boolean;
  models: { reviewer: string; escalation: string; escalation_after: number | string; escalation_cycles: number; vision: string };
  codex: { enabled: boolean; max_runs: number | string; timeout_min: number; proactive: boolean; workorder: boolean; workorder_max: number | string; command?: string; repair?: 'advies' | 'projectmap' | 'volledig'; writer?: 'lokaal' | 'hulp'; helpers?: string[]; workorder_reuse?: boolean };
  perf: { auto_ctx: boolean }; night_mode?: boolean; night_hours?: number | string; auto_resume?: boolean; park_cycles?: number | string; api_enabled?: boolean; api_port?: number | string;
}
export interface CheckResult { structure?: {create:boolean;files:string[];profile:string} | null; ok: boolean; errors: string[]; plan: string[]; active?: string | null; ollama?: { ok: boolean; error?: string } }
export interface OllamaModel { name: string; size?: number; family?: string; parameters?: string; vision?: boolean }
export interface Preset { name: string; label: string; description: string; scaffold: boolean; routes: string[] }
export interface FsList { path: string; parent: string | null; dirs: string[]; project_marks?: string[]; files?: string[]; entries?: { path: string; name: string; kind: 'dir' | 'file' | 'drive'; size: number | null; mtime: number | null }[] }
export interface Bootstrap { path: string; name: string; variants?: string[]; sessions?: number; description?: string; error?: string; fresh?: boolean; origin?: 'release' | 'eigen' | 'geïmporteerd'; group?: 'eigen' | 'voorbeeld' | 'project'; added?: number; hours?: number; preset?: string; codex?: boolean; steps?: BootStep[] }
export interface BootStep { name: string; criteria: number; approval: boolean }
export interface BootCheck { ok: boolean; errors: string[]; warnings: string[]; notes: string[]; name?: string; description?: string; hours?: number; preset?: string; variants?: string[]; steps?: BootStep[] }
export interface LoraFit { model: string; relation: 'trained' | 'derived'; why?: string; check?: 'ok' | 'failed' | null; check_text?: string | null }
export interface NeedsModel { base: { id: string; found: boolean; gated?: boolean; parameters?: number | null } | null; installed: LoraFit[]; options: { id: string; file: string; quant: string; size: number; estimated: boolean; exact: boolean; fit: Fit; downloads: number }[]; too_large: number | null }
export interface LoraCard { category: string | null; does: string; use_when: string; avoid: string; keywords: string[]; at: string }
export interface Lora { id: string; profile?: LoraCard | null; fits?: LoraFit[] | null; name: string; repo: string; path: string; size_mib: number; enabled: boolean; format: string; tasks: string; describe: string; specialisms?: Specialism[]; license?: string | null; used?: Usage | null; load_check?: string | null; status: string; ok: boolean }
export interface LoraState { items: Lora[]; mode: 'manual' | 'automatic'; active: string[]; runtime: { executable?: string; model_path?: string; adapter_path?: string; context?: number; mode?: string }; decisions: { run: string; at: string; reason: string; adapter?: string | null }[] }
export interface Job { id: string; kind: string; state: 'running' | 'done' | 'failed'; progress: string; error?: string | null; result?: unknown; label?: string; cancellable?: boolean; log?: string[] }
export interface Specialism { key: string; label: string; does: string }
export interface Usage { runs: number; requests: number; gen_tps: number | null; invalid_rate: number | null }
export interface CardText { summary?: string; does?: string; results?: string; limits?: string; training?: string; usage?: string }
export interface HubInfo { id: string; name: string; author: string; downloads: number; likes: number; updated: string; gated: boolean; specialisms: Specialism[]; does: string | null; summary?: string | null; original?: string | null; has_results: boolean; license?: string | null; datasets: string[]; base_models: string[] }
export type Match = 'yes' | 'no' | 'unknown';
export interface HubResult extends HubInfo { lora: boolean; gguf: boolean; ready: boolean; convertible: boolean; base_match: Match; fits?: LoraFit[] }
export interface Fit { level: 'gpu' | 'partial' | 'no' | 'unknown'; text: string; pct?: number }
export interface Hardware { gpu?: string | null; vram: number; ram: number; disk_free: number; models_dir: string }
export interface ModelResult extends HubInfo { parameters?: number | null; architecture?: string | null; context?: number | null; versions: number; vision?: boolean; best: { quant: string; size: number; estimated?: boolean; fit: Fit } | null; fit: Fit }
export interface ModelFile { name: string; quant: string; size: number; fit: Fit; tag: string; installed: boolean }
export interface ModelRepo extends HubInfo { revision: string; card: CardText; files: ModelFile[]; recommended?: string | null; why?: string | null; parameters?: number | null; architecture?: string | null; context?: number | null; vision: boolean; other: { id: string; downloads: number; quant: string; size: number }[]; hardware: Hardware }
export interface ModelStep { key: string; label: string; ok: boolean | null; detail: string; seconds: number }
export interface ModelProfile { verdict: 'ok' | 'warn' | 'failed'; when: string; digest?: string | null; capabilities: Record<string, boolean | null>; performance: { load_seconds?: number; gen_tps?: number | null; schema?: string; edits?: string; anchor_edits?: string; gpu_pct?: number }; preflight: Record<string, unknown>; execution: { think: boolean; num_ctx?: number | null; edit_format?: 'text' | 'anchors' }; recovery: Record<string, unknown>; stops: string[]; repair: { remove_stops: string[] } | null; issues: string[]; steps: ModelStep[] }
export interface LocalModel { profile?: ModelProfile | null; repaired_from?: string | null; name: string; size: number; family?: string; parameters?: string; quant?: string; capabilities: string[]; enabled: boolean; specialism: string; guessed: boolean; does?: string | null; check?: 'ok' | 'failed' | null; check_text?: string | null; repo?: string | null; fit: Fit; main: boolean; builds: boolean; loras?: { label: string; relation: 'trained' | 'derived'; check?: 'ok' | 'failed' | null; enabled: boolean }[]; used?: Usage | null }
export interface ModelRoute { key: string; label: string; target: string; choice: string; now?: string | null; missing?: string | null; off?: string | null }
export interface ModelState { models: LocalModel[]; error?: string | null; hardware: Hardware; routes: ModelRoute[]; adapters: string[]; specialisms: { key: string; label: string }[] }
export interface HubFile { name: string; size: number; action: 'gguf' | 'convert' | 'no'; note: string; installed: boolean }
export interface HubRepo extends HubInfo { revision: string; card: CardText; tech: { rank?: number; alpha?: number; targets?: number | null }; base: string; base_match: Match; model?: NeedsModel | null; recommended?: string | null; files: HubFile[] }
export interface McpCheck { state: 'ok' | 'warn' | 'failed'; message: string; at: string; seconds: number; available: string[]; missing: string[] }
export interface McpCard { phase?: string | null; does?: string; use_when?: string; avoid?: string; keywords?: string[]; tools?: string[]; by: 'night shift' | 'codex' | 'eigenaar' }
export interface McpServer { name: string; package?: string | null; version?: string | null; tools: string[]; command: string[]; check?: McpCheck | null; card?: McpCard | null; registry?: string | null }
export interface McpCatalogItem { key: string; title: string; description: string; version: string; tools: string[]; state: 'missing' | 'installed' | 'name_taken'; installed_version?: string | null; card?: McpCard | null; needs?: { text: string; ok: boolean }[]; note?: string | null }
export interface McpState { catalog: McpCatalogItem[]; servers: McpServer[]; phases?: Record<string, string>; unfiled?: number }
export interface McpTool { name: string; description: string; advised?: boolean; read_only?: boolean | null }
export interface McpNeed { id: string; label: string; kind: 'secret' | 'value'; required: boolean; name: string }
export interface McpFound { exact?: boolean; name: string; title: string; description: string; version: string; publisher: string; repo: string | null; updated: string; installable: boolean; why: string; kind: 'npm' | 'pypi' | null; package: string | null; package_version: string | null; installed?: string | null; needs: McpNeed[] }
export interface McpDetail extends McpFound { downloads: number | null; license: string | null; stars: number | null; scripts?: string[] }
export interface HelperRow { id: string; label: string; cost: string; enabled: boolean; runnable: boolean; removable?: boolean; kind?: string; same_as?: string; statusline?: boolean; key_hint?: string; spent?: { tokens: number; cost: number; requests: number };
  api?: { base_url: string; model: string; max_tokens_run: number; max_cost?: number | null; price_in?: number | null; price_out?: number | null }; state: string; note?: string; account?: { email?: string; plan?: string; workspace?: string; until?: string; tier?: string; expired?: boolean };
  limits?: { windows: { kind: string; remaining: number; minutes?: number | null; reset?: number | null; label?: string }[]; balance?: string | null; source?: string; blocked?: boolean; checked?: number } | null }
export interface Settings {
  taal?: { model: 'en' | 'nl'; opdracht: boolean; scherm: 'en' | 'nl' };
  nie?: 'uit' | 'meekijken' | 'helpen';
  codex_models: { primary: string; fallback: string; economy?: boolean; reserve?: number }; codex_choices: string[];
  auto_resume: boolean; quick_check?: boolean; api_enabled: boolean; api_port: number | string; home: string;
  codex: Draft['codex'] & { found?: string | null }; health_thresholds: Record<string, number>; health_defaults: Record<string, number>; helpers?: HelperRow[];
}
export interface SessionView { id: string; name: string; status: string; goal?: string; criteria?: string[]; passed?: number; total?: number }
