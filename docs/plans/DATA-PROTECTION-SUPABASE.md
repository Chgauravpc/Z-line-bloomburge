# Data protection remediation, on Supabase

The design for closing the nine **data protection and privacy** findings in
[INDUSTRY-READINESS.md](../INDUSTRY-READINESS.md) §Data protection (D1–D9), with managed Postgres
on Supabase as the durability and authorization substrate instead of the local `zlcg.db`.

Written 2026-07-31 against `main` @ `00958c1`. Every claim about current behaviour below was
re-read out of the code at that commit, not carried over from the audit — which was taken at
`619b5f2` on 2026-07-29 and has since gone stale in three places. Those corrections are §1,
and they change what some of the remediation items are.

**Nothing here is implemented.** This is the design and the sequence, not a progress report.

---

## 1. Corrections to the audit, before anything is built

### 1.1 Three findings are already closed and should be struck

| Backlog row | Audit said | Actually |
| --- | --- | --- |
| **2.10** — migrations for `zlcg.db` | "Alembic or a versioned script runner" | **Done.** `server/db.py:97-100` — `MIGRATIONS = [_BASELINE, _PROFILES]` behind a `PRAGMA user_version` ladder (`db.py:103-126`), refusing to run against a newer schema (`db.py:114-118`). Migration 1 is the verbatim `IF NOT EXISTS` baseline so a live v0 database adopts it as a no-op (rationale at `db.py:23-27`). |
| **1.11 / A12** — password-length 500 | "returns HTTP 500 instead of a 400" | **Done.** `server/routers/auth.py:47-48` rejects >72 bytes with a 400, and `auth.py:24-28` catches `ValueError` in `verify_password` so a legacy long password 401s rather than 500ing. |
| **1.15 / S4** — no Python lockfile | "declares floors only — `fastapi>=0.115`, `bcrypt>=4.0`" | **Done.** `requirements.txt` is exact pins throughout, `bcrypt==5.0.0`, `starlette==1.3.1` pinned directly because fastapi lets it float. The header comment records why. |

The `user_profiles` table (migration 2, `db.py:76-95`) is also the **precedent to copy** for D6 —
a per-user table keyed on `users.id`, JSON-in-`TEXT` for the list-valued column, with the
append-only discipline documented inline. It did not exist when the audit was written.

### 1.2 Three findings are worse than written

- **D3 understates the identity-key problem.** `POST /api/keys/publish` does
  `INSERT ... ON CONFLICT(user_id) DO UPDATE SET curve25519_key = excluded..., ed25519_key = excluded...`
  (`server/routers/keys.py:38-46`). So an identity key is not merely unverified — it is **silently
  overwritable on every call**, with no first-write-wins, no rotation ceremony, no change record and
  no peer notification. Anyone holding a session cookie can rotate the victim's identity key; so can
  the server, at will. The audit describes a server that *could* substitute keys. The server does not
  need to substitute anything: the write path is open.

- **D3 misses a second, independent MITM path.** `zentinel-ai/src/lib/olm/messages-stream.ts:33-44`
  takes `data.senderUsername` **from the server frame** and uses it both to select the Olm session
  and to label the stored message. Nothing binds that name to the ciphertext cryptographically. A
  server can attribute any message to any sender. Fixing key verification without fixing this leaves
  the attack intact in a different shape.

- **D2's blast radius extends past XSS: logout does not clear the transcript.**
  `messenger.ts:135-140` `reset()` clears the in-memory `account`, `pickleKey`, `username` and
  `sessionCache` and **touches IndexedDB not at all**. `idb.ts` exports `idbGet`, `idbPut` and
  `idbGetAllByIndex` and **no delete, clear or `deleteDatabase` of any kind** — so there is no code
  path in the application that can remove the plaintext log. Signing out of a shared machine leaves
  the full cleartext transcript, the PBKDF2 salt and the pickled account behind.

### 1.3 One suggested remedy is not achievable

Backlog **2.3** offers: *"Encrypt the local message log, **or drop it and re-derive from the server
on demand**."* The second half is not available. Olm is a forward-secret double ratchet: decrypting
advances the chain and the message key is destroyed, and the one-time key that opened the session is
consumed server-side (`keys.py:76-83`). Stored ciphertext is **not re-decryptable on demand**. Drop
the local log and messages become readable exactly once, then gone — which is not the feature.

**So D2 has one fix, not two: encrypt the log in place.** §D2 below is written on that basis.

### 1.4 Two gaps the D-section does not cover but this work must

- **Session tokens are stored in the clear.** `sessions.token TEXT PRIMARY KEY` (`db.py:36-41`),
  written verbatim from `secrets.token_urlsafe(32)` (`auth.py:32,36-39`) and matched by equality
  (`auth.py:52-57`). A leaked backup, a read replica or a support query is 30 days of live sessions
  (`auth.py:12`) for every user. This is squarely D1's problem — the whole point of D1 is that copies
  of this file will start existing — and the schema port is the one moment it is free to fix.
- **`messages` and `keys` have no tests at all.** No `tests/test_messages.py`, no
  `tests/test_keys.py`. The two routers holding all the ciphertext and all the key material are the
  two with zero coverage, while `tests/test_profile_store.py:128-129` is the only anonymous-rejection
  assertion pattern in the suite. Everything below needs those files to exist first.

---

## 2. The architecture decision

### 2.1 Only `zlcg.db` moves. The other four stay SQLite.

Five SQLite files sit beside the code. They are not the same kind of thing:

| Database | Contents | Moves? |
| --- | --- | --- |
| `zlcg.db` (`db.py:21`) | accounts, sessions, E2EE key material, ciphertext, profiles | **Yes — this is D1** |
| `ferc.db` (62 MB), `eia.db`, `puc.db`, `rag.db` | upstream public data, re-fetchable | **No** |

The four data stores hold no personal data, are gitignored precisely because they rebuild from
upstream, and moving them would buy nothing D1 asks for. One of them would also cost something
specific: `server/ferc_sql.py:31-50` sandboxes model-generated SQL with `sqlite3.set_authorizer` —
a default-deny authorizer, `ATTACH` denied, an object allowlist, a row cap and a wall-clock
watchdog. The audit calls it "the strongest security code in the repo." **`set_authorizer` has no
Postgres equivalent.** Rebuilding that sandbox out of Postgres roles, `SET ROLE`, `statement_timeout`
and grants is a real project with a real chance of being weaker than what exists. It is not in
scope here and should not be undertaken as a side effect of a durability fix.

