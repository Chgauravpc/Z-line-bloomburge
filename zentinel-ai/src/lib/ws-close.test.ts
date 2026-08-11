/**
 * AUTH12: what a socket does about a close code.
 *
 * Small, but it is the piece that decides whether a routine hourly token rotation is invisible or
 * turns into a logout, and whether a misconfigured `ZLCG_WS_ALLOWED_ORIGINS` announces itself or
 * spins silently forever. The mapping lives in one function precisely so both sockets cannot
 * drift apart on it, and so it can be tested without standing up a WebSocket.
 */

import { describe, expect, it } from "vitest";

import {
  actionForCloseCode,
  WS_FORBIDDEN_ORIGIN,
  WS_TOKEN_EXPIRED,
  WS_TOO_MANY_CLIENTS,
  WS_UNAUTHENTICATED,
} from "./ws-close";

describe("actionForCloseCode", () => {
  it("refreshes on an expired token, which is the routine hourly case", () => {
    expect(actionForCloseCode(WS_TOKEN_EXPIRED)).toBe("refresh");
  });

  it("also refreshes on 4401 -- the access cookie may have aged out with the refresh cookie good", () => {
    expect(actionForCloseCode(WS_UNAUTHENTICATED)).toBe("refresh");
  });

  it("STOPS on a cross-origin refusal rather than looping", () => {
    // The regression this file exists for. Before AUTH12 both onclose handlers ignored the code
    // and reconnected on a timer, so a bad origin allowlist presented as an empty grid and an
    // endless reconnect loop with nothing on screen -- the symptom CLAUDE.md records from a real
    // incident. A retry cannot fix a deployment fault.
    expect(actionForCloseCode(WS_FORBIDDEN_ORIGIN)).toBe("stop");
  });

  it("retries on the client cap, which is genuinely transient", () => {
    expect(actionForCloseCode(WS_TOO_MANY_CLIENTS)).toBe("retry");
  });

  it("retries on an ordinary close, preserving the pre-AUTH12 behaviour as the default", () => {
    expect(actionForCloseCode(1000)).toBe("retry");
    expect(actionForCloseCode(1006)).toBe("retry");
  });

  it("keeps the two auth codes distinct", () => {
    // Conflating them is the failure mode: 4402 must never mean "show the login screen", and the
    // numbers have to match server/ws_close.py exactly or the mapping above is decorative.
    expect(WS_UNAUTHENTICATED).toBe(4401);
    expect(WS_TOKEN_EXPIRED).toBe(4402);
    expect(WS_FORBIDDEN_ORIGIN).toBe(4403);
    expect(WS_TOO_MANY_CLIENTS).toBe(4429);
  });
});
