import { apiGet, apiPost } from "./api-client";
import type { MeResponse } from "./types";

export type Credentials = { username: string; password: string };

export const authRepository = {
  register: (creds: Credentials) => apiPost<MeResponse>("/api/auth/register", creds),
  login: (creds: Credentials) => apiPost<MeResponse>("/api/auth/login", creds),
  logout: () => apiPost<{ ok: boolean }>("/api/auth/logout"),
  me: () => apiGet<MeResponse>("/api/auth/me"),
};
