import { useSyncExternalStore } from "react";

class AiConsoleState {
  private open = false;
  private listeners = new Set<() => void>();
  private trigger: HTMLElement | null = null;

  get(): boolean {
    return this.open;
  }

  getTrigger(): HTMLElement | null {
    return this.trigger;
  }

  set(value: boolean) {
    if (this.open === value) return;
    if (value) this.trigger = document.activeElement as HTMLElement | null;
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

export const aiConsoleState = new AiConsoleState();

export function useAiConsoleOpen(): boolean {
  return useSyncExternalStore(
    (onChange) => aiConsoleState.subscribe(onChange),
    () => aiConsoleState.get(),
    () => false,
  );
}
