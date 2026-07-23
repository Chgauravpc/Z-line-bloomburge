import { apiGet } from "./api-client";
import type { SecResponse } from "./types";

export const secRepository = {
  get: (ticker: string) => apiGet<SecResponse>(`/api/sec/${encodeURIComponent(ticker)}`),
};
