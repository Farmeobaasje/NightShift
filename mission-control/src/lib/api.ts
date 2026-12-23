// Same-origin API client. The session cookie is HttpOnly (set by /auth); POSTs carry the CSRF token from /v2/session.
let csrf: string | null = null;

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function session(): Promise<string> {
  if (csrf) return csrf;
  const r = await fetch('/v2/session', { credentials: 'same-origin' });
  if (!r.ok) throw new ApiError(r.status, r.status === 401 ? 'Niet aangemeld — open NightShift via de launcher.' : `Sessie: ${r.status}`);
  csrf = (await r.json()).csrf as string;
  return csrf;
}

export async function get<T>(path: string): Promise<T> {
  const r = await fetch(path, { credentials: 'same-origin' });
  if (!r.ok) throw new ApiError(r.status, (await r.json().catch(() => ({}))).error ?? `${r.status}`);
  return r.json() as Promise<T>;
}

export async function post<T>(path: string, body: unknown): Promise<T> {
  const token = await session();
  const r = await fetch(path, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRF': token }, body: JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(r.status, data.error ?? `${r.status}`);
  return data as T;
}

/** For the moment the window closes: the request is still sent after the page is gone (needs the CSRF token already fetched). */
export function postOnClose(path: string, body: unknown): void {
  if (!csrf) return;
  void fetch(path, { method: 'POST', keepalive: true, credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRF': csrf }, body: JSON.stringify(body) }).catch(() => undefined);
}

export const fileUrl = (run: string, rel: string) => `/v2/runs/${run}/file?path=${encodeURIComponent(rel)}`;

export { session as ensureSession };
