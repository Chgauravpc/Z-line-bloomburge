import { useSyncExternalStore } from "react";

const STORAGE_KEY = "zt-terminal-session";
const VALID_USERNAME = "root";
const VALID_PASSWORD = "root";

function readStored(): boolean {
  if (typeof window === "undefined") return false;
  return window.sessionStorage.getItem(STORAGE_KEY) === "1";
}

class SessionAuthStore {
  private authed = readStored();
  private listeners = new Set<() => void>();

  get(): boolean {
    return this.authed;
  }

  attempt(username: string, password: string): boolean {
    const ok = username === VALID_USERNAME && password === VALID_PASSWORD;
    if (ok) {
      this.authed = true;
      if (typeof window !== "undefined") window.sessionStorage.setItem(STORAGE_KEY, "1");
      for (const l of this.listeners) l();
    }
    return ok;
  }

  logout() {
    this.authed = false;
    if (typeof window !== "undefined") window.sessionStorage.removeItem(STORAGE_KEY);
    for (const l of this.listeners) l();
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

export const sessionAuth = new SessionAuthStore();

export function useSessionAuthed(): boolean {
  return useSyncExternalStore(
    (onChange) => sessionAuth.subscribe(onChange),
    () => sessionAuth.get(),
    () => false,
  );
}
