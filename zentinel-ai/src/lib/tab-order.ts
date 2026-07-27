import { useSyncExternalStore } from "react";

/**
 * "Show me the default tab order" -- the one click back from a personalised strip.
 *
 * Local rather than a profile field, following watchlist/positions/orders. Two reasons: it is a
 * view preference rather than a fact about the user, and putting it in `localStorage` means it
 * works for an anonymous visitor too, who has no profile to store it in.
 *
 * It persists, which is the point. A reset that lasted until the next page load would be a
 * button that appears to work and does not -- and the whole rule for this feature is that the
 * user can always get back to the terminal everyone else sees.
 */
const STORAGE_KEY = "zt-default-tab-order";

function readStored(): boolean {
  if (typeof window === "undefined") return false;
  try {
    return window.localStorage.getItem(STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

class TabOrderStore {
  private useDefault = readStored();
  private listeners = new Set<() => void>();

  private persist() {
    if (typeof window !== "undefined") {
      try {
        window.localStorage.setItem(STORAGE_KEY, this.useDefault ? "1" : "0");
      } catch {
        // A blocked or full localStorage must not take the tab strip down with it.
      }
    }
    for (const l of this.listeners) l();
  }

  get(): boolean {
    return this.useDefault;
  }

  set(useDefault: boolean) {
    this.useDefault = useDefault;
    this.persist();
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };
}

export const tabOrderStore = new TabOrderStore();

export function usePrefersDefaultTabOrder(): boolean {
  return useSyncExternalStore(
    tabOrderStore.subscribe,
    () => tabOrderStore.get(),
    () => false,
  );
}
