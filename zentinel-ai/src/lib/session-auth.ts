import { useSyncExternalStore } from "react";
import { ApiError, setUnauthorizedHandler } from "./repositories/api-client";
import { authRepository, type Credentials } from "./repositories/auth-repository";

/**
 * Terminal access, backed by the FastAPI session in `server/routers/auth.py`.
 *
 * This used to be a hardcoded `root`/`root` comparison in the browser with a
 * `sessionStorage` flag -- the credentials shipped in the bundle, and passing the gate
 * established no server session at all, so every authenticated endpoint behind it
 * (`/api/auth/me`, `/api/users`, `/api/messages/*`) still answered 401.
 *
 * The source of truth is now the cookie the backend sets. The store holds only what the server
 * reported, which is why a reload re-asks `/api/auth/me` rather than trusting anything kept
 * locally.
 *
 * **AUTH12 changed what is in that cookie, and added a third state.** It holds a Supabase access
 * token now, it is HttpOnly (so nothing here can read it or its expiry), and it lasts about an
 * hour rather than thirty days. Two consequences live in this file: `refreshTokens()`, which is
 * how anything that discovers a dead token asks the server to rotate it, and the `unavailable`
 * status, which is AUTH13's decided posture for the identity provider being unreachable.
 */

export type SessionState = {
  /**
   * - "checking"    -- until the first /api/auth/me settles, so a live cookie skips the gate.
   * - "ready"       -- the server answered. `username` null means genuinely signed out.
   * - "unavailable" -- AUTH13: the identity provider could not be reached. NOT the same as
   *   signed out, and the distinction is the whole point of the state existing. A Supabase
   *   outage leaves the VPS and its database perfectly healthy, so collapsing this into
   *   `username: null` would render the login screen and present a provider incident as
   *   "your password stopped working" -- with a login form that cannot succeed. RUNBOOK
   *   section 4.10 decided this in advance: never a blank terminal, never a silent logout.
   */
  status: "checking" | "ready" | "unavailable";
  username: string | null;
};

const INITIAL: SessionState = { status: "checking", username: null };

/** A 503 from any auth route means the provider, not the credential (see routers/auth.py). */
function isProviderOutage(err: unknown): boolean {
  if (err instanceof ApiError) return err.status === 503 || err.status === 502;
  // A TypeError from fetch is the network itself failing -- same class of problem as far as the
  // user is concerned, and the same explicit state is the honest thing to show.
  return err instanceof TypeError;
}

