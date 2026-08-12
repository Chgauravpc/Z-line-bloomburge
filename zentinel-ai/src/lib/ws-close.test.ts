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
  RefreshGate,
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

  it("does not promise that a failed refresh is the ONLY way to stop", () => {
    // The premise this file used to carry in a comment -- "the refresh call failing is what turns
    // this into a stop" -- was wrong, and RefreshGate below is the correction. A suspended account
    // refreshes successfully and is refused anyway, so the mapping alone cannot terminate.
    expect(actionForCloseCode(WS_UNAUTHENTICATED)).toBe("refresh");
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

describe("RefreshGate", () => {
  it("allows exactly one refresh attempt per failure episode", () => {
    const gate = new RefreshGate();
    expect(gate.allow()).toBe(true);
    expect(gate.allow()).toBe(false);
    expect(gate.allow()).toBe(false);
  });

  it("reproduces the suspended-account loop and stops it", () => {
    // The exact sequence measured against the server: the handshake is refused with 4401, the
    // refresh SUCCEEDS (POST /api/auth/refresh consulted the refresh cookie, not is_active), and
    // the reconnect is refused with 4401 again. Before the gate this ran forever with no backoff
    // at all -- one GoTrue call and one handshake per turn, on both sockets, for as long as the
    // tab stayed open.
    const gate = new RefreshGate();
    let refreshCalls = 0;
    for (let turn = 0; turn < 50; turn++) {
      if (actionForCloseCode(WS_UNAUTHENTICATED) !== "refresh") break;
      if (!gate.allow()) break; // -> stop, revalidate, no reconnect
      refreshCalls++;
      // The reconnect that follows is refused again. onopen never fires, so nothing re-arms.
    }
    expect(refreshCalls).toBe(1);
  });

  it("re-arms once a socket actually opens, so a later expiry still refreshes", () => {
    // The routine hourly 4402 has to keep working indefinitely, or the gate has traded one bug
    // for a worse one: a terminal that stops refreshing after its first token rotation.
    const gate = new RefreshGate();
    expect(gate.allow()).toBe(true);
    gate.reset(); // onopen: the reconnect succeeded
    expect(gate.allow()).toBe(true);
    gate.reset();
    expect(gate.allow()).toBe(true);
  });

  it("is not re-armed by a successful refresh alone", () => {
    // The distinction the whole class rests on. A refresh succeeding says the refresh cookie is
    // good; only a socket opening says the server accepts this account.
    const gate = new RefreshGate();
    expect(gate.allow()).toBe(true);
    expect(gate.allow()).toBe(false);
  });
});
