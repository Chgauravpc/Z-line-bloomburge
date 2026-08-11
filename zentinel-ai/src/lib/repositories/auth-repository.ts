import { apiGet, apiPost, apiPut } from "./api-client";
import type { MeResponse } from "./types";

export type Credentials = { username: string; password: string };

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
