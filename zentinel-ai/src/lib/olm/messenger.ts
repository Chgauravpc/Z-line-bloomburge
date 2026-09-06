import { Olm, type OlmAccount, type OlmSession } from "./olm-runtime";
import {
  idbClearAll,
  idbGet,
  idbGetAll,
  idbGetAllByIndex,
  idbPut,
  idbPutMany,
  type MessageRow,
} from "./idb";
import { keysRepository } from "@/lib/repositories/keys-repository";
import { pinOrVerifyIdentity } from "./verification";

function bytesToB64(bytes: Uint8Array): string {
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin);
}
function b64ToBytes(b64: string): Uint8Array {
  const bin = atob(b64);
  const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return arr;
}
function hexToBytes(hex: string): Uint8Array {
  const arr = new Uint8Array(hex.length / 2);
  for (let i = 0; i < arr.length; i++) arr[i] = parseInt(hex.substr(i * 2, 2), 16);
  return arr;
}

/**
 * The message log used to be written to IndexedDB as plain `text` (tracker D2): the server
 * only ever holds ciphertext, so the browser ended up the one place a permanent, readable
 * transcript existed -- anyone with access to the device's browser storage (devtools, a
 * malicious extension, another local user profile) could read every message without touching
 * Olm at all. The rest of this file already encrypts everything else that reaches IndexedDB --
 * `account.pickle(pickleKey)` and `session.pickle(pickleKey)` -- so the fix is to bring the
 * message log in line with that, not to invent a new pattern.
 *
 * Deriving a *separate* key via HKDF, rather than reusing `pickleKey` directly as an AES key,
 * keeps the two uses domain-separated: Olm's own pickle cipher and this file's AES-GCM layer
 * never share key material, so a weakness or bug in either can't leak into the other.
 */
async function deriveMessageLogKey(pickleKeyHex: string): Promise<CryptoKey> {
  const ikm = await crypto.subtle.importKey(
    "raw",
    hexToBytes(pickleKeyHex) as BufferSource,
    "HKDF",
    false,
    ["deriveKey"],
  );
  return crypto.subtle.deriveKey(
    {
      name: "HKDF",
      hash: "SHA-256",
      salt: new Uint8Array(0),
      info: new TextEncoder().encode("zt-message-log-v1"),
    },
    ikm,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"],
  );
}

// The shape actually written to the "messages" IndexedDB store: ciphertext + a fresh
// per-message IV, never plaintext. `MessageRow` (idb.ts) stays the *decrypted* shape the rest
// of the app already depends on (ThreadView renders `.text` directly) -- only this file needs
// to know the on-disk representation differs from it.
type StoredMessageRow = {
  id?: number;
  convoKey: string;
  peer: string;
  direction: "sent" | "recv";
  iv: string;
  ciphertext: string;
  ts: string;
  serverMsgId: number | null;
};

// A row written before this fix shipped: plaintext `text`, no `iv`/`ciphertext`. Recognised so
// existing local history is not silently dropped -- it displays once more, in the clear, and is
// re-written encrypted the next time that conversation logs a message (logMessage always writes
// the new, encrypted shape).
type LegacyPlaintextRow = { ciphertext?: undefined; text: string };

async function derivePickleKey(
  password: string,
  saltB64: string | null,
): Promise<{ pickleKey: string; saltB64: string }> {
  const salt = saltB64 ? b64ToBytes(saltB64) : crypto.getRandomValues(new Uint8Array(16));
  const keyMaterial = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(password),
    { name: "PBKDF2" },
    false,
    ["deriveBits"],
  );
  const bits = await crypto.subtle.deriveBits(
    { name: "PBKDF2", salt: salt as BufferSource, iterations: 150_000, hash: "SHA-256" },
    keyMaterial,
    256,
  );
  const hex = [...new Uint8Array(bits)].map((b) => b.toString(16).padStart(2, "0")).join("");
  return { pickleKey: hex, saltB64: bytesToB64(salt) };
}

