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

type UnauthorizedHandler = () => void;
let onUnauthorized: UnauthorizedHandler | null = null;

/**
 * Registered once, by session-auth.ts. A single callback rather than an event target -- there is
 * exactly one subscriber, and this file has no business knowing what session-auth does with it
 * (importing it here would also make this the wrong direction: session-auth already depends on
 * this module for `ApiError`, not the other way round).
 */
export function setUnauthorizedHandler(handler: UnauthorizedHandler): void {
  onUnauthorized = handler;
}

async function handle<T>(res: Response): Promise<T> {
  if (!res.ok) {
    if (res.status === 401) onUnauthorized?.();
    throw new ApiError(res.status, await parseErrorMessage(res), retryAfterOf(res));
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/**
 * Where the API lives, for the deployments where it is NOT the origin serving this page.
 *
 * Empty by default, and that default is the supported shape: `uvicorn server.main:app` serves
 * the built client itself (server/spa.py), so every path stays relative, the session cookie is
 * first-party, and there is no CORS anywhere. Setting this changes nothing about that
 * deployment -- it is only read when a value is actually present.
 *
 * Baked in at BUILD time, not read at runtime. Vite substitutes `import.meta.env` literals
 * during the build, so a static host cannot change this after the fact: the value has to be
 * set wherever the build runs (on Vercel, a project environment variable, then redeploy).
 *
 * Three things have to line up for a cross-origin deployment to work, and the browser fails
 * each one differently:
 *  - The backend must send CORS headers naming this exact frontend origin, with credentials
 *    allowed (ZLCG_CORS_ALLOWED_ORIGINS).
 *  - Its session cookie must be `SameSite=None; Secure`, or the browser accepts the login
 *    response and then silently declines to send the cookie back.
 *  - Both ends must be HTTPS. A page served over TLS cannot call `http://`, and the request
 *    is blocked as mixed content before it reaches the network -- which also rules out a bare
 *    IP, since a certificate cannot be issued for one.
 */
const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/+$/, "");

/** Absolute when a base is configured, otherwise the path untouched (same-origin). */
export function apiUrl(path: string): string {
  return API_BASE ? `${API_BASE}${path}` : path;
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
  return fetch(apiUrl(withParams(path, params)), { credentials: "include" }).then((r) =>
    handle<T>(r),
  );
}

/**
 * Like `apiGet`, but also surfaces one response header -- `apiGet` alone discards every header
 * on every endpoint. First needed by I10 (`X-As-Of` on `/api/universe`, set server-side but
 * never read client-side until now). Headers are readable off `Response` before the body is
 * consumed, so this reuses `handle<T>()` unchanged rather than duplicating its error/401 logic.
 */
export async function apiGetWithHeader<T>(
  path: string,
  header: string,
): Promise<{ data: T; header: string | null }> {
  const res = await fetch(apiUrl(path), { credentials: "include" });
  const value = res.headers.get(header);
  const data = await handle<T>(res);
  return { data, header: value && value.length > 0 ? value : null };
}

export function apiPost<T>(path: string, body?: unknown): Promise<T> {
  return fetch(apiUrl(path), {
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
  return fetch(apiUrl(path), {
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
  return fetch(apiUrl(path), {
    method: "DELETE",
    credentials: "include",
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  }).then((r) => handle<T>(r));
}

/**
 * GET an endpoint whose response is a FILE (Content-Disposition: attachment), not JSON --
 * the compliance export and anything else that hands back a document rather than data.
 *
 * Cannot reuse apiGet(): its handle() calls res.json() unconditionally on success, which would
 * throw trying to parse a CSV body. A failed request still comes back as JSON, though (FastAPI's
 * own HTTPException shape), so the ERROR path below deliberately mirrors handle()'s.
 */
export async function apiDownload(
  path: string,
  params?: Record<string, string | number | undefined>,
): Promise<{ blob: Blob; filename: string }> {
  const res = await fetch(apiUrl(withParams(path, params)), { credentials: "include" });
  if (!res.ok) {
    if (res.status === 401) onUnauthorized?.();
    throw new ApiError(res.status, await parseErrorMessage(res), retryAfterOf(res));
  }
  // The server names the file (zlcg-ai-audit-<subject>-<date>.csv) so the download keeps that
  // name rather than whatever the browser would default to from the URL alone.
  const disposition = res.headers.get("Content-Disposition") ?? "";
  const match = /filename="([^"]+)"/.exec(disposition);
  return { blob: await res.blob(), filename: match?.[1] ?? "export.csv" };
}

export function wsUrl(path: string): string {
  if (typeof window === "undefined") return path;
  // Derived from the SAME base as every fetch, so a cross-origin deployment cannot end up
  // with its REST calls reaching the backend while the quote stream still dials the CDN --
  // which would show a working grid that never ticks, with nothing on screen to explain it.
  if (API_BASE) return `${API_BASE.replace(/^http/, "ws")}${path}`;
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}${path}`;
}
