/**
 * WebSocket close codes, mirroring `server/ws_close.py`.
 *
 * Before AUTH12 both sockets' `onclose` handlers ignored `ev.code` entirely and reconnected on a
 * timer, so every refusal looked the same from here: an empty grid and an endless reconnect loop.
 * That is the symptom `CLAUDE.md` records from a misconfigured `ZLCG_WS_ALLOWED_ORIGINS`, and it
 * is what an expired access token would have produced after the cutover -- forever, once a
 * second, with nothing on screen explaining it.
 *
 * Two constants in two languages is the price of a protocol boundary. Changing one without the
 * other breaks the reconnect logic silently, so both files name each other.
 */

/** No credential, or one that is no longer accepted. One refresh attempt, then stop and re-login. */
export const WS_UNAUTHENTICATED = 4401;

/** Valid at the handshake, now past its own `exp`. Routine: refresh and reconnect, no user action. */
export const WS_TOKEN_EXPIRED = 4402;

/** AC11: the Origin header did not match. A deployment fault -- stop, and say so. */
export const WS_FORBIDDEN_ORIGIN = 4403;

/** This server process is at its client cap. Genuinely retryable, so the backoff still applies. */
export const WS_TOO_MANY_CLIENTS = 4429;

/**
 * What a socket should do about a close code.
 *
 * - `refresh`  -- POST /api/auth/refresh, then reconnect immediately.
 * - `retry`    -- reconnect on the existing backoff, no refresh.
 * - `stop`     -- do not reconnect; the reason will not resolve itself.
 */
export type CloseAction = "refresh" | "retry" | "stop";

export function actionForCloseCode(code: number): CloseAction {
  switch (code) {
    case WS_TOKEN_EXPIRED:
      return "refresh";
    case WS_UNAUTHENTICATED:
      // Also a refresh: the access cookie may simply have been dropped by the browser at its
      // max-age while the refresh cookie is still good, which is indistinguishable from here.
      // A refresh that FAILS turns this into a stop -- and so does a refresh that succeeds and
      // gets refused again anyway, which is what `RefreshGate` below is for.
      return "refresh";
    case WS_FORBIDDEN_ORIGIN:
      return "stop";
    default:
      return "retry";
  }
}

/**
 * One refresh attempt per failure episode, per socket.
 *
 * **The bug this closes, because "refresh then reconnect" is not self-limiting.** A refused
 * handshake maps to `refresh` above; `POST /api/auth/refresh` consults the refresh cookie and
 * succeeds; the socket reconnects and is refused *again*, for a reason a new access token cannot
 * fix. A suspended account (AC6) is the reachable case: the server's handshake filters on
 * `is_active`, which no amount of token rotation changes. Each fresh close then started a fresh
 * attempt -- `refreshTokens()` clears its own single-flight in a `finally` -- so the pair looped
 * with no backoff at all, one GoTrue call and one handshake per turn, on both sockets, for as long
 * as the tab stayed open. That is the endless-reconnect symptom `actionForCloseCode` was written to
 * end, arrived at from the other direction.
 *
 * `ws-close.test.ts` pins the sequence. Note the plan (AUTH12 section 5.4) already said "ONE
 * `POST /api/auth/refresh` attempt"; nothing enforced the "one".
 */
export class RefreshGate {
  private spent = false;

  /**
   * May this close be answered with a refresh? True at most once per episode.
   *
   * Consumes the attempt, so a caller must act on `false` by stopping rather than by retrying.
   */
  allow(): boolean {
    if (this.spent) return false;
    this.spent = true;
    return true;
  }

  /**
   * A socket actually opened, so whatever went wrong is over and the next failure is a new
   * episode. Called from `onopen` -- not from a successful refresh, which is exactly the event
   * that is NOT evidence the credential works.
   */
  reset(): void {
    this.spent = false;
  }
}
