import { apiGet } from "./api-client";
import type { MarketState } from "./types";

export const marketStateRepository = {
  get: () => apiGet<MarketState>("/api/market-state"),
};