class SessionAuthStore {
  private state: SessionState = INITIAL;
  private listeners = new Set<() => void>();
  private probe: Promise<void> | null = null;
  private refreshing: Promise<boolean> | null = null;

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
      .catch((err) => {
        // A 401 here is ordinary after AUTH12: no cookie at all, or an access token that aged
        // out while the refresh cookie is still good. Try one refresh before concluding the user
        // is signed out -- the access cookie now expires roughly hourly where the old session
        // cookie lasted thirty days, so "reload the tab after lunch" would otherwise land on the
        // login screen every single time.
        if (err instanceof ApiError && err.status === 401) {
          return authRepository
            .refresh()
            .then(() => authRepository.me())
            .then((me) => this.emit({ status: "ready", username: me.username }))
            .catch((refreshErr) => this.settleFailure(refreshErr));
        }
        return this.settleFailure(err);
      })
      .finally(() => {
        this.probe = null;
      });
  }

  /**
   * Signed out, or provider down? The whole reason `unavailable` exists (AUTH13).
   *
   * Getting this wrong in the safe-looking direction -- treating every failure as signed out --
   * shows a login form during a Supabase outage. That form cannot succeed, and it reads as "your
   * password stopped working" while /api/readyz reports the system perfectly healthy, which is
   * the exact confusion RUNBOOK section 4.10 was written in advance to prevent.
   */
  private settleFailure(err: unknown): void {
    if (isProviderOutage(err)) {
      this.emit({ status: "unavailable", username: this.state.username });
      return;
    }
    this.emit({ status: "ready", username: null });
  }

  /**
   * Rotate the access cookie. Resolves true if the caller can retry what it was doing.
   *
   * Single-flight, and not merely to save a request: Supabase rotates the refresh token on every
   * use and reuse-detects it, so two concurrent refreshes race to invalidate each other. Both
   * sockets and `hydrate` can discover a dead token within milliseconds -- one tab holds a grid
   * socket and a messages socket, and the token they share expires for both at once -- so they
   * have to share one call.
   */
  refreshTokens(): Promise<boolean> {
    if (!this.refreshing) {
      this.refreshing = authRepository
        .refresh()
        .then(() => {
          // Keep the username: a rotation is not a sign-in, and re-emitting one would flicker
          // the whole shell through its loading state on a routine hourly event.
          if (this.state.status !== "ready") {
            this.emit({ status: "ready", username: this.state.username });
          }
          return true;
        })
        .catch((err) => {
          this.settleFailure(err);
          return false;
        })
        .finally(() => {
          this.refreshing = null;
        });
    }
    return this.refreshing;
  }

  /** AUTH13: a socket that cannot be re-established for a reason the user has to be told. */
  reportUnavailable(): void {
    this.emit({ status: "unavailable", username: this.state.username });
  }

  /**
   * Re-ask the server who we are, from a `ready` state that `hydrate()` would otherwise skip.
   *
   * Needed because a socket can discover that we are no longer accepted while every HTTP call the
   * shell has made so far still looks fine. A suspended account (AC6) is the case: the handshake is
   * refused, a token rotation does not help, and without this the shell would sit on a signed-in
   * terminal whose sockets are dead -- an interface asserting a state that is not true, which is
   * the `withFallback` failure rule 3.3 exists to forbid. `/api/auth/me` is the authority, so this
   * goes and asks it and lets the ordinary paths settle to the login screen or to `unavailable`.
   */
  revalidate(): void {
    this.probe = null;
    this.emit({ status: "checking", username: this.state.username });
    this.hydrate();
  }

  /**
   * The "try again" button on the outage screen. Drops back to `checking` and re-probes, so a
   * provider that has come back recovers without a page reload -- and so the button does
   * something visible even when it fails, rather than appearing inert.
   */
  retryAfterOutage(): void {
    this.revalidate();
  }

  async login(creds: Credentials): Promise<void> {
    const me = await this.authenticate(() => authRepository.login(creds));
    this.emit({ status: "ready", username: me.username });
  }

  async register(creds: Credentials): Promise<void> {
    const me = await this.authenticate(() => authRepository.register(creds));
    this.emit({ status: "ready", username: me.username });
  }

  /**
   * AUTH13 again, for a sign-in attempted DURING an outage. The row is explicit that this case
   * gets the same explicit state, not a generic error -- and the login form's own error line
   * would otherwise render "sign-in is temporarily unavailable" as though the user had typed
   * something wrong. Still rethrows, so the form clears its busy state.
   */
  private async authenticate<T>(call: () => Promise<T>): Promise<T> {
    try {
      return await call();
    } catch (err) {
      if (isProviderOutage(err)) this.emit({ status: "unavailable", username: null });
      throw err;
    }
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

/**
 * The fix for a panel-level 401 that used to just sit there as inline text ("Your session has
 * expired.") while the rest of the shell carried on as if nothing happened. Any apiGet/Post/etc.
 * anywhere in the app now feeds its 401 here -- one refresh attempt, shared with hydrate()'s own
 * (refreshTokens() is single-flight), and if that also fails it settles the WHOLE shell to
 * signed-out or `unavailable`, which is what makes every screen drop back to the login gate
 * together instead of one panel quietly admitting defeat.
 *
 * Guarded on already being `ready` with a username: the initial anonymous `/api/auth/me` probe
 * also 401s on a fresh visit, and that one is hydrate()'s own to settle -- reacting here too
 * would just be a redundant, harmless-but-pointless second refresh attempt against no cookie.
 */
setUnauthorizedHandler(() => {
  if (sessionAuth.get().status === "ready" && sessionAuth.get().username !== null) {
    void sessionAuth.refreshTokens();
  }
});

export function useSession(): SessionState {
  return useSyncExternalStore(
    (onChange) => sessionAuth.subscribe(onChange),
    () => sessionAuth.get(),
    () => INITIAL,
  );
}