This is a clean boundary: **the migration touches exactly the five tables in `db.py` plus the two
new ones D6 adds.**

### 2.2 Authorization goes in the database, via Postgres RLS keyed on a request-local setting

The tempting shape is: FastAPI connects with the Supabase `service_role` key, RLS is bypassed, and
authorization stays where it is today — in each handler. That is a straight lift-and-shift and it
buys nothing but backups. D5 exists because a handler returned too many rows
(`messages.py:33-39`); D6 adds two more tables full of per-user rows to get wrong the same way.

**Recommended: connect as a dedicated role that does not have `BYPASSRLS`, and scope every request
in the database.** Each request opens a transaction and does:

```sql
SET LOCAL app.user_id = '4711';     -- or not set at all, for an anonymous request
```

with policies written against it:

```sql
ALTER TABLE messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE messages FORCE ROW LEVEL SECURITY;   -- the owner is subject to policy too

CREATE POLICY messages_participant ON messages FOR SELECT USING (
      sender_id    = current_setting('app.user_id', true)::bigint
   OR recipient_id = current_setting('app.user_id', true)::bigint
);
```

**The load-bearing property: `current_setting('app.user_id', true)` returns `NULL` when unset**, so
`sender_id = NULL::bigint` is `NULL`, the policy does not pass, and the query returns nothing. An
unscoped request sees **zero rows, not all rows.** Fail-closed is the default and forgetting to scope
is a visible empty result rather than a silent cross-user leak. That is the entire argument for doing
this in the database rather than in Python, and it is the reason to accept the extra work.

Three consequences to build in deliberately:

- **`SET LOCAL`, never `SET`.** Supabase's pooler (Supavisor) in transaction mode hands a
  connection back to the pool at commit. `SET LOCAL` is transaction-scoped and unwinds; a bare `SET`
  is session-scoped and **persists onto the next borrower of that connection** — one user's
  `app.user_id` answering another user's query. This is the single worst failure mode available in
  this design, it is one keyword away, and it will not show up in a single-user test. Pin it with a
  test that runs two interleaved transactions on a pool of size 1.
- **Transaction mode disables prepared statements.** psycopg3 starts preparing after five executions;
  set `prepare_threshold=None` on the pool, or use the session-mode port (5432) and accept the lower
  connection ceiling.
- **The service role stays out of the request path entirely.** Migrations and administrative jobs use
  it; handlers never do. If a handler needs to read across users (an admin surface, 2.1), that is an
  explicit policy with an explicit role, not a bypass.

### 2.3 Our own auth stays, for now. Supabase Auth is a separate decision.

Supabase Auth (GoTrue) would hand us password reset, email verification, MFA, breached-password
checks and an OIDC/SAML path — i.e. most of A5, A8 and 4.2 — and it would stop our server from
ever seeing a plaintext password (`routers/auth.py:71-77`). It is very likely the right destination.
It is **not** part of this work, for two reasons that are about this codebase specifically:

1. **It would move the session out of an `HttpOnly` cookie.** The audit's §What is already right
   opens with the cookie being `HttpOnly` + `SameSite=Lax` with the flags pinned by test
   (`tests/test_auth_session.py:34-52`), and with the app being one origin by design
   (`server/spa.py:1-16`, `vite.config.ts:15-18` — every frontend path is relative, there is no
   configured base URL). A browser-held JWT, in an app with **no CSP at all** (verified: zero
   occurrences of `Content-Security-Policy` anywhere, and `server/main.py` has no `add_middleware`
   call of any kind) and a live plaintext-in-IndexedDB finding, is a downgrade. Do A7 and D2 first.
2. **It collides with the Olm pickle key.** The pickle key is PBKDF2-SHA256(login password, 150k)
   (`messenger.ts:17-36`), fed the raw password straight from
   `zentinel-ai/src/hooks/use-messages.ts:26`. Any change to how passwords are handled has to answer
   what re-wraps that key, and there is no re-key path today (the audit notes this under D2 as A8's
   problem). Answering it is §D2's job, and it is easier to answer once, against the current auth,
   than simultaneously with an identity-provider swap.

**So: Supabase Postgres now, Supabase Auth later, and design the RLS layer so the swap is cheap.**
`app.user_id` is deliberately *not* `auth.uid()`; when GoTrue arrives, the policies change in one
place and the setting becomes `request.jwt.claims`. Note that in the sequence, not in the code.

### 2.4 Migrations: keep the append-only discipline, change the mechanism

`PRAGMA user_version` does not exist in Postgres. Two candidates:

- **Supabase CLI migrations** (`supabase/migrations/NNNN_name.sql`, `supabase db push`) — platform
  native, append-only by convention, and it gives a local Postgres for tests via Docker.
- A hand-rolled `schema_migrations` table mirroring the existing ladder's shape.

**Recommended: Supabase CLI**, because §2.5 needs a local Postgres anyway and the CLI is how you get
one that matches production. Migration `0001` is the Postgres translation of `_BASELINE` + `_PROFILES`
as a single baseline — the existing SQLite ladder is not replayed, it is superseded, and `db.py`'s
`MIGRATIONS` list is deleted with it.

CLAUDE.md §3.6 still binds: **never edit a shipped migration.** `docs/RUNBOOK.md:353` says the same
("Bad migration shipped → append a new migration"). That rule survives the mechanism change intact.

### 2.5 The real cost: the offline test suite

CLAUDE.md §2 states it as a property worth protecting — *"1085 passing on this branch, fully
offline, no secrets needed."* A Postgres-backed `zlcg.db` threatens it, and the way that usually
gets resolved is the trap:

> **Rejected: keeping a SQLite path for tests and a Postgres path for production.** Two dialects
> means the tests stop testing what ships, and every finding in this document is a
> *data-handling* finding — exactly the class a dialect gap hides. The RLS design in §2.2 is
> not even expressible in SQLite, so the tests that matter most would be the ones that could not run.

