export class ApiError extends Error {
  status: number;
  /** Seconds from the Retry-After header, when the server sent one. Null otherwise. */
  retryAfterSec: number | null;
  constructor(status: number, message: string, retryAfterSec: number | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.retryAfterSec = retryAfterSec;
  }
}

function retryAfterOf(res: Response): number | null {
  const raw = res.headers.get("Retry-After");
  if (raw === null) return null;
  const n = Number(raw);
  return Number.isFinite(n) && n >= 0 ? n : null;
}

async function parseErrorMessage(res: Response): Promise<string> {
  try {
    const body = await res.clone().json();
    if (typeof body?.detail === "string") return body.detail;
    if (typeof body?.message === "string") return body.message;
    return JSON.stringify(body);
  } catch {
    try {
      return await res.text();
    } catch {
      return res.statusText;
    }
  }
}

async function handle<T>(res: Response): Promise<T> {
  if (!res.ok) {
    throw new ApiError(res.status, await parseErrorMessage(res), retryAfterOf(res));
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

function withParams(path: string, params?: Record<string, string | number | undefined>): string {
  if (!params) return path;
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined) qs.set(k, String(v));
  }
  const s = qs.toString();
  return s ? `${path}?${s}` : path;
}

export function apiGet<T>(
  path: string,
  params?: Record<string, string | number | undefined>,
): Promise<T> {
  return fetch(withParams(path, params), { credentials: "include" }).then((r) => handle<T>(r));
}

export function apiPost<T>(path: string, body?: unknown): Promise<T> {
  return fetch(path, {
    method: "POST",
    credentials: "include",
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  }).then((r) => handle<T>(r));
}

/**
 * PUT, for endpoints that REPLACE a resource rather than append to it.
 *
 * `/api/profile` is the first: sending a partial profile has to clear the fields it omits, or
 * unsetting a role would be impossible. Worth having as its own verb rather than folding into
 * `apiPost`, since the difference between "replace this" and "add this" is exactly what a reader
 * of the call site needs to know.
 */
export function apiPut<T>(path: string, body?: unknown): Promise<T> {
  return fetch(path, {
    method: "PUT",
    credentials: "include",
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  }).then((r) => handle<T>(r));
}

/**
 * DELETE. First needed by D6 (watchlist/positions/demo-orders removal) -- everything before
 * it only ever added or replaced a resource, never removed one outright.
 */
export function apiDelete<T = void>(path: string, body?: unknown): Promise<T> {
  return fetch(path, {
    method: "DELETE",
    credentials: "include",
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  }).then((r) => handle<T>(r));
}

export function wsUrl(path: string): string {
  if (typeof window === "undefined") return path;
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}${path}`;
}
