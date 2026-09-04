import { apiGet, apiPost, apiPut } from "./api-client";
import type { MeResponse } from "./types";

/**
 * `inviteCode` is optional here and required by the server in the common case, which is the
 * awkward-looking part and is correct.
 *
 * `ZLCG_REGISTRATION_MODE` defaults to `invite` (AC5), so `POST /api/auth/register` refuses with
 * 400 "an invite code is required to register" without one -- EXCEPT for the very first account
 * on an empty database, which is exempt by the virgin-database rule and becomes admin. The
 * browser cannot tell which case it is in: no endpoint reports the registration mode, and adding
 * one would publish a deployment setting to anonymous callers for no gain. So the field is always
 * offered on the register form and the server decides, which also means a deployment running in
 * `open` mode simply ignores it.
 *
 * Until this existed the field was absent from the frontend entirely, so after the first account
 * the register form could not succeed at all and there was nowhere to type a code.
 */
export type Credentials = { username: string; password: string; inviteCode?: string };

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

  // U4. `forgotPassword` resolves the same way for a known and an unknown address -- the
  // server refuses to distinguish them, so the UI must not imply it can either.
  forgotPassword: (email: string) =>
    apiPost<{ ok: boolean; detail: string }>("/api/auth/forgot-password", { email }),
  /**
   * `encryptedMessagesLost` is always true and is not a failure -- see the server route. A reset
   * by emailed code means the browser never held the old password, so the Olm pickle key cannot be
   * re-wrapped and this account's message history is gone on every device (AUTH4). The screen that
   * calls this must say so.
   */
  resetPassword: (body: { email: string; code: string; newPassword: string }) =>
    apiPost<{ ok: boolean; encryptedMessagesLost?: boolean }>("/api/auth/reset-password", body),
  setEmail: (body: { email: string; currentPassword: string }) =>
    apiPut<{ ok: boolean }>("/api/auth/email", body),
  /**
   * Unlike resetPassword (the forgotten-password path), the caller supplies BOTH passwords --
   * which is exactly what lets the UI re-wrap the local Olm identity afterwards instead of
   * abandoning it (see profile.tsx's ChangePassword). `otherSessionsRevoked` can read false on
   * a provider hiccup; the password change itself still succeeded either way.
   */
  changePassword: (body: { currentPassword: string; newPassword: string }) =>
    apiPost<{ ok: boolean; otherSessionsRevoked: boolean }>("/api/auth/password", body),
};