**Recommended: scope the damage instead of avoiding it.** Only about five test files touch
`zlcg.db` — `test_auth_session.py`, `test_profile_store.py`, `test_db_migrations.py`, plus the new
`test_messages.py` and `test_keys.py` §1.4 requires. Mark those `@pytest.mark.pg`, run them against
a real Postgres (a `services: postgres:17` container in CI, `supabase start` locally), and leave the
other ~1080 exactly as they are: offline, no secrets, no Docker. `pytest -q -m "not pg"` stays the
command that works on a laptop with nothing installed.

Be honest in `RUNBOOK.md` about what that costs: **the auth, profile and messaging tests now need
Docker.** That is a real regression in developer setup and it should be written down rather than
discovered.

The existing seam makes this cheaper than it sounds: tests already swap the database by
monkeypatching the module constant (`tests/test_auth_session.py:23` sets `db.DB_PATH`), and
`get_db` reads it at call time (`db.py:131`). Keep that shape — a `db.DSN` read per call — and the
fixtures change shape but not strategy.

---

## 3. The port itself

Everything in §4 depends on this landing first. It is behaviour-preserving by intent: the same
endpoints, the same responses, the same tests (plus dialect fixtures), on a different database.

### P1 · Translate the schema, with the two changes worth making now (3 d)

| SQLite today | Postgres | Note |
| --- | --- | --- |
| `INTEGER PRIMARY KEY AUTOINCREMENT` | `BIGINT GENERATED ALWAYS AS IDENTITY` | `users.id`, `messages.id`, `one_time_keys.id` |
| `password_hash BLOB` | `bytea` | bcrypt output is bytes; keep it bytes |
| `created_at TEXT` / `expires_at TEXT` (ISO strings) | `timestamptz` | kills the lexicographic string comparison at `auth.py:55-56` |
| `industries TEXT` holding `json.dumps([...])` | `jsonb` | `routers/profile.py:54-64,186` adapts; the defensive decode there stays useful |
| `PRAGMA foreign_keys = ON` (`db.py:133`) | *(delete)* | always on |
| `INSERT ... ON CONFLICT DO UPDATE` | unchanged | Postgres syntax already |

Two schema changes to make **in the baseline**, because doing them later costs a migration on live
account data:

- **`sessions.token` becomes `token_sha256 bytea`** (§1.4). Store `sha256(token)`, look up by hash,
  keep the cookie value as-is. Existing rows cannot be converted (the hash is one-way from a value
  we hold, so in fact they can — hash them in the backfill) — either way, do it at cutover, not after.
- **`ON DELETE CASCADE` on every `user_id` FK** *except* the audit log D4 adds. Account deletion (D4)
  needs the cascade; the audit log must survive the account it describes, or "who deleted this
  account" is unanswerable.

### P2 · Port `db.py`'s connection layer (1 d)

`get_db()` (`db.py:129-141`) is connection-per-call: a fresh `sqlite3.connect`, `row_factory = Row`,
commit-on-clean-exit, rollback-on-exception. Replace with a `psycopg_pool.ConnectionPool` and a
context manager that additionally issues the `SET LOCAL app.user_id` from §2.2.

Two contract breaks to fix at the same time, both already documented in the code:

- **`sqlite3.Row` leaks into the app's types.** `auth.user_for_token` returns a Row and
  `routers/profile.py:83-86` carries a comment explaining that it has no `.get`. Use
  `psycopg.rows.dict_row` and delete the comment — a plain dict is what the rest of the code wanted.
- **`sqlite3.IntegrityError` is caught by name** for the duplicate-username 409
  (`routers/auth.py:62`). Becomes `psycopg.errors.UniqueViolation`.

**Free win, worth recording:** finding **O6** ("SQLite write contention will surface as 500s" —
`get_db` has no `timeout=` and `zlcg.db` has no WAL, so concurrent writers raise
`OperationalError: database is locked` and nothing catches it) is **resolved by this port**, not
worked around. Postgres MVCC does not take a database-wide write lock. Strike backlog row 2.11.

### P3 · The one query that changes meaning under Postgres (0.5 d)

`server/routers/keys.py:76-83` claims a one-time key:

```sql
UPDATE one_time_keys SET claimed = 1
 WHERE id = (SELECT id FROM one_time_keys WHERE user_id = ? AND claimed = 0 LIMIT 1)
 RETURNING key_id, public_key
```

SQLite serializes writers, so this is atomic there. **Under Postgres READ COMMITTED it is not.** Two
concurrent claims both evaluate the subquery, both pick the same `id`, the second blocks on the row
lock, then re-checks the `UPDATE`'s own `WHERE id = <that id>` — which still matches — and **returns
the same prekey to a second caller.** Two sessions established against one one-time key is a
cryptographic failure, not a race to shrug at.

Fix in the same commit as the port:

```sql
WITH claimed AS (
  SELECT id FROM one_time_keys
   WHERE user_id = $1 AND claimed = false
   ORDER BY id LIMIT 1
   FOR UPDATE SKIP LOCKED
)
UPDATE one_time_keys o SET claimed = true
  FROM claimed WHERE o.id = claimed.id
  RETURNING o.key_id, o.public_key;
```

**Test it with two concurrent transactions asserting two distinct `key_id`s.** A single-threaded test
passes against the broken version, which is why this one needs concurrency in the test and not just
in the reasoning.

### P4 · Cutover (1 d)

Copy the live `zlcg.db` rows into the new schema (hashing session tokens, or expiring all sessions
and making everyone log in once — the simpler and more defensible choice), verify counts per table,
keep the SQLite file as a cold artefact, and rehearse the rollback. `docs/RUNBOOK.md:354,356` is the
text to rewrite when this lands: *"`zlcg.db` lost → **Unrecoverable.** … Total"* stops being true,
which is the whole point.

---

## 4. The nine findings

### D1 — BLOCKING · One local disk, no backup → managed Postgres with PITR

