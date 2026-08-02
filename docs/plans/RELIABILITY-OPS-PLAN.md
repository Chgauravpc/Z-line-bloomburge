# Reliability & Operations — implementation plan (O1–O9)

Scope: the nine Reliability & Operations findings in
[`../INDUSTRY-READINESS.md`](../INDUSTRY-READINESS.md) ("Reliability and operations" section,
O1–O9). That document is frozen at `619b5f2` (2026-07-29).

**This is the third revision.** The first pass was written against `main` @ `143c7c6` and
treated seven of the nine findings as open. Before it could be reviewed, three more plans landed
on `main` (`docs/plans/AUTH-HARDENING-PLAN.md`, implemented in real code by PR #86;
`docs/plans/DEPLOYABILITY.md` and `docs/plans/DEPLOYMENT-READINESS-SHEET.md`, both design
documents with "nothing implemented" / "Status: Not started" stated explicitly in their own
text) and `main` moved to `c3d6f7d` — 19 commits past what the first pass checked. The second
revision re-verified against that HEAD and found **five of the nine findings already resolved in
real, running code**, but for the remaining two open findings that already had a design
elsewhere (O3, O4) it only pointed at those other documents instead of writing the plan out —
which meant this document wasn't actually a single, self-contained O1–O9 plan. This revision
fixes that: **O3 and O4 are now designed in full below**, synthesized from
`docs/plans/DEPLOYABILITY.md` and `docs/plans/DEPLOYMENT-READINESS-SHEET.md` (credited
throughout, and re-verified against the code rather than copied) rather than left as a pointer.

**So: this single document now covers all nine.** Five are closed in code, with the evidence
below. Four — O1, O3, O4, O9 — are still open, and all four get a full design in this document:
file-level steps, code sketches, tests, effort, and a definition of done. Nothing here
contradicts `DEPLOYABILITY.md`/`DEPLOYMENT-READINESS-SHEET.md`'s own O3/O4 rows — where this
document's O3/O4 sections differ from a straight copy of those rows, it's because re-reading the
current code surfaced something to adjust, and that's called out inline.

## Already resolved in code — do not redo

Verified by reading the actual files at `origin/main` (`c3d6f7d`), not inferred from a PR title.

| # | Finding | Evidence |
|---|---|---|
| O2 | `/ws/quotes` unauthenticated and uncapped | `server/routers/stream.py` — `ws_quotes` now checks `user_for_token(websocket.cookies.get(SESSION_COOKIE))` and closes with `4401` before accepting if it's `None`, and closes with `4429` if `len(CLIENTS) >= config.STREAM_MAX_CLIENTS`. The code comment names the finding directly: `"# O2. A WebSocket route can't use a router-level HTTP dependency..."`. `STREAM_MAX_CLIENTS = _env_int("ZLCG_STREAM_MAX_CLIENTS", 64)` in `config.py`. |
| O5 | No `zlcg.db` migration system | `server/db.py` — a `MIGRATIONS` list behind a `PRAGMA user_version` ladder, mirroring `ferc_store`. Confirmed already in the prior revision of this doc; unchanged. |
| O6 | No WAL / busy timeout on `zlcg.db` | `server/db.py` — `PRAGMA journal_mode = WAL` set once at `init_db()`, `PRAGMA busy_timeout = 5000` set on every `get_db()` connection. Both have code comments explaining the reasoning (WAL persists in the file; the busy timeout is what a concurrent writer waits on instead of raising immediately). |
| O7 | No security scanning in CI | Closed in stages across PRs #68 and #77–#82: `pip-audit`, a blocking `ruff` gate at a zero baseline, bandit (`-lll`, blocking), gitleaks (blocking, SHA-verified release binary), a blocking mypy gate at zero, coverage measurement, pre-commit hooks, and Dependabot for pip/npm/actions. `docs/plans/DEPLOYABILITY.md` §1 has the fullest current accounting of exactly what's closed vs. still gated only by `S1` (branch protection unavailable on this plan/ownership — see `[[repo-ownership-and-ci-limits]]`). |
| O8 | Authorization is untested, because there was none | `tests/test_auth_authorization.py` exists and is exactly the "self-maintaining matrix" this plan's first draft tried to design from scratch, done better: it imports the *real* `server.main.app` (not a bare router) so it pins actual production wiring, is shaped as a table so a newly added router that forgets its auth dependency fails loudly, and its own docstring calls out the two traps that would make a naive version of this test lie (422 is not 401; 200 is not the property being pinned — several protected routes legitimately answer 404/OFFLINE/BUSY/empty). This landed alongside A1 itself: `server/main.py`'s `include_router` calls now carry `dependencies=AUTHENTICATED` (`AUTHENTICATED = [Depends(auth.get_current_user)]`) on every router except `auth`, `messages`, and `stream` (which have their own per-route or per-socket checks). |