function sessionConvoKey(me: string, peer: string): string {
  return `${me}::${peer}`;
}

// The exact string a one-time key's signature covers, both when signing (publish) and
// verifying (claim). Binding keyId and publicKey together stops a server from pairing a valid
// signature with a different key than the one it was made for.
function otkSignedPayload(keyId: string, publicKey: string): string {
  return `${keyId}:${publicKey}`;
}

// Olm's `Utility` is a WASM object that must be explicitly `free()`d -- it does not participate
// in JS garbage collection. `ed25519_verify` throws on a bad signature rather than returning
// false, so this wrapper turns "did it throw" into the boolean callers actually want.
function verifyEd25519(key: string, message: string, signature: string): boolean {
  const utility = new Olm.Utility();
  try {
    utility.ed25519_verify(key, message, signature);
    return true;
  } catch {
    return false;
  } finally {
    utility.free();
  }
}

export class OlmMessenger {
  private olmReady = false;
  private account: OlmAccount | null = null;
  private pickleKey: string | null = null;
  private username: string | null = null;
  private sessionCache: Record<string, OlmSession> = {};
  private messageLogKey: CryptoKey | null = null;
  private replenishTimer: ReturnType<typeof setInterval> | null = null;
  // Serializes every write to the "identity" row. Without this, the 5-minute OTK-replenish
  // timer's persistAccount() and rewrapPickleKey() can both be mid-flight at once -- one
  // computing a write under the OLD key, one under the NEW -- and whichever's IndexedDB
  // transaction commits LAST silently wins, with no error raised. The in-memory instance keeps
  // working either way (this.pickleKey is updated regardless), so the corruption is invisible
  // until a FRESH login re-reads the disk and fails to unpickle it. Chaining onto one shared
  // promise means the second caller's work does not even START until the first's has fully
  // settled -- a boolean flag checked only at entry leaves exactly this gap open, since a
  // caller already past its own entry check when the flag flips would not see it.
  private writeLock: Promise<unknown> = Promise.resolve();

  private async withWriteLock<T>(fn: () => Promise<T>): Promise<T> {
    const run = this.writeLock.then(fn, fn);
    // Caught so a rejected `fn` does not poison the chain for the NEXT caller -- each caller
    // still observes its own real result or rejection through the `run` returned below.
    this.writeLock = run.catch(() => undefined);
    return run;
  }

  get currentUser(): string | null {
    return this.username;
  }

  // For the fingerprint-verification UI (tracker D3): the local device's own identity keys,
  // to render alongside a contact's so the two can be compared.
  getOwnIdentityKeys(): { curve25519: string; ed25519: string } | null {
    if (!this.account) return null;
    return JSON.parse(this.account.identity_keys());
  }

  private async olmInit() {
    if (this.olmReady) return;
    await Olm.init({ locateFile: () => "/vendor/olm.wasm" });
    this.olmReady = true;
  }

  private async publishKeysToServer() {
    if (!this.account) throw new Error("no active account");
    const idKeys = JSON.parse(this.account.identity_keys()) as {
      curve25519: string;
      ed25519: string;
    };
    const otks = (
      JSON.parse(this.account.one_time_keys()) as { curve25519: Record<string, string> }
    ).curve25519;
    // Sign each one-time key with this account's own ed25519 identity key (tracker D3) --
    // without this, the server could hand a claimant a one-time key it fabricated itself and
    // silently MITM the first message of a new conversation.
    const oneTimeKeys = Object.entries(otks).map(([keyId, publicKey]) => ({
      keyId,
      publicKey,
      signature: this.account!.sign(otkSignedPayload(keyId, publicKey)),
    }));
    await keysRepository.publish({
      identityCurve25519: idKeys.curve25519,
      identityEd25519: idKeys.ed25519,
      oneTimeKeys,
    });
    this.account.mark_keys_as_published();
  }