`zlcg.db` holds every account, every session and all E2EE identity key material, on one disk, with
no backup, no replication, no point-in-time recovery, no offsite copy and no encryption at rest.
`RUNBOOK.md:354-356` correctly calls it unrecoverable and the only backup guidance in the file is
the imperative *"Back it up."* — no procedure, schedule, destination, retention or restore step.

**§3 is the fix.** Supabase provides encryption at rest and managed daily backups from the Pro plan,
with point-in-time recovery as a paid add-on above it. What §3 does *not* provide, and what has to be
built:

1. **A restore that has actually been performed.** Backlog 1.9 says "*rehearsed*" and it is the only
   part that matters — an untested backup is a belief. Restore into a scratch project, point a local
   server at it, log in as a real account, decrypt a real message. Write the steps into `RUNBOOK.md`
   §5 replacing the current one-line imperative, and put a date on the last rehearsal.
2. **An independent logical dump.** Managed backups protect against disk failure, not against
   account loss, a billing lapse, or a mistaken `DELETE` that replicates faithfully to every replica.
   A nightly `pg_dump`, encrypted with a key not stored in the same place, to storage outside the
   Supabase account.
3. **Session-token hashing** (§1.4, §P1). The moment backups exist, so do copies of the session
   table; unhashed tokens make every copy a credential store.

**A billing decision comes before a configuration change**, exactly as S1's branch protection does:
the free tier pauses an inactive project after about a week, so Pro is the floor, and PITR is an
add-on above that. Verify current pricing at decision time rather than trusting this sentence.

**Done when:** a restore has been performed end-to-end and dated in `RUNBOOK.md`, a nightly
encrypted logical dump lands outside the Supabase account, and the `RUNBOOK.md:354` "Total" data-loss
row is gone.

**Effort:** covered by §3, plus 1 d for the rehearsal and the dump job.

---

### D2 — CRITICAL · Plaintext transcript in IndexedDB → encrypt it in place

`logMessage` writes the cleartext body straight into IndexedDB (`messenger.ts:207-223`, `text` field
of `MessageRow` at `idb.ts:6-14`). The server holds only ciphertext; the browser holds a permanent
readable transcript. Per §1.3 the log cannot be dropped, so it must be encrypted. Per §1.2 there is
additionally no code path that can delete it.

**Design:**

1. **A random Content Encryption Key, not a password-derived one.** Generate 32 bytes on first use,
   hold it as a **non-extractable** `AES-GCM` `CryptoKey`, and store it wrapped. This matters
   concretely: the current pickle key is materialised as a 64-char hex **string** in a plain field
   (`messenger.ts:34-35,45`), which XSS can read out and exfiltrate; a non-extractable `CryptoKey`
   can be used but not read. libolm needs a string pickle key, so the *account* pickle cannot get
   this treatment — the message log can, and it is the bigger surface.
2. **Wrap the CEK under a KEK derived from the password, and record the KDF parameters.** The
   existing derivation stores only `pbkdf2Salt` (`idb.ts:4`) and **no iteration count**, so 150,000
   (`messenger.ts:31`) can never be raised for an existing device without breaking unpickle. Store
   `{v, kdf, iterations, salt}` beside the wrapped key so it can be raised later, and add
   domain separation (`info: "zlcg/olm-log/v1"`) so the log key and the pickle key are not the same
   bytes.
3. **Encrypt per row.** AES-GCM, a fresh 96-bit IV per row, `additionalData` binding the row to its
   `convoKey` and `id` so a row cannot be moved between conversations.
4. **Encrypt the index key too, or the fix is half a fix.** `convoKey` is `"me::peer"` and `peer` is
   a bare username (`idb.ts:5,8-9`), both plaintext, both indexed (`idb.ts:27`). Encrypting only
   `text` leaves **the complete contact graph and message timing in the clear** — who talks to whom
   and when, which for a finance product is frequently the more sensitive half. Replace the index key
   with `HMAC-SHA256(CEK, convoKey)`: deterministic, so the index still works; opaque, so it reveals
   nothing.
5. **Add the delete path that does not exist.** `idbClear()` and `idbDeleteDatabase()` in `idb.ts`,
   called from `reset()` (`messenger.ts:135-140`) on logout, with a "keep messages on this device"
   opt-in for people who want history. Today logout leaves everything (§1.2).
6. **Fix the README.** `README.md:93` claims keys are "encrypted at rest in IndexedDB with a key
   derived from your password." That is true of the account pickle and false of the message log
   beside it. It becomes true when this lands; until then it is a false security claim in the
   user-facing document.

**What this does not fix, stated plainly:** the KEK still derives from the login password, which the
server still receives in plaintext at `routers/auth.py:64,71-77`. At-rest protection and the
server-side credential remain non-independent. The genuine fix is a **separate E2EE passphrase** (or
a WebAuthn PRF-derived key), which is a product decision about a second thing users must remember —
see §7. Encrypting the log is worth doing *before* that decision, because it also defends against
machine access, profile theft and forensic recovery, none of which involve the server at all.

**Depends on:** nothing in §3 — this is entirely frontend and can proceed in parallel. Its value
against XSS specifically depends on **A7 (CSP)**, which has no CSP at all today and should land
alongside.

**Watch for:** a migration path for existing devices. On first run after the upgrade, read the
plaintext rows, encrypt them, delete the originals, in one IndexedDB transaction — and if it fails
part-way, the store must not end up half-readable with no record of which half.

**Done when:** `text`, `peer` and the index key are ciphertext at rest, the KDF parameters are
stored and raisable, logout can actually erase, and a manual inspection of the IndexedDB store in
devtools shows no message body and no username. **Effort: 3 d.**

---

### D3 — CRITICAL · No device verification → TOFU pinning, signed prekeys, bound senders

The ed25519 signing key is fetched and stored (`keys.py:45,87`) and **never read by the client** —
`messenger.ts:176` consumes only `identityCurve25519` and the one-time key. One-time keys are
unsigned (`keys.py:18-21` has no signature field; `messenger.ts:65-73` publishes raw pairs). There is
no fingerprint UI, no cross-signing, no key-change warning. Plus the two escalations in §1.2:
identity keys are silently overwritable, and sender attribution comes from a server-supplied string.

**Ordered by value per day of work, which is not the order the audit implies:**

