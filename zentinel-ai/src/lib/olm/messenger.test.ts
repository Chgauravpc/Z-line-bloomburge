// AUTH4. rewrapPickleKey is the highest-stakes function in this codebase: get it wrong and a
// real user's entire local message history becomes permanently, silently undecryptable. Every
// test here runs against a real Olm WASM module and a real (fake, in-memory) IndexedDB -- no
// mocking of the crypto or the storage layer, only of the network-backed keys repository,
// which this code exercises but this file is not about.
import "fake-indexeddb/auto";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { publish, count, claim } = vi.hoisted(() => ({
  publish: vi.fn().mockResolvedValue({ ok: true }),
  count: vi.fn().mockResolvedValue({ unclaimed: 20 }),
  claim: vi.fn(),
}));

vi.mock("@/lib/repositories/keys-repository", () => ({
  keysRepository: { publish, count, claim, identity: vi.fn() },
}));

// olm-runtime.ts's Olm.init() passes `locateFile: () => "/vendor/olm.wasm"` -- correct for a
// browser (an absolute URL the built app serves), meaningless under Node, where it gets read
// as a literal filesystem path. @matrix-org/olm's own Node-detection finds its bundled
// olm.wasm just fine with no options at all, so this strips the browser-only option rather
// than faking anything about the crypto itself -- Account/Session/Utility below are the real
// classes, unmodified.
vi.mock("./olm-runtime", async () => {
  const mod = await vi.importActual<{ default?: unknown }>("@matrix-org/olm");
  const real = (mod.default ?? mod) as {
    init(opts?: unknown): Promise<void>;
    Account: unknown;
    Session: unknown;
    Utility: unknown;
  };
  let initPromise: Promise<void> | null = null;
  return {
    // Getters, not a spread -- @matrix-org/olm attaches Account/Session/Utility onto this
    // same object DURING init(), so a spread taken before init() ever runs would freeze in
    // whatever those properties were at that instant (undefined). Reading them lazily means
    // every access sees the real, post-init constructors.
    Olm: {
      get Account() {
        return real.Account;
      },
      get Session() {
        return real.Session;
      },
      get Utility() {
        return real.Utility;
      },
      init: () => {
        if (!initPromise) initPromise = real.init();
        return initPromise;
      },
    },
  };
});

// verification.ts's pinOrVerifyIdentity touches its own IndexedDB store (pinnedIdentities) --
// real behaviour, not mocked, since it is not network-backed and exercising it for real is
// part of proving encryptTo/decryptFrom build a genuine session the same way production does.

import { OlmMessenger } from "./messenger";
import { Olm } from "./olm-runtime";
import { idbGetAll } from "./idb";

function otkSignedPayload(keyId: string, publicKey: string): string {
  return `${keyId}:${publicKey}`;
}

function uniqueUsername(prefix: string): string {
  return `${prefix}-${Math.random().toString(36).slice(2)}`;
}

/** A real peer account, with a real signed one-time key ready for `claim()` to hand back. */
function makePeer() {
  const account = new Olm.Account();
  account.create();
  account.generate_one_time_keys(1);
  const identity = JSON.parse(account.identity_keys()) as {
    curve25519: string;
    ed25519: string;
  };
  const otks = (JSON.parse(account.one_time_keys()) as { curve25519: Record<string, string> })
    .curve25519;
  const [keyId, publicKey] = Object.entries(otks)[0];
  const signature = account.sign(otkSignedPayload(keyId, publicKey));
  return { account, identity, oneTimeKey: { keyId, publicKey, signature } };
}

beforeEach(() => {
  publish.mockClear();
  count.mockClear();
  claim.mockClear();
});

