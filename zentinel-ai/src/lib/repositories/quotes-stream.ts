import { sessionAuth } from "../session-auth";
import { actionForCloseCode, RefreshGate } from "../ws-close";
import { wsUrl } from "./api-client";

export type LiveQuote = { price: number; chg: number; vol?: number };
export type QuoteMap = Record<string, LiveQuote>;

type Listener = (quotes: QuoteMap) => void;

/**
 * One WebSocket to /ws/quotes, shared by every component that wants live prices.
 *
 * Two things went wrong here, and the visible symptom of both was the same: after moving
 * between a handful of tabs the browser logged `WebSocket connection failed: Insufficient
 * resources`, the feed stopped, `withFallback` quietly swapped in mock data, and the header
 * flipped to DEMO DATA -- which reads as "the data is wrong" rather than "the socket is
 * gone". Server-side client count climbed 9 -> 30 during a twelve-route sweep.
 *
 * 1. **A closing socket's handler clobbered its replacement.** Unsubscribing set
 *    `this.ws = null` and called `close()`, but `close()` is asynchronous. The next route
 *    mounted and opened socket B. Socket A's `onclose` then fired and ran `this.ws = null`
 *    -- dropping the only reference to B, and clearing B's heartbeat timer. B stayed open
 *    forever with nothing able to close it, and the next subscriber opened C. Every
 *    navigation could strand one live socket. Handlers now ignore events from a socket that
 *    is no longer the current one.
 *
 * 2. **Every navigation tore the socket down and built a new one.** React unmounts the old
 *    page before mounting the new one, so the listener count passes through zero on every
 *    route change. Closing on that boundary meant a full reconnect -- and a fresh 1,513-symbol
 *    snapshot -- for a transition the user experiences as instant. Disconnecting is now
 *    deferred, so passing through zero costs nothing.
 */

/** Long enough to cover an unmount/mount, short enough that a closed tab stops streaming. */
const IDLE_CLOSE_MS = 10_000;
const HEARTBEAT_MS = 15_000;
const RECONNECT_MS = 3_000;

class QuotesStream {
  private ws: WebSocket | null = null;
  private quotes: QuoteMap = {};
  private listeners = new Set<Listener>();
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  private idleTimer: ReturnType<typeof setTimeout> | null = null;
  private refreshGate = new RefreshGate();

  private clearHeartbeat() {
    if (this.heartbeatTimer) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  private connect() {
    // Any non-closed socket counts as connected. Checking `this.ws` alone was not enough,
    // because it used to be nulled while the socket was still in CLOSING.
    if (this.ws || typeof window === "undefined") return;

    const ws = new WebSocket(wsUrl("/ws/quotes"));
    this.ws = ws;

    // Guard every handler on identity: a socket that is no longer `this.ws` must not be able
    // to touch shared state. This is the fix for the stranded-socket bug above.
    const isCurrent = () => this.ws === ws;

    ws.onopen = () => {
      if (!isCurrent()) {
        try {
          ws.close();
        } catch {}
        return;
      }
      // A socket that actually opened ends the failure episode, so the next refusal gets its own
      // refresh attempt. Deliberately here and not on a successful refresh: a refresh succeeding
      // is not evidence the server will accept us.
      this.refreshGate.reset();
      this.clearHeartbeat();
      this.heartbeatTimer = setInterval(() => {
        try {
          ws.send("ping");
        } catch {}
      }, HEARTBEAT_MS);
    };

    ws.onmessage = (ev) => {
      if (!isCurrent()) return;
      let msg: { type: string; d: Record<string, number[]> };
      try {
        msg = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (msg.type === "snapshot") {
        const next: QuoteMap = {};
        for (const [sym, [price, chg, vol]] of Object.entries(msg.d)) {
          next[sym] = { price, chg, vol };
        }
        this.quotes = next;
      } else if (msg.type === "q") {
        const next = { ...this.quotes };
        for (const [sym, [price, chg]] of Object.entries(msg.d)) {
          next[sym] = { ...next[sym], price, chg };
        }
        this.quotes = next;
      } else {
        return;
      }
      this.emit();
    };

    ws.onclose = (ev) => {
      if (!isCurrent()) return; // a superseded socket finishing its close -- nothing to do
      this.ws = null;
      this.clearHeartbeat();
      if (this.listeners.size === 0) return;

      // AUTH12. This handler used to ignore ev.code entirely and reconnect on a fixed timer,
      // which was survivable while the credential lasted thirty days. It is not now: an expired
      // access token means 4401 forever, once every three seconds, showing an empty grid with
      // nothing on screen explaining why -- the same symptom CLAUDE.md already records from a
      // misconfigured ZLCG_WS_ALLOWED_ORIGINS.
      const action = actionForCloseCode(ev.code);
      if (action === "stop") {
        // A cross-origin refusal is a deployment fault. Retrying cannot fix it, and looping
        // silently is what made it hard to diagnose the first time.
        console.error(
          `/ws/quotes refused with code ${ev.code} -- not retrying. If this is a dev proxy, ` +
            `ZLCG_WS_ALLOWED_ORIGINS must include this page's origin (docs/RUNBOOK.md).`,
        );
        return;
      }
      if (action === "refresh") {
        // Bounded to ONE attempt per episode. Without the gate, a refusal a new token cannot fix
        // -- a suspended account, whose handshake is filtered on is_active -- loops here with no
        // backoff: refresh succeeds, reconnect is refused, repeat. See RefreshGate.
        if (!this.refreshGate.allow()) {
          console.error(
            `/ws/quotes was refused again (code ${ev.code}) immediately after a successful token ` +
              `refresh -- not retrying. The server is declining this account, not this token.`,
          );
          sessionAuth.revalidate();
          return;
        }
        // 4402 is the routine hourly case: the token reached its own exp. Rotate the cookie and
        // reconnect at once rather than waiting out the backoff, so the grid does not visibly
        // stall on something the user did not do.
        void sessionAuth.refreshTokens().then((ok) => {
          if (this.listeners.size === 0) return;
          if (ok) {
            this.connect();
            return;
          }
          // The refresh failed. Either genuinely signed out or the provider is down --
          // sessionAuth has already put the shell into whichever state that is, and reconnecting
          // would just spin against a credential that will not come back.
        });
        return;
      }
      if (!this.reconnectTimer) {
        this.reconnectTimer = setTimeout(() => {
          this.reconnectTimer = null;
          this.connect();
        }, RECONNECT_MS);
      }
    };

    ws.onerror = () => {
      try {
        ws.close();
      } catch {}
    };
  }

  private disconnect() {
    this.clearHeartbeat();
    const ws = this.ws;
    this.ws = null;
    if (ws) {
      try {
        ws.close();
      } catch {}
    }
  }

  private emit() {
    for (const l of this.listeners) l(this.quotes);
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    listener(this.quotes);

    if (this.idleTimer) {
      clearTimeout(this.idleTimer);
      this.idleTimer = null;
    }
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.connect();

    return () => {
      this.listeners.delete(listener);
      if (this.listeners.size > 0 || this.idleTimer) return;
      // Do not close on the spot: a route change drops to zero listeners for a moment
      // before the next page subscribes.
      this.idleTimer = setTimeout(() => {
        this.idleTimer = null;
        if (this.listeners.size === 0) this.disconnect();
      }, IDLE_CLOSE_MS);
    };
  }

  getSnapshot(): QuoteMap {
    return this.quotes;
  }
}

export const quotesStream = new QuotesStream();