1. **Trust-on-first-use pinning, client-side (1 d).** On the first `claim` for a peer, store their
   `identityCurve25519` **and** `identityEd25519` locally. On every subsequent claim, compare. A
   mismatch stops the send and shows a blocking warning. This is the cheapest item and it is the one
   that actually detects the attack — a substituted key is only useful if the client accepts it
   silently. Ship it first, before any UI.
2. **First-write-wins on the server, with a rotation record (0.5 d).** Change `keys.py:38-46` from a
   blind upsert to: insert if absent; if present and different, require an explicit rotation
   endpoint and **append a row to an `identity_key_history` table**. Peers read that history to
   distinguish "this user got a new laptop on Tuesday" from "someone swapped this key mid-conversation."
3. **Sign the one-time keys (1 d).** `Olm.Account.sign()` and `Olm.Utility().ed25519_verify()` exist
   in libolm but are **not declared in the runtime shim** — `olm-runtime.ts:3-21` omits `sign`,
   `Utility`, `matches_inbound` and `create_inbound_from`, and casts the module through
   `as unknown as OlmModuleShape` (`olm-runtime.ts:29`), so the primitives a verified implementation
   needs are not merely unused, they are unreachable. Widen the shim, sign each published prekey with
   the ed25519 key, add a `signature` field to `OneTimeKeyIn`/`OneTimeKeyOut`, and verify on claim
   against the *pinned* ed25519 key from step 1.
4. **Bind the sender cryptographically (1 d).** Stop trusting `data.senderUsername`
   (`messages-stream.ts:33-44`). Use `matches_inbound_from(identity_key, ...)` / `create_inbound_from`
   so an inbound pre-key message only establishes a session if it was authored by the holder of the
   pinned identity key for the claimed sender. The server's label becomes a routing hint that is
   checked, not an identity that is believed.
5. **Safety-number UI (3 d).** Render the ed25519 fingerprint as a comparable safety number, per
   conversation, with an out-of-band compare flow and a "verified" state that survives a reconnect.
   Loud, non-dismissable banner on an identity change for a previously-verified peer.

Also fix `keys.py:69,74`, which returns distinguishable 404s for "no such user" and "user has not set
up messaging yet" — an enrolment oracle on top of D5's directory leak.

**Until step 5 exists, state the E2EE claim with the caveat**, as backlog 2.4 says. `README.md` and
any marketing surface currently assert end-to-end encryption without qualification; with no
verification path, what is authenticated is the server's claim about identity, not identity.

**Done when:** a peer's key change is detected and surfaced, prekeys are signed and the signature is
verified against a pinned key, an inbound session cannot be established under a forged sender name,
and two users can compare a safety number. **Effort: 1.5 w.**

---

### D4 — HIGH · No retention, deletion or erasure → policy, cascade, export

There is no `DELETE FROM messages` anywhere, no `@router.delete` in the whole `server/` tree, no
expiry, no delete-for-me, no delete-for-everyone, no export, no account deletion and no consent
record. `messages.created_at` and `messages.delivered` are both written and never read
(`messages.py:90`). GDPR/CCPA subject-access and erasure requests cannot be served at all.

Postgres makes most of this cheap, which is a reason to sequence it after §3 rather than fight
SQLite for it:

1. **Retention.** A configurable policy, enforced by `pg_cron` on a schedule, with the horizon and
   the last run visible in the app rather than implied. Default to *no* automatic deletion and make
   the operator choose — a silent purge is its own data-loss incident.
2. **Delete-for-me and delete-for-everyone.** The first is local (D2's store, plus a server-side
   tombstone so history backfill does not resurrect it); the second deletes the row and pushes a
   tombstone over the existing WebSocket. Note honestly in the UI that delete-for-everyone cannot
   retract what a peer already decrypted and stored.
3. **Account deletion that erases.** `ON DELETE CASCADE` on the `user_id` FKs (§P1) makes this one
   statement — with the deliberate exception of the audit log, which must survive.
4. **Export.** A JSON bundle of profile, positions, orders, watchlist (D6) and the *plaintext*
   transcript, which only the browser can produce (§1.3) — so this is a client-side assembly with a
   server-side data half, not an endpoint.
5. **A consent record**, timestamped and versioned, so "what did this user agree to and when" has an
   answer.
6. **Move the hardcoded personal email out of source.** `config.py:1651` —
   `SEC_USER_AGENT = "ZLCG Terminal zlinecapital@gmail.com"` — is sent as the `User-Agent` on every
   SEC request (`sec_client.py:22`), where SEC mandates a real contact. It is duplicated in
   `docs/DATA-CONTRACTS.md:416-417`, `docs/RUNBOOK.md:36` and referenced in `.env.example:8-9`, so
   there are four places to change. `RUNBOOK.md:36` already lists it in the environment-variable
   table as though it were configurable, which it is not — making that true is the fix.
   *(Adjacent doc drift found while checking: `.env.example:8` cites `config.py:323`, the constant is
   at `1651`; `.env.example:3-4` cites `ferc_client.py:60` and `llm.py:50`, the reads are at `21` and
   `25`. Fix in the same pass.)*

**Also needed here, though the audit files it elsewhere:** `GET /api/messages/history/{username}`
returns **every message ever** with no `LIMIT`, no offset and no cursor (`messages.py:79-88`), and
performs an `UPDATE ... SET delivered = 1` as a side effect of a `GET` (`messages.py:89-92`). Retention
work is the natural moment to paginate it and move the delivery receipt to its own call.

**Done when:** a user can delete a message, export their data and delete their account; a retention
horizon is configurable and visibly enforced; and no personal email address is a source constant.
**Effort: 1 w.**

---

### D5 — HIGH · Public user directory → searched, capped, opt-out, RLS-enforced

`GET /api/users` returns every username on the deployment to any authenticated caller
(`messages.py:33-39`) — no pagination, no limit, no search, no visibility flag. It is polled every
15 s by the client (`use-messages.ts:63`). On a multi-customer deployment this is the client list,
handed to every client.

Full org-scoping is multi-tenancy (backlog 4.1) and is not available yet. What is available now, and
is most of the value:

