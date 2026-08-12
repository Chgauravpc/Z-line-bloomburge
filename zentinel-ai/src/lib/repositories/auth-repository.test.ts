/**
 * Does the invite code actually leave the browser?
 *
 * The bug this pins was not a wrong value, it was an absent field: `Credentials` had only
 * `username` and `password`, so `POST /api/auth/register` never carried `inviteCode` at all.
 * Registration is invite-gated by default (`ZLCG_REGISTRATION_MODE=invite`, AC5), and the only
 * exemption is the first account on an empty database -- so after that first account the register
 * form could not succeed, and there was nowhere in the UI to type a code.
 *
 * The backend half is thoroughly covered already (`tests/test_registration_gate.py`, twelve
 * tests). What had no coverage at all is the wire: that the field survives serialisation into the
 * request body. Asserting on the real `JSON.stringify` output rather than on a mocked repository
 * is the point -- a test that stubbed `authRepository.register` itself would have passed happily
 * throughout the whole period the field did not exist.
 *
 * **Stated plainly, because it would be easy to overclaim:** the `describe("register")` block
 * below would NOT have caught the original bug at runtime. The repository passes its argument
 * straight through, so `register({..., inviteCode})` always *would* have serialised; what stopped
 * it was the type rejecting the property at compile time and the form never collecting one. Those
 * tests pin the wire contract (undefined omitted, right path, login does not leak it). The
 * regression that actually matters -- someone deleting the field from the form again -- is pinned
 * by the source check at the bottom, the same technique
 * `tests/test_copilot_identity.py::test_neither_ask_endpoint_uses_the_strict_dependency` uses for
 * the same reason: it is the substitution that looks harmless in review.
 */

import { readFileSync } from "node:fs";

import { afterEach, describe, expect, it, vi } from "vitest";

import { authRepository } from "./auth-repository";

function captureFetch() {
  const calls: Array<{ path: string; body: Record<string, unknown> }> = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init: RequestInit) => {
      calls.push({ path, body: JSON.parse(String(init.body)) });
      return new Response(JSON.stringify({ username: "ada" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("register", () => {
  it("sends the invite code in the request body", async () => {
    const calls = captureFetch();
    await authRepository.register({
      username: "ada",
      password: "correct-horse-1",
      inviteCode: "ZLCG-123",
    });

    expect(calls).toHaveLength(1);
    expect(calls[0].path).toBe("/api/auth/register");
    expect(calls[0].body).toEqual({
      username: "ada",
      password: "correct-horse-1",
      inviteCode: "ZLCG-123",
    });
  });

  it("omits the key entirely when no code was given", async () => {
    // `JSON.stringify` drops undefined values, so an unset code produces the same body a
    // deployment with no invite gate would send -- rather than an explicit empty string.
    const calls = captureFetch();
    await authRepository.register({
      username: "ada",
      password: "correct-horse-1",
      inviteCode: undefined,
    });

    expect(calls[0].body).toEqual({ username: "ada", password: "correct-horse-1" });
    expect("inviteCode" in calls[0].body).toBe(false);
  });

  it("still works for the first-account case with no code at all", async () => {
    const calls = captureFetch();
    await authRepository.register({ username: "ada", password: "correct-horse-1" });

    expect(calls[0].body).toEqual({ username: "ada", password: "correct-horse-1" });
  });
});

describe("login", () => {
  it("never sends an invite code", async () => {
    // Logging in has no invite concept; the shared `Credentials` type makes it expressible, so
    // this pins that the form does not start leaking it onto the wrong endpoint.
    const calls = captureFetch();
    await authRepository.login({ username: "ada", password: "correct-horse-1" });

    expect(calls[0].path).toBe("/api/auth/login");
    expect("inviteCode" in calls[0].body).toBe(false);
  });
});

describe("the register form still collects an invite code", () => {
  // Source-level, because there is no jsdom/testing-library in this project and adding one to
  // assert a single input would be disproportionate. Crude, but it fails for the right reason:
  // the original bug WAS the absence of these two lines, and it survived indefinitely because
  // nothing anywhere referred to them.
  const source = readFileSync(new URL("../../components/login-gate.tsx", import.meta.url), "utf-8");

  it("renders an input bound to the invite code", () => {
    expect(source).toMatch(/setInviteCode\(e\.target\.value\)/);
    expect(source).toMatch(/placeholder="invite code"/);
  });

  it("passes it to register, and only in register mode", () => {
    expect(source).toMatch(/sessionAuth\.register\(\{[^}]*inviteCode/s);
    expect(source).not.toMatch(/sessionAuth\.login\(\{[^}]*inviteCode/s);
  });
});
