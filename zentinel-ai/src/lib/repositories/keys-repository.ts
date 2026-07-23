import { apiGet, apiPost } from "./api-client";
import type { ClaimResponse, PublishKeysRequest } from "./types";

export const keysRepository = {
  publish: (body: PublishKeysRequest) => apiPost<{ ok: boolean }>("/api/keys/publish", body),
  count: () => apiGet<{ unclaimed: number }>("/api/keys/count"),
  claim: (username: string) =>
    apiGet<ClaimResponse>(`/api/keys/claim/${encodeURIComponent(username)}`),
};