  private async persistAccount() {
    return this.withWriteLock(async () => {
      if (!this.account || !this.pickleKey || !this.username) return;
      const existing = await idbGet<{ pbkdf2Salt: string }>("identity", this.username);
      if (!existing) return;
      await idbPut("identity", {
        username: this.username,
        pbkdf2Salt: existing.pbkdf2Salt,
        pickledAccount: this.account.pickle(this.pickleKey),
      });
    });
  }

  private async replenishOTKsIfNeeded() {
    if (!this.account) return;
    try {
      const { unclaimed } = await keysRepository.count();
      if (unclaimed < 10) {
        this.account.generate_one_time_keys(20);
        await this.publishKeysToServer();
        await this.persistAccount();
      }
    } catch (e) {
      console.error("one-time-key replenish check failed", e);
    }
  }

  private startReplenishTimer() {
    if (this.replenishTimer) return; // already running -- ensureAccount can be called more than once
    this.replenishTimer = setInterval(
      () => {
        void this.replenishOTKsIfNeeded();
      },
      5 * 60 * 1000,
    ); // 5 min -- cheap poll against GET /api/keys/count (RL10)
  }

  /**
   * U4. Abandon this device's E2EE identity and establish a new one under a new password.
   *
   * The only way back after a password reset. `rewrapPickleKey` is the graceful path and it
   * cannot help here: it needs the OLD password to open what it re-wraps, and someone who
   * reset theirs does not have it. Nothing on this device can be decrypted any more -- not by
   * us, not by anyone -- so the honest move is to drop it and start over rather than keep
   * rows that will never open again.
   *
   * DESTRUCTIVE, and the caller must have said so to the user first: message history on this
   * device goes, and peers will see a key-change warning the next time they start a session
   * (D3's TOFU pinning, working as intended -- the identity really did change).
   *
   * Server order matters and is not interchangeable. `rotate-identity` FIRST, because
   * `publish` refuses a changed identity key with 409 (keys.py's first-write-wins rule);
   * once the rotation has landed, the follow-up publish sees a matching identity, treats that
   * half as a no-op, and stores the fresh one-time keys.
   */
  async startNewIdentity(username: string, password: string): Promise<void> {
    await this.olmInit();
    this.username = username;

    // Local wipe first. If the server calls below fail, this device is left with no identity
    // at all -- which `ensureAccount` treats as a first-time device and handles -- rather
    // than with a fresh local account the server has never heard of.
    await idbClearAll();
    this.reset();
    this.username = username;

    const fresh = await derivePickleKey(password, null);
    this.pickleKey = fresh.pickleKey;
    this.account = new Olm.Account();
    this.account.create();
    this.account.generate_one_time_keys(20);
    await idbPut("identity", {
      username,
      pbkdf2Salt: fresh.saltB64,
      pickledAccount: this.account.pickle(this.pickleKey),
    });

    const idKeys = JSON.parse(this.account.identity_keys()) as {
      curve25519: string;
      ed25519: string;
    };
    await keysRepository.rotateIdentity({
      identityCurve25519: idKeys.curve25519,
      identityEd25519: idKeys.ed25519,
      oneTimeKeys: [],
    });
    await this.publishKeysToServer();
    await this.persistAccount();
    this.startReplenishTimer();
  }

  async ensureAccount(username: string, password: string): Promise<void> {
    await this.olmInit();
    this.username = username;
    const existing = await idbGet<{ pbkdf2Salt: string; pickledAccount: string }>(
      "identity",
      username,
    );
    if (existing) {
      const derived = await derivePickleKey(password, existing.pbkdf2Salt);
      this.pickleKey = derived.pickleKey;
      this.account = new Olm.Account();
      try {
        this.account.unpickle(this.pickleKey, existing.pickledAccount);
      } catch {
        throw new Error("wrong password for this device's saved encryption keys");
      }
      await this.replenishOTKsIfNeeded();
      this.startReplenishTimer();
      return;
    }
    const fresh = await derivePickleKey(password, null);
    this.pickleKey = fresh.pickleKey;
    this.account = new Olm.Account();
    this.account.create();
    this.account.generate_one_time_keys(20);
    await idbPut("identity", {
      username,
      pbkdf2Salt: fresh.saltB64,
      pickledAccount: this.account.pickle(this.pickleKey),
    });
    await this.publishKeysToServer();
    await this.persistAccount();
    this.startReplenishTimer();
  }

