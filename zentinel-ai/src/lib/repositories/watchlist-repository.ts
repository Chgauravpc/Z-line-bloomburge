import { apiDelete, apiGet, apiPost } from "./api-client";

/**
 * D6: the watchlist, server-side. A plain set of symbols -- no custody implications, the
 * cleanest of the three D6 stores to move server-side.
 */
export const watchlistRepository = {
  list: () => apiGet<string[]>("/api/watchlist"),
  add: (symbol: string) => apiPost<void>("/api/watchlist", { symbol }),
  remove: (symbol: string) => apiDelete<void>(`/api/watchlist/${encodeURIComponent(symbol)}`),
};
