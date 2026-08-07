import { apiDelete, apiGet, apiPost } from "./api-client";

/**
 * D6: the user's own position notes, server-side. Still "notes to self," not a real
 * holding or execution record -- only the storage location changed (see positions.ts).
 *
 * `id` is now a server-generated number, not the client-generated `${symbol}-${Date.now()}`
 * string the old localStorage version used -- the server is the one source of truth for
 * identity now, so there's nothing left for the client to invent.
 */
export type Position = {
  id: number;
  symbol: string;
  shares: number;
  avgCost: number;
};

export type PositionAddRequest = {
  symbol: string;
  shares: number;
  avgCost: number;
};

export const positionsRepository = {
  list: () => apiGet<Position[]>("/api/positions"),
  add: (body: PositionAddRequest) => apiPost<Position>("/api/positions", body),
  remove: (id: number) => apiDelete<void>(`/api/positions/${id}`),
};