1. **Require a search term of ≥ 3 characters and cap the result set.** A prefix search returning at
   most *N* matches is not a bulk dump, and it keeps discovery working. This alone converts the
   finding from "leaks the client list" to "confirms a guessed username," which is a different
   severity.
2. **Always return existing conversation partners** regardless of search, so open threads keep
   resolving.
3. **`users.discoverable boolean NOT NULL DEFAULT true`** plus a settings toggle. Default `true`
   preserves today's behaviour for existing accounts — defaulting to `false` would silently break
   discovery for everyone, which is the kind of "personalisation as a substitute for coverage"
   failure CLAUDE.md §6.7 warns about.
4. **Enforce it in RLS, not only in the handler** (§2.2). This is the finding that most justifies
   the RLS design: a policy that a user is visible only when `discoverable`, or self, or a
   conversation partner, makes the bulk dump unexpressible rather than merely un-written.
5. Keep it cheap — it is polled every 15 s. Index the prefix search; consider raising the poll
   interval while you are there.

**Done when:** an unsearched call returns only the caller's contacts, a search is capped and
minimum-length, a user can opt out, and the RLS policy denies a cross-user read even if a handler
asks for one. **Effort: 2 d.**

---

### D6 — HIGH · Client-only portfolio state → per-user tables behind RLS

Positions, orders and the watchlist live solely in `localStorage`: `"zt-positions"`
(`positions.ts:24`), `"zt-demo-orders"` (`orders.ts:24`, capped at 100), `"zt-watchlist"`
(`watchlist.ts:3`). Clearing browser data destroys them, they do not follow the user, they are never
backed up, and nothing server-side can alert or reconcile against a portfolio.

**This reverses a documented decision and the plan should say so.** `positions.ts:12-14` argues the
local choice explicitly ("Local, not server-side, on purpose … Clearing site data clears them"), and
`orders.ts:9-10` does the same. The counter-argument is D6 itself: no backup, no second device, and
no server-side view means no alerting, no reporting and no reconciliation — and CLAUDE.md §6.2 P1-d
already settled the general question the other way (profile is server-side, keyed on `users.id`).

**Design:**

1. **Three tables, migration 3+, mirroring `user_profiles`'s shape** (`db.py:76-95`), all with RLS
   policies keyed on `app.user_id`. Watchlist is `(user_id, symbol)`; orders keep the existing
   `MAX = 100` newest-first cap (`orders.ts:25,57`) as a server-side constraint rather than a client
   convention.
2. **Keep the lots.** `positions.ts:54-58` averages a new buy into an existing row and discards the
   individual lot, so `avgCost` is a lossy recomputed mean with no timestamp. A server-side table is
   the moment to store lots and derive the average, or to record deliberately that we are not. Do not
   port the lossiness by accident.
3. **Keep the three stores' interface.** Each is a module-level singleton plus a
   `useSyncExternalStore` hook, consumed at seven sites (`portfolio.tsx`, `order-ticket.tsx`,
   `command-bar.tsx`, `universe-table.tsx`, `watchlist.tsx`, `terminal-sidebar.tsx`, `profile.tsx`).
   Swap the persistence behind `readStored`/`persist` and the consumers do not change.
4. **Anonymous users keep working.** Everything except MSG works logged-out today and this must not
   change it (CLAUDE.md §6.2 P1-c). Logged out → `localStorage`, exactly as now. Logged in → server,
   with a one-time "import the 4 positions from this browser?" prompt. Never a silent merge, and
   never a silent discard.
5. **Leave `tab-order.ts` and the theme alone.** `tab-order.ts:7` argues it is a view preference
   rather than a fact about the user, and that is right.

**Done when:** a position survives clearing site data and appears on a second browser, a logged-out
user's experience is unchanged, and no local data is discarded without being offered for import.
**Effort: 4 d.**

---

### D7 — MEDIUM · Unbounded writes → bounds at three layers

`SendRequest.ciphertext` is an unconstrained `str` (`messages.py:21`) and there is no request body
limit anywhere: no `max_body`, no `Content-Length` check, no `uvicorn.run(...)` call to configure,
and **`server/main.py` has no `add_middleware` call at all** — so this would be the first middleware
in the app. `PublishKeysRequest.oneTimeKeys` is likewise an unbounded list (`keys.py:21`) of
unbounded strings, inserted row-per-item (`keys.py:47-51`) with no per-user quota. The only `Field`
constraints in the entire router tree are numeric ones in `options.py:163-172`.

**The in-repo precedent is the modeling upload, which got this right, and the trick is worth
copying exactly.** `model_copilot.py:1179` reads `await file.read(MODELING_UPLOAD_MAX_BYTES + 1)` —
capped **before** validation, with the comment at `:1177-1178` explaining that an unbounded read
lets a large upload allocate before any size check can run — and `uploads.py:78-81` then rejects on
`>`. The `+ 1` is what makes the comparison able to detect over-limit rather than silently truncate
at exactly the limit.

Three layers, because each catches what the others cannot:

1. **A body-size middleware** rejecting over-large requests at the boundary with a 413, so nothing
   downstream allocates. Generalise the per-endpoint cap that `config.py:1773-1779` deliberately
   scoped narrowly.
2. **Pydantic `Field(max_length=...)`** on `ciphertext`, `recipientUsername`, the key fields, and
   `max_length` on the `oneTimeKeys` list. Also bound `msgType`, which today accepts any int
   including negative (Olm defines 0 and 1).
3. **A Postgres `CHECK` constraint** on `ciphertext` length and a per-user row cap on
   `one_time_keys`, so a future handler cannot reintroduce the hole.

WebSocket inbound frames are also unbounded (`messages.py:114-115`, where the received text is read
and discarded) — cap them or stop reading them.

**Done when:** an over-large send is rejected with a 413 before allocation, the caps are pinned by
test at each layer, and the database refuses an over-long row. **Effort: 1 d.**

---

### D8 — MEDIUM · One-time-key exhaustion → rate limit, replenish properly, fallback key

`claim_keys` consumes a prekey per call (`keys.py:76-83`) with no rate limit, no cooldown, no
attribution and no log. Any authenticated account can drain another user's pool in a loop; once
drained, `messenger.ts:170-174` raises and new conversations with that user fail. There is no
rate-limiting middleware or library anywhere in `server/` — every `throttle`/`ratelimit` hit in the
codebase is *outbound* politeness to yfinance, SEC, FERC or EIA.

