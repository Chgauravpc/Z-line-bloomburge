import { apiDelete, apiGet, apiPost } from "./api-client";

/**
 * D6: the demo order blotter, server-side. Still a DEMO log, never routed anywhere -- this
 * terminal has no order endpoint and executes nothing. See order-ticket.tsx's own UI copy.
 */
export type DemoOrder = {
  id: number;
  symbol: string;
  side: "BUY" | "SELL";
  qty: number;
  orderType: "MKT" | "LMT";
  limitPrice?: number | null;
  price: number;
  createdAt: string;
};

export type DemoOrderCreate = {
  symbol: string;
  side: "BUY" | "SELL";
  qty: number;
  orderType: "MKT" | "LMT";
  limitPrice?: number;
  price: number;
};

export const demoOrdersRepository = {
  list: () => apiGet<DemoOrder[]>("/api/demo-orders"),
  record: (body: DemoOrderCreate) => apiPost<DemoOrder>("/api/demo-orders", body),
  clear: () => apiDelete<void>("/api/demo-orders"),
};
