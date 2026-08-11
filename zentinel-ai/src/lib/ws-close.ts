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
      // The refresh call failing is what turns this into a stop.
      return "refresh";
    case WS_FORBIDDEN_ORIGIN:
      return "stop";
    default:
      return "retry";
  }
}
