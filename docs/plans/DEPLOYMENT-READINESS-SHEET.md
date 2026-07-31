# Deployment readiness sheet — legend and critical path

Companion to [DEPLOYMENT-READINESS-SHEET.csv](DEPLOYMENT-READINESS-SHEET.csv): **120 changes**
across 15 domains, everything needed to take this backend from "runs on a laptop" to "runs in
production and is functional there."

Built 2026-07-31 against `main` @ `00958c1`, with every claim re-read out of the code rather than
carried over from [INDUSTRY-READINESS.md](../INDUSTRY-READINESS.md) — which was audited at
`619b5f2` and is stale in several places (its CI findings are largely closed; three of its data
findings are closed; two of its remedies are wrong).

**Nothing here is implemented.** The `Status` column is `Not started` on all 120 rows.

## How this differs from the existing tracker

`INDUSTRY-READINESS-TRACKER.csv` is **finding-oriented** — one row per problem, 45 rows. This sheet
is **change-oriented** — one row per unit of work, with dependencies and a verification step. They
are complementary: the `Addresses` column maps each change back to the findings it closes, and some
changes (the container, the migrations, the health probes, the pooler settings) close no numbered
finding because the audit predates the question.

## Columns

| Column | Meaning |
| --- | --- |
| `ID` | Stable reference, prefixed by domain (`DB`, `AC`, `RL`, `CFG`, `SEC`, `IMG`, `PLAT`, `CI`, `REL`, `OBS`, `HRD`, `CMP`, `QA`, `DOC`, `SC`) |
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
| **T1 Deploy** | 72 | Required before a first production deployment exists at all |
| **T2 Operate** | 37 | Required before you can run it responsibly — restart, observe, roll back |
| **Compliance** | 8 | Required before holding another organisation's data |
| **T3 Scale** | 3 | Deferred. More than one instance |

**T3 is deliberately last and it is only three rows.** `SC1` (moving process-local state out of
process) blocks scaling, high availability and zero-downtime deploys — it does **not** block
deploying. One container on `--workers 1` is a legitimate deployment. Treating O1 as a
prerequisite is the single most expensive misreading available here.

## Critical path — the first week

Of the 72 T1 rows, these are the ones with the most dependents. In order:

1. **`DB1`** provision Supabase (billing decision) → unblocks all 18 `DB` rows.
2. **`CFG1`** make config environment-driven → unblocks `IMG1`, and `CFG2` resolves a live
   contradiction where the documented TLS procedure edits a constant a test asserts.
3. **`AC1`** + **`AC2`** put a session on the data routers and test it. One day of work, and it is
   the difference between a private tool and a public API serving your data and spending your LLM
   quota to anyone who finds the port.
4. **`RL1`** choose the rate-limit counter store (Postgres, not in-process) → unblocks `RL2`–`RL6`.
5. **`PLAT5`** + **`PLAT6`** health and readiness probes → `IMG1` and every platform row need them.
6. **`QA1`** write `test_messages.py` and `test_keys.py`. They do not exist, and seven other rows
   edit that code.
7. **`IMG1`** the Dockerfile → **`CI1`** build and push → **`CI2`** deploy.

## Five rows that are easy to get wrong

Called out because each is a correctness trap rather than a task:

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

## Related documents

- [DEPLOYABILITY.md](DEPLOYABILITY.md) — the prose design behind the `CFG`, `IMG`, `PLAT`, `CI`,
  `REL` and `OBS` rows.
- [DATA-PROTECTION-SUPABASE.md](DATA-PROTECTION-SUPABASE.md) — the prose design behind the `DB`,
  `HRD` and `CMP` rows.
- [INDUSTRY-READINESS.md](../INDUSTRY-READINESS.md) — the original 45-finding audit the
  `Addresses` column points back to.