Three parts, and the replenishment half is as important as the limit:

1. **Rate-limit the claim**, per caller and per target. Because the app is heading multi-instance
   (O1) an in-process counter would be wrong the moment there are two workers — put the counter in
   Postgres (a small `rate_limit_events` table with a partial index on a recent window). It doubles
   as the failed-login record that **A6** needs, which is the argument for building it here rather
   than reaching for an in-memory limiter.
2. **Fix replenishment, which is broken independently of the attack.**
   `replenishOTKsIfNeeded` (`messenger.ts:88-100`) tops up below 10 — but is called **only** from the
   existing-device login path (`messenger.ts:118`), so it runs once per login and never again. A
   long-lived session that gets drained mid-session never refills, and failures are swallowed to
   `console.error` (`:97-99`) so it is invisible. Trigger it after every consumption
   (`messenger.ts:198`) and on an interval, and surface a failure.
   Note the related bug on that path: `persistAccount` returns silently without saving if the
   identity row is missing (`messenger.ts:77-86`), so an OTK removal can be lost.
3. **Publish a signed fallback key** so exhaustion degrades instead of failing —
   `keys.py:76-83` has no last-resort concept, making a drained pool a hard failure. Verify the
   vendored `/vendor/olm.wasm` build exposes `generate_fallback_key`/`unpublished_fallback_key`
   before designing around it; if it does not, this reduces to a documented limitation.

**Done when:** a claim loop is throttled and logged, a drained pool refills without a re-login, and
a user with zero prekeys can still be messaged. **Effort: 1 d** (excluding the shared limiter
infrastructure, which A6 also pays for).

---

### D9 — MEDIUM · No secret management → a real store, rotation, and one new critical secret

The call-time read pattern is right and the audit says so: each of `llm.py:24-25`,
`ferc_client.py:19-21`, `eia_client.py:22-23`, `embeddings.py:21-24` reads `os.environ` inside a small
accessor, strips it, defaults to `""`, and pairs it with an `available()` gate. Nothing is captured at
import; nothing is written to disk; there is no `load_dotenv` anywhere. Six env vars total, plus the
PUC Socrata token whose variable *name* is instance data (`puc/socrata_adapter.py:32`).

What is missing is everything around it: no secret store, no rotation procedure, no expiry tracking,
and an unencrypted `.env` in the repo root as the documented delivery mechanism (`RUNBOOK.md` §1 —
*"Source it in the shell you start uvicorn from"*).

**This migration makes it worse before it makes it better, and that needs saying:** the Postgres
connection string becomes **the most sensitive secret in the system** — it grants read/write access
to every account, every session and all key material. It must never live in a `.env` on a developer's
disk. Neither may the `service_role` key.

1. **Use the deploy platform's secret manager** for `DATABASE_URL`, the service-role key and the four
   API keys, injected as environment variables at process start. The call-time read pattern needs no
   change — it is already the right shape and should be preserved, not replaced.
2. **Rotation, written down and rehearsed once per secret.** `.env.example:14-17` notes the FERC key
   is tied to a named individual and throttled per key, and that their docs warn explicitly about
   exposure — so at minimum that one needs an owner and a rotation date.
3. **No long-lived `.env` on any host.** Local development keeps `.env`; deployed environments do
   not. `RUNBOOK.md` §1 needs to describe two paths instead of one.
4. **Supabase Vault** (pgsodium) is available for secrets that belong *in* the database, but it is
   not where `DATABASE_URL` can live — chicken and egg. Keep it in mind for D4's export signing keys
   and anything similar, not for bootstrap credentials.
5. Fix the `.env.example` line-number drift noted in §D4.

The audit also observes there is no per-user API key concept, which is what would make **A2**'s
shared-LLM-quota problem solvable. That is A2's work; note the dependency and leave it.

**Done when:** no deployed process reads a secret from a file on disk, every secret has a named owner
and a rotation date, and `DATABASE_URL` has never been written to a developer's `.env`.
**Effort: 2 d.**

---

## 5. Sequencing

```
  ┌─ P1 schema port ─ P2 connection layer ─ P3 the OTK claim race ─ P4 cutover ─┐
  │  (§3 — everything server-side waits on this)                                │
  │                                                                             ├─► D1  backup + rehearsed restore
  │                                                                             ├─► D5  directory (needs RLS)
  │                                                                             ├─► D6  portfolio tables (needs RLS)
  │                                                                             ├─► D4  retention / erasure / export
  └─ P0 tests for messages + keys ──────────────────────────────────────────────┘      (needs D6 for the export bundle)

  D2  encrypt the local log ─────────── parallel, frontend only. Pair with A7 (CSP).
  D3  1 TOFU pin → 2 first-write-wins → 3 signed prekeys → 4 sender binding → 5 safety numbers
  D7  write bounds ──────────────────── parallel, cheap, do it early
  D8  claim limit ──────────────────── needs the shared limiter; shares it with A6
  D9  secret management ────────────── must land WITH P4, not after (DATABASE_URL)
```

**Hard ordering constraints, as opposed to preferences:**

- **`tests/test_messages.py` and `tests/test_keys.py` come first (P0).** Those two routers have no
  tests at all (§1.4). Porting the database under untested endpoints means any regression is
  invisible, and D3, D5, D7 and D8 all edit them. Copy the anonymous-rejection shape from
  `tests/test_profile_store.py:128-129`, which is the only instance of it in the suite.
- **P3 is not optional and not deferrable.** Shipping the port without `FOR UPDATE SKIP LOCKED`
  introduces a prekey-reuse bug that no single-threaded test detects.
- **D9 lands with P4, not after.** The cutover creates `DATABASE_URL`; if the first thing that
  happens to it is being pasted into a `.env`, it is in shell history and on disk permanently.
- **D5 and D6 want RLS to exist**, so they follow §3. D6 also gates D4's export bundle.
- **D2 and D3 are independent of Supabase entirely** and are the right work to hand a second
  conversation. D3 step 1 (TOFU pinning, ~1 d) is the highest value-per-day item in this whole
  document and should not wait behind a database migration.

