import { useSyncExternalStore } from "react";

/**
 * The user's own positions, kept in this browser.
 *
 * The portfolio tab used to show a fixed six-holding, $479K book that every account -- even
 * one registered seconds ago -- opened to. There is no positions backend to fetch a real
 * book from, so the honest version is this: a book the user builds themselves, stored
 * locally the same way the watchlist is, empty until they add something. Every price and
 * P/L on the page is then that real book valued against the live feed.
 *
 * Local, not server-side, on purpose: these are the user's notes to themselves, not orders
 * anyone executed. Clearing site data clears them, which is the correct mental model for a
 * demo terminal that holds no custody.
 */

export type Position = {
  id: string;
  symbol: string;
  shares: number;
  avgCost: number;
};

const STORAGE_KEY = "zt-positions";

function readStored(): Position[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    const parsed = raw ? (JSON.parse(raw) as Position[]) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

class PositionsStore {
  private items = readStored();
  private listeners = new Set<() => void>();
  private snapshot: Position[] = this.items;

  private persist() {
    this.snapshot = [...this.items];
    if (typeof window !== "undefined") {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(this.snapshot));
    }
    for (const l of this.listeners) l();
  }

  add(symbol: string, shares: number, avgCost: number) {
    const sym = symbol.trim().toUpperCase();
    if (!sym || !(shares > 0) || !(avgCost > 0)) return;
    // Adding a symbol already held averages into the existing lot rather than duplicating it.
    const existing = this.items.find((p) => p.symbol === sym);
    if (existing) {
      const totalShares = existing.shares + shares;
      existing.avgCost = (existing.avgCost * existing.shares + avgCost * shares) / totalShares;
      existing.shares = totalShares;
    } else {
      this.items = [...this.items, { id: `${sym}-${Date.now()}`, symbol: sym, shares, avgCost }];
    }
    this.persist();
  }

  remove(id: string) {
    this.items = this.items.filter((p) => p.id !== id);
    this.persist();
  }

  list(): Position[] {
    return this.snapshot;
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

export const positionsStore = new PositionsStore();

export function usePositions(): Position[] {
  return useSyncExternalStore(
    (onChange) => positionsStore.subscribe(onChange),
    () => positionsStore.list(),
    () => [],
  );
}
