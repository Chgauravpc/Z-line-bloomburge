import { useSyncExternalStore } from "react";
import { authRepository, type Credentials } from "./repositories/auth-repository";

/**
 * Terminal access, backed by the FastAPI session in `server/routers/auth.py`.
 *
 * This used to be a hardcoded `root`/`root` comparison in the browser with a
 * `sessionStorage` flag -- the credentials shipped in the bundle, and passing the gate
 * established no server session at all, so every authenticated endpoint behind it
 * (`/api/auth/me`, `/api/users`, `/api/messages/*`) still answered 401.
 *
 * The source of truth is now the session cookie the backend sets. The store holds only
 * what the server reported, which is why a reload re-asks `/api/auth/me` rather than
 * trusting anything kept locally.
 */

export type SessionState = {
  /** "checking" until the first /api/auth/me settles, so a live cookie skips the gate. */
  status: "checking" | "ready";
  username: string | null;
};

const INITIAL: SessionState = { status: "checking", username: null };

class SessionAuthStore {
  private state: SessionState = INITIAL;
  private listeners = new Set<() => void>();
  private probe: Promise<void> | null = null;

  get(): SessionState {
    return this.state;
  }

  private emit(next: SessionState) {
    this.state = next;
    for (const l of this.listeners) l();
  }

  /** Ask the server who we are. Idempotent -- concurrent callers share one request. */
  hydrate(): void {
    if (this.probe || this.state.status === "ready") return;
    this.probe = authRepository
      .me()
      .then((me) => this.emit({ status: "ready", username: me.username }))
      .catch(() => this.emit({ status: "ready", username: null }))
      .finally(() => {
        this.probe = null;
      });
  }

  async login(creds: Credentials): Promise<void> {
    const me = await authRepository.login(creds);
    this.emit({ status: "ready", username: me.username });
  }

  async register(creds: Credentials): Promise<void> {
    const me = await authRepository.register(creds);
    this.emit({ status: "ready", username: me.username });
  }

  async logout(): Promise<void> {
    try {
      await authRepository.logout();
    } finally {
      // Drop the local view even if the call failed: showing a signed-in shell over a
      // cookie that may already be gone is the worse of the two wrong states.
      this.emit({ status: "ready", username: null });
    }
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    this.hydrate();
    return () => {
      this.listeners.delete(listener);
    };
  }
}

export const sessionAuth = new SessionAuthStore();

export function useSession(): SessionState {
  return useSyncExternalStore(
    (onChange) => sessionAuth.subscribe(onChange),
    () => sessionAuth.get(),
    () => INITIAL,
  );
}