**Rough total: 5–6 weeks** for one developer familiar with the codebase — §3 is about a week, D3
alone is a week and a half, and the rest is roughly two and a half.

---

## 6. Verification

Per-item "done when" clauses are in §4. Across the whole change:

1. **`pytest -q -m "not pg"` still passes offline with no secrets and no Docker** — the property
   CLAUDE.md §2 names, and the one most at risk (§2.5). Count the tests before and after; a drop is a
   regression to explain, not a rounding error.
2. **`pytest -q` against a real Postgres**, in CI on a service container and locally via
   `supabase start`. Includes the two concurrency tests that only fail on a real database: the
   `SET LOCAL` pool-leak test (§2.2) and the two-transaction OTK claim test (§P3).
3. **An RLS negative test per table.** Open a transaction *without* setting `app.user_id` and assert
   every user-scoped `SELECT` returns zero rows. This is what proves the fail-closed property is real
   and not just intended.
4. **Restore rehearsal, dated** (D1). Restore into a scratch project, log in as a real account,
   decrypt a real message, record the date in `RUNBOOK.md`.
5. **Manual devtools inspection for D2.** Open Application → IndexedDB and confirm no message body,
   no username and no readable `convoKey`. This one needs eyes; a passing unit test on the crypto
   helper does not prove the write path uses it.
6. **Drive the real thing over HTTP for D3.** CLAUDE.md §3.8: *test the agent, not just the engine* —
   the same logic applies here. Two browser profiles, two accounts, send a message, then swap an
   identity key directly in the database and confirm the second client refuses and warns. Green
   crypto unit tests have sat on top of a client that never called them.
7. **Documentation that stops being false.** `RUNBOOK.md:354,356` (unrecoverable → restore
   procedure), `RUNBOOK.md` §1 (one `.env` path → two), `RUNBOOK.md:36` and `.env.example`
   (`SEC_USER_AGENT` becomes genuinely env-driven, plus the line-number drift),
   `README.md:93` (the at-rest claim becomes true), `INDUSTRY-READINESS.md` rows 2.10/2.11/1.11/1.15
   (struck per §1.1 and §P2), and `INDUSTRY-READINESS-TRACKER.csv` D1–D9.

---

## 7. Risks

| Risk | Mitigation |
| --- | --- |
| **`SET` instead of `SET LOCAL` leaks one user's scope onto another's pooled connection.** The worst outcome available here, one keyword away, and invisible in single-user testing. | §2.2. A test with a pool of size 1 and two interleaved transactions. Grep for `SET ` without `LOCAL` in a lint rule. |
| **The prekey-reuse race (§P3).** Passes every single-threaded test; corrupts session establishment in production. | Concurrent-transaction test, written before the port. |
| **The offline test suite quietly becomes a Docker-required suite.** The thing CLAUDE.md §2 promises, lost by drift rather than decision. | §2.5's `pg` marker, and asserting the non-`pg` count in CI so a test silently acquiring a database dependency fails. |
| **A dual-dialect codebase.** The likely response to §2.5, and it makes tests stop testing what ships. | Rejected explicitly in §2.5. One dialect. |
| **D2 encrypts the body and leaves the contact graph.** The obvious implementation encrypts `text` and keeps `convoKey`/`peer` plaintext because they are the index. | §D2 item 4 — `HMAC(CEK, convoKey)` as the index key. Assert in the devtools check, not just in a unit test. |
| **D3 ships steps 3–5 without step 1.** Signed prekeys and a fingerprint UI while the client still accepts a changed identity key silently: the appearance of verification with none of it. | Ship TOFU pinning first. It is the only step that detects the attack; the rest make it legible. |
| **Migrating `ferc.db` "for consistency."** Would destroy the `sqlite3.set_authorizer` sandbox — the strongest security code in the repo — as a side effect of a durability fix. | §2.1. Out of scope, in writing. |
| **D6 defaults to server-side for logged-out users** and quietly discards a local portfolio, or silently merges two. | §D6 item 4. Explicit import prompt; never a silent merge or discard. |
| **`DATABASE_URL` in a `.env`.** The path of least resistance at the exact moment it is created. | §D9, sequenced *with* P4 rather than after it. |
| **Supabase's free tier pauses the project** after about a week of inactivity — silently, on the database holding every account. | Pro is the floor (D1). Confirm current pricing and pause policy at decision time. |
| **"Cloud" read as "cloud-hosted."** This makes the *data* cloud-resident and durable. The FastAPI process still runs wherever it runs, and O1 (in-process quote cache, modeling stores, WS registries, LLM budget) still means exactly one instance. | Stated here. Hosting the app is O1/O3/O4; a single managed instance is a small add on top of this, horizontal scale is not. |

---

## 8. Decisions needed from a human before this starts

1. **Supabase plan.** Pro is the floor for D1 (free pauses on inactivity); PITR is a paid add-on
   above it. A billing decision gates a configuration change, the same way S1's branch protection
   does — worth settling in the same conversation rather than discovering during implementation.
2. **A separate E2EE passphrase, or not?** §D2 closes the plaintext-at-rest hole but leaves the
   wrapping key derived from the login password, which the server sees. Making them independent
   means a second secret users must remember and can lose — with no recovery, because there is
   nothing to recover it with. Recommendation: **not now.** Encrypt the log first, revisit alongside
   Supabase Auth, where MFA and recovery codes give it somewhere to live.
3. **Supabase Auth: in this project or the next one?** Recommendation: **the next one**, per §2.3 —
   after A7 (CSP) and D2, and designed for from the start via `app.user_id`.
4. **Retention default.** No automatic deletion (safe, but the GDPR answer stays "we keep everything
   until asked"), or a default horizon (defensible, but a silent purge is a data-loss incident with
   a policy attached). Recommendation: **no automatic deletion, operator must choose**, and make the
   horizon and last run visible in the app.
5. **Does the `SEC_USER_AGENT` contact stay a personal address** once it moves to configuration
   (§D4 item 6)? SEC requires a real, monitored contact, so this is a "who gets the 403 email"
   question, not just a config move.