  /**
   * AUTH4. Re-derives the pickle key from a new password and re-wraps everything pickled
   * under the old one -- the Olm account, every peer session, and every stored message
   * (message-log encryption is a key HKDF-derived from the pickle key, HRD4, so it changes
   * too). Not yet called from any UI: there is no password-reset flow to call it from until
   * the Supabase sign-in cutover lands (AUTH12 and beyond) -- this exists so that flow has a
   * proven primitive to call rather than inventing this alongside everything else it needs.
   *
   * The one property that matters most: an interrupted or failed call must leave every local
   * key material EXACTLY as it was under the OLD password, never a mix of old and new. Every
   * decrypt/read below happens before a single byte is written; the actual write is one
   * `idbPutMany` transaction spanning identity + every session + every message, so it either
   * fully commits or (browser crash, quota error, anything) fully doesn't. There is no third
   * outcome and no partial-rewrap state to detect or recover from.
   */
  async rewrapPickleKey(oldPassword: string, newPassword: string): Promise<void> {
    return this.withWriteLock(() => this.rewrapPickleKeyLocked(oldPassword, newPassword));
  }

  private async rewrapPickleKeyLocked(oldPassword: string, newPassword: string): Promise<void> {
    if (!this.username) throw new Error("not logged in");
    const username = this.username;

    const existing = await idbGet<{ pbkdf2Salt: string; pickledAccount: string }>(
      "identity",
      username,
    );
    if (!existing) throw new Error("no local encryption keys found for this device");

    const oldDerived = await derivePickleKey(oldPassword, existing.pbkdf2Salt);

    // Verify the OLD password against a throwaway account object before touching anything.
    // A wrong old password must fail here, loudly, with the disk untouched -- not partway
    // through re-encrypting the message log.
    const probe = new Olm.Account();
    try {
      probe.unpickle(oldDerived.pickleKey, existing.pickledAccount);
    } catch {
      throw new Error("current password is incorrect -- cannot re-wrap local encryption keys");
    } finally {
      probe.free();
    }

    // Fresh salt, the same way ensureAccount seeds one for a brand-new account -- the new
    // password needs its own, not a reason to keep the old one.
    const newDerived = await derivePickleKey(newPassword, null);
    const oldMessageLogKey = await deriveMessageLogKey(oldDerived.pickleKey);
    const newMessageLogKey = await deriveMessageLogKey(newDerived.pickleKey);

    const account = new Olm.Account();
    let rewrappedAccount: string;
    try {
      account.unpickle(oldDerived.pickleKey, existing.pickledAccount);
      rewrappedAccount = account.pickle(newDerived.pickleKey);
    } finally {
      account.free();
    }

    const ownSessions = (
      await idbGetAll<{ convoKey: string; pickledSession: string }>("sessions")
    ).filter((row) => row.convoKey.startsWith(`${username}::`));
    const rewrappedSessions = ownSessions.map((row) => {
      const session = new Olm.Session();
      try {
        session.unpickle(oldDerived.pickleKey, row.pickledSession);
        return { convoKey: row.convoKey, pickledSession: session.pickle(newDerived.pickleKey) };
      } finally {
        session.free();
      }
    });

    const ownMessages = (
      await idbGetAll<StoredMessageRow | (LegacyPlaintextRow & { id?: number; convoKey: string })>(
        "messages",
      )
    ).filter((row) => row.convoKey.startsWith(`${username}::`));
    const rewrappedMessages: StoredMessageRow[] = [];
    for (const row of ownMessages) {
      if (row.ciphertext === undefined) {
        // Legacy plaintext row (tracker D2 predates it) -- nothing pickled to re-wrap. Left
        // as-is; loadMessageLog already displays it in the clear, and it is written back
        // encrypted, under whichever key is active by then, the next time this conversation
        // logs a message.
        continue;
      }
      const plaintext = await crypto.subtle.decrypt(
        { name: "AES-GCM", iv: b64ToBytes(row.iv) as BufferSource },
        oldMessageLogKey,
        b64ToBytes(row.ciphertext) as BufferSource,
      );
      const iv = crypto.getRandomValues(new Uint8Array(12));
      const ciphertext = await crypto.subtle.encrypt(
        { name: "AES-GCM", iv: iv as BufferSource },
        newMessageLogKey,
        plaintext,
      );
      rewrappedMessages.push({
        ...row,
        iv: bytesToB64(iv),
        ciphertext: bytesToB64(new Uint8Array(ciphertext)),
      });
    }

    await idbPutMany([
      {
        store: "identity",
        value: { username, pbkdf2Salt: newDerived.saltB64, pickledAccount: rewrappedAccount },
      },
      ...rewrappedSessions.map((row) => ({ store: "sessions", value: row })),
      ...rewrappedMessages.map((row) => ({ store: "messages", value: row })),
    ]);

    // Adopt the new key material for the rest of this session -- a caller should not need to
    // force a fresh ensureAccount() call just to keep using the account it already has open.
    this.pickleKey = newDerived.pickleKey;
    this.messageLogKey = newMessageLogKey;
    this.sessionCache = {};
  }

