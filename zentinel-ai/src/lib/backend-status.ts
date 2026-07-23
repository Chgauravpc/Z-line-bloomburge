import { useSyncExternalStore } from "react";

class BackendStatusStore {
  private online = true;
  private listeners = new Set<() => void>();

  setOnline() {
    if (this.online) return;
    this.online = true;
    for (const l of this.listeners) l();
  }

  setOffline() {
    if (!this.online) return;
    this.online = false;
    for (const l of this.listeners) l();
  }

  get(): boolean {
    return this.online;
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

export const backendStatus = new BackendStatusStore();

export function useBackendOnline(): boolean {
  return useSyncExternalStore(
    (onChange) => backendStatus.subscribe(onChange),
    () => backendStatus.get(),
    () => true,
  );
}
