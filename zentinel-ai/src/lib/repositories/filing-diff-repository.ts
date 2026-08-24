import { apiGet } from "./api-client";
import type { FilingDiffResponse } from "./types";

export const filingDiffRepository = {
  get: (ticker: string, form: string) =>
    apiGet<FilingDiffResponse>(`/api/sec/${encodeURIComponent(ticker)}/diff`, { form }),
};