describe("rewrapPickleKey", () => {
  it("re-wraps the account, a real session, and the message log so all of it survives under the new password", async () => {
    const username = uniqueUsername("alice");
    const oldPassword = "old-horse-battery-1";
    const newPassword = "new-horse-battery-2";

    const alice = new OlmMessenger();
    await alice.ensureAccount(username, oldPassword);

    const bob = makePeer();
    claim.mockResolvedValueOnce({
      identityCurve25519: bob.identity.curve25519,
      identityEd25519: bob.identity.ed25519,
      oneTimeKey: bob.oneTimeKey,
    });

    // A real outbound session, created and persisted through the actual production code path.
    const sent = await alice.encryptTo("bob", "hello bob, this must survive the re-wrap");
    await alice.logMessage(
      "bob",
      "sent",
      "hello bob, this must survive the re-wrap",
      new Date().toISOString(),
      1,
    );

    // Bob decrypts for real too, proving the session alice just persisted is genuinely usable
    // crypto, not merely well-formed bytes.
    const bobSession = new Olm.Session();
    bobSession.create_inbound(bob.account, sent.body);
    expect(bobSession.decrypt(sent.type, sent.body)).toBe(
      "hello bob, this must survive the re-wrap",
    );

    const beforeMessages = await alice.loadMessageLog("bob");
    expect(beforeMessages).toHaveLength(1);

    await alice.rewrapPickleKey(oldPassword, newPassword);

    // Everything must now read back correctly through the SAME messenger instance (it adopts
    // the new key material in place -- no fresh ensureAccount() needed).
    const afterMessages = await alice.loadMessageLog("bob");
    expect(afterMessages).toHaveLength(1);
    expect(afterMessages[0].text).toBe("hello bob, this must survive the re-wrap");

    // And a FRESH instance, logging in with only the NEW password, must see the exact same
    // history -- this is the property AUTH4 actually cares about: the user regains full access
    // with the new password, not merely that the in-memory instance kept working.
    const aliceAfterRelogin = new OlmMessenger();
    await aliceAfterRelogin.ensureAccount(username, newPassword);
    const relogMessages = await aliceAfterRelogin.loadMessageLog("bob");
    expect(relogMessages).toHaveLength(1);
    expect(relogMessages[0].text).toBe("hello bob, this must survive the re-wrap");

    // The re-wrapped session must still be usable for a NEW outbound message too.
    const secondSent = await aliceAfterRelogin.encryptTo("bob", "second message after rewrap");
    const bobSecondPlaintext = bobSession.decrypt(secondSent.type, secondSent.body);
    expect(bobSecondPlaintext).toBe("second message after rewrap");

    // The OLD password must no longer unlock anything.
    const aliceWithOldPassword = new OlmMessenger();
    await expect(aliceWithOldPassword.ensureAccount(username, oldPassword)).rejects.toThrow(
      /wrong password/,
    );
  });

  it("refuses a wrong old password and mutates nothing on disk", async () => {
    const username = uniqueUsername("alice");
    const oldPassword = "old-horse-battery-1";

    const alice = new OlmMessenger();
    await alice.ensureAccount(username, oldPassword);
    await alice.logMessage(
      "bob",
      "sent",
      "untouched by a failed rewrap",
      new Date().toISOString(),
      1,
    );

    const identityBefore = await idbGetAll<{ pickledAccount: string }>("identity");
    const messagesBefore = await idbGetAll<{ ciphertext?: string }>("messages");

    await expect(
      alice.rewrapPickleKey("definitely-the-wrong-password", "new-password"),
    ).rejects.toThrow(/current password is incorrect/);

    const identityAfter = await idbGetAll<{ pickledAccount: string }>("identity");
    const messagesAfter = await idbGetAll<{ ciphertext?: string }>("messages");
    expect(identityAfter).toEqual(identityBefore);
    expect(messagesAfter).toEqual(messagesBefore);

    // The account must still be usable with the ORIGINAL password after the failed attempt.
    const aliceAgain = new OlmMessenger();
    await expect(aliceAgain.ensureAccount(username, oldPassword)).resolves.toBeUndefined();
  });

  it("serializes concurrent writers instead of letting them interleave", async () => {
    // Regression test for the write lock itself, at the mechanism level rather than by hoping
    // real crypto/IndexedDB timing happens to reproduce the danger -- it does not reliably: an
    // earlier version of this test raced rewrapPickleKey() against the PRIVATE persistAccount()
    // directly and passed even against the UNFIXED code, because persistAccount() has fewer
    // awaits and simply finished first every time in this environment. That made it a test that
    // could not fail, which proves nothing (see CLAUDE.md rule 3.8). This version controls the
    // interleaving explicitly instead of hoping for it.
    //
    // In production, OlmMessenger's 5-minute OTK-replenish timer calls persistAccount() to
    // re-write the same "identity" row rewrapPickleKey() writes, on its own independent
    // schedule -- if that timer's write lands AFTER a password change's rewrap commits, it
    // silently overwrites the new-key blob with one pickled under the OLD key. The in-memory
    // instance keeps working regardless (its own pickleKey field is updated unconditionally),
    // so nothing looks wrong until a FRESH login re-reads the disk and fails to unpickle it --
    // exactly what surfaced in manual testing of this feature.
    const alice = new OlmMessenger() as unknown as {
      withWriteLock<T>(fn: () => Promise<T>): Promise<T>;
    };
    const order: string[] = [];
    let releaseFirst: () => void = () => {};
    const firstMayFinish = new Promise<void>((resolve) => {
      releaseFirst = resolve;
    });

    const first = alice.withWriteLock(async () => {
      order.push("first-start");
      await firstMayFinish; // held open deliberately, released only below
      order.push("first-end");
    });
    const second = alice.withWriteLock(async () => {
      order.push("second-start");
      order.push("second-end");
    });

    // Give "second" every opportunity to jump the queue before "first" is released. Without a
    // real lock, an async function with no awaits before its first push (like "second" here)
    // would run to completion on this very tick.
    await Promise.resolve();
    await Promise.resolve();
    expect(order).toEqual(["first-start"]);

    releaseFirst();
    await first;
    await second;

    expect(order).toEqual(["first-start", "first-end", "second-start", "second-end"]);
  });

  it("leaves a legacy plaintext message row untouched", async () => {
    const username = uniqueUsername("alice");
    const oldPassword = "old-horse-battery-1";
    const newPassword = "new-horse-battery-2";

    const alice = new OlmMessenger();
    await alice.ensureAccount(username, oldPassword);

    // Simulate a row written before D2's encryption fix shipped -- plaintext, no iv/ciphertext.
    const legacyRow = {
      convoKey: `${username}::carol`,
      peer: "carol",
      direction: "recv" as const,
      text: "a message from before encryption shipped",
      ts: new Date().toISOString(),
      serverMsgId: 2,
    };
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const req = indexedDB.open("zt-messaging", 3);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction("messages", "readwrite");
      tx.objectStore("messages").put(legacyRow);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });

    await expect(alice.rewrapPickleKey(oldPassword, newPassword)).resolves.toBeUndefined();

    const messages = await alice.loadMessageLog("carol");
    expect(messages.some((m) => m.text === "a message from before encryption shipped")).toBe(true);
  });
});