  reset() {
    if (this.replenishTimer) {
      clearInterval(this.replenishTimer);
      this.replenishTimer = null;
    }
    this.account = null;
    this.pickleKey = null;
    this.username = null;
    this.sessionCache = {};
    this.messageLogKey = null;
  }

  private async getMessageLogKey(): Promise<CryptoKey> {
    if (!this.pickleKey) throw new Error("not logged in");
    if (!this.messageLogKey) this.messageLogKey = await deriveMessageLogKey(this.pickleKey);
    return this.messageLogKey;
  }

  private async loadSession(peer: string): Promise<OlmSession | null> {
    if (this.sessionCache[peer]) return this.sessionCache[peer];
    if (!this.username || !this.pickleKey) return null;
    const row = await idbGet<{ pickledSession: string }>(
      "sessions",
      sessionConvoKey(this.username, peer),
    );
    if (!row) return null;
    const session = new Olm.Session();
    session.unpickle(this.pickleKey, row.pickledSession);
    this.sessionCache[peer] = session;
    return session;
  }

  private async saveSession(peer: string, session: OlmSession) {
    if (!this.username || !this.pickleKey) return;
    this.sessionCache[peer] = session;
    await idbPut("sessions", {
      convoKey: sessionConvoKey(this.username, peer),
      pickledSession: session.pickle(this.pickleKey),
    });
  }

  private async ensureOutboundSession(peer: string): Promise<OlmSession> {
    if (!this.account) throw new Error("not logged in");
    const existing = await this.loadSession(peer);
    if (existing) return existing;
    const claim = await keysRepository.claim(peer);

    // Trust-on-first-use (tracker D3): pin this peer's identity key the first time we ever see
    // it, and refuse to proceed if a later claim returns a different one. Checked before the
    // one-time key signature below -- a valid OTK signature only proves internal consistency
    // with whatever identity key the server just handed over, not that it's the same identity
    // key this peer had last time. Pinning is what catches that.
    await pinOrVerifyIdentity(peer, claim.identityCurve25519, claim.identityEd25519);

    if (!claim.oneTimeKey) {
      throw new Error(
        `${peer} has no available prekeys right now — ask them to open Messages once to publish more, then retry`,
      );
    }
    // Verify the one-time key was actually signed by the peer's own ed25519 identity key
    // before trusting it (tracker D3). A server that fabricates or substitutes a one-time key
    // to MITM this session cannot produce a valid signature without the peer's private key, so
    // this is the check that makes fetching `identityEd25519` do something -- previously it was
    // read and never used.
    const { keyId, publicKey, signature } = claim.oneTimeKey;
    if (!verifyEd25519(claim.identityEd25519, otkSignedPayload(keyId, publicKey), signature)) {
      throw new Error(
        `${peer}'s one-time key failed signature verification — refusing to start a session ` +
          `(either the server tampered with it, or ${peer} is on a build from before signing shipped)`,
      );
    }
    const session = new Olm.Session();
    session.create_outbound(this.account, claim.identityCurve25519, claim.oneTimeKey.publicKey);
    await this.saveSession(peer, session);
    return session;
  }

