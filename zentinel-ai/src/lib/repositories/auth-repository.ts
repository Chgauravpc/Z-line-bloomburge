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

  // U4. `forgotPassword` resolves the same way for a known and an unknown address -- the
  // server refuses to distinguish them, so the UI must not imply it can either.
  forgotPassword: (email: string) =>
    apiPost<{ ok: boolean; detail: string }>("/api/auth/forgot-password", { email }),
  resetPassword: (body: { email: string; code: string; newPassword: string }) =>
    apiPost<{ ok: boolean }>("/api/auth/reset-password", body),
  setEmail: (body: { email: string; currentPassword: string }) =>
    apiPut<{ ok: boolean }>("/api/auth/email", body),
};
