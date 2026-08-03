import { apiGet, apiPost } from "./api-client";
import type { ClaimResponse, IdentityResponse, PublishKeysRequest } from "./types";

export const keysRepository = {
  publish: (body: PublishKeysRequest) => apiPost<{ ok: boolean }>("/api/keys/publish", body),
  count: () => apiGet<{ unclaimed: number }>("/api/keys/count"),
  claim: (username: string) =>
    apiGet<ClaimResponse>(`/api/keys/claim/${encodeURIComponent(username)}`),
  // Read-only -- unlike claim(), never consumes a one-time key. Used to fetch a contact's
  // identity keys for a fingerprint comparison (tracker D3).
  identity: (username: string) =>
    apiGet<IdentityResponse>(`/api/keys/identity/${encodeURIComponent(username)}`),
};
