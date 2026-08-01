# Deployment readiness sheet — legend and critical path

Companion to [DEPLOYMENT-READINESS-SHEET.csv](DEPLOYMENT-READINESS-SHEET.csv): **132 changes**
across 16 domains, everything needed to take this backend from "runs on a laptop" to "runs in
production and is functional there."

Built 2026-07-31 against `main` @ `00958c1`, with every claim re-read out of the code rather than
carried over from [INDUSTRY-READINESS.md](../INDUSTRY-READINESS.md) — which was audited at
`619b5f2` and is stale in several places (its CI findings are largely closed; three of its data
findings are closed; two of its remedies are wrong).

**Nothing here is implemented.** The `Status` column is `Not started` on all 132 rows.

**Revised 2026-07-31 after a self-review against the repo** — 37 rows corrected, 13 added, 1 dropped.
See [Errata](#errata--what-the-self-review-changed), which is the most important section here if you
read an earlier version.

## How this differs from the existing tracker

`INDUSTRY-READINESS-TRACKER.csv` is **finding-oriented** — one row per problem, 45 rows. This sheet
is **change-oriented** — 132 rows, one per unit of work, with dependencies and a verification step. They
are complementary: the `Addresses` column maps each change back to the findings it closes, and some
changes (the container, the migrations, the health probes, the pooler settings) close no numbered
finding because the audit predates the question.

## Columns

| Column | Meaning |
| --- | --- |
| `ID` | Stable reference, prefixed by domain (`DB`, `AC`, `RL`, `CFG`, `SEC`, `IMG`, `PLAT`, `CI`, `REL`, `OBS`, `HRD`, `CMP`, `QA`, `DOC`, `FE`, `SC`) |
| `Change` | What to do, with the `file:line` it applies to |
| `What breaks without it` | The consequence — written so the row can be de-prioritised on evidence rather than vibes |
| `Severity` | Blocking / Critical / High / Medium / Low |
| `Gate` | Which tier it belongs to — see below |
| `Effort` | Engineering time for someone familiar with this codebase. `included in X` means it is not separately schedulable |
| `Depends on` | Other IDs that must land first |
| `Verification` | How you know it worked. Several are deliberately negative tests |
| `Addresses` | Findings from `INDUSTRY-READINESS.md` (`-` = not in the audit) |

## The four gates

| Gate | Rows | Meaning |
| --- | --- | --- |
| **T1 Deploy** | 79 | Required before a first production deployment exists at all |
| **T2 Operate** | 41 | Required before you can run it responsibly — restart, observe, roll back |
| **Compliance** | 9 | Required before holding another organisation's data |
| **T3 Scale** | 3 | Deferred. More than one instance |

**T3 is deliberately last and it is only three rows.** `SC1` (moving process-local state out of
process) blocks scaling, high availability and zero-downtime deploys — it does **not** block
deploying. One container on `--workers 1` is a legitimate deployment. Treating O1 as a
prerequisite is the single most expensive misreading available here.

## Critical path — the first week

Of the 79 T1 rows, these are the ones with the most dependents. In order:

1. **`AC0`** decide whether the terminal stays usable logged out. `AC1`, `AC3` and `RL5` are
   unbuildable until it is settled — see Errata 1.
2. **`DB1`** provision Supabase (billing decision) → unblocks all 20 `DB` rows.
3. **`CFG1`** make config environment-driven → unblocks `IMG1`, and `CFG2` resolves a live
   contradiction where the documented TLS procedure edits a constant a test asserts.
4. **`AC1`** + **`AC2`** put a session on the data routers that can take one, and test it — the
   difference between a private tool and a public API serving your data to anyone who finds the port.
5. **`RL1`** choose the rate-limit counter store (Postgres, not in-process) → unblocks `RL2`–`RL6`.
6. **`PLAT5`** + **`PLAT6`** health and readiness probes → `IMG1` and every platform row need them.
7. **`QA1`** write `test_messages.py` and `test_keys.py`, and **`DB20`** port the fixtures 27
   assertions depend on. Neither exists, and the database rows turn the suite red without them.
8. **`IMG1`** the Dockerfile → **`CI1`** build and push → **`CI2`** deploy.

## Six rows that are easy to get wrong

Called out because each is a correctness trap rather than a task:

- **`AC0`** — not a task at all, a decision. Skipping it and applying `AC1` turns five tests red
  and logs every anonymous visitor out of the AI console. See Errata 1.

- **`DB7`** — `SET LOCAL`, never bare `SET`. A session-scoped setting persists onto the next
  borrower of a pooled connection, so one user's identity answers another user's query. One keyword,
  and invisible in single-user testing.
- **`DB9`** — the one-time-key claim is atomic under SQLite and **is not** under Postgres READ
  COMMITTED. Two concurrent claims get the same prekey. A single-threaded test passes against the
  broken version, so `QA3` is not optional.
- **`PLAT6`/`PLAT7`** — `spa.py` answers every unreserved path with the shell at HTTP 200, so a
  probe on `/healthz` reports healthy with the API dead. And readiness must **not** include data
  freshness: a cold sweep measures ~216 s, so gating on coverage means the container is killed
  before it is ever ready.
- **`PLAT10`** — `load_cik_map` runs before `yield` and HTTP 429 is the one response for which its
  intended degradation does not run, so startup aborts, the container restarts, and it hits SEC
  again. The restart policy manufactures the condition causing the failure.
- **`PLAT2`** — two *replicas* fail exactly as two *workers* do, and most platforms default to an
  autoscaler or a two-instance rollout. Baking `--workers 1` into `CMD` does not cover this.

## Decisions that gate work and are not engineering

- **`DB1`/`DB12`** Supabase plan tier. Free pauses an inactive project after roughly a week, so Pro
  is the floor; PITR is an add-on above it.
- **`CI5`** branch protection. Unavailable on a private free-plan repository, which means four
  blocking CI gates cannot prevent a merge and **every constraint in this sheet is advisory**.
- **`PLAT1`** which platform — with single-replica pinning as a hard requirement.
- **`PLAT3`** persistent volume, or rebuild the four SQLite caches on every deploy (`ferc.db` is
  62 MB behind an ingestion pipeline).
- **`CFG4`** who owns the `SEC_USER_AGENT` contact address, since SEC 403s without a real one.

## Errata — what the self-review changed

The first version of this sheet was reviewed against the repo for rows that **contradict something
already there** or are **not actually required to deploy**. It found both. 37 rows were corrected,
13 added, 1 dropped. Recorded here because a plan that quietly changed is worse than one that
shows its corrections.

### 1. Three rows reversed a documented product decision (the worst one)

`AC1` said "require a session on the data routers" and listed the copilots. But
`tests/test_copilot_identity.py:111-119` **greps the router source** and asserts
`"Depends(get_current_user)" not in src`, and `CLAUDE.md:518` states: *"Everything except MSG works
logged-out today, and this feature must not change that."* `CLAUDE.md:616` even predicts the
outcome — *"swapping in the strict dependency turns four tests red."* A fifth test,
`test_profile_store.py:227-229`, asserts an anonymous `GET /api/alerts` returns data.

`AC3` (authenticate `/ws/quotes` — the socket that makes the grid tick) and `RL5` (per-user LLM
budget, which *needs* an identified caller) inherit the same conflict.

**Fixed:** added **`AC0`**, a blocking decision row. `AC1`/`AC3`/`RL5` now depend on it and `AC1`
names its exclusions explicitly. Either anonymous access stays and those rows narrow, or the
product decision changes deliberately, with the tests and `CLAUDE.md` updated in the same change.
Guessing either way silently reverses a written decision.

### 2. The RLS design would have broken E2EE messaging

`DB5` proposed one policy shape for "every user-scoped table," and `DB6`/`QA2` verified that no
cross-user read is possible. But `keys.py:67-83` must read the **target's** `users`,
`identity_keys` and `one_time_keys` rows to establish a session. A blanket owner-only policy makes
`GET /api/keys/claim/{username}` return nothing and **no new conversation can ever start.**

**Fixed:** `DB5` now requires a per-table policy shape and names the cross-user reads; `DB6` and
`QA2` no longer assert a blanket rule that would pin the broken behaviour.

### 3. The cutover was sequenced before the backups

`DB17` — the one-way migration of the only irreplaceable data in the system — was `T1` depending
only on `DB10`, while `DB12` (confirm backups), `DB13` (off-account dump) and `DB14` (rehearse a
restore) were all `T2`. That contradicts `DB14`'s own rationale, which this sheet wrote: *"an
untested backup is a belief."*

**Fixed:** `DB12`/`DB13`/`DB14` moved to `T1`, and `DB17` now depends on all three.

### 4. A CSP would have silently killed E2EE

`HRD1`'s verification implied no `unsafe-eval`. `messenger.ts:55` instantiates Olm from
`/vendor/olm.wasm`, which needs `'wasm-unsafe-eval'` under `script-src`, and the TanStack Start
shell emits inline scripts needing a nonce or hash. Both `HRD4` and `HRD5` depend on `HRD1`, so
the whole messaging feature sat behind it.

**Fixed:** `HRD1` names both requirements and verifies that MSG still decrypts.

### 5. Four factual errors

- **`QA4` was simply wrong.** It claimed `QUOTES_REFRESH_SEC=120` being under the ~216 s sweep means
  "quotes effectively run back to back." `_loop` awaits the sweep *then* sleeps
  (`main.py:268-275`), so the cycle is ~336 s with a real idle gap — and the 216 s measurement is
  attached to `QUOTES_TIMEOUT_SEC = 420`, where the repo applied its own
  timeout-above-measured-cost rule **correctly**. The row's justification was removed.
- **`DB2` proposed `jsonb` for `user_profiles.industries`.** `db.py:84-87` chose TEXT+JSON
  deliberately and `test_profile_store.py:141-151` pins a corrupt-value degradation path that
  `jsonb` makes unwritable. Reverted to TEXT.
- **`DB2`'s `timestamptz`** breaks the wire contract: `MessageOut.createdAt` is declared `str`
  (`messages.py:30`), so psycopg returning a `datetime` is a 500 on every history read. Now called out.
- **`DB11` said "every `user_id` foreign key."** `messages` has `sender_id`/`recipient_id` and no
  `user_id` (`db.py:60-61`), so as written it left **every message** behind and `CMP3` (erasure)
  could not pass.

### 6. Rows that were not actually deploy blockers

Re-gated from `T1 Deploy` to `T2 Operate`, because the app deploys and runs without them:
**`HRD3`** (self-hosted fonts — the CSP can allow the Google origins instead), **`IMG6`**
(`.python-version` — the Dockerfile pins the base image by digest), **`IMG7`** (delete `bun.lock`
— inert while the image uses `npm ci`), **`DOC3`** (documentation does not gate a deployment).

**`DB16`** was dropped entirely: it fixed `get_db()` ignoring `init_db(db_path=...)`, but `DB4`
replaces `get_db` and `DB2`/`DB3` remove the SQLite file — and the "inconsistency" is load-bearing,
since `get_db` reading module-level `DB_PATH` is exactly what lets every test fixture redirect the
database.

### 7. Three circular dependencies and three duplicates

Circular: `DB15`↔`PLAT3`, `OBS3`↔`OBS5`, `CI9`↔`REL3` — each was the other's precondition. Broken
by pointing the dependency one way and adding the missing provisioning row.

Duplicated: `AC3`/`RL8` both delivered a per-account WebSocket cap (`RL8` is now frame size only);
`QA2`/`QA3` restated `DB5`/`DB7`/`DB9`'s verification as their own work, budgeting it twice
(the `QA` rows now own the tests, the `DB` rows own the fix); `SC1` counted state that `RL1`/`RL5`
and `AC3`/`RL8` already move at `T1`.

Also: `AC12`'s "first-write-wins" read literally would have made `RL10` impossible, because
`POST /api/keys/publish` is the **only** prekey top-up path and `messenger.ts:88-98` always resends
the identity keys alongside new one-time keys. Now scoped to the identity key alone.

### 8. Nine missing prerequisites — capabilities no row provided

The sheet assumed infrastructure that nothing set up. Added: **`SEC6`** transactional email (four
rows assumed it — `AC5` verification, `AC8` reset, `OBS6` paging, `CMP7` notification, and `users`
has no email column); **`OBS9`** an error-tracking service (`OBS3` and `OBS5` both verified against
"the error sink"); **`PLAT13`** a container registry (`CI1` pushed nowhere); **`DB19`**
off-account storage, a scheduler and a dump encryption key (`DB13` had nowhere to write and nothing
to run it — `pg_cron` cannot write off-account); **`DB20`** retiring the 27 assertions that
reference `db.MIGRATIONS`; **`DB21`** adding `psycopg` to `requirements.txt`, absent from all three
files; **`CI11`** registering the `pg` marker, since `pytest.ini` has no `markers` section; and
**`FE1`–`FE5`**, a new **Frontend** domain, because seven rows specified server behaviour with no
UI to operate it — most sharply `AC4`, which cannot move the download token out of the URL while
`model.tsx:319-326` uses an `<a href download>` anchor that cannot send a header.

### What the review did not find

No row violates `CLAUDE.md` §3.3 (no mock fallback), §3.7 (no user-controlled keys in `cache.py` —
`RL1` explicitly rejects an in-process counter), or §6.5 (order, never hide). Nothing contradicts
`ARCHITECTURE.md`. The `Addresses` mapping had no dangling references before or after.

## Related documents

- [DEPLOYABILITY.md](DEPLOYABILITY.md) — the prose design behind the `CFG`, `IMG`, `PLAT`, `CI`,
  `REL` and `OBS` rows.
- [DATA-PROTECTION-SUPABASE.md](DATA-PROTECTION-SUPABASE.md) — the prose design behind the `DB`,
  `HRD` and `CMP` rows.
- [INDUSTRY-READINESS.md](../INDUSTRY-READINESS.md) — the original 45-finding audit the
  `Addresses` column points back to.
