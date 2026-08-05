import { useSyncExternalStore } from "react";

/**
 * Whether the orientation panel has been dismissed on this browser.
 *
 * Local rather than a profile field, following watchlist/positions/orders and tab-order: it is
 * a fact about this browser ("you have seen the tour here"), not about the user, and it must
 * work before a profile exists -- which is precisely when it shows.
 *
 * Dismissal is sticky. A panel that came back every load would be an advert, not an
 * introduction.
 */
const STORAGE_KEY = "zt-first-run-dismissed";

function readStored(): boolean {
  if (typeof window === "undefined") return true;
  try {
    return window.localStorage.getItem(STORAGE_KEY) === "1";
  } catch {
    // A browser with storage blocked would otherwise show the panel on every single load.
    return true;
  }
}

class FirstRunStore {
  private dismissed: boolean | null = null;
  private listeners = new Set<() => void>();

  get(): boolean {
    if (this.dismissed === null) this.dismissed = readStored();
    return this.dismissed;
  }

  dismiss(): void {
    this.dismissed = true;
    try {
      window.localStorage.setItem(STORAGE_KEY, "1");
    } catch {
      // Storage blocked: the panel still closes for this session, it just returns next load.
    }
    for (const l of this.listeners) l();
  }

  /** Used by the "show me this again" affordance on the profile page. */
  reset(): void {
    this.dismissed = false;
    try {
      window.localStorage.removeItem(STORAGE_KEY);
    } catch {
      /* nothing to undo */
    }
    for (const l of this.listeners) l();
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

export const firstRunStore = new FirstRunStore();

export function useFirstRunDismissed(): boolean {
  return useSyncExternalStore(
    (onChange) => firstRunStore.subscribe(onChange),
    () => firstRunStore.get(),
    // Server render assumes dismissed, so the panel never flashes into a hydrating page.
    () => true,
  );
}
