import { useSyncExternalStore } from "react";

const STORAGE_KEY = "zt-watchlist";

function readStored(): Set<string> {
  if (typeof window === "undefined") return new Set();
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    return raw ? new Set(JSON.parse(raw) as string[]) : new Set();
  } catch {
    return new Set();
  }
}

class WatchlistStore {
  private symbols = readStored();
  private listeners = new Set<() => void>();
  private snapshot: string[] = [...this.symbols];

  private persist() {
    this.snapshot = [...this.symbols];
    if (typeof window !== "undefined") {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(this.snapshot));
    }
    for (const l of this.listeners) l();
  }

  has(symbol: string) {
    return this.symbols.has(symbol);
  }

  toggle(symbol: string) {
    if (this.symbols.has(symbol)) this.symbols.delete(symbol);
    else this.symbols.add(symbol);
    this.persist();
  }

  list(): string[] {
    return this.snapshot;
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

export const watchlistStore = new WatchlistStore();

export function useWatchlist(): string[] {
  return useSyncExternalStore(
    (onChange) => watchlistStore.subscribe(onChange),
    () => watchlistStore.list(),
    () => [],
  );
}
