const IDB_NAME = "zt-messaging";
// v2 added "verifiedContacts" (manual verification). v3 adds "pinnedIdentities" (automatic
// trust-on-first-use, see verification.ts) -- a different mechanism from verifiedContacts:
// TOFU pins silently on first contact and blocks on any later mismatch, with no user action
// required, where verifiedContacts only ever changes when the user explicitly confirms a
// fingerprint out of band. Bumped rather than left at 2 because IndexedDB only runs
// `onupgradeneeded` -- and so only creates a new store on an existing database -- when the
// requested version is greater than what is already stored.
const IDB_VERSION = 3;

export type IdentityRow = { username: string; pbkdf2Salt: string; pickledAccount: string };
export type SessionRow = { convoKey: string; pickledSession: string };
export type MessageRow = {
  id?: number;
  convoKey: string;
  peer: string;
  direction: "sent" | "recv";
  text: string;
  ts: string;
  serverMsgId: number | null;
};

function idbOpen(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(IDB_NAME, IDB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains("identity"))
        db.createObjectStore("identity", { keyPath: "username" });
      if (!db.objectStoreNames.contains("sessions"))
        db.createObjectStore("sessions", { keyPath: "convoKey" });
      if (!db.objectStoreNames.contains("messages")) {
        const s = db.createObjectStore("messages", { keyPath: "id", autoIncrement: true });
        s.createIndex("convoKey", "convoKey");
      }
      if (!db.objectStoreNames.contains("verifiedContacts"))
        db.createObjectStore("verifiedContacts", { keyPath: "peer" });
      if (!db.objectStoreNames.contains("pinnedIdentities"))
        db.createObjectStore("pinnedIdentities", { keyPath: "peer" });
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

export async function idbGet<T>(store: string, key: string): Promise<T | null> {
  const db = await idbOpen();
  return new Promise((resolve, reject) => {
    const req = db.transaction(store, "readonly").objectStore(store).get(key);
    req.onsuccess = () => resolve((req.result as T) ?? null);
    req.onerror = () => reject(req.error);
  });
}

export async function idbPut(store: string, value: unknown): Promise<void> {
  const db = await idbOpen();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(store, "readwrite");
    tx.objectStore(store).put(value);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export async function idbGetAllByIndex<T>(
  store: string,
  indexName: string,
  key: string,
): Promise<T[]> {
  const db = await idbOpen();
  return new Promise((resolve, reject) => {
    const req = db.transaction(store, "readonly").objectStore(store).index(indexName).getAll(key);
    req.onsuccess = () => resolve((req.result as T[]) ?? []);
    req.onerror = () => reject(req.error);
  });
}

// No store here is indexed by username -- "identity" is keyed by username itself, but
// "sessions"/"messages" key on convoKey ("${username}::${peer}"), with no username-prefix
// index. A full-store scan, filtered client-side on the prefix, is the only way to find every
// row belonging to one user (AUTH4's pickle-key re-wrap). Fine at this scale: one person's
// local session/message history, not a shared table.
export async function idbGetAll<T>(store: string): Promise<T[]> {
  const db = await idbOpen();
  return new Promise((resolve, reject) => {
    const req = db.transaction(store, "readonly").objectStore(store).getAll();
    req.onsuccess = () => resolve((req.result as T[]) ?? []);
    req.onerror = () => reject(req.error);
  });
}

// AUTH4. A single IndexedDB transaction across every store touched, so a pickle-key re-wrap
// (identity + every session + every message, all re-encrypted under a new key) commits as one
// atomic unit. Browser-crash-mid-write is the failure this exists to rule out: IndexedDB
// guarantees a transaction either fully commits or leaves every store exactly as it was --
// there is no partial state where some rows are under the old key and others the new one,
// which would be undetectable and unrecoverable (no row carries a marker saying which key it
// needs). Looping idbPut per row, across separate transactions, could not make that guarantee.
export async function idbPutMany(items: { store: string; value: unknown }[]): Promise<void> {
  if (items.length === 0) return;
  const db = await idbOpen();
  const storeNames = [...new Set(items.map((i) => i.store))];
  return new Promise((resolve, reject) => {
    const tx = db.transaction(storeNames, "readwrite");
    for (const { store, value } of items) tx.objectStore(store).put(value);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

/**
 * U4. Wipe every store this device holds for the E2EE identity, in ONE transaction.
 *
 * Only reachable from the post-password-reset recovery path, and destructive by design: the
 * pickle key is derived from the password, so after a reset none of this can be decrypted by
 * anyone -- keeping it would leave permanently unreadable rows that only get in the way of
 * establishing the new identity.
 *
 * One transaction across every store for the same reason `idbPutMany` uses one: a half-wiped
 * device (fresh identity, stale sessions pickled under a key that no longer exists) is a
 * state nothing downstream can detect or recover from.
 */
export async function idbClearAll(): Promise<void> {
  const db = await idbOpen();
  const storeNames = [
    "identity",
    "sessions",
    "messages",
    "verifiedContacts",
    "pinnedIdentities",
  ].filter((s) => db.objectStoreNames.contains(s));
  if (storeNames.length === 0) return;
  return new Promise((resolve, reject) => {
    const tx = db.transaction(storeNames, "readwrite");
    for (const store of storeNames) tx.objectStore(store).clear();
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}
