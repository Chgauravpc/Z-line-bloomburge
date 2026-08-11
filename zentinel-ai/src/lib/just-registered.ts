import { useSyncExternalStore } from "react";

/**
 * Whether the account was created in THIS page session.
 *
 * It exists so `/profile` can present itself as the last step of signing up -- an explicit
 * "Continue to terminal" -- rather than as the settings page a brand-new user was silently
 * dropped into with no way out but the tab strip.
 *
 * In memory on purpose, and this is the one decision here worth not "fixing" later: unlike
 * `first-run.ts` there is no `localStorage`, because this is a fact about the current
 * navigation, not about the browser. Persisted, it would greet someone opening their own
 * settings a week later with a finish-signing-up button, which is the interface asserting a
 * state that is not true. Losing it on reload is the correct behaviour, not a gap -- a reload
 * mid-signup lands on an ordinary profile page, which is exactly what it then is.
 */
class JustRegisteredStore {
  private value = false;
  private listeners = new Set<() => void>();

  get(): boolean {
    return this.value;
  }

  set(next: boolean): void {
    if (this.value === next) return;
    this.value = next;
    for (const l of this.listeners) l();
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }
}

export const justRegisteredStore = new JustRegisteredStore();

export function useJustRegistered(): boolean {
  return useSyncExternalStore(
    (onChange) => justRegisteredStore.subscribe(onChange),
    () => justRegisteredStore.get(),
    // Server render never just registered -- the flag is only ever set by a click in the browser.
    () => false,
  );
}