**Consequence for A2, noted here because it changes how the OpenRouter/LLM-budget picture reads
elsewhere in the docs tree:** the per-user, restart-persistent LLM budget
(`server/llm_budget.py` + `server/ratelimit.py`, backed by `zlcg.db`'s `usage_counters` table)
also shipped in this same run of work. See
[`OPENROUTER-KEY-STRATEGY.md`](OPENROUTER-KEY-STRATEGY.md) for what that does and doesn't close.

Both `DEPLOYABILITY.md` and `DEPLOYMENT-READINESS-SHEET.md` state plainly that nothing in them
is implemented yet, so O3 and O4 below are genuinely open findings, not open *gaps in planning* —
the design work already happened once; this section carries it into a single O1–O9 document and
re-verifies it against the code rather than re-deriving it from nothing.

---

## O1 — Get shared state out of the process

**Still open, and still not designed anywhere else in comparable depth.**
`docs/plans/DEPLOYMENT-READINESS-SHEET.md` has it as `SC1`/`SC2` ("Scale (deferred)", Tier 3),
correctly scoped out of the deployability work with the same reasoning this plan uses — "one
container on `--workers 1` is a legitimate deployment; this blocks *scaling*, not deploying" — but
as two single-row entries (1.5 weeks + 3 days, "Not started"), not a design. This plan's job is
that design.

**Root cause, re-confirmed at `c3d6f7d`.** `--workers 2` breaks roughly half of downloads and
doubles the outbound sweep rate (documented, `RUNBOOK.md` §9) because five things are still bare
process-local structures, unchanged by any of the work above (`SC1`'s own text confirms this:
"the LLM budget and the WS registries are already moved by `RL1`/`RL5` and `AC3`/`RL8` **at T1**"
— future tense, describing what its *own* Tier-1 rows will do, not current state; verified by
reading the actual files, not the row's prose):

| State | Location | What breaks with >1 process |
|---|---|---|
| Quote cache | `server/cache.py:7` (`TTLCache._data`) | Two workers each poll Yahoo independently — doubled outbound rate, and a client can be routed to a worker whose cache hasn't populated yet. |
| Modeling upload/workbook stores | `server/modeling/store.py:33` (`TTLStore._data`, x2 instances — note: this table's rows now carry an `owner` field too, `(exp, owner, value)`, added for A3's download-token-ownership fix; still process-local regardless) | A user uploads to worker A, the LLM tool call to build the model lands on worker B — the upload is invisible there. This is the "breaks downloads roughly half the time" RUNBOOK already names. |
| Quote WebSocket registry | `server/routers/stream.py:13` (`CLIENTS: set[WebSocket]`) | A socket accepted by worker A can only ever be pushed to by worker A's `broadcast_loop` — worker B's ticks never reach it. |
| Message WebSocket registry | `server/routers/messages.py:16` (`CONNECTIONS: dict`) | Same problem for direct messages: delivery depends on which worker holds the recipient's live socket. |
| LLM daily budget | Moved off a process dict onto `zlcg.db` (`server/ratelimit.py`'s `usage_counters` table) as part of A2 — **this one row is now resolved**, ahead of the rest of O1. It's the reason O1's remaining scope is four items, not five. | — |

**Design.** Introduce a swappable backend behind each remaining interface, default to the current
in-process behaviour (so nothing changes for local dev or a genuinely single-instance deploy),
and add a Redis-backed implementation selected by an env var. This is deliberately *not* a
rewrite of every call site to talk to Redis directly — every call site keeps calling
`cache.get(...)`, `stream_client is dirty`, etc.; only what's behind those functions changes.

1. **New module `server/state_backend.py`** — the seam. Two small primitives cover the remaining
   four: a TTL key-value store (covers `cache.py` and `modeling/store.py`) and, separately, the
   pub/sub fan-out pattern below for the two WebSocket registries. Sketch:
   ```python
   class KVBackend(Protocol):
       def get(self, key: str) -> Any | None: ...
       def set(self, key: str, value: Any, ttl: float | None = None) -> None: ...
       def delete(self, key: str) -> None: ...

   def kv_backend() -> KVBackend:
       return _RedisKV(...) if config.STATE_BACKEND == "redis" else _MemoryKV()
   ```
   `_MemoryKV` is a thin wrapper around what `cache.py`/`modeling/store.py` already do today —
   this step should be behaviour-preserving by construction, provable by running the existing test
   suite unchanged against the `memory` backend before writing a single line of Redis code.
2. **Migrate `cache.py` and `modeling/store.py` onto `KVBackend`.** Both already have TTL
   semantics; this is re-plumbing, not a redesign. `TTLStore`'s existing "oldest-first eviction
   past `max_entries`" logic and its `owner`-tagged entries (added for A3) both need to survive
   the move — don't drop the bound or the ownership tag just because Redis makes both easier;
   `EXPIRE` plus a bounded key pattern has to reproduce the same guarantees, not merely approximate
   them.
3. **WebSocket registries need a different pattern — pub/sub, not shared storage.** A live socket
   is bound to the process holding the TCP connection; it can never be "moved" to another process.
   The fix isn't to put `CLIENTS`/`CONNECTIONS` in Redis, it's Redis pub/sub as a fan-out bus: each
   worker keeps its own local `CLIENTS`/`CONNECTIONS` exactly as today, but also subscribes to a
   Redis channel (`quotes:broadcast`, `messages:<user_id>`) and republishes anything it receives
   from that channel to its own local sockets. `stream.broadcast_loop` publishes to the channel
   instead of (or in addition to, during a transition) iterating `CLIENTS` directly; every worker's
   subscriber then delivers to whichever sockets it happens to hold. `O2`'s per-connection cap
   (`STREAM_MAX_CLIENTS`) becomes a per-*process* cap under this design — decide explicitly whether
   the global ceiling should become `STREAM_MAX_CLIENTS × worker_count` or move to a
   cluster-wide counter in the same KV backend; don't let it silently become either without a
   decision recorded, since it's exactly the kind of number `CLAUDE.md` §3.4 says must sit above a
   measured cost, not a guess made twice by accident.
4. **Config.** Add `STATE_BACKEND = _env_str("STATE_BACKEND", "memory")` and
   `REDIS_URL = _env_str("REDIS_URL", "")` to `config.py`, following the `_env_str`/`_env_int`
   helper pattern already established there for the auth-hardening and deployability config work
   — don't invent a second convention. Default stays `memory`. Flipping to `redis` in production is
   a deliberate, separate decision, and needs Redis added to whatever container/compose setup
   `docs/plans/DEPLOYABILITY.md`'s `B6` produces at that point — this plan does not add Redis to
   that document's image; that's a sequencing dependency to record, not to solve here.
5. **This is also the trigger point for `SC1`/`SC2` and `PLAT2`'s replica pinning.**
   `DEPLOYMENT-READINESS-SHEET.md`'s `PLAT2` pins `min = max = 1` replicas *until* `SC1` — so this
   plan's O1 work is precisely what that row is waiting on. Landing O1 doesn't retire `PLAT2`
   automatically; it's what makes retiring `PLAT2` a decision someone can actually make.
6. **Sequencing within O1 itself.** Land in this order, each behind its own PR with the existing
   test suite green: (a) the `state_backend.py` seam plus `_MemoryKV`, no behaviour change; (b)
   `cache.py` and `modeling/store.py` migrated together (they share the same TTL-store shape,
   including the `owner` field); (c) the pub/sub fan-out for both WebSocket registries, the
   riskiest step, last and on its own.

**Files touched.** New `server/state_backend.py`; `server/cache.py`, `server/modeling/store.py`,
`server/routers/stream.py`, `server/routers/messages.py`, `server/config.py`,
`requirements.txt` (add a pinned `redis` client).

**Tests.** Every existing test for `cache.py`, `store.py`, and both WS routers must pass unchanged
against the default `memory` backend — that's the proof this refactor is behaviour-preserving, the
same bar `MODELING.md`'s existing refactors are held to. Add a second parametrized run of the
*same* test modules against a `redis` backend, guarded to skip automatically if no `REDIS_URL` is
set in the test environment (CI can run a `redis:7-alpine` service container for this job; local
dev without Redis running still gets full coverage of the default path). Add one new integration
test that starts two in-process "workers" (two threads or two app instances against the same
Redis) and confirms a value written by one is visible from the other for each of the two KV
migrations, and that a quote tick published by one worker's sweep loop reaches sockets held by the
other.

**Effort.** ~1.5 weeks, matching `SC1`'s own estimate — smaller than this plan's first draft
estimated (2 weeks) because the LLM budget migration is no longer part of this item's scope; it's
done. Seam + memory backend: 1.5 d. `cache`/`store` migration: 3 d. Pub/sub fan-out for both WS
registries: 4 d. Tests throughout: 2.5 d (parallel with each step) plus 1 d for the two-worker
integration test.

**Definition of done.** `STATE_BACKEND=redis` with a real `REDIS_URL` set, running two
`uvicorn` processes (or `--workers 2`) against the same Redis instance: an upload on one process
is visible to a build request on the other; a quote tick published by whichever process's sweep
loop fires reaches sockets held by *either* process. The default (`memory`, single process) path
is unchanged and every pre-existing test still passes against it. `PLAT2`'s replica pin is
revisited as an explicit decision, not silently.

---

## O3 — Observability

**Still open.** Re-verified directly against the code (not taken on the sheet's word): the only
logging configuration is still `logging.basicConfig(level=logging.INFO)` (`server/main.py:23`) —
no format string, no timestamps, no request IDs. `add_middleware` has zero occurrences anywhere
in `server/`, so there is no access log and nothing to correlate a user's bug report with a log
line. There is no `/api/healthz` or `/api/readyz` (`grep -rn "healthz\|readyz" server/` returns
nothing). `zentinel-ai/src/lib/lovable-error-reporting.ts:23` still calls
`window.__lovableEvents?.captureException?.()`, and nothing in the repo ever assigns
`__lovableEvents`, so every optional-chain call is a silent no-op — every production React
root-level crash (its one caller is the TanStack root error boundary, `__root.tsx:44`) is
reported to nothing. This section synthesizes `DEPLOYMENT-READINESS-SHEET.md`'s `OBS1`–`OBS9`
and `PLAT5`–`PLAT8` rows and `DEPLOYABILITY.md` §4 into one build order, re-checked against
current line numbers.

**Build order, because several items are prerequisites for the next rather than independent:**

1. **Structured JSON logging (`OBS1`) — 1 d.** The named-logger hierarchy already exists and is
   used consistently (`zlcg.main`, `zlcg.db`, `zlcg.sec`, `zlcg.stream`, `zlcg.stream.ws`,
   `zlcg.messages`, `zlcg.llm.budget`, `zlcg.puc`, `zlcg.ferc.form1`, and more added since —
   nothing consumes any of them today). Replace the one `basicConfig` call with
   `logging.config.dictConfig`, a JSON formatter, and per-logger levels settable from the
   environment via the `_env_str` helper `config.py` already has. This is the prerequisite for
   everything below that reads a log line.
2. **A request-ID middleware (`OBS2`) — 0.5 d.** This would be the app's *first* middleware. Give
   every request a UUID, put it in a `contextvars.ContextVar` so the JSON formatter can attach it
   to every log line inside that request, and echo it back as a response header. `D7`'s
   request-body-size-limit finding needs its own middleware too (out of this document's scope —
   it's a Data-protection finding) — introduce the middleware pattern once here rather than twice.
3. **Liveness and readiness — `PLAT5`/`PLAT6`/`PLAT7` — 1.5 d combined.**
   - `GET /api/healthz`: process up, event loop responsive, **touches no database and no
     upstream**. Deliberately trivial — a liveness probe that fails when Yahoo is down converts a
     data outage into a restart loop, which is a worse failure than the outage.
   - `GET /api/readyz`: database reachable (a plain `SELECT 1` through `get_db()`), schema at the
     expected `PRAGMA user_version`, SPA shell present. **Explicitly not data freshness** — a cold
     1,513-ticker sweep measures ~216 s (`config.py:1637` region) and `RUNBOOK.md` §4 already says
     a cold terminal looks broken for several minutes; gating readiness on quote coverage means
     the container never becomes ready before an orchestrator kills it for taking too long to
     start.
   - **The trap that makes this worth stating explicitly, verified in the code:**
     `server/spa.py`'s catch-all answers *every* unreserved path with the SPA shell at HTTP 200
     (pinned by its own test), and `RESERVED` is matched on the first path segment only. Put both
     new routes **under `/api/`** so the existing reservation covers them automatically — a probe
     misconfigured against bare `/healthz` instead of `/api/healthz` would report the instance
     healthy with the API completely broken, and that's a probe *configuration* mistake to guard
     against in the deploy docs, not something `spa.py` should be changed to prevent.
   - Startup probe window: set above the *measured* 216 s cold-sweep cost, not a guess — this is
     the same rule (`CLAUDE.md` §3.4) this repo has already violated twice historically.
4. **Metrics endpoint (`OBS4`) — 1 d.** `stream_client.stats()` is already the right shape to
   extend. Add cache coverage, sweep duration, and expose `llm_budget`'s account/per-user
   remaining counts (already computed, just not surfaced). Gate it — this is operational data,
   not something to hand an anonymous caller. Given the admin router (`server/routers/admin.py`)
   already exists behind `require_admin` for exactly this class of question, put it there rather
   than inventing a second auth mechanism.
5. **Replace the dead frontend error hook (`OBS3`) — 0.5 d**, and **provision real backend + frontend
   error tracking (`OBS5`/`OBS9`) — 1 d combined.** Point `lovable-error-reporting.ts` at a real
   sink instead of the no-op, and add the same for backend exceptions (currently logged to stderr
   and lost). Choosing the error-tracking provider is a decision for whoever owns budget/vendor
   approval, not this document — the design requirement is a release identifier wired through
   once `O4`'s image tagging exists (§4.4 below), so a crash can be attributed to a build.
6. **Uptime monitoring (`OBS6`) — 0.5 d.** Alert against `/api/healthz`/`/api/readyz` once they
   exist. Nobody currently learns the service is down except a user reporting it.
7. **Data-staleness alerting (`OBS7`) — 0.5 d.** Via the `X-As-Of` response header pattern
   already present on `feed`, `news` and `universe` — **not** via the readiness probe, which item
   3 above deliberately keeps narrow. `_loop` (`server/main.py`) swallows per-cycle exceptions, so
   almost nothing today surfaces an upstream failure as a status; the app boots and serves an
   empty grid forever with no signal that anything is wrong. This is the alerting half of O9's
   yfinance-throttle measurement below — O9 measures the failure, this alerts on it in production.
8. **Log retention and a no-secrets-in-logs rule (`OBS8`) — 0.5 d.** Ciphertext, usernames and
   message metadata must never enter a log line — write it as a rule, not just a habit, given D2
   and D4 exist specifically to protect that data. The OpenRouter key-strategy doc's own §0.5
   already commits to this same discipline for its new usage-logging line; state it once here so
   it's a repo-wide rule rather than a one-off promise in a sibling document.
9. **Fix the graceful-shutdown gap (`PLAT8`) — 1 d**, found while re-reading `main.py`'s lifespan
   for this section and confirmed still present: the RAG-corpus build task
   (`asyncio.create_task(asyncio.to_thread(rag_index.build_docs))`) is created but its return
   value is **discarded**, so it's never added to the `tasks` list the shutdown path cancels and
   gathers — it escapes cancellation entirely and is subject to garbage collection mid-run.
   Cancelling it wouldn't even help (`asyncio.to_thread` can't interrupt its worker thread), so
   the honest fix is to track the task and await it with a timeout on shutdown rather than orphan
   it. Separately, in-flight WebSockets are never closed on shutdown — the registries are only
   discarded from — so a client learns about a deploy when its TCP connection drops, up to
   `HEARTBEAT_TIMEOUT_SEC` (40 s) later. Send a close frame to every open socket during shutdown.

**Files touched.** `server/main.py`, new `server/logging_config.py`, new
`server/routers/health.py` (or added to an existing router), `server/routers/admin.py`,
`zentinel-ai/src/lib/lovable-error-reporting.ts`, `requirements.txt` (whatever the chosen
error-tracking SDK needs), `docs/RUNBOOK.md`.

**Tests.** `/healthz` always 200 regardless of upstream state (mock a dead cache/DB and assert
this explicitly — that's the property item 3 exists to guarantee). `/readyz` 503 before the
database is reachable, 200 after. A deliberately raised exception inside a request produces one
JSON log line carrying the request ID. A deliberate frontend crash (Playwright, triggering a
thrown error in a component) reaches the new error sink instead of vanishing.

**Effort.** ~6.5 days total across the nine items above, matching the sum of the individual
`DEPLOYMENT-READINESS-SHEET.md` row estimates (`OBS1`–`OBS9` + `PLAT5`–`PLAT8`).

**Definition of done.** Every log line is one JSON object carrying a request ID; `/api/healthz`
and `/api/readyz` answer different questions and a load balancer's liveness/readiness probes can
point at them respectively without hitting the SPA catch-all; a metrics endpoint exists behind
admin auth; a deliberately thrown frontend error and a deliberately raised backend exception both
reach a real sink; an uptime check pages someone on an induced outage; stale data alerts without
failing a readiness probe; no log line anywhere contains ciphertext, a password, or an API key;
and shutdown drains in-flight sockets and the RAG build task cleanly rather than orphaning either.

---

## O4 — Deployment automation

**Still open.** Confirmed absent from the entire tree by glob: `Dockerfile`, `.dockerignore`,
`docker-compose*`, `Procfile`, and every other IaC/deploy-config filename `DEPLOYABILITY.md`
checked for. The documented procedure is still prose (`RUNBOOK.md` §9): a manual `git pull`,
`pip install`, `npm ci && npm run build`, source `.env`, run uvicorn by hand, with no rollback
step. This section synthesizes `DEPLOYABILITY.md` §2 (`B1`–`B7`) and §3, and
`DEPLOYMENT-READINESS-SHEET.md`'s `IMG*`, `PLAT1`–`PLAT4`, `CI2`, `REL1`, `DB15` rows, re-checked
against the current code — three of those checks turned up something worth flagging before
anyone starts building.

**Re-verified, and worth knowing before starting:** `DEPLOYABILITY.md` was written 2026-07-31,
before PR #86's env-config sweep. Re-checking its `B1` item (`config.py` reads no environment at
all) against current `server/config.py`: **that's no longer true in general**, though it's still
true for two of the specific settings `B1` names.

| `B1` named | Current state |
| --- | --- |
| `SESSION_COOKIE_SECURE` | **Done.** `_env_bool("ZLCG_SESSION_COOKIE_SECURE", False)` — `B1`'s sharpest example (a test pinning the default while `RUNBOOK.md` told an operator to edit the constant) is resolved. |
| `SEC_USER_AGENT` | **Still a literal.** `config.py` — `SEC_USER_AGENT = "ZLCG Terminal zlinecapital@gmail.com"`. SEC mandates a real monitored contact and 403s without one (`sec_client.py`); still needs to move to `_env_str`. |
| `ZLCG_ENV`, `ZLCG_DATA_DIR`, `SPA_CLIENT_DIR` | **Still absent/literal.** No `ZLCG_ENV` or `ZLCG_DATA_DIR` anywhere; `SPA_CLIENT_DIR = "zentinel-ai/dist/client"` is still a bare literal. |

So `B1` is **partially done** — the LLM block and `SESSION_COOKIE_SECURE` moved as part of the
auth-hardening sweep, but the deployment-specific settings (`ZLCG_ENV`, `ZLCG_DATA_DIR`,
`SPA_CLIENT_DIR`, `SEC_USER_AGENT`, the nine feature-flag booleans) did not, because that sweep
was scoped to auth and LLM budgeting, not deployability. Anyone picking this item up should
finish `B1` rather than assume it's done because part of it is.

**Build order:**

1. **Finish `B1` — the remaining env-driven config — 1 d.** `ZLCG_ENV` (`development` default,
   selects production behaviour: turns off `/docs`/`/redoc`/`/openapi.json`, which is finding
   `A11`), `ZLCG_DATA_DIR` (§2 below), `SEC_USER_AGENT`, `SPA_CLIENT_DIR`, and the nine feature
   flags (`STREAM_ENABLED`, `SEC_ENABLED`, `FERC_ENABLED`, `EIA_ENABLED`, `PUC_ENABLED`,
   `LLM_ENABLED`, `EMBEDDINGS_ENABLED`, `ANALYSIS_ENABLED`, `MODELING_ENABLED`) so a staging
   environment can turn off the LLM and not spend money on every smoke test. Use the same
   `_env_bool`/`_env_str` helpers already established — don't invent a second convention.
2. **`B2` — database paths — 1 d.** All five SQLite paths are still
   `Path(__file__).resolve().parent.parent / "*.db"` — hardcoded into the source tree. A
   read-only or ephemeral container filesystem breaks all five. Fix the live inconsistency found
   while reading this: `init_db(db_path=...)` accepts an override but `get_db()` ignores it and
   always opens the module constant `DB_PATH` (confirmed still true — `server/db.py`). Note this
   genuinely depends on the Supabase migration tracked in `DATA-PROTECTION-SUPABASE.md` for
   `zlcg.db` specifically — that's the one file too important to leave on an ephemeral disk; the
   other four (`ferc.db`, `eia.db`, `puc.db`, `rag.db`) are rebuildable and just need
   `ZLCG_DATA_DIR` pointed at a persistent volume.
3. **`B3` — host, port, proxy headers — 0.5 d.** No `uvicorn.run()` call exists anywhere (correct
   — the invocation should stay a CLI flag), but every *documented* invocation binds `127.0.0.1`.
   A container needs `--host 0.0.0.0 --port $PORT`. `RUNBOOK.md` documents
   `--forwarded-allow-ips='127.0.0.1'`, which assumes the proxy shares the host — behind a cloud
   load balancer that has to become the balancer's actual address or `'*'` with the balancer
   locking ingress, and the choice has a real security consequence (`X-Forwarded-For` becomes
   attacker-controlled unless ingress is provably balancer-only) that must be written down, not
   just flipped.
4. **`B4` — fix the boot-abort-on-429 bug before any auto-restart policy — 0.5 d.** Re-confirmed
   still present: `sec_client.load_cik_map()` is awaited synchronously before `yield`
   (`server/main.py`, the `if config.SEC_ENABLED:` block), and while the code clearly intends to
   degrade gracefully on a bad response (`load_cik_map` returns `0` and logs a warning, and the
   lifespan takes an `else` branch), `_get` **raises** `SECRateLimitError` on an HTTP 429, which
   `load_cik_map` does not catch and which the lifespan call is not wrapped to catch either. So a
   429 propagates out of `lifespan` and **aborts startup entirely** — one status code defeats an
   otherwise-correct degradation path. Under a container restart policy this is actively
   dangerous: startup aborts → the container exits → the platform restarts it → it fetches SEC
   again → the rate limit gets deeper. **The restart policy manufactures the exact condition that
   causes the failure.** Fix: wrap the call the same way the FERC/EIA/PUC/RAG inits already are
   (`try`/`except Exception: log.exception(...)`), or move the first fetch into the SEC refresh
   loop's own first iteration so a cold CIK map degrades the SEC overlay instead of blocking boot.
5. **`B6`/`IMG1`–`IMG5` — the container image — 2 d.** Two-stage `Dockerfile`: `node:22` (pinned
   by digest) builds `zentinel-ai` to `dist/client`; `python:3.13-slim` (pinned by digest) runs
   it. Five specifics `DEPLOYABILITY.md` already caught that are easy to rediscover the hard way:
   `static/vendor/` is mounted **unguarded** by `main.py` (unlike the SPA mount, which checks and
   degrades) so a missing directory raises at import and the app never starts — it must ship in
   the image; `docs/` must ship too or the copilot's retrieval corpus is empty; `.dockerignore`
   must exclude `.venv`, `node_modules`, `*.db`, `.env`, `dist` and `.git` — a stray `.env` or a
   copied `zlcg.db` (53 KB, easy to miss in a layer diff) baked into an image is a credential leak
   into every registry that image reaches; two frontend lockfiles coexist
   (`zentinel-ai/bun.lock` and `package-lock.json`) while CI and `run-dev.sh` both require npm —
   delete `bun.lock` or the image build is one careless `bun install` away from a different
   dependency tree; and `CMD` binds `--host 0.0.0.0 --port $PORT --workers 1 --proxy-headers` with
   the `--forwarded-allow-ips` value item 3 decided — `--workers 1` is not a placeholder (O1).
6. **`PLAT1`–`PLAT4` — platform decisions, mostly non-engineering — 1.5 d combined.** Choose a
   platform with the ability to pin to **exactly one replica** as a hard requirement (most
   platforms default to an autoscaler or a two-instance minimum for zero-downtime rollouts, and
   either one reproduces O1's download-token and cache-disagreement failures — see `PLAT2`'s note
   under O1 above). Attach a persistent volume for `ZLCG_DATA_DIR`. Terminate TLS in front of the
   app and add HSTS — `SESSION_COOKIE_SECURE` is meaningless without it, now that it's a flag
   someone can actually set (item 1). **Do not expose a `WORKERS` environment variable** — an env
   var that must never be changed is an invitation.
7. **`CI2` — a deploy workflow with an approval gate — 1 d.** A GitHub Environment with a
   required reviewer (there are zero environment keys in `.github/` today), triggered on a tag or
   manual dispatch, building and pushing the image, then deploying. Rollback = redeploy the
   previous tag.
8. **`REL1` — image tag as version — 0.5 d.** No version exists anywhere today (`package.json`'s
   `name` is still the scaffold default; no `__version__`; no `pyproject.toml`). Tag every image
   with the commit SHA, bake `GIT_SHA`/`APP_VERSION` in as build args, and surface them from
   `/api/healthz` (O3, item 3) — "what is running?" becomes one HTTP request instead of a guess.
   **Migrations do not roll back** (`CLAUDE.md` §3.6, append-only) — the deployment consequence is
   that every migration must stay backward-compatible with the *previous* release, because rolling
   code back onto a newer schema has to keep working. Expand-then-contract across two releases,
   never a rename in one.

**Files touched.** `server/config.py`, `server/db.py`, `server/main.py`, `server/sec_client.py`
(or wherever `load_cik_map`'s call site lives), new `Dockerfile`, `.dockerignore`,
`docker-compose.yml` (for local/staging parity — Redis deliberately left out of it per O1's own
note above, since O4 doesn't need it), `.github/workflows/deploy.yml`, `docs/RUNBOOK.md` §9.

**Tests.** A CI job that runs `docker build .` on every PR touching `Dockerfile`,
`requirements.txt`, or `zentinel-ai/package*.json` — the same reasoning `CLAUDE.md` §2 already
applies to the frontend build ("a frontend that does not build is a deployment that does not
work"). `B4`'s fix gets a unit test: simulate `load_cik_map` raising `SECRateLimitError` and
assert the lifespan logs and continues rather than propagating. The rest is verified by the
container actually running end-to-end, not by pytest: `docker build` from a clean checkout with
no `.venv`/`node_modules`/`dist`; the container starting with no `.env` present, taking every
setting from the environment; killing SEC egress and confirming the container still reaches
`/api/readyz`; scaling to two replicas in a scratch environment and observing the intermittent
404 O1 predicts, then pinning back to one.

**Effort.** ~8 days total (item 1: 1 d, item 2: 1 d, item 3: 0.5 d, item 4: 0.5 d, item 5: 2 d,
item 6: 1.5 d, item 7: 1 d, item 8: 0.5 d), consistent with `DEPLOYABILITY.md`'s own "about a week
of application changes plus half a week of image and pipeline" estimate for its Tier 1.

**Definition of done.** `docker build .` succeeds from a clean checkout; the container starts
with no `.env` and takes every setting from the environment; `GET /api/readyz` returns 200 while
`GET /api/universe` is still empty (the specific behaviour O3's readiness design exists to
produce); killing SEC egress and restarting still reaches ready (`B4`'s regression test); a
tagged deploy can be rolled back by redeploying the previous tag without a human editing anything
on the host by hand; and replicas are confirmed pinned to exactly one, with the two-replica
failure mode demonstrated once in a scratch environment so the constraint is a measured fact in
this repo rather than inherited prose.

---

## O9 — Load and soak testing

**Still open.** `DEPLOYMENT-READINESS-SHEET.md`'s `QA4` row covers the same finding in one line
("A load and soak test, and fix the yfinance throttle feedback loop... 1 week, Not started") and
its own text already corrects one thing this plan's first draft got wrong — worth carrying
forward exactly: **the quote loop is not back-to-back.** `_loop` (`main.py:282-289`) awaits the
sweep, *then* sleeps `QUOTES_REFRESH_SEC` (120 s) — it does not immediately retry. And
`QUOTES_TIMEOUT_SEC` is `420` today, not the `180` the original `RUNBOOK.md` §4.1 measurement was
taken against — someone already raised it, correctly, above the ~336 s real cycle cost
(~216 s sweep + 120 s idle), which is `CLAUDE.md` §3.4's own rule applied correctly for once
rather than the two historical violations that rule exists to prevent.

**What that means for the "fix": there's no retry-into-throttle loop left to fix at the timeout
layer, because the timeout is no longer set below the real cost.** What's still missing is a
*measurement* — nobody has re-run `RUNBOOK.md` §4.1's original test since `QUOTES_TIMEOUT_SEC`
was raised, so it's unverified whether raising the timeout alone resolved the throttle feedback
loop or only reduced its frequency. `_loop` still has no backoff: a cycle that times out sleeps
the same fixed 120 s as a cycle that succeeds, so *if* a timeout still occurs under real load (a
sweep that's slow for a reason other than the old too-tight cap — e.g. Yahoo throttling harder
under sustained polling, which is what the original measurement actually attributed the failures
to, not the timeout value itself), the loop still walks straight back into the same conditions
with no widening delay. Re-measure before deciding whether backoff is still needed at all — it may
turn out the timeout fix already resolved it, in which case building backoff logic against a
problem that no longer reproduces would be exactly the kind of unmeasured, unnecessary code this
codebase's own conventions argue against.

**Implementation.**

1. Add `locust` to `requirements-dev.txt` (dev-only — nothing in `server/` imports it, matching how
   `pytest-cov` was added for the quality-gate work, with a comment explaining why it's dev-only
   the same way).
2. `tests/load/locustfile.py` with three scenarios, each a `locust.User` class:
   - `QuoteStreamUser`: opens `/ws/quotes` (with a real session cookie obtained via `/api/auth/
     login` in `on_start`, since O2 now requires one — the load test itself is the first consumer
     of that auth check under concurrency, which is worth having anyway), holds the connection,
     measures time between `q`-type pushes.
   - `UniversePollUser`: hits `GET /api/universe` (also now authenticated — same note) on a
     realistic interval, the read path most users spend most of their time on.
   - `CopilotUser`: sends `/api/copilot` questions at a rate **deliberately kept under the new
     per-user daily request ceiling** (`config.LLM_DAILY_REQUEST_BUDGET_PER_USER`, 12/day by
     default) — this scenario measures request latency and server load, not the LLM budget system,
     and running it hard enough to trip `llm_budget`'s per-user or per-account limit would be
     testing a different, already-covered thing.
3. Run it locally (or via a manually-triggered CI job — not on every PR, this is a multi-minute
   run and doesn't belong in the fast feedback loop) at increasing concurrent-user counts. Record
   `stream.CLIENTS` count, request latency, and — reproducing `RUNBOOK.md` §4.1's own measurement —
   sweep failure count and stream reconnect count over a sustained hour-long run, **against
   today's `QUOTES_TIMEOUT_SEC=420`**, to establish whether the original 2026-07-19 measurement
   (3 of 9 sweep failures, 63 reconnects after an hour) still reproduces at all.
4. Record results as a table in a new `docs/RUNBOOK.md` §10 ("Capacity"), same shape as §4.1's
   existing table, extended with a concurrency axis (10 / 100 / 1000 simulated clients). This is
   the artefact that gives `config.STREAM_MAX_CLIENTS` (currently `64`, `config.py`, a value with
   no stated measurement behind it either) a number backed by an actual measurement, and — per
   O1's step 3 above — the number this plan needs before deciding how `STREAM_MAX_CLIENTS` should
   behave once there's more than one worker.
5. **Only if step 3 shows the feedback loop still reproduces**, add backoff to `_loop`
   (`main.py:282-289`): double the retry delay each consecutive timeout, capped, reset to the
   baseline `QUOTES_REFRESH_SEC` on the next successful sweep. Gate this step on the measurement —
   do not write it speculatively.

**Files touched.** New `tests/load/locustfile.py`, `requirements-dev.txt`,
`docs/RUNBOOK.md` (new §10), and — conditionally, per step 5 — `server/main.py`'s `_loop`.

**Tests.** If step 5's backoff fix is needed, it gets a unit test independent of the load harness:
simulate N consecutive sweep timeouts, assert the retry delay grows each time and resets after a
recorded success — pure control-flow logic, fast and deterministic, in the normal `pytest -q`
suite. The Locust scenarios themselves are not part of that suite — they're a manually-invoked
tool, documented in the new RUNBOOK section with the exact command to run them.

**Effort.** 1 week, matching `QA4`'s own estimate. Harness + baseline run + RUNBOOK write-up: 3
days. Re-measurement against the current `QUOTES_TIMEOUT_SEC`: 1 day (mostly wall-clock, an
hour-long run). The conditional backoff fix + its unit test, if step 3 shows it's still needed: 1
day. Slack for whatever step 3 actually finds: 1–2 days.

**Definition of done.** `docs/RUNBOOK.md` §10 exists with a measured table at at least three
concurrency levels; the current (2026-07-19) figures in §4.1 are either reproduced or explicitly
superseded with a note explaining why they no longer hold; `STREAM_MAX_CLIENTS`'s value is either
confirmed adequate by the measurement or changed to one that is; and the backoff fix, if built at
all, is built because the measurement showed it was still needed, not on the strength of the
original audit's prose alone.

---

## Summary

All nine, in one place. Updated 2026-08-01/02 as each item landed in real code, re-verified by
running the actual test suite (including against a real Redis instance for O1's parametrized
tests) rather than marking a row done on the strength of having written the code:

| # | Item | State | Notes |
|---|---|---|---|
| O1 | Redis-backed shared state (cache, modeling stores, WS pub/sub) | **Done** — `server/state_backend.py`, `server/pubsub.py` | Behind `ZLCG_STATE_BACKEND`/`ZLCG_REDIS_URL`, default `memory` unchanged. Found and fixed two real bugs this way, neither of which reading the client docs alone would have caught: `_RedisKV.set`'s TTL flooring sub-second values via `EX` instead of `PX`, and `_RedisBus`'s listen task being created (`_ensure_listening`) but never cancelled anywhere — `pubsub.Bus.shutdown()` closes that gap, called from `main.py`'s lifespan shutdown alongside the RAG-task/WebSocket drain. `STREAM_MAX_CLIENTS` stays a per-process cap, decision recorded in `stream.py`'s own comment rather than left to fall out silently. |
| O2 | `/ws/quotes` auth + cap | **Done** — `server/routers/stream.py` | — |
| O3 | Observability (logging, healthz/readyz, metrics, error tracking, staleness alerts, shutdown) | **Mostly done — uptime monitoring (OBS6) is NOT** | `server/logging_config.py`, `server/routers/health.py`, `server/routers/admin.py`, `server/routers/errors.py` cover items 1-5, 7, 8, and PLAT8. **OBS6 ("alert against `/api/healthz`/`/api/readyz`") was never built** — this row was marked Done without carving that out, which was wrong; fixed here. Uptime monitoring needs an external service polling the endpoint (UptimeRobot, Better Uptime, Pingdom, ...), the same class of decision as OBS5's error-tracking vendor, which this document already (correctly) left open rather than guessing. `/api/healthz` exists and is exactly what such a service should point at; provisioning and paying for one is not something a coding session can do, and doc guidance for it is in `docs/RUNBOOK.md` §3. |
| O4 | Deployment automation (env config, container image, deploy pipeline, versioning) | **Done** (image + env config); **deploy target still a business decision** | `Dockerfile`/`docker-compose.yml` built AND run — `/api/healthz`/`/api/readyz` verified against the actual container. `.github/workflows/deploy.yml` builds/pushes to GHCR behind a `production` Environment but its final deploy step is a deliberate, documented placeholder: no platform (PLAT1-4) has been chosen, and the Environment's required-reviewer gate needs repo admin this collaborator doesn't have. **Three more gaps found by actually running the container, not just building it:** it ran as root (fixed: a non-root `zlcg` user); `--forwarded-allow-ips` had no env-driven way to set it per deployment short of a rebuild (fixed: `ZLCG_FORWARDED_ALLOW_IPS`, shell-form `CMD` with `exec` so signals still reach uvicorn directly); and a real `docker stop` revealed graceful shutdown can take up to ~180s (a sweep's own retry/backoff unwinding) rather than being instant — `server/main.py`'s `_DaemonThreadPoolExecutor` makes this *bounded* instead of an indefinite hang requiring SIGKILL, and `docker-compose.yml`'s `stop_grace_period: 240s` documents the actual number to use. None of these three were in the original nine-finding audit; they surfaced only from running the built artifact end-to-end, which is exactly why this document's own testing philosophy insists on that over trusting `docker build` succeeding. |
| O5 | `zlcg.db` migrations | **Done** — `server/db.py` | — |
| O6 | WAL + busy timeout | **Done** — `server/db.py` | — |
| O7 | CI security scanning | **Done** — `.github/workflows/tests.yml` | — |
| O8 | Router-auth test matrix | **Done** — `tests/test_auth_authorization.py` | — |
| O9 | Load/soak harness, re-measure the throttle feedback loop, conditional backoff fix | **Harness done; re-measurement not yet run** | `tests/load/locustfile.py` verified end-to-end against a real running instance (register, poll, WS connect, copilot round-trip all succeeded). `CopilotUser`'s cap was originally per-user only (well under `LLM_DAILY_REQUEST_BUDGET_PER_USER`) — real gap found on review: at real concurrency (the 10/100/1000 users this harness is meant to run at) that multiplies with user count and can exhaust the much smaller **account-wide** `LLM_DAILY_REQUEST_BUDGET` (50/day by default), starving every other user of the copilot for the rest of the day. Fixed with a run-wide cap alongside the per-user one. The actual hour-long re-measurement against today's `QUOTES_TIMEOUT_SEC=420` (docs/RUNBOOK.md §4.1) has NOT been run — that needs a real deployment and real wall-clock time, not something to fabricate a result for. The conditional backoff fix stays unbuilt until that measurement says it's still needed. |

**What "done" means here, stated once rather than per row:** every item above that says Done
has passing tests exercising it — for O1 specifically, against both the default backend and a
real `redis:7-alpine` instance, including two independent `Bus`/store instances proving actual
cross-process delivery, not just that the code compiles. O4's container claims are backed by
an actual `docker build` + `docker run` + `curl /api/healthz` cycle done while writing this,
not assumed from reading the Dockerfile. The container also now runs as a non-root user and
takes its reverse-proxy trust setting (`--forwarded-allow-ips`) from an environment variable
rather than requiring a Dockerfile edit per deployment — both real gaps found on review, not
in the first pass. The three exceptions, named rather than glossed over: O3's uptime-monitoring
*vendor*, O4's deploy *target*, and O9's *re-measurement* each require a decision or a resource
(an external service account; a chosen platform; an hour against a live deployment) that this
pass could not manufacture, and doing any of them by guessing would be exactly the
fabricated-plausible-work this repo's own conventions argue against.
