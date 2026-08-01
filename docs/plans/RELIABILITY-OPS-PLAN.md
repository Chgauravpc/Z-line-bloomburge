# Reliability & Operations — implementation plan (O1–O9)

Scope: the nine Reliability & Operations findings in
[`../INDUSTRY-READINESS.md`](../INDUSTRY-READINESS.md) ("Reliability and operations" section,
O1–O9). That document is frozen at `619b5f2` (2026-07-29).

**This is the second revision, and the correction is the point.** The first pass was written
against `main` @ `143c7c6` and treated seven of the nine findings as open. Before that pass
could be reviewed, three more plans landed on `main` (`docs/plans/AUTH-HARDENING-PLAN.md`,
implemented in real code by PR #86; `docs/plans/DEPLOYABILITY.md` and
`docs/plans/DEPLOYMENT-READINESS-SHEET.md`, both design documents with "nothing implemented" /
"Status: Not started" stated explicitly in their own text) and `main` moved to `c3d6f7d` — 19
commits past what the first pass checked. Re-verifying against that HEAD rather than trusting
either the frozen audit or the first pass of this plan: **five of the nine findings are already
resolved in real, running code**, and two more already have a better, more detailed plan sitting
on `main` than this document's first draft wrote. Re-planning any of those seven here would be
exactly the "stale gap analysis" mistake `CLAUDE.md` warns against — sending someone to build a
thing that exists, or a worse version of a plan that already exists.

**What this document actually delivers now: O1 and O9.** Those are the two findings that are
neither shipped in code nor already designed elsewhere in comparable depth. Everything else below
is either evidence that a finding is closed, or a pointer to where it's already planned.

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

## Already planned, in more depth than this document would add — point here instead

| # | Finding | Where it's actually planned |
|---|---|---|
| O3 | No observability | `docs/plans/DEPLOYMENT-READINESS-SHEET.md`'s `OBS1`–`OBS9` rows: structured JSON logging (`OBS1`), a request-ID middleware (`OBS2`), replacing the dead `window.__lovableEvents` frontend hook (`OBS3`), a metrics endpoint (`OBS4`), backend error tracking (`OBS5`), uptime alerting against `/api/healthz`/`/api/readyz` (`OBS6`), data-staleness alerting via the existing `X-As-Of` header pattern rather than the readiness probe (`OBS7`), and a log-retention/no-ciphertext-in-logs rule (`OBS8`). `docs/plans/DEPLOYABILITY.md` §4 and §5 cover the same ground in prose with the reasoning behind each. The liveness/readiness split this plan's first draft designed from scratch is `PLAT5`–`PLAT7` in the same sheet, with a sharper trap identified than the first draft caught: `spa.py`'s catch-all answers *every* unreserved path with the SPA shell at HTTP 200 (pinned by `test_spa.py:66-71`), so a probe misconfigured at `/healthz` instead of `/api/healthz` reports healthy with the API dead — the fix is probe *configuration*, not changing the SPA. |
| O4 | No deployment automation | `docs/plans/DEPLOYABILITY.md` §2 (`B1`–`B7`) and §3, and the corresponding `IMG1`–`IMG5`, `PLAT1`–`PLAT4`, `CI2`, `REL1` rows in `DEPLOYMENT-READINESS-SHEET.md`: a two-stage Dockerfile pinned by digest, `--workers 1` enforcement plus pinning replicas to exactly one (the same O1-adjacent reasoning this plan's O1 section below depends on), a deploy workflow behind a GitHub Environment approval gate, and release tagging. Notably sharper than what this plan's first draft sketched: `main.py:336`'s pre-`yield` SEC CIK-map fetch raises `SECRateLimitError` uncaught on a 429, so a rate-limited cold start aborts boot entirely — and a container restart policy *manufactures* the exact throttle condition that causes it (`DEPLOYABILITY.md` §2 `B4`, `DEPLOYMENT-READINESS-SHEET.md` `PLAT10`). Fix that before wiring any auto-restart policy, not after. |

Both of those documents state plainly that nothing in them is implemented yet, so O3 and O4 are
genuinely still open — they're just not open *gaps in planning*. If you're picking up either one,
start from those two documents, not from re-deriving the design here.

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

| # | Item | State | Where |
|---|---|---|---|
| O1 | Redis-backed shared state (cache, modeling stores, WS pub/sub) | **Open — designed above** | This document |
| O9 | Load/soak harness, re-measure the throttle feedback loop, conditional backoff fix | **Open — designed above** | This document |
| O3 | Observability | Open, planned in more depth elsewhere | `DEPLOYABILITY.md` §4–5, `DEPLOYMENT-READINESS-SHEET.md` `OBS1`–`OBS9`, `PLAT5`–`PLAT7` |
| O4 | Deployment automation | Open, planned in more depth elsewhere | `DEPLOYABILITY.md` §2–3, `DEPLOYMENT-READINESS-SHEET.md` `IMG1`–`IMG5`, `PLAT1`–`PLAT4`, `CI2`, `REL1` |
| O2 | `/ws/quotes` auth + cap | **Done** | `server/routers/stream.py` |
| O5 | `zlcg.db` migrations | **Done** | `server/db.py` |
| O6 | WAL + busy timeout | **Done** | `server/db.py` |
| O7 | CI security scanning | **Done** | `.github/workflows/tests.yml` |
| O8 | Router-auth test matrix | **Done** | `tests/test_auth_authorization.py` |

Total new engineering effort this document actually asks for: **~2.5 weeks** (O1 ~1.5 w, O9 ~1 w),
down from the ~4 weeks the first draft estimated across all nine items — the difference is real
work that turned out to already exist, not scope quietly dropped.
