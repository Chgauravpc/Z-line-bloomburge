import { apiGet } from "./api-client";
import type { HistoryPeriod, HistoryResponse } from "./types";

export const historyRepository = {
  get: (ticker: string, period: HistoryPeriod = "1M") =>
    apiGet<HistoryResponse>(`/api/history/${encodeURIComponent(ticker)}`, { period }),
};
