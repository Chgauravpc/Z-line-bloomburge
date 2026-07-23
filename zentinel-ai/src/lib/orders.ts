import { useSyncExternalStore } from "react";

/**
 * A local log of demo tickets the user has submitted.
 *
 * The blotter used to render a fixed list of invented fills (O-8821 "Filled", …) for an
 * account that had never placed anything. This terminal executes nothing -- there is no
 * broker and no order endpoint -- so the honest blotter is the user's own demo tickets:
 * empty until they submit one, then a record of exactly what they entered, marked as the
 * demo entries they are. Nothing here is routed anywhere; see order-ticket.tsx.
 */

export type DemoOrder = {
  id: string;
  symbol: string;
  side: "BUY" | "SELL";
  qty: number;
  type: "MKT" | "LMT";
  limit?: number;
  price: number; // the live mark at submission, recorded for reference
  time: string; // ISO
};

const STORAGE_KEY = "zt-demo-orders";
const MAX = 100;

function readStored(): DemoOrder[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    const parsed = raw ? (JSON.parse(raw) as DemoOrder[]) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

class OrdersStore {
  private items = readStored();
  private listeners = new Set<() => void>();
  private snapshot: DemoOrder[] = this.items;

  private persist() {
    this.snapshot = [...this.items];
    if (typeof window !== "undefined") {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(this.snapshot));
    }
    for (const l of this.listeners) l();
  }

  record(order: Omit<DemoOrder, "id" | "time">) {
    const entry: DemoOrder = {
      ...order,
      id: `D-${Date.now()}`,
      time: new Date().toISOString(),
    };
    this.items = [entry, ...this.items].slice(0, MAX);
    this.persist();
  }

  clear() {
    this.items = [];
    this.persist();
  }

  list(): DemoOrder[] {
    return this.snapshot;
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

export const ordersStore = new OrdersStore();

export function useDemoOrders(): DemoOrder[] {
  return useSyncExternalStore(
    (onChange) => ordersStore.subscribe(onChange),
    () => ordersStore.list(),
    () => [],
  );
}
