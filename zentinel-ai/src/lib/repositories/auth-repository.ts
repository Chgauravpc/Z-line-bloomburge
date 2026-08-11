import { apiGet, apiPost } from "./api-client";
import type { MeResponse } from "./types";

export type Credentials = { username: string; password: string };

export const authRepository = {
  register: (creds: Credentials) => apiPost<MeResponse>("/api/auth/register", creds),
  login: (creds: Credentials) => apiPost<MeResponse>("/api/auth/login", creds),
  logout: () => apiPost<{ ok: boolean }>("/api/auth/logout"),
  me: () => apiGet<MeResponse>("/api/auth/me"),
  /**
   * AUTH12. Rotates the access-token cookie from the refresh cookie, server-side.
   *
   * There is no token here to inspect and no expiry to read -- both cookies are HttpOnly, which
   * is the point -- so this is never called on a timer. It is called when something has already
   * told us the access token is done: a socket closing with 4402/4401, or a 401 from an ordinary
   * request. Returns nothing; the new cookies are the effect.
   */
  refresh: () => apiPost<void>("/api/auth/refresh"),
};
