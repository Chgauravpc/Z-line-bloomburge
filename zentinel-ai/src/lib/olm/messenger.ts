import { Olm, type OlmAccount, type OlmSession } from "./olm-runtime";
import { idbGet, idbGetAllByIndex, idbPut, type MessageRow } from "./idb";
import { keysRepository } from "@/lib/repositories/keys-repository";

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

class OlmMessenger {
  private olmReady = false;
  private account: OlmAccount | null = null;
  private pickleKey: string | null = null;
  private username: string | null = null;
  private sessionCache: Record<string, OlmSession> = {};

  get currentUser(): string | null {
    return this.username;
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
    const oneTimeKeys = Object.entries(otks).map(([keyId, publicKey]) => ({ keyId, publicKey }));
    await keysRepository.publish({
      identityCurve25519: idKeys.curve25519,
      identityEd25519: idKeys.ed25519,
      oneTimeKeys,
    });
    this.account.mark_keys_as_published();
  }

  private async persistAccount() {
    if (!this.account || !this.pickleKey || !this.username) return;
    const existing = await idbGet<{ pbkdf2Salt: string }>("identity", this.username);
    if (!existing) return;
    await idbPut("identity", {
      username: this.username,
      pbkdf2Salt: existing.pbkdf2Salt,
      pickledAccount: this.account.pickle(this.pickleKey),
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
  }

  reset() {
    this.account = null;
    this.pickleKey = null;
    this.username = null;
    this.sessionCache = {};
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
    if (!claim.oneTimeKey) {
      throw new Error(
        `${peer} has no available prekeys right now — ask them to open Messages once to publish more, then retry`,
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
    await idbPut("messages", {
      convoKey: sessionConvoKey(this.username, peer),
      peer,
      direction,
      text,
      ts,
      serverMsgId,
    } satisfies MessageRow);
  }

  async loadMessageLog(peer: string): Promise<MessageRow[]> {
    if (!this.username) return [];
    const rows = await idbGetAllByIndex<MessageRow>(
      "messages",
      "convoKey",
      sessionConvoKey(this.username, peer),
    );
    return rows.sort((a, b) => new Date(a.ts).getTime() - new Date(b.ts).getTime());
  }
}

export const olmMessenger = new OlmMessenger();