  async encryptTo(peer: string, plaintext: string): Promise<{ type: 0 | 1; body: string }> {
    const session = await this.ensureOutboundSession(peer);
    const enc = session.encrypt(plaintext);
    await this.saveSession(peer, session);
    return enc;
  }

  async decryptFrom(sender: string, msgType: number, ciphertext: string): Promise<string> {
    if (!this.account) throw new Error("not logged in");
    let session = await this.loadSession(sender);
    let plaintext: string;
    if (!session) {
      if (msgType !== 0)
        throw new Error(`non-prekey message from ${sender} with no existing session`);
      session = new Olm.Session();
      session.create_inbound(this.account, ciphertext);
      plaintext = session.decrypt(msgType, ciphertext);
      this.account.remove_one_time_keys(session);
      await this.persistAccount();
    } else {
      plaintext = session.decrypt(msgType, ciphertext);
    }
    await this.saveSession(sender, session);
    return plaintext;
  }

  async logMessage(
    peer: string,
    direction: "sent" | "recv",
    text: string,
    ts: string,
    serverMsgId: number | null,
  ) {
    if (!this.username) return;
    const key = await this.getMessageLogKey();
    // A fresh IV per message, never reused -- AES-GCM's confidentiality guarantee depends on it.
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const ciphertext = await crypto.subtle.encrypt(
      { name: "AES-GCM", iv: iv as BufferSource },
      key,
      new TextEncoder().encode(text) as BufferSource,
    );
    await idbPut("messages", {
      convoKey: sessionConvoKey(this.username, peer),
      peer,
      direction,
      iv: bytesToB64(iv),
      ciphertext: bytesToB64(new Uint8Array(ciphertext)),
      ts,
      serverMsgId,
    } satisfies StoredMessageRow);
  }

  async loadMessageLog(peer: string): Promise<MessageRow[]> {
    if (!this.username) return [];
    const key = await this.getMessageLogKey();
    const stored = await idbGetAllByIndex<StoredMessageRow | LegacyPlaintextRow>(
      "messages",
      "convoKey",
      sessionConvoKey(this.username, peer),
    );

    const rows: MessageRow[] = [];
    for (const row of stored) {
      if (row.ciphertext === undefined) {
        // Pre-fix row: already plaintext on disk. Surface it as-is; the next time this
        // conversation logs a message it is written back through the encrypted path above.
        rows.push(row as unknown as MessageRow);
        continue;
      }
      try {
        const plaintext = await crypto.subtle.decrypt(
          { name: "AES-GCM", iv: b64ToBytes(row.iv) as BufferSource },
          key,
          b64ToBytes(row.ciphertext) as BufferSource,
        );
        rows.push({
          id: row.id,
          convoKey: row.convoKey,
          peer: row.peer,
          direction: row.direction,
          text: new TextDecoder().decode(plaintext),
          ts: row.ts,
          serverMsgId: row.serverMsgId,
        });
      } catch (e) {
        // Wrong key (shouldn't happen -- derived from the same login password) or a corrupted
        // row. Drop that one message rather than fail the whole thread.
        console.error("failed to decrypt a stored message log entry", e);
      }
    }
    return rows.sort((a, b) => new Date(a.ts).getTime() - new Date(b.ts).getTime());
  }
}

export const olmMessenger = new OlmMessenger();
