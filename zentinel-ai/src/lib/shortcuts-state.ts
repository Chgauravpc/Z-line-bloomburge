import { useSyncExternalStore } from "react";

class ShortcutsState {
  private open = false;
  private listeners = new Set<() => void>();

  get(): boolean {
    return this.open;
  }

  set(value: boolean) {
    if (this.open === value) return;
    this.open = value;
    for (const l of this.listeners) l();
  }

  toggle() {
    this.set(!this.open);
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

export const shortcutsState = new ShortcutsState();

export function useShortcutsOpen(): boolean {
  return useSyncExternalStore(
    (onChange) => shortcutsState.subscribe(onChange),
    () => shortcutsState.get(),
    () => false,
  );
}
