# Reliability & Operations — implementation plan (O1–O9)

Scope: the nine Reliability & Operations findings in
[`../INDUSTRY-READINESS.md`](../INDUSTRY-READINESS.md) ("Reliability and operations" section,
O1–O9). That document is frozen at `619b5f2` (2026-07-29). This plan is written after
re-checking every one of the nine against the code at the current HEAD (`143c7c6`, 2026-07-31,
after PR #82) — two are already resolved, and re-planning them would waste a reviewer's time
re-verifying something already shipped. The other seven are re-confirmed open below with fresh
file:line citations, not carried over from the audit unchecked.

Between the audit and this HEAD, a long run of supply-chain and code-quality PRs landed (#68
CI hardening, #77 baselines/tracker, #79 ruff blocking, #80 SAST/secret scanning, #81 coverage
+ pre-commit, #82 mypy blocking at zero). All of that lands in the Supply chain section (S1–S8)
and closes O7 more thoroughly than the single commit this plan first checked against — confirmed
by diffing `7934ce4..143c7c6` for anything touching the files this plan cites (`server/llm.py`,
`server/routers/analysis.py`): the only changes are mypy type annotations and an `assert`
documenting an invariant, no behaviour change. None of it touches O1–O9 directly.

This plan does not cover the Authentication (A1–A12), Data protection (D1–D9), UI/UX (U1–U7) or
Supply chain (S1–S8) sections — those are tracked separately in the same audit document. Where
an O-item's fix genuinely depends on one of those (O2 on session auth, O8 on A1), the dependency
is named but not re-planned here.

## Already resolved — do not redo

| # | Finding | Evidence it's fixed |
|---|---|---|
| O5 | No `zlcg.db` migration system | `server/db.py:97-126` — `MIGRATIONS` list plus a `PRAGMA user_version` ladder, mirroring `ferc_store`. `_BASELINE` (migration 1) is the pre-ladder schema kept verbatim under `IF NOT EXISTS` so a live database adopts the ladder as a no-op; `_PROFILES` (migration 2) already shipped through it and added `user_profiles`. Shipped in PR #61 per `CLAUDE.md` §8's ledger. |
| O7 | No security scanning in CI | Landed in stages across #68 ("CI/CD hardening": `pip-audit`, a `ruff` gate, a CodeQL workflow parked behind `workflow_dispatch` since this private, personal-account repo can't enable GitHub Code Security without an org transfer, and Dependabot for pip/npm/actions) and #80 ("Add SAST and secret scanning, neither needing Advanced Security" — commit `b3b5767`), with `7f0e577`'s own message stating "close O7" once gitleaks was gated on a measured baseline. `S1`–`S8` and `A12` were addressed across the same run of PRs. |

Both are worth a glance to confirm they still hold before this plan's other items land, but
neither needs engineering work.

## Still open — re-confirmed at HEAD

| # | Severity (per audit) | One-line state at HEAD |
|---|---|---|
| O1 | Blocking for scale | Five independent process-local state stores confirmed: `server/cache.py:7-8` (`TTLCache._data`), `server/modeling/store.py:22` (`TTLStore._data`, x2 instances), `server/routers/stream.py:12` (`CLIENTS: set[WebSocket]`), `server/routers/messages.py:15` (`CONNECTIONS: dict`), `server/llm_budget.py:10-11` (`_day`/`_count` globals). |
| O2 | Critical | `server/routers/stream.py:31-34` — `ws_quotes` calls `await websocket.accept()` unconditionally, no cookie check, no cap. Contrast `server/routers/messages.py:103-110` — `ws_messages` closes with `4401` before accepting if `user_for_token(token)` is `None`. The pattern to copy already exists two files away. |
| O3 | High | `server/main.py:23` — `logging.basicConfig(level=logging.INFO)` and nothing else. `zentinel-ai/src/lib/lovable-error-reporting.ts:23` still calls `window.__lovableEvents?.captureException`, which no self-hosted deployment defines. `/api/stream/health` (`stream.py:23-25`) returns cache stats plus a client count — it answers "is the quote feed healthy," not "is this process alive" vs "is this process ready to take traffic," which are different questions with different consumers (a load balancer needs both, distinctly). |
| O4 | High | No `Dockerfile`, `docker-compose.yml`, or `Procfile` anywhere in the tree (checked by glob). `docs/RUNBOOK.md` §9's documented deploy procedure is `git pull` → `pip install` → `npm ci && npm run build` → source `.env` → run uvicorn by hand. |
| O6 | Medium | `server/db.py:131` — `sqlite3.connect(DB_PATH)`, no `timeout=` argument, no `PRAGMA journal_mode=WAL` anywhere in `db.py`. `init_db` (`db.py:103-126`) never sets it either. Nothing catches `sqlite3.OperationalError` in `main.py` or any router. |
| O8 | Medium | No test anywhere asserts an endpoint rejects an anonymous caller (confirmed: no `401` assertion against any of the 13 open routers in `tests/`). Consistent with A1 still being open — `server/main.py:374-392`'s thirteen `include_router` calls for `universe`/`feed`/`history`/`world`/`econ`/`news`/`sec`/`copilot`/`model_copilot`/`analysis`/`ferc`/`eia`/`puc`/`options` carry no auth dependency. |
| O9 | Medium | `docs/RUNBOOK.md` §4.1 still documents the yfinance throttle feedback loop as the "main operational risk," measured once (2026-07-19) and never re-measured. No load-test or soak-test tooling exists in the repo. |

---

## Sequencing

```
O6 (WAL + busy timeout)  ─┐  independent, no dependencies, do first
O2 (ws auth + cap)       ─┤  independent, reuses server/auth.py primitives directly
O8a (auth inventory test)─┘  independent of A1 landing; O8b (full coverage) blocked on A1

O3 (observability)  ──────────► O4 (deploy automation)     O3's /readyz feeds O4's
                     └────────► O9a (baseline soak test)    HEALTHCHECK; O9 needs metrics
                                                             to read during the run

O1 (extract shared state) ────► O9b (re-run soak, prove the fix)
```

O6, O2, and O8a have no dependencies on anything else in this list and should land first — each
is under a day and each closes a real gap on its own. O3 is the pivot: O4's container
`HEALTHCHECK` and O9's soak test both want something to observe, so build the observability
surface before either. O1 is the largest and most invasive change in this plan; O9 is written in
two halves on purpose — measure the current ceiling *before* O1 lands (O9a), then re-run the same
scenario after (O9b) to prove the migration actually bought something rather than asserting it did.

---

## O6 — WAL and a busy timeout on `zlcg.db`

**Why this is first.** Cheapest fix in the list, zero new dependencies, and it converts a silent
`OperationalError: database is locked` under concurrent writers into either a wait or a clean
retry — a change worth having before anything else in this plan adds write traffic.

**Root cause.** `server/db.py:129-141`'s `get_db()` opens a bare `sqlite3.connect(DB_PATH)` per
call. SQLite's default `busy_timeout` is effectively 0 under the Python driver unless
`timeout=` is passed to `connect()`, and the default journal mode (`DELETE`/rollback-journal)
serializes writers more aggressively than WAL. `ferc.db` already runs in WAL (its `-wal`/`-shm`
files are present on disk); `zlcg.db`, the one database taking live user writes, does not.

**Implementation.**

1. In `server/db.py`, set WAL mode once inside `init_db()`, right after the version-newer-than-
   known guard and before applying any pending migration:
   ```python
   with contextlib.closing(sqlite3.connect(path)) as conn:
       conn.execute("PRAGMA journal_mode=WAL")
       ...  # existing version check and migration loop
   ```
   `journal_mode=WAL` is persisted in the database file itself, so this only needs to run once
   per file — but it's idempotent to re-run on every startup (SQLite no-ops if already WAL),
   which is simpler than tracking whether it's been set.
2. In `get_db()`, add a busy timeout to the connection and set it as a pragma too (the
   `timeout=` constructor argument and `PRAGMA busy_timeout` do the same thing in seconds vs.
   milliseconds — set both so the behaviour doesn't depend on which one some future refactor
   reads):
   ```python
   conn = sqlite3.connect(DB_PATH, timeout=10.0)
   conn.execute("PRAGMA busy_timeout = 10000")
   conn.row_factory = sqlite3.Row
   conn.execute("PRAGMA foreign_keys = ON")
   ```
3. Add a translation layer so a lock that outlasts the busy timeout returns a clean `503` instead
   of an unhandled `500`. `server/main.py` already has room for exception handlers near where the
   app is constructed (`main.py:372`) — add:
   ```python
   @app.exception_handler(sqlite3.OperationalError)
   async def _db_locked(request: Request, exc: sqlite3.OperationalError):
       log.warning("zlcg.db operation failed: %s", exc)
       return JSONResponse(status_code=503, content={"detail": "database busy, retry"})
   ```
   This is a deliberately generic catch — it fires on *any* `OperationalError`, not only lock
   contention, which is correct: any other cause (corrupt file, disk full) should also surface as
   "the database isn't answering" rather than a bare 500 with a traceback.

**Files touched.** `server/db.py`, `server/main.py`.

**Tests.**
- `tests/test_db_wal_mode.py`: after `init_db()` on a temp path, `PRAGMA journal_mode` reads
  `"wal"`.
- `tests/test_db_lock_returns_503.py`: hold a write transaction open on one connection (via
  `get_db()` internals directly, not through the context manager's auto-commit), fire a second
  write through a real endpoint (e.g. `/api/auth/register`) from a separate connection, assert
  `503` with the `"database busy"` body rather than an unhandled exception. Use a *short*
  `timeout=` in the test's own second connection (e.g. `0.2`) so the test doesn't take 10 real
  seconds to fail — inject it via a fixture that monkeypatches `db.get_db` rather than waiting out
  the production timeout.

**Effort.** 0.5 day, including tests.

**Definition of done.** `zlcg.db` and its `-wal`/`-shm` files exist after a fresh `init_db()`; a
deliberately provoked lock returns 503 with a log line, not a stack trace; existing auth/session
tests are unaffected.

---

## O2 — Authenticate and cap `/ws/quotes`

**Why this doesn't need to wait for A1.** A1 (auth on the thirteen open HTTP routers) is a
separate, larger effort tracked in the audit's Authentication section. `/ws/quotes` doesn't need
it: `server/auth.py` already exports `user_for_token`, and `server/routers/messages.py:103-110`
already shows the exact pattern — read the session cookie, resolve it, close before accepting if
it doesn't resolve. Copying that four-line pattern into `stream.py` is independent of whatever
A1 eventually does to the HTTP routers.

**Root cause.** `server/routers/stream.py:31-34`:
```python
@router.websocket("/ws/quotes")
async def ws_quotes(websocket: WebSocket):
    await websocket.accept()
    CLIENTS.add(websocket)
```
No cookie is read, so any TCP connection that completes a WebSocket handshake gets a live feed
and a slot in `CLIENTS`, with no per-account or global ceiling. `broadcast_loop` (`stream.py:62-
79`) then does `asyncio.gather` over every entry in `CLIENTS` on every tick — the cost of an
unbounded `CLIENTS` set is not just "free access," it's a growing per-tick fan-out cost paid by
every legitimate client.

**Implementation.**

1. Add two config constants to `server/config.py`, near `STREAM_PUSH_MS` (`config.py:1648`):
   ```python
   WS_QUOTES_MAX_PER_USER = 3     # tabs/devices one account may have open at once
   WS_QUOTES_MAX_TOTAL = 500      # hard ceiling regardless of who's asking
   ```
   Pick `500` as a starting number to be replaced once O9's soak test (below) measures where
   `broadcast_loop`'s per-tick gather actually starts costing tail latency — this is exactly the
   kind of number rule §3.4 in `CLAUDE.md` says must sit above a *measured* cost, not a guess, so
   treat this as a provisional ceiling pending O9a's numbers, not the final answer.
2. In `server/routers/stream.py`, restructure `CLIENTS` from a flat `set` into a registry that
   can answer "how many does this user have open" without an O(n) scan:
   ```python
   from server.auth import SESSION_COOKIE, user_for_token

   CLIENTS: set[WebSocket] = set()
   CLIENTS_BY_USER: dict[int, set[WebSocket]] = {}

   @router.websocket("/ws/quotes")
   async def ws_quotes(websocket: WebSocket):
       token = websocket.cookies.get(SESSION_COOKIE)
       user = user_for_token(token)
       if user is None:
           await websocket.close(code=4401)
           return
       if len(CLIENTS) >= config.WS_QUOTES_MAX_TOTAL:
           await websocket.close(code=4429)
           return
       user_slots = CLIENTS_BY_USER.setdefault(user["id"], set())
       if len(user_slots) >= config.WS_QUOTES_MAX_PER_USER:
           await websocket.close(code=4429)
           return
       await websocket.accept()
       CLIENTS.add(websocket)
       user_slots.add(websocket)
       try:
           ...  # unchanged body
       finally:
           CLIENTS.discard(websocket)
           user_slots.discard(websocket)
           if not user_slots:
               CLIENTS_BY_USER.pop(user["id"], None)
   ```
   The `if not user_slots: pop(...)` matters — without it `CLIENTS_BY_USER` grows one entry per
   distinct user forever, which is the exact per-user-unbounded-dict shape rule §3.7 warns about
   for `cache.py`. Every entry here is tied to a real, bounded user id and is removed the moment
   that user has zero open sockets, so it doesn't have that problem, but it's worth stating
   explicitly since it's the same shape.
3. Close codes: `4401` (matches `ws_messages`'s existing convention for "not authenticated") and
   `4429` (mirrors HTTP 429, "too many requests" — not a standard WS close code, but in the
   private 4000–4999 range this app already uses for `4401`, so it's consistent with existing
   practice rather than inventing a new numbering scheme from nothing).
4. `_send_or_drop` (`stream.py:55-59`) already discards a socket from `CLIENTS` on send failure —
   it needs the same discard from `CLIENTS_BY_USER`, which means it needs the user id. Simplest
   fix: store `(user_id, websocket)` pairs instead of bare sockets in `CLIENTS`, or keep a reverse
   `dict[WebSocket, int]` populated alongside `CLIENTS_BY_USER`. Prefer the reverse-dict — it
   keeps `CLIENTS` itself unchanged (nothing downstream in `broadcast_loop` needs to change) and
   is a one-line addition at each of the three places a socket is added or removed.

**Files touched.** `server/routers/stream.py`, `server/config.py`.

**Tests.** New `tests/test_ws_quotes_auth.py`:
- Connecting without a session cookie gets closed with `4401` and never receives the initial
  `snapshot` message.
- Connecting with a valid cookie succeeds and receives the snapshot (regression guard for the
  existing behaviour).
- A `WS_QUOTES_MAX_PER_USER`-th-plus-one connection from the same authenticated user is closed
  with `4429`; closing one of the first N frees a slot for a new connection.
- Monkeypatch `config.WS_QUOTES_MAX_TOTAL` to `1` in the test, confirm a second connection from a
  *different* user is also rejected with `4429` — proves the global cap is enforced independent
  of the per-user one.
- `broadcast_loop` still delivers to every remaining authenticated client after a rejection (i.e.
  the cap doesn't leak into the broadcast path).

**Effort.** 1 day, including tests. (Slightly above the audit's original 0.5 d estimate — the
original scoped only the auth check; this plan adds the connection-cap bookkeeping the finding
also asked for, "and cap connections per account," which the 0.5 d estimate didn't really cover.)

**Definition of done.** `curl`/a raw WS client with no cookie cannot open `/ws/quotes`; a loop
opening sockets from one account stops being accepted at `WS_QUOTES_MAX_PER_USER`; a loop from
many distinct accounts still stops at `WS_QUOTES_MAX_TOTAL`; `test_ws_quotes_auth.py` is green.

---

## O3 — Observability

**Why this is the pivot item.** O4's container healthcheck and O9's soak test both need
something to read while the app is under load. Building the read surface first means O4 and O9
aren't blocked waiting for it later.

**Root cause.** `server/main.py:23` is the entire logging configuration:
`logging.basicConfig(level=logging.INFO)`. That's stderr, unstructured, unshipped, unretained.
There's no metrics endpoint, no tracing, and no uptime alerting. `/api/stream/health`
(`stream.py:23-25`) is the only health surface and it answers one question (is the quote cache
populated) that conflates liveness and readiness. On the frontend,
`lovable-error-reporting.ts:23` posts to `window.__lovableEvents`, a hook from the original
Lovable scaffold that no self-hosted deployment defines — every production frontend crash is
silently swallowed.

**Implementation.**

1. **Structured logging.** Add `server/logging_config.py`:
   ```python
   import json
   import logging
   import os

   class JsonFormatter(logging.Formatter):
       def format(self, record: logging.LogRecord) -> str:
           payload = {
               "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
               "level": record.levelname,
               "logger": record.name,
               "msg": record.getMessage(),
           }
           if record.exc_info:
               payload["exc"] = self.formatException(record.exc_info)
           return json.dumps(payload)

   def configure() -> None:
       level = os.environ.get("LOG_LEVEL", "INFO").upper()
       handler = logging.StreamHandler()
       handler.setFormatter(JsonFormatter())
       logging.basicConfig(level=level, handlers=[handler], force=True)
   ```
   Call `logging_config.configure()` at the top of `server/main.py` in place of the current
   `basicConfig` line. `force=True` matters — without it, if anything else has already called
   `basicConfig` (uvicorn's own startup does, depending on how it's launched), this becomes a
   no-op and the JSON formatter silently never takes effect.
2. **Liveness vs. readiness.** Add to `server/main.py` (or a new `server/routers/health.py`):
   - `GET /healthz` — process is up and the event loop is responsive. No I/O, no dependency
     checks. Returns `200` unconditionally if the handler runs at all.
   - `GET /readyz` — the app is ready to serve real traffic: the quote cache has completed at
     least one sweep (`cache.py` — check whatever flag or timestamp the cache already exposes for
     "has this been populated," or add one if it doesn't have one) and `zlcg.db` is reachable
     (`SELECT 1` through `get_db()`). Returns `503` until both are true.
   Keep `/api/stream/health` exactly as it is — it's a real diagnostic (cache stats, client
   count) and other things may already depend on its current shape; `/healthz`/`/readyz` are new,
   narrower-purpose additions, not a replacement.
3. **Metrics.** Add `prometheus_client` to `requirements.txt` (pinned exactly, per the S4 fix
   already in place for the rest of `requirements.txt`). Add a `GET /metrics` endpoint exposing:
   request count and latency histogram (via a small ASGI middleware wrapping every request),
   `stream.CLIENTS` gauge, `llm_budget.remaining()` gauge, and per-router error counters. Gate it
   — this is operational data, not something to hand to an anonymous caller alongside A11's
   `/docs` finding making the same point about `/openapi.json`. Simplest gate consistent with a
   single-process app: bind the check to a `METRICS_TOKEN` env var checked via a bearer header,
   returning `404` (not `401` — don't confirm the endpoint's existence to an unauthenticated
   prober) when absent or wrong.
4. **Frontend error reporting.** Replace the dead `window.__lovableEvents` call in
   `lovable-error-reporting.ts` with a POST to a new `server/routers/client_errors.py` ->
   `POST /api/client-error`, body capped (reuse the same size-limit approach D7's fix will need
   for `ciphertext` — a small `Field(max_length=...)` on the Pydantic model is enough here, this
   endpoint doesn't need a new mechanism invented for it) and rate-limited per session so a
   crashing component in a tight render loop can't flood the log. Server-side, log it through the
   new JSON formatter at `WARNING` with the route and stack trace as fields — that alone turns
   "lost" into "in the log," which is the whole point; shipping it further (Sentry, etc.) is a
   later decision once there's a log-shipping destination at all (part of O1/O4's infrastructure
   work, not this item).

**Files touched.** `server/main.py`, new `server/logging_config.py`, new
`server/routers/health.py`, new `server/routers/client_errors.py`, `requirements.txt`,
`zentinel-ai/src/lib/lovable-error-reporting.ts`.

**Tests.**
- `tests/test_health.py`: `/healthz` always 200; `/readyz` 503 before the cache has a sweep
  recorded (mock or reset the flag), 200 after.
- `tests/test_metrics.py`: `/metrics` 404 with no token or a wrong one; 200 with the right one;
  body contains at least the request-count metric name.
- `tests/test_client_error_endpoint.py`: oversized body rejected; a normal payload logged (assert
  via `caplog`) with route and message fields present.

**Effort.** 3 days total (logging + healthz/readyz: 0.5 d; metrics endpoint + gate: 1 d; frontend
error endpoint: 1 d; tests: 0.5 d).

**Definition of done.** Every log line is one JSON object; `/healthz` and `/readyz` answer
different questions and a load balancer could point liveness and readiness probes at them
respectively; `/metrics` exists and is not reachable without the token; a thrown frontend error
during manual testing produces a log line on the server, not silence.

---

## O4 — Deployment automation

**Depends on O3** for something to point a container `HEALTHCHECK` at (`/readyz`), and pairs
naturally with the supply-chain S5 item (release engineering / versioned artefacts) already
tracked separately — this plan builds the container and the automation; giving the resulting
image a version tag is S5's job, not re-planned here.

**Root cause.** No `Dockerfile`, `docker-compose.yml`, or IaC of any kind exists in the tree
(confirmed by glob at HEAD). `docs/RUNBOOK.md` §9's deploy procedure is prose describing manual
steps a human runs by hand, with no rollback if the result is wrong.

**Implementation.**

1. **Multi-stage `Dockerfile`** at the repo root:
   - Stage `frontend`: `node:20-slim`, `cd zentinel-ai && npm ci && npm run build` — reuses
     exactly what CI already runs (`tests.yml`), so this is provably the same build path, not a
     second one to keep in sync.
   - Stage `runtime`: `python:3.13-slim`, `pip install -r requirements.txt` (already
     exact-pinned per S4), copy `server/`, copy `zentinel-ai/dist/client` from the `frontend`
     stage, create and switch to a non-root user, `EXPOSE 8000`,
     `HEALTHCHECK CMD curl -f http://localhost:8000/readyz || exit 1`,
     `CMD ["uvicorn", "server.main:app", "--host", "0.0.0.0", "--port", "8000"]` — no `--workers`
     flag, deliberately: O1 hasn't landed yet at this point in the sequence, and a second worker
     process breaks downloads and the LLM budget counter today (O1's own finding). Comment this
     directly in the Dockerfile so it isn't "fixed" by someone adding `--workers 2` without
     reading O1 first.
2. **`.dockerignore`**: exclude `.venv`, `node_modules`, `*.db`, `.env`, `zentinel-ai/dist` (built
   inside the image, not copied from the host).
3. **`docker-compose.yml`** for local/staging parity: one `app` service built from the
   `Dockerfile`, an env file reference (not a baked-in `.env`), and a named volume for the five
   SQLite files so they survive a container recreate. Leave Redis out of this compose file for
   now — it belongs with O1, not O4; adding it here before O1 needs it is dead weight in the
   compose file that nothing reads.
4. **Deploy workflow.** `.github/workflows/deploy.yml`, manually triggered
   (`workflow_dispatch`) or triggered on a release tag once S5 exists — build the image, push to
   a registry, and (given this is a single host today, not an orchestrator) SSH in and
   `docker compose pull && docker compose up -d`. Gate it behind a GitHub Environment with a
   required reviewer (this also gives S8's "no environments" finding its first real environment
   to attach a protection rule to). Rollback = re-run the same workflow against the previous
   image tag.
5. Update `docs/RUNBOOK.md` §9 to document the container path as the supported deploy, keeping
   the existing manual-uvicorn instructions as the documented *local development* path rather
   than deleting them — they're still correct for someone iterating on the backend without
   wanting a rebuild-the-image loop for every change.

**Files touched.** New `Dockerfile`, `.dockerignore`, `docker-compose.yml`,
`.github/workflows/deploy.yml`; `docs/RUNBOOK.md` §9.

**Tests.** Not unit-testable in the pytest sense. Add a CI job (can piggyback on the existing
`tests.yml` or a new lightweight workflow) that runs `docker build .` on every PR touching
`Dockerfile`/`requirements.txt`/`zentinel-ai/package*.json`, so a broken image is caught before
merge rather than at deploy time — this is the same reasoning `CLAUDE.md` §2 already applies to
the frontend build ("a frontend that does not build is a deployment that does not work").

**Effort.** 3 days (Dockerfile + compose: 1 d; deploy workflow + environment gate: 1 d; CI build
check + RUNBOOK update: 1 d).

**Definition of done.** `docker build .` succeeds and the resulting container serves the app
end-to-end (manually verified: hit `/readyz`, then the actual UI, through the container); a
tagged deploy can be rolled back by re-running the workflow against the prior tag without a
human editing anything by hand on the host.

---

## O1 — Get shared state out of the process

**The largest item in this plan, and the one everything else in "cannot run it as a service"
(the audit's Phase 3) is downstream of.** Do it after O2/O3/O4/O6/O8a have landed, not before —
none of those depend on it, and landing the small wins first means this large, riskier change
isn't also blocking four independent fixes.

**Root cause, confirmed at five separate sites.** `--workers 2` breaks roughly half of downloads
and doubles the outbound sweep rate (documented, `RUNBOOK.md` §9) because these are all bare
process dicts with no cross-process visibility:

| State | Location | What breaks with >1 process |
|---|---|---|
| Quote cache | `server/cache.py:7-8`, `TTLCache._data` | Two workers each poll Yahoo independently — doubled outbound rate, and a client can be routed to a worker whose cache hasn't populated yet. |
| Modeling upload/workbook stores | `server/modeling/store.py:22`, `TTLStore._data` (x2) | A user uploads to worker A, the LLM tool call to build the model lands on worker B — the upload is invisible there. This is the "breaks downloads roughly half the time" RUNBOOK already names. |
| Quote WebSocket registry | `server/routers/stream.py:12`, `CLIENTS` | A socket accepted by worker A can only ever be pushed to by worker A's `broadcast_loop` — worker B's ticks never reach it. |
| Message WebSocket registry | `server/routers/messages.py:15`, `CONNECTIONS` | Same problem for direct messages: delivery depends on which worker holds the recipient's live socket. |
| LLM daily budget | `server/llm_budget.py:10-11`, `_day`/`_count` | Each worker undercounts independently — exactly the "per process, not per key" problem `RUNBOOK.md` §4.2a already documents for multi-*server* deployments, and it's the same bug for multi-*worker* single-server deployments. |

**Design.** Introduce a swappable backend behind each existing interface, default to the current
in-process behaviour (so nothing changes for local dev or a genuinely single-instance deploy),
and add a Redis-backed implementation selected by an env var. This is deliberately *not* a
rewrite of every call site to talk to Redis directly — every call site keeps calling
`cache.get(...)`, `stream_client is dirty`, `llm_budget.note_request()`, etc.; only what's behind
those functions changes.

1. **New module `server/state_backend.py`** — the seam. Two small primitives cover every one of
   the five: a TTL key-value store (covers `cache.py` and `store.py`) and a counter with UTC-day
   rollover (covers `llm_budget.py`). Sketch:
   ```python
   class KVBackend(Protocol):
       def get(self, key: str) -> Any | None: ...
       def set(self, key: str, value: Any, ttl: float | None = None) -> None: ...
       def delete(self, key: str) -> None: ...

   class CounterBackend(Protocol):
       def incr(self, key: str) -> int: ...
       def get(self, key: str) -> int: ...
       def reset(self, key: str) -> None: ...

   def kv_backend() -> KVBackend:
       return _RedisKV(...) if config.STATE_BACKEND == "redis" else _MemoryKV()

   def counter_backend() -> CounterBackend:
       return _RedisCounter(...) if config.STATE_BACKEND == "redis" else _MemoryCounter()
   ```
   `_MemoryKV`/`_MemoryCounter` are thin wrappers around what `cache.py`/`llm_budget.py` already
   do today — this step should be behaviour-preserving by construction, provable by running the
   existing test suite unchanged against the `memory` backend before writing a single line of
   Redis code.
2. **Migrate `cache.py` and `modeling/store.py` onto `KVBackend`.** Both already have TTL
   semantics; this is a re-plumbing, not a redesign. `TTLStore`'s existing "oldest-first eviction
   past `max_entries`" logic (`store.py:25-31`) needs to move into `_RedisKV` too, or Redis's own
   `EXPIRE` plus a bounded key pattern needs to reproduce the same guarantee — don't drop the
   bound just because Redis makes TTL easy; the max-entries cap is there so a burst can't grow the
   store past a known ceiling even *inside* the TTL window, and that reasoning doesn't change
   just because the storage moved.
3. **Migrate `llm_budget.py` onto `CounterBackend`.** This one directly fixes the "per process,
   not per key" problem `RUNBOOK.md` §4.2a names — once every worker (or every server sharing a
   Redis instance) increments the same counter, the count is accurate cluster-wide for the first
   time.
4. **WebSocket registries need a different pattern — pub/sub, not shared storage.** A live socket
   is bound to the process holding the TCP connection; it can never be "moved" to another process.
   The fix isn't to put `CLIENTS`/`CONNECTIONS` in Redis, it's Redis pub/sub as a fan-out bus: each
   worker keeps its own local `CLIENTS`/`CONNECTIONS` exactly as today, but also subscribes to a
   Redis channel (`quotes:broadcast`, `messages:<user_id>`) and republishes anything it receives
   from that channel to its own local sockets. `stream.broadcast_loop` publishes to the channel
   instead of (or in addition to, during a transition) iterating `CLIENTS` directly; every worker's
   subscriber then delivers to whichever sockets it happens to hold. This is the standard pattern
   for exactly this problem and is worth naming as such rather than inventing a bespoke one.
5. **Config.** Add `STATE_BACKEND = os.environ.get("STATE_BACKEND", "memory")` and
   `REDIS_URL = os.environ.get("REDIS_URL", "")` to `config.py`. Default stays `memory` — this
   plan does not change the default deployment mode, it makes a second mode possible. Flipping to
   `redis` in production is a deliberate, separate decision (and needs the Redis service added to
   `docker-compose.yml` at that point, which O4 explicitly deferred for this reason).
6. **Sequencing within O1 itself.** Land in this order, each behind its own PR with the existing
   test suite green: (a) the `state_backend.py` seam plus `_Memory*` implementations, no behaviour
   change; (b) `llm_budget.py` migrated — smallest, highest-value single migration, directly fixes
   a documented bug; (c) `cache.py` and `modeling/store.py` migrated together (they share the same
   TTL-store shape); (d) the pub/sub fan-out for both WebSocket registries, the riskiest step,
   last and on its own.

**Files touched.** New `server/state_backend.py`; `server/cache.py`, `server/modeling/store.py`,
`server/llm_budget.py`, `server/routers/stream.py`, `server/routers/messages.py`,
`server/config.py`, `requirements.txt` (add a pinned `redis` client).

**Tests.** Every existing test for `cache.py`, `store.py`, `llm_budget.py`, and both WS routers
must pass unchanged against the default `memory` backend — that's the proof this refactor is
behaviour-preserving, the same bar `MODELING.md`'s existing refactors are held to. Add a second
parametrized run of the *same* test modules against a `redis` backend, guarded to skip
automatically if no `REDIS_URL` is set in the test environment (CI can run a `redis:7-alpine`
service container for this job; local dev without Redis running still gets full coverage of the
default path). Add one new integration test that starts two in-process "workers" (two threads or
two app instances against the same Redis) and confirms a value written by one is visible from the
other for each of the three KV/counter migrations.

**Effort.** 2 weeks, matching the audit's own estimate — this is genuinely the largest item here.
Seam + memory backend: 2 d. `llm_budget` migration: 1 d. `cache`/`store` migration: 3 d. Pub/sub
fan-out for both WS registries: 4 d. Tests throughout: 3 d (parallel with each step, not purely at
the end) plus 1 d for the two-worker integration test.

**Definition of done.** `STATE_BACKEND=redis` with a real `REDIS_URL` set, running two
`uvicorn` processes (or `--workers 2`) against the same Redis instance: an upload on one process
is visible to a build request on the other; the LLM budget counter reflects requests from both
processes combined; a quote tick published by whichever process's sweep loop fires reaches
sockets held by *either* process. The default (`memory`, single process) path is unchanged and
every pre-existing test still passes against it.

---

## O8 — Authorization test suite

**Split into two parts because only one of them is blocked.** O8b (asserting the thirteen
currently-open routers *reject* an anonymous caller) can't be written meaningfully until A1
actually adds that rejection — writing it now would mean asserting today's insecure behaviour as
correct, which is the opposite of the point. O8a (an inventory of the auth status of every
router, kept as a single source of truth) doesn't have that problem and is useful immediately,
independent of when A1 lands.

**Implementation — O8a, do now.**

Add `tests/test_router_auth_inventory.py`: one parametrized test walking every router registered
in `server/main.py:374-392`, hitting one representative `GET` endpoint per router with no cookie,
and asserting against an explicit, hand-maintained table of expected status:

```python
EXPECTED_AUTH = {
    "/api/auth/me": 401,            # already authenticated
    "/api/keys/claim/x": 401,       # already authenticated (or 404-before-401 -- check)
    "/api/users": 401,              # already authenticated
    "/api/universe": 200,           # OPEN -- tracked as A1, not yet fixed
    "/api/feed": 200,               # OPEN -- tracked as A1
    # ... one line per router, each OPEN one commented with the tracking reference
}
```
The value of this test is precisely that it's a **canary**, not a guard rail: the moment someone
adds `Depends(get_current_user)` to a router without updating this table, the test fails loudly
— "you just changed this router's auth status, go update the inventory (and, not incidentally,
`docs/INDUSTRY-READINESS.md`'s A1 finding, since that's now stale too)." That's a feature, not a
flake: it's the mechanism that keeps A1's eventual fix from landing invisibly.

**Implementation — O8b, once A1 lands.** Flip each `200` entry the table above marks `OPEN` to
`401` as A1 adds the dependency, router by router — A1 doesn't have to land as one atomic change
for this test to stay meaningful; it can go router-by-router and this table tracks exactly how
much of A1 is done at any point, which is arguably more useful than a single pass/fail.

**Files touched.** New `tests/test_router_auth_inventory.py`.

**Tests.** This item *is* the test — no separate test-the-test needed beyond confirming it fails
if the table is edited to claim `401` for a router that's actually open (a quick manual check
while writing it, not a permanent CI assertion).

**Effort.** 1 day for O8a (one test file, sixteen routers to enumerate correctly — the time is in
getting a genuinely representative endpoint per router, not in the test logic itself). O8b is
free — it's editing an existing table's values as A1 proceeds, not new engineering.

**Definition of done (O8a).** The inventory test exists, passes against today's code, and its
table is the accurate, single place a reviewer checks to answer "which routers are open right
now" without re-deriving it from `main.py` by hand.

---

## O9 — Load and soak testing

**Written in two halves on purpose.** O9a establishes the *current* ceiling — useful on its own,
and it's the baseline O1's eventual before/after comparison needs. O9b re-runs the identical
scenario after O1 lands to prove the migration bought real headroom rather than asserting it did.
Do O9a early (right after O3, since it needs the metrics endpoint to read during the run); O9b
waits for O1.

**Root cause / what's being measured.** `RUNBOOK.md` §4.1 already names the top operational risk
(the yfinance throttle feedback loop) and measured it exactly once, by hand, on 2026-07-19. There
is no repeatable harness, so nobody can tell today whether a given change made it better, worse,
or unchanged.

**Implementation.**

1. Add `locust` to `requirements-dev.txt` (dev-only, matching how `pytest-cov` was added for S6 —
   a comment there should say why it's dev-only the same way that entry does: nothing in
   `server/` imports it, it's a tool for a human to run, not runtime behaviour).
2. `tests/load/locustfile.py` with three scenarios, each a `locust.User` class:
   - `QuoteStreamUser`: opens `/ws/quotes` (with a real session cookie obtained via `/api/auth/
     login` in `on_start`), holds the connection, measures time between `q`-type pushes.
   - `UniversePollUser`: hits `GET /api/universe` on a realistic interval, the read path most
     users spend most of their time on.
   - `CopilotUser`: sends `/api/copilot` questions at a *low* rate deliberately throttled well
     under `LLM_DAILY_REQUEST_BUDGET` — this scenario exists to measure request latency and
     server load, not to hammer the shared LLM budget the way an adversarial test would; keep it
     separate from anything O2-style rate-limiting tests do, which *are* supposed to hammer a
     limit.
3. Run it locally (or via a manually-triggered CI job — not on every PR, this is a multi-minute
   run and doesn't belong in the fast feedback loop S8 is trying to protect) at increasing
   concurrent-user counts, reading `/metrics` (from O3) during each run for: `stream.CLIENTS`
   gauge, request latency histogram, and — specifically reproducing §4.1's own measurement — sweep
   failure count and stream reconnect count over a sustained hour-long run.
4. Record results as a table in a new `docs/RUNBOOK.md` §10 ("Capacity"), same shape as §4.1's
   existing table (fresh process vs. after ~1 hour), extended with a concurrency axis (10 / 100 /
   1000 simulated clients). This is the artefact that lets `WS_QUOTES_MAX_TOTAL` (O2, currently a
   provisional `500`) get replaced with a number backed by an actual measurement, closing the loop
   rule §3.4 asks for.
5. Separately, fix the feedback loop `RUNBOOK.md` §4.1 already diagnoses precisely (this is a
   genuine reliability fix living inside the O9 item because the soak test is what proves it
   worked): back off after a sweep timeout instead of retrying straight back into the same
   throttle. Find the loop referenced at `main.py:32-36` (`QUOTES_TIMEOUT_SEC` handling) and add
   exponential backoff — e.g. double the retry delay each consecutive timeout, capped, reset to
   the baseline `120s` on the next successful sweep.

**Files touched.** New `tests/load/locustfile.py`, `requirements-dev.txt`,
`docs/RUNBOOK.md` (new §10), and whatever function contains the sweep-retry loop currently at
`main.py:32-36` for the backoff fix.

**Tests.** The backoff fix itself gets a unit test independent of the load harness: simulate N
consecutive sweep timeouts, assert the retry delay grows each time and resets after a recorded
success — this doesn't need Locust or real network calls, it's pure control-flow logic and should
be tested as such (fast, deterministic, in the normal `pytest` run). The Locust scenarios
themselves are not part of the `pytest -q` suite that must pass before every commit
(`CLAUDE.md` §2) — they're a manually-invoked tool, documented in the new RUNBOOK section with the
exact command to run them.

**Effort.** O9a (harness + first baseline run + RUNBOOK write-up): 3 days. The backoff fix + its
unit test: 1 day, can land independently and immediately regardless of when the rest of O9 is
scheduled — it's the one item in this whole plan that's a pure bug fix with a known cause and a
named fix already sitting in the RUNBOOK, so there's no reason to gate it behind the harness that
merely *proves* it worked. O9b (post-O1 re-run): 1 day, once O1 exists to re-run against.

**Definition of done (O9a).** `docs/RUNBOOK.md` §10 exists with a measured table at at least
three concurrency levels; the sweep backoff fix has a passing unit test and is confirmed by a live
hour-long run to not reproduce §4.1's original 3-of-9 failure rate. **Definition of done (O9b).**
The identical scenario re-run against an O1-migrated, multi-worker deployment shows the ceiling
moved — a concrete number, not "it should scale better now."

---

## Summary table

| # | Item | Depends on | Effort | Sequencing |
|---|---|---|---|---|
| O6 | WAL + busy timeout on `zlcg.db` | — | 0.5 d | First |
| O2 | Auth + cap `/ws/quotes` | — (reuses `auth.py`) | 1 d | First |
| O8a | Router auth inventory test | — | 1 d | First |
| O3 | Structured logs, `/healthz`/`/readyz`, `/metrics`, client-error endpoint | — | 3 d | After the three above; before O4/O9a |
| O4 | Dockerfile, compose, deploy workflow | O3 (`/readyz` for `HEALTHCHECK`) | 3 d | After O3 |
| O9a | Load/soak harness, baseline capacity table, sweep backoff fix | O3 (metrics to read during runs) | 3 d (+1 d backoff fix, independent) | After O3, parallel with O4 |
| O1 | Redis-backed shared state (cache, stores, budget, WS pub/sub) | — | 2 w | After the small items land |
| O9b | Re-run soak test against the O1 migration | O1 | 1 d | Last |
| O8b | Flip inventory entries to 401 as A1 lands | A1 (external to this plan) | ~0 (ongoing) | Alongside A1, whenever that happens |
| O5 | zlcg.db migrations | — | — | **Already done** |
| O7 | Security scanning in CI | — | — | **Already done** |

Total new engineering effort: roughly **4 weeks** for one developer familiar with the codebase
(0.5 + 1 + 1 + 3 + 3 + 3 + 1 + 10 days ≈ 22.5 working days for O1–O4/O6/O8a/O9a/O9b, dominated by
O1's two weeks), consistent with the original audit's Phase 3 estimate for the reliability
portion of that phase.
