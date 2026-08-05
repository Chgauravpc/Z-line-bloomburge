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
