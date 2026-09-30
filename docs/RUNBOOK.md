# Runbook

Operating, diagnosing, and recovering the ZLCG terminal.

---

## 1. Running it

### Prerequisites
Python 3.10+ (3.13 in use), and **Node for the frontend** — that changed in mid-2026 when
`zentinel-ai/` replaced the single-file `index.html`; earlier text here saying "no Node, no
npm" predates it. The *backend alone* still needs only Python: `vendor/olm.js` is a
committed static asset and there is nothing to vendor.

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt   # includes runtime deps
cd zentinel-ai && npm install                       # frontend only; bun is unsupported --
                                                      # its net.Socket shim lacks destroySoon(),
                                                      # which crashes the dev proxy (run-dev.sh)
```

**On Windows, always use `.venv/Scripts/python.exe` explicitly.** A system `python` on
PATH may be 3.9, which fails at import on `X | None` union syntax. Also pass
`PYTHONIOENCODING=utf-8` for any script that prints FERC data — the console defaults to
cp1252 and will raise `UnicodeDecodeError` on legitimate content.

### Environment

Keys are read from the environment **at call time**, never written to disk. Everything in the
second table (the auth-hardening variables) is read **at import** instead — a real difference,
covered just below. `.env` and `.env.*` are gitignored.

| Variable | Required for | Notes |
|---|---|---|
| `DATABASE_URL` | Everything — accounts, sessions, E2EE messaging | **Required, no degraded mode.** Postgres connection string from the Supabase dashboard (Settings → Database → Connection string → URI tab). `server/db.py` raises loudly at startup if unset rather than failing confusingly on the first request. Unrelated to `ferc.db`/`eia.db`/`puc.db`/`rag.db`, which stay local SQLite files. |
| `FERC_API_KEY` | FERC ingest | 40 chars. FERC docs warn explicitly against exposing it; it is tied to a named individual and throttled per key. |
| `OPENROUTER_API_KEY` | Copilot | `sk-or-v1-…`. Free tier is 50 req/day **per account**, shared by all users. |
| `EMBEDDINGS_API_KEY` | Copilot RAG (optional) | OpenAI-compatible key for semantic `search_docs`/`search_filings`. `OPENAI_API_KEY` accepted as a fallback name. **Without it the copilot still works** — doc search degrades to keyword and `search_filings` keyword-ranks the cached filing text instead of embedding it (still advertised, still returns real passages). |
| `EIA_API_KEY` | EIA energy data (`/api/eia/state/{state}`) | Free, instant registration at eia.gov/opendata. **Without it** `ZLCG_EIA_ENABLED` still defaults true and every EIA call 403s, logged once at startup into a log nobody is watching — so an unset key means a silently empty panel that looks exactly like the upstream being down, rather than the subsystem visibly turning off. Set `ZLCG_EIA_ENABLED=false` if you mean to run without EIA. |
| `ZLCG_SEC_USER_AGENT` | SEC overlay | Not a credential — SEC requires no API key, only a real, monitored contact string, and 403s a request without one. **Defaults to empty**, not a shipped address: `sec_client.available()` requires it the same way the API-key clients require theirs, so an unset value disables the SEC overlay (filings, insider trades, segments, subsidiaries) rather than sending a made-up contact. |

**Ownership and rotation.** `config.TRACKED_SECRETS` names five of the six above (not
`ZLCG_SEC_USER_AGENT` — it is a public contact string, not a credential) and the housekeeping
pass (`main.py`, `audit.check_for_rotations`/`audit.stale_secrets`) detects a rotation
automatically and flags anything unrotated past `SECRET_ROTATION_MAX_AGE_DAYS` (90) at
`GET /api/admin/audit`. What that mechanism cannot supply is the human half — who actually holds
each one and where it gets re-issued:

| Secret | Holder | Re-issued at | What breaks during the gap |
|---|---|---|---|
| `DATABASE_URL` | *(named owner not yet recorded — this is the one entry that cannot be deferred; see below)* | Supabase dashboard → Settings → Database → Reset password | Everything: accounts, sessions, E2EE messaging. No degraded mode. |
| `OPENROUTER_API_KEY` | *(named owner not yet recorded)* | openrouter.ai → Keys → Create Key (shown once) | `/api/copilot` returns in-band `COPILOT OFFLINE`, HTTP 200. Nothing else affected. |
| `FERC_API_KEY` | *(named owner not yet recorded — FERC's own key is already tied to whoever registered it; that person IS the holder)* | data.ferc.gov/developer → re-register, or email FERC's API support | FERC panel and ingest loop empty. Nothing else affected. |
| `EIA_API_KEY` | *(named owner not yet recorded)* | eia.gov/opendata/register.php (instant) | EIA panel silently empty (subsystem does not visibly turn off — see the table above). |
| `EMBEDDINGS_API_KEY` | *(named owner not yet recorded)* | dash.voyageai.com → API Keys | `search_docs` degrades to keyword search, `search_filings` keyword-ranks instead of embedding. Copilot still answers. |

**This table is deliberately incomplete, not wrong.** Naming a person here on this repository's
own behalf would be a guess dressed as a fact — exactly what rule §3.2 exists to prevent — and
whoever actually operates this deployment is the only one who can fill in the "Holder" column
honestly. Do that before treating `SEC3` as closed. `DATABASE_URL`'s row is flagged separately
because it is the one secret with no degraded mode: a gap there is not "one panel goes empty",
it is the whole terminal down.

**The rehearsal this table's mechanism still needs.** `record_rotation_if_changed` is proven
against `tests/test_secret_rotation.py`'s fixtures, not against a real provider re-issuing a
live key. Before relying on it in an incident, rotate one real secret end to end (a paid
`OPENROUTER_API_KEY` is the lowest-blast-radius choice) and confirm the next housekeeping pass
logs the detection and that `stale_secrets` clears for it. That rehearsal is an operational
action against a live deployment, not a code change, so it is named here rather than performed
by this edit.

Nothing loads `.env` for you — no module in `server/` calls `load_dotenv`. Source it in the
shell you start uvicorn from, or the copilot answers `COPILOT OFFLINE` while the key sits in
a file three lines away:

```bash
set -a && source .env && set +a          # bash
.venv/Scripts/python.exe -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

**Auth & authorization variables (docs/plans/AUTH-HARDENING-PLAN.md).** These are read by
`server/config.py` at **import**, not at call time — editing `.env` and re-`source`-ing it
does nothing until uvicorn actually restarts. All default to today's behaviour.

| Variable | Default | Notes |
|---|---|---|
| `ZLCG_REGISTRATION_MODE` | `invite` | `invite` \| `closed` \| `open`. The first-ever registration on an empty database is exempt and becomes admin regardless. |
| `ZLCG_SESSION_COOKIE_SECURE` | `false` | Set `true` behind TLS only — a Secure cookie from plain HTTP never comes back. |
| `ZLCG_HSTS_ENABLED` | `false` | Own flag, not tied to the one above: an HSTS header from `http://localhost` pins every other project on that host. |
| `ZLCG_CSP_MODE` | `report` | `off` \| `report` \| `enforce`. Ship `report`, check the console (MSG tab + a chart panel), then flip. |
| `ZLCG_DOCS_ENABLED` | `false` | `/docs`/`/openapi.json` exist again, behind an admin session, when true. |
| `ZLCG_TRUST_PROXY_IP` | `false` | Only with a reverse proxy you control — an unconditionally trusted XFF defeats every per-IP rate limit. |
| `ZLCG_LLM_DAILY_REQUEST_BUDGET` | `50` | Account-wide OpenRouter ceiling. |
| `ZLCG_LLM_DAILY_REQUEST_BUDGET_PER_USER` | `12` | Per signed-in user (or per IP). See section 9 for the paid-tier numbers. |
| `ZLCG_LLM_MODEL` / `ZLCG_LLM_MODEL_FALLBACK` / `ZLCG_LLM_MAX_TOKENS` | today's values | The free-to-paid cutover, section 9. |
| `ZLCG_RL_LOGIN_PER_IP` / `ZLCG_RL_LOGIN_FAILS_PER_USERNAME` / `ZLCG_RL_LOGIN_LOCKOUT_SEC` / `ZLCG_RL_REGISTER_PER_IP` | `.env.example` | Rate limits; the defaults are sane for a small deployment. |
| `ZLCG_AUTH_EVENT_RETENTION_DAYS` | `90` | How long `auth_events` rows live before the housekeeping loop prunes them. |
| `ZLCG_SEC_USER_AGENT` | *empty* | Mandatory descriptive UA for SEC EDGAR requests — SEC 403s a request without a real, monitored contact. **No address ships as a default**: unset disables the SEC overlay rather than sending someone else's contact, the same way the API-key clients treat a missing key. Format SEC asks for: `Sample Company Name AdminContact@sample.com`. A bare `SEC_USER_AGENT` (no `ZLCG_` prefix) is a different, unread name. |
| `ZLCG_WORKFLOW_RAIL_ENABLED` | `false` | Sequential-workflow rail (docs/plans/SEQUENTIAL-WORKFLOWS-PLAN.md). Off: `GET /api/profile`'s `workflow` key is empty for everyone. Flip only after walking the plan's section 13.1 browser protocol in a real browser — there is no frontend test suite to catch a regression in the rail otherwise. |
| `ZLCG_STREAM_MAX_CLIENTS` | `64` | Caps concurrent `/ws/quotes` connections. |

**Bootstrapping the first admin.** The very first registration on an empty `zlcg.db` becomes
an admin automatically, regardless of `ZLCG_REGISTRATION_MODE` — that is what lets a fresh
clone become usable without a chicken-and-egg problem. On an existing deployment (`users` is
not empty), use `server/admin_cli.py` instead:

```bash
.venv/Scripts/python.exe -m server.admin_cli grant-admin <username>
.venv/Scripts/python.exe -m server.admin_cli mint-invite --uses 5 --days 30 --note "for the team"
.venv/Scripts/python.exe -m server.admin_cli reset-password <username>   # prompts, never argv
.venv/Scripts/python.exe -m server.admin_cli deactivate <username>
```

### Serving the frontend

Two ways, both single-origin (see ARCHITECTURE §8 for why that matters):

```bash
# A -- frontend work: Vite hot-reloads and proxies /api, /ws, /vendor to :8000
cd zentinel-ai && npm run dev                   # then open http://127.0.0.1:8080
#      ZLCG_BACKEND_URL=http://host:port  to proxy somewhere other than localhost:8000

# AC11: Vite's proxy rewrites the Host header the backend sees to match its target
# (localhost:8000, changeOrigin: true) but does NOT touch the Origin header, which stays
# the real browser origin (http://localhost:8080). The backend's WebSocket same-origin
# check therefore sees a mismatch and refuses /ws/quotes and /ws/messages under this dev
# setup unless the Vite origin is explicitly allowlisted:
export ZLCG_WS_ALLOWED_ORIGINS=http://localhost:8080   # before starting uvicorn, dev only

# B -- self-hosted: build once, uvicorn serves the API and the UI
cd zentinel-ai && npm run build          # emits zentinel-ai/dist/client
                                                # then open http://127.0.0.1:8000
```

**Symptom: `/` returns `{"service":"zlcg-api", ...,"frontend":"not built ..."}`.** Expected
in a fresh checkout — `dist/client` is gitignored, so it exists only after a local
`npm run build`. The API is fine; the UI simply has not been built. Startup logs the same
thing.

**Symptom: the page loads but a panel shows an error state and the header pill reads
`OFFLINE`.** A data hook's fetch failed — the backend is down, on another port, or still
cold. This used to read `DEMO DATA` and show fabricated numbers instead: `lib/mock-fallback.ts`
silently substituted mock data on any failure. That fallback is gone
(`docs/ARCHITECTURE.md` §8) — a failed fetch now stays failed, the panel offers a `Retry`
button (`components/panel-state.tsx`), and no fake row appears. It is not a rendering bug;
check `/api/universe` directly.

**Symptom: an unknown `/api/...` path returns HTML.** Should be impossible —
`server/spa.py` reserves the API prefixes and `tests/test_spa.py` pins it. If it happens,
the catch-all was registered before a router in `main.py`.

### Feature gates in `config.py`

`FERC_ENABLED`, `SEC_ENABLED` and seven others (`ZLCG_STREAM_ENABLED`, `ZLCG_EIA_ENABLED`,
`ZLCG_PUC_ENABLED`, `ZLCG_LLM_ENABLED`, `ZLCG_EMBEDDINGS_ENABLED`, `ZLCG_ANALYSIS_ENABLED`,
`ZLCG_MODELING_ENABLED`) are environment-readable and default `true` — corrected here because
an earlier version of this page said the opposite. If a whole subsystem is silently absent,
check the corresponding `ZLCG_*_ENABLED` value first, and see `.env.example`'s "Feature
gates" section for the full list. `_env_bool` (`server/config.py`) raises at startup on any
value outside `1/true/yes/on/0/false/no/off` rather than reading it as `false` — an
unrecognised spelling like `ZLCG_FERC_ENABLED=y` used to disable FERC silently; now it stops
the process instead, which is the failure this incident actually needs.

### Running the test suite locally

`pytest -q` needs a **local test Postgres** since the D1 cutover moved `zlcg.db` off SQLite —
roughly 25 test files reset a shared schema through the `zlcg_db` fixture
(`tests/conftest.py`) instead of spinning up a per-test SQLite file. CI's `pytest`,
`redis-backend-tests`, `docker-build` and `coverage` jobs each run their own
`postgres:16-alpine` service container and set `DATABASE_URL` to port `5432`; nothing stands
one up for you locally.

```bash
docker run -d -p 5433:5432 -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=zlcg_test postgres:16-alpine
export TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5433/zlcg_test
.venv/Scripts/python.exe -m pytest -q
```

**The `export` line is not optional, and skipping it fails in a way that looks like a Postgres
problem rather than a missing-env-var one.** `conftest.py`'s fallback order is
`TEST_DATABASE_URL` first, then `DATABASE_URL`, then the bare `localhost:5433/zlcg_test`
default — and if you already `source`d `.env` per the Environment section above (which exports
`DATABASE_URL` pointed at Supabase), that takes priority over the 5433 default, not the other
way around. Every one of the ~25 DB-backed test files then errors, because
`reset_zlcg_schema` refuses to touch a database whose name doesn't contain `test` — and
Supabase's database is named `postgres`. Setting `TEST_DATABASE_URL` explicitly, every time,
is what actually avoids that collision; port 5433 (vs. 5432) only keeps this container from
colliding with the *application's own* local-Postgres recipe in `docker-compose.yml`'s
comment, if you happen to run both at once.

**If no local Docker is available, `.env`'s own `TEST_DATABASE_URL` (a real remote Supabase
project, database name `zlcg_test`) works too and is not the naming collision the paragraph
above warns about — that warning is about `DATABASE_URL` (database `postgres`), not
`TEST_DATABASE_URL`. It is simply much slower: each DB-backed test file's `zlcg_db` fixture
drops and recreates the whole schema over a real network round trip rather than a local
socket, so a file that runs in seconds against a local container can take several minutes
against the remote one. Budget for that difference rather than assuming a slow run is stuck.**

**AUTH11, not done here: no `pg`/`not pg` pytest marker exists yet.** The AUTH register's own
verification text for AUTH11 assumes `pytest -m 'not pg'` already separates the ~25 DB-backed
files from the rest of the suite — it doesn't; no marker is registered in `pytest.ini` and no
test carries one. Retrofitting that split touches every DB-backed test file, which is a
larger, repo-wide test-infrastructure change than AUTH11's own 0.5-day scope (a single
JWT-verification concern) implies. What AUTH11 actually needed — that AUTH2's JWT verifier
introduces no new network or secret dependency into the suite — is satisfied and proven in
`tests/test_supabase_auth.py`. The marker split itself is a separate, larger piece of work for
whoever picks it up next.

---

## 2. Expected startup behaviour

**A cold terminal looks broken for the first several minutes, and fills over the first
hour. This is normal.** The per-feature figures below were measured 2026-07-24 on the full
1,513-ticker universe, on a fresh (un-throttled) process. Two mechanics explain the shape:

**Re-measured 2026-09-28 after the universe expanded to all NYSE + Nasdaq common stock
(1,513 -> 5,536 tickers).** Only the Quotes row below has a real re-measurement (calling
`yf_client.fetch_bulk_quotes` directly against the live, un-mocked universe — this session had
no local Postgres/Docker available to boot the full app and re-run every row the way the
2026-07-24 pass did). Fundamentals/earnings/SEC/news are `FETCH_CONCURRENCY`-bound the same way
quotes is, so expect roughly the same ~3.7x scaling factor (5,536/1,513), but that is an
extrapolation, not a measurement — re-run this full table for real once a real environment is
available, per the same "measure, don't guess" rule the Quotes row's own re-measurement follows.

**Corrected 2026-09-29: the final universe is 5,333, not 5,536.** A follow-up data-quality pass
found 203 of those 5,536 rows were not common equity — closed-end funds, a handful of bonds and
trust-preferred vehicles the source filter mislabeled (see `config.py`'s own "CORRECTED
2026-09-29" comment above the universe list). The Quotes measurement above and §10.1/§10.2
below were all taken against the pre-correction 5,536-ticker set and were **not** re-run against
5,333 — since 5,333 is a strict subset with strictly less load, those numbers stand as a safe,
very slightly conservative upper bound, not a fresh measurement of the shipped count.

- **yfinance sweeps run concurrently** at `FETCH_CONCURRENCY` (8). The old `_YF_LOCK` that
  serialized every yfinance call is gone (measured thread-safe on yfinance 1.5.1 — see
  ARCHITECTURE §2), which is why fundamentals/earnings now fill in ~1–2 min rather than the
  ~13/~60 min they took serialized. The ceiling is Yahoo's per-IP rate limit; the per-call
  latencies below are healthy-case, and under throttling the wall-clock is longer. To avoid
  doubling concurrent yfinance load at cold start, earnings is held back until fundamentals
  finishes its first pass (see the Earnings row).
- **yfinance throttles under sustained load.** Repeatedly cold-restarting the process (or a
  long-running one polling every cycle) makes yfinance return slow responses and spurious
  `possibly delisted` errors, which stretches all the yfinance-backed sweeps well past the
  figures below. A freshly-started, then-left-alone process is fastest; the numbers below
  assume that. See §Degradation.
- **Coverage fills progressively, not all-at-once.** Both `_sweep` (fundamentals/earnings/
  SEC) and `fetch_bulk_quotes` (quotes) mutate the same dict object the cache already holds,
  so each ticker/batch becomes visible the instant its fetch returns — panels populate
  gradually rather than flipping from empty to full. Quotes publish in `BULK_QUOTE_CHUNK`
  (100-name) batches; the grid visibly fills ~100 rows at a time.

| Feature | First data | ~Full coverage (1,513-ticker figures; see note above) | Notes |
|---|---|---|---|
| **Quotes / prices** (grid, heatmap, chart price) | seconds (first 100-name batch) | ~2–4 min at 1,513 tickers; **~8 min at 5,536** (re-measured 2026-09-28: 482.6 s, 5,526/5,536 = 99.8%) | Published in 100-name batches as the daily pass lands (measured ~100 rows every ~10–15 s), then an intraday pass refines the last price. Priced 1,506/1,513 (99.5%) at the old scale. WebSocket ticks overlay live names sooner when the market is open. |
| **Fundamentals** (mkt cap, P/E, div, 52w, beta) | seconds | **~1.5–2 min** | 0.53 s/call, now run at `FETCH_CONCURRENCY=8` (no lock) — ~8× faster than when serialized. |
| **Earnings tab** (EPS estimate, next date) | after fundamentals' first pass (or a 30 min cap) | ~6–8 min from then | 2.53 s/call at `FETCH_CONCURRENCY=8`, so ~5× slower per call than fundamentals. **Held back** until the fundamentals sweep finishes once (`_earnings_loop`, `config.EARNINGS_START_MAX_WAIT_SEC`) so the two per-ticker sweeps don't double the concurrent yfinance load at cold start. 24 h cadence after that. A few names legitimately have no yfinance earnings date. |
| **SEC facts + filings** (SEC panel) | ~1 min | ~4–6 min each loop | CIK map loads in one fetch (**1,513/1,513 = 100% coverage**, measured); facts/filings then sweep per-ticker at `FETCH_CONCURRENCY=8` on SEC's own session. |
| **Per-ticker news** | ~1 min | a few min | 10 min cadence; a full pass can approach the interval at 1,513 tickers. |
| **Wire news / World / Econ (FRED)** | seconds | <1 min | Small fixed fetch sets, independent of universe size. |
| **FERC / EIA** (energy-company & state data) | minutes | see coverage note | Gated on API keys; **not** universe-wide — see the coverage matrix below. |

This progressive fill is the single most common false alarm. Measured on 2026-07-19 (at
524 tickers), an audit at t+45 s reported P/E coverage of **275/524** and `facts=False`;
after the sweeps completed it reported **524/524** and `facts=True`. **Nothing was wrong.**
The same "empty then full" pattern holds at 1,513 tickers, just over the longer windows
above. Do not diagnose anything until the log shows `refreshed quotes`,
`refreshed fundamentals`, and `sec:facts coverage`.

### Feature coverage across the universe — not everything is universe-wide

Growing `UNIVERSE` (1,513 tickers as of 2026-07-24; 5,333 as of 2026-09-29, all NYSE + Nasdaq
common stock) does **not** mean every panel now has data for every name. Three features are
deliberately narrower, and this is by design:

| Feature | Scope | Why |
|---|---|---|
| Quotes, fundamentals, earnings, SEC facts/filings, news, chart | **All tickers in `config.UNIVERSE`** | Keyed off `config.TICKERS`; scale automatically. SEC CIK resolution measured 100% at 1,513; not yet re-measured at 5,333. |
| **FRED macro** (ECON tab: yield curve, PCE, unemployment, GDP, VIX, DXY) | **Global, not per-stock** | FRED here is macroeconomic series, universe-independent. There is no per-company or "energy-stock" FRED data — the ECON tab is the same regardless of universe size. |
| **FERC regulatory data** (`get_ferc_overview`, `query_ferc_sql`, `/api/ferc/{ticker}`) | **~66 curated tickers only** | `ferc_project.TICKER_PREFIXES` maps FERC legal names to a hand-curated set of utilities/energy majors -- 52 original + 14 added 2026-09-29 after the universe expansion, each verified against the real FERC Company Identifier Listing rather than guessed (see `ferc_project.py`'s own comment above the new entries). Every other name in the universe -- thousands more -- gets **no** FERC data unless a prefix is added there. Gated on `FERC_API_KEY`. |
| **EIA energy data** (`/api/eia/state/{state}`) | **By US state, not by ticker** | Keyed on state, not company; universe growth does not change it. Gated on `EIA_API_KEY`. |

**To extend FERC coverage to a newly added energy name**, add its FERC legal-name prefixes
to `TICKER_PREFIXES` in `server/ferc_project.py` and re-run the projection — the universe
list alone does nothing for it.

### Market-closed behaviour is not a fault

On a weekend or outside session hours:
- `/api/stream/health` shows `symbols_live: 0`, `ticks: 0` — correct; nothing is trading.
- Quote values are identical between sweeps — the cache timestamp advances while values do
  not. The pipe works; nothing is flowing.

To distinguish "frozen because closed" from "frozen because broken", check the `X-As-Of`
response header on `/api/universe`. If it is advancing, ingestion is healthy regardless of
whether values change.

---

## 3. Health checks

```bash
curl -s localhost:8000/api/healthz                # liveness -- process up, no DB/upstream touched
curl -s localhost:8000/api/readyz                 # readiness -- DB reachable + migrated; 503 otherwise
curl -s localhost:8000/api/stream/health          # shards, ticks, reconnects
curl -sI localhost:8000/api/universe | grep -i as-of
grep -c "refreshed quotes"          server.log    # successes
grep -c "refresh loop quotes failed" server.log   # failures
grep "refresh loop .* failed" server.log | sort | uniq -c
```

Healthy fresh process: **0 loop failures, 0 stream reconnects.**

Full feature audit — 61 checks across every route, both WebSockets, and frontend assets:
```bash
.venv/Scripts/python.exe -m pytest -q             # 70 unit tests, offline
```

### O3 additions: `/api/healthz`, `/api/readyz`, `/api/admin/metrics`, structured logs

`/api/healthz` and `/api/readyz` (`server/routers/health.py`) answer different questions and a
load balancer's liveness/readiness probes must point at them **respectively**, not
interchangeably: `/api/healthz` touches nothing and is meant to always answer 200 while the
process is alive, even during a cold sweep or an upstream outage — pointing a liveness probe at
`/api/readyz` instead turns a slow-but-recovering data source into a restart loop. `/api/readyz`
checks the database is reachable and migrated to the current schema version; it deliberately
does **not** check quote coverage (a cold sweep of the full universe takes ~483 s at 5,333
tickers as of 2026-09-28, up from ~216 s at 1,513 -- see §2 -- and would never look "ready" in
time for most orchestrators' startup-probe windows). Both are registered
under `/api/`, which `spa.py`'s `RESERVED` already claims, so a probe misconfigured against the
bare path (`/healthz` instead of `/api/healthz`) gets a clean 404 rather than the SPA shell with
a false-healthy 200 — a probe configuration mistake to catch at review time, not something the
server can prevent for you.

`GET /api/admin/metrics` (admin-only, alongside `/api/admin/audit`) reports cache coverage per
sweep key, the last measured sweep duration, stream/message WebSocket registry sizes, and the
account-wide (and, given `?username=`, per-user) LLM request budget usage.

**Uptime monitoring (OBS6) is NOT wired up, and `/api/healthz` existing does not close this on
its own.** Nobody currently learns the service is down except a user reporting it — this needs
an external service actually polling the endpoint and paging someone, which is a vendor/budget
decision (an UptimeRobot/Better Uptime/Pingdom account, or whatever your platform's own health
check already provides) the same way OBS5's error-tracking provider was left open rather than
guessed. Point whichever service you pick at `GET /api/healthz` (not `/api/readyz` — see above
for why) on an interval matched to how fast you want to know, and alert on anything but 200.

**Logs are one JSON object per line now** (`server/logging_config.py`), each carrying a
`request_id` that's also echoed back as the `X-Request-ID` response header — matching a user's
bug report to a log line no longer requires guessing from a timestamp. The existing `grep`
commands above still work (`message` is a plain string field), and `jq` works better:
`tail -f server.log | jq -r 'select(.level=="ERROR")'`. Set `ZLCG_LOG_LEVEL` (default `INFO`) to
change verbosity; nothing loads `.env` for you (§1), so this needs a restart like every other
setting here.

**No secrets in logs, as a rule, not a habit (OBS8):** ciphertext, password hashes, session
tokens and API keys must never enter a log line — `D2`/`D4` exist specifically to protect that
data, and an audit log or a log aggregator is not the place to accidentally keep a second copy.
`JSONFormatter` redacts common secret-bearing key names (`password`, `token`, `session`,
`ciphertext`, `api_key`, `cookie`, the E2EE key columns, ...) as a mechanical backstop, but that
is defence in depth, not the only guard — a log line should never carry a raw request/response
body in the first place. Retention is whatever your log shipper/aggregator is configured to keep;
this repo does not manage log rotation itself (stdout only, by design, so a container platform's
own log collection owns retention).

---

## 4. Known failure modes

### 4.1 Degradation over a long session — **the main operational risk**

yfinance throttles per client under sustained polling. Measured 2026-07-19:

| | Fresh process | After ~1 hour |
|---|---:|---:|
| Quote sweep failures | 0 | **3 of 9** |
| Stream reconnects | 0 | **63** |

**Mechanism:** yfinance slows under throttle → the sweep exceeds `QUOTES_TIMEOUT_SEC`
(180 s) → `asyncio.wait_for` cancels it → `_loop` sleeps 120 s → retries straight back into
the same throttle. A feedback loop.

**Symptom:** prices stop updating during market hours; roughly a third of refreshes vanish
silently. Mass `possibly delisted; no price data found` in the log for tickers that are
plainly listed is throttling wearing a misleading error message.

**Immediate mitigation:** restart the process. Reliability resets to 0 failures.

**Proper fix (not yet implemented):** back off after a sweep timeout instead of retrying
into the throttle.

**Related historical bug**, recorded at `main.py:32-36`: `QUOTES_TIMEOUT_SEC` was once 45 s
against a 60–70 s healthy sweep, so *every* healthy cycle was cancelled and the quote cache
never populated at all. **Any timeout must sit above the measured cost of the call it
guards.**

**Status as of O9 (2026-08-01): `QUOTES_TIMEOUT_SEC` was raised to 420 s** (`config.py`, on the
1,513-ticker universe's own ~216 s measured cost, roughly the same headroom-over-cost ratio the
old 180/90 s cap had) since the table above was measured, but **the 2026-07-19 figures above
have not been re-run against the new timeout** — it is not yet known whether raising the
timeout resolved the feedback loop or only made it rarer. **Superseded again 2026-09-28: see
§10.1 — the universe grew to 5,536 tickers (corrected 2026-09-29 to 5,333, see §10's own note)
and `QUOTES_TIMEOUT_SEC` is now 900 s. The
hour-long throttle re-run below is still only proven at the OLD, 1,513-ticker scale; §10.1
says plainly it does not re-prove it at the new one.** `tests/load/locustfile.py` is a
Locust harness for exactly this re-measurement (three scenarios: `/ws/quotes`, `/api/universe`
polling, and copilot questions kept under the per-user LLM budget so as not to trip a different,
already-covered limit); run it manually (`locust -f tests/load/locustfile.py`, not part of CI —
see the file's own header) and record the result as a new §10 table here, in this same shape,
before deciding whether `_loop`'s retry-into-throttle behaviour still needs a backoff fix. Do
not add backoff speculatively — if the timeout fix already resolved the feedback loop, backoff
logic would be defending against a problem that no longer reproduces.

**Answered 2026-08-31 — see §10.** The re-measurement is done: 0 sweep failures and 0 stream
reconnects across a real hour-long run. The timeout fix resolved the feedback loop; no backoff
was added.

### 4.2 Copilot returns `COPILOT ERROR`

Three distinct causes:

| Log line | Cause | Action |
|---|---|---|
| `openrouter ConnectionError -- retrying once` then `retry also failed` | Network down, not a blip | Check connectivity. A single retry is automatic; a second failure gives up rather than storming. |
| `LLMRateLimitError` / in-band `COPILOT BUSY` | 50 req/day free tier exhausted | Wait, or make the one-time $10 purchase for 1,000/day. |
| `openrouter 404 for model … -- slug likely withdrawn` then `model … unavailable -- trying next` | Free model slug withdrawn without notice | Handled automatically — the copilot fails over to `LLM_MODEL_FALLBACK` for the rest of that request. To make it permanent, promote the fallback to `LLM_MODEL` and pick a new fallback (see below). |
| `no usable model: every slug in […] was withdrawn` | Both `LLM_MODEL` and `LLM_MODEL_FALLBACK` are gone (or the fallback is `""`) | Re-pick both slugs. `GET https://openrouter.ai/api/v1/models`, filter for ids ending `:free` with `tools` in `supported_parameters`. |
| `openrouter upstream error (code=502)` … `ResourceExhausted` | Free-tier provider momentarily out of capacity. Common under load — it cost two consecutive questions during testing. | Retried once automatically. If it persists, the provider is saturated; switch `LLM_MODEL`, or add credit to route to paid capacity. |

`COPILOT OFFLINE` is different — it means no API key is configured. That is a normal,
expected state, reported in-band with HTTP 200 by design.

### 4.2a Copilot returns `COPILOT BUSY: …` (a request-quota message)

Not an error. Two ceilings now, both enforced by `server/llm_budget.py` on top of
`server/ratelimit.py` (a SQLite counter, not a process dict — see the note below). The message
names which one was hit:

- **"near today's ACCOUNT-WIDE request quota"** — the deployment's shared daily ceiling
  (`ZLCG_LLM_DAILY_REQUEST_BUDGET`, 50 on the free tier) is nearly spent. It refuses *with*
  budget remaining on purpose: one question can spend up to `LLM_MAX_TOOL_ROUNDS` (6)
  requests, so starting a loop that cannot finish would spend them and return nothing.
- **"you have used your share of today's requests"** — this SIGNED-IN USER's own ceiling
  (`ZLCG_LLM_DAILY_REQUEST_BUDGET_PER_USER`, 12 on the free tier — two full tool loops) is
  spent, even though the account overall still has room. This is what stops one caller
  spending the whole account's day alone.

| Situation | Action |
|---|---|
| Testing, hit the wall | Wait for UTC midnight, or raise `ZLCG_LLM_DAILY_REQUEST_BUDGET` / `ZLCG_LLM_DAILY_REQUEST_BUDGET_PER_USER` after the one-time $10 OpenRouter purchase (restart required — these are read at import). |
| Message appears immediately after a restart | Expected now, and correct: the counter is a row in `zlcg.db`, not a process-local dict, so it survives a restart on purpose. |
| Real 429s but no `COPILOT BUSY` | Still possible near the boundary — `LLMRateLimitError` is the backstop for whatever this counter did not catch. |

**The count is per deployment, not per process.** Multiple uvicorn workers sharing one
`zlcg.db` would share the same counters (see RUNBOOK section 9 on `--workers 1` not being a
placeholder — this is one more reason it holds). Two servers sharing one
`OPENROUTER_API_KEY` but different databases still count separately and can together
overshoot; each tester having their own key is what makes that workable.

### 4.2b Copilot answers `query rejected: …`

`query_ferc_sql` refused the model's SQL. This is usually *working as designed* — the
rejection text goes back into the tool loop and the model normally corrects itself on the
next round. Escalate only if it loops.

| Rejection | Meaning |
|---|---|
| `query touched an object that is not queryable` | The model used a table outside `config.FERC_SQL_ALLOWED_OBJECTS`. To add a curated table: add it to that set **and** document it in `schema_tables`/`schema_docs` via a new migration, or `ferc_schema_brief()` will not show it and the model will not know it exists. |
| `only SELECT (or WITH ... SELECT) queries are allowed` | Model attempted DDL/DML. Never legitimate. |
| `comments are not allowed` | A trailing `--` would neutralize the row-cap wrapper, so comments are refused outright. |
| `query exceeded the 3.0s time limit` | Usually a missing join predicate. Raise `FERC_SQL_TIMEOUT_SEC` only after confirming the query is genuinely necessary, not accidentally cartesian. |

Every accepted query is logged at INFO as `ferc sql: <statement>` before it runs — this is
the only place in the system that executes model-generated code, so grep here first when
auditing what the copilot actually did.

### 4.2c Copilot answers a question about the system with the wrong doc section

**With an `EMBEDDINGS_API_KEY` set, `search_docs` is semantic** (cosine over embeddings via
`rag_index`), which is the direct fix for this failure — meaning-based retrieval does not
reward a terse section that merely repeats the query's words. This entry describes the
**keyword fallback** the copilot uses when embeddings are unavailable; if you are seeing it,
confirming the key is set is the first move.

`docs_index` (the fallback) is keyword term-frequency over `docs/*.md` (79 sections), not
semantic search, and **the model reformulates the user's question before searching**. Both
facts matter when an answer looks confidently wrong.

Observed 2026-07-20 on a question about partial regulatory coverage: the copilot answered
from §4.3 below — a troubleshooting entry about the feature being misconfigured — when the
correct source was `DATA-CONTRACTS#3.3`. Searching the user's *literal* wording ranks 3.3
first; the model's shortened reformulation ranks §4.3 first, because that entry is terse
and dense in the same terms, which the length normalisation rewards.

> **Note for whoever edits this section.** Keep the example above paraphrased rather than
> quoting the failing question word-for-word. These runbook entries sit in the same corpus
> `search_docs` reads, so a verbatim quote makes *this* entry the top hit for that question
> and buries the section that actually answers it — which is exactly what happened on the
> first draft, caught by `test_the_literal_question_retrieves_the_section_that_answers_it`.
> Documenting a retrieval failure can cause it.

**Diagnosis:** grep the log for `docs search:` — it records the model's actual query and
the sections returned. Without it this is guesswork.

**Mitigations in place:** the system prompt's ground rules explicitly outrank `search_docs`,
and say a troubleshooting section is not an answer to a coverage question.

**If it recurs on the keyword fallback:** set `EMBEDDINGS_API_KEY` to switch to semantic
retrieval; failing that, better scoring in `server/docs_index.py` (the length normalisation
is the lever) or a more distinctive heading on the section being missed. `rag.db` is a
rebuildable cache — deleting it and restarting re-embeds the corpus, which is the fix if a
doc edit is not reflected in answers (embeddings re-embed only changed sections on restart,
so this is rarely needed).

### 4.3 FERC panel empty for every ticker
1. `FERC_ENABLED` is `False` in `config.py` (§1).
2. `FERC_API_KEY` unset — logged as `FERC enabled but FERC_API_KEY is unset`.
3. `ferc.db` missing — the router returns 200 with empty arrays, by design. Rebuild per
   [SCHEMA.md](SCHEMA.md) §3.

### 4.4 FERC panel empty for ONE ticker

Usually correct, not a bug. Check first:

```sql
SELECT legal_name, ticker FROM ferc_entities WHERE lower(legal_name) LIKE '%company%';
```

- Rows exist with `ticker IS NULL` → **mapping gap.** Add a prefix to
  `ferc_project.TICKER_PREFIXES`, re-run `project_entities()`. This is how XOM was fixed.
- No rows at all → the company has no FERC nexus. AAPL returning nothing is correct.
- Entities but no fleet → correct for midstream. See [DATA-CONTRACTS.md](DATA-CONTRACTS.md)
  §3.3.

**Before adding a prefix, check what else it would claim.** See DATA-CONTRACTS §3.2 —
`devon` catches an NRG plant, `williams` catches a member-owned co-op.

### 4.5 FERC dataset silently loads wrong data
The one genuinely dangerous FERC failure. Dataset IDs move; resolution is by name every
run. If a resolved id differs from `datasets.dataset_id`, it is logged loudly. If a name
in `V1_DATASETS` is missing from the catalog, FERC renamed or withdrew it — also logged
loudly. **Never "fix" either by hardcoding an id.**

### 4.6 `has_more: true` in a FERC pull
Logged at ERROR. The pull was truncated; because absent rows are soft-retained, the data
looks healthy. Re-run the sync. If it persists, the dataset has outgrown the single-request
model and needs a different strategy.

### 4.7 SEC filing "open" links 404 for one company
Symptom: the filing links in a company's SEC panel (and its key-form strip) all 404, while
every other company is fine. Cause: `company_tickers.json` mapped the ticker to a **newly-
assigned alias CIK** that owns no `/Archives` folder, while the documents still live under the
company's original registrant CIK. Seen with **XOM** (mapped to `2115436`; documents under
`34088`).

Handled automatically: `sec_client._archive_cik` detects the mismatch (the mapped CIK never
appears among the company's own accession-number prefixes) and resolves the registrant via
EDGAR's 10-K filer lookup, cached per process. A log line records it:
`SEC archive CIK for XOM: ticker maps to 2115436 but documents live under 34088`. If a *new*
company shows 404 links and no such line appears, the mismatch detection missed it — check
whether the mapped CIK does appear as a self-filed accession prefix (a partial self-filer would
defeat the heuristic) and fall back to `_edgar_cik_by_ticker(ticker)` for the correct folder.

### 4.8 Auth & authorization — new response codes to recognise

All added by docs/plans/AUTH-HARDENING-PLAN.md. None of these are bugs; each is documented
here because it will otherwise be reported as one.

| Response | Cause | Action |
|---|---|---|
| `429 Too Many Requests` on `/api/auth/login` | Per-IP login rate limit (`ZLCG_RL_LOGIN_PER_IP`, default 10/15min). Carries `Retry-After`. | Wait. Raise the limit only for a deployment that genuinely needs it — it exists to slow credential stuffing. |
| `401 invalid username or password` that does not clear even with the RIGHT password | Per-username lockout (`ZLCG_RL_LOGIN_FAILS_PER_USERNAME`, default 5/15min) — deliberately returns 401, not 429, so a lockout cannot be used to tell which usernames exist. Persists across a restart; it is a row in `zlcg.db`, not a process dict. | Wait out `ZLCG_RL_LOGIN_LOCKOUT_SEC` (default 15 min), or clear it directly: it is the `usage_counters` row with `bucket = 'login:user:<lowercased username>'`. |
| `403 registration is closed on this deployment` | `ZLCG_REGISTRATION_MODE=closed`. Working as configured. | Mint an invite and set the mode to `invite`, or use `server/admin_cli.py` to create the account directly. |
| `400 an invite code is required to register` | `ZLCG_REGISTRATION_MODE=invite` (the default) and no code was supplied. | `python -m server.admin_cli mint-invite`, give the code to the person registering. |
| `401 not authenticated` after being logged in for what felt like a normal amount of time | **No longer an app-side idle timeout** — AUTH12 handed session lifetime to Supabase and AUTH8 removed the setting that used to describe this (`ZLCG_SESSION_IDLE_TIMEOUT_DAYS`; if you find it in an old `.env`, it does nothing). Now it is one of: the access token expired and the refresh failed, the account was suspended, or `tokens_valid_after`/`pending_signout_at` refused the token after a "sign out everywhere" or password change. | Check `GET /api/admin/audit` for a suspension or a sign-out event on that account, then have the user sign in again. Session lifetime is a Supabase project setting, not an env var here. |
| `429` on `/api/keys/publish`, `/api/keys/claim/{username}` or `/api/messages/send` | Per-user rate limits (A6). | Wait for the window (`Retry-After` header). `keys/publish` can also 400 for a per-call or cumulative-unclaimed-keys cap (D8) — that is a different, non-transient refusal. |
| `403 admin access required` on any `/api/admin/*` route | Signed in, but `users.app_role != 'admin'`. | `python -m server.admin_cli grant-admin <username>`, or have an existing admin `PUT /api/admin/users/<username>/role`. |
| An empty grid under `npm run dev`, with a console error naming code `4403` | AC11's Origin check refusing the WebSocket upgrade. Since AUTH12 both `quotes-stream.ts` and `messages-stream.ts` act on the close code: `4403` stops the retry loop and logs the cause, rather than looping silently on a fixed timer the way it did when this row was first written. | Set `ZLCG_WS_ALLOWED_ORIGINS=http://localhost:8080` (see the dev-setup note above) — it is required for the split dev server, not optional. |
| An empty grid plus a console error saying a socket **"was refused again … immediately after a successful token refresh"** | The account is suspended (`users.is_active = 0`). The token is fine and rotating it changes nothing, because both handshakes filter on `is_active` — so the client stops after one refresh attempt (`RefreshGate`) and re-checks `/api/auth/me`, which lands on the login screen. Before that gate existed this looped with no backoff, one GoTrue call per turn. | Intended, if the suspension was. To reinstate: `PUT /api/admin/users/<username>/active` with `{"isActive": true}` as an admin — that is the only door, since `admin_cli.py` has `deactivate` and no matching `activate`. |
| `POST /api/auth/logout-all` returns **502** with `"revocation … deferred"` | The local half succeeded (every existing access token is refused from now on) but Supabase could not be reached to kill the refresh tokens. Recorded in `users.pending_signout_at`, so it is deferred rather than lost: the next `POST /api/auth/refresh` for that account is refused **and** retries the revocation, which clears the flag once it lands. | Nothing, if you can wait — it completes automatically as soon as the provider is reachable, and no surviving refresh token can be used in the meantime. Retry the call if you want it confirmed. Check `§4.9` if the provider is paused. |

### 4.9 Supabase project paused — everything looks healthy and no one can log in (AUTH15)

The failure mode a free-tier Supabase project creates once AUTH1 makes Supabase Auth the sole
identity provider. A project on the free plan **pauses itself after roughly a week with no
activity** — a normal Supabase behaviour, not an incident on their end.

**Symptom, and why it is confusing:** the Hostinger VPS keeps running and keeps answering
`/api/healthz`/`/api/readyz` perfectly, because those checks never touch Supabase (§3). Every
login attempt fails, for every user including the admin, with no distinguishing error the
frontend surfaces specially — it looks identical to a generic auth failure. There is nothing
in `zlcg`'s own logs pointing at Supabase, because the VPS-side code has nothing to log beyond
"the token request failed."

**Fix:** un-pause the project from the Supabase dashboard. Takes a minute or two to come back;
existing sessions whose access token has not yet expired keep working the whole time (see
§4.10 for the general shape of "Supabase is unreachable" — a pause is one specific cause of
that same class of outage).

**Prevention, not recovery:** this is exactly why the Pro plan is a launch requirement, not a
nice-to-have — see "Before the first TLS deploy" below. Pro-tier projects do not pause on
inactivity. Free tier is the right choice only while still building, where a pause is
survivable and self-inflicted (just log back into the dashboard).

### 4.10 Supabase is unreachable — the outage posture, decided in advance (AUTH13)

A new single point of failure the pre-AUTH1 self-hosted plan did not have: the Hostinger VPS
and its own Postgres can be perfectly healthy and serving while login/refresh fails, because
Supabase is now in the login path. **The decision, so the next incident is a known state
rather than an improvised one:**

- **Access-token lifetime:** Supabase's default, one hour. Not shortened, not lengthened —
  there is no argument in this register for deviating from the default, and a non-default
  lifetime is one more fact a future reader has to rediscover instead of assume.
- **An already-signed-in session keeps working until its access token actually expires**,
  outage or not. Nothing about a failed *refresh* invalidates a token that is still valid.
- **A refresh that fails during an outage must show an explicit "sign-in unavailable" state**
  — never a blank terminal, and never a silent logout. The difference matters operationally:
  a blank terminal reads as *this app is broken*; an explicit state reads as *this app knows
  something is wrong and is telling me*, which is the entire point of writing this down before
  it happens instead of after. This applies equally to a brand-new sign-in attempted during
  the outage — refused with the same explicit state, not a generic error.
- **Built by AUTH12, 2026-08-11.** This section was written as a decision to build against; the
  build has landed. `SessionState` in `zentinel-ai/src/lib/session-auth.ts` carries a third
  status, `unavailable`, and `LoginGate` renders an explicit "sign-in unavailable" screen for it
  — checked *before* the signed-out branch, because an outage can hit someone already signed in
  (a refresh that failed) as easily as someone signing in fresh, and both need the explicit
  state rather than a login form that cannot succeed. A "try again" button re-probes, so a
  provider that comes back recovers without a page reload.

**How the two failure modes are told apart, since everything above depends on it:**
`server/supabase_client.py` raises `SupabaseUnavailable` (DNS, TLS, timeout, 5xx, a paused
free-tier project) separately from `SupabaseAuthError` (a credential GoTrue judged and refused).
The routers map the first to **503** and the second to **401**, and the frontend keys the explicit
state off the 503. Collapsing them is how an outage comes to read as *everyone's password stopped
working*. One consequence worth knowing: an outage does **not** advance the per-username lockout
counter, because the password was never actually judged — pinned by
`test_an_outage_does_not_count_as_a_failed_login_attempt`.

**Verification — now runnable, and still not run for real.** Block the Supabase host at the
firewall on a scratch deploy. Expect: a signed-in session keeps working until its token's natural
expiry (nothing in the request path calls the provider — the JWT verifier works off a cached
JWKS); a new sign-in attempt shows the explicit state; both sockets close with 4402 at expiry and
then fail to refresh, leaving the same explicit state rather than an endless reconnect loop. The
paging half still depends on OBS6 (uptime monitoring), which remains an open vendor decision (§3
above). The application behaviour is covered offline by
`tests/test_auth12_token_transport.py::test_an_already_signed_in_caller_keeps_working_during_an_outage`;
what the firewall test adds is proof that a real network partition presents the same way as the
fake's `unavailable` flag.

---

## 5. Recovery

| Situation | Action | Data loss |
|---|---|---|
| Cache poisoned / weird values | Restart the process | None — everything re-fetches |
| Long-session degradation | Restart the process | None |
| `ferc.db` corrupt or suspect | Delete it, rebuild per [SCHEMA.md](SCHEMA.md) §3 | None — fully rebuildable |
| Bad FERC projection logic | Fix, re-run `project_all()` | None — raw rows already local, **no re-fetch** |
| Bad migration shipped | **Append a new migration.** Never edit a shipped one. | — |
| `zlcg.db` lost | **Unrecoverable via the app itself.** Recovery is Supabase's automatic backups/PITR (section 5.1), not a local file. | Bounded by Supabase's retention window |

**`zlcg.db` is the only dataset in this system that cannot be regenerated. Back it up** —
Supabase does this for you (section 5.1), but confirm it is actually configured for your
project before relying on it, especially **before running migration 5** (the current tip of
the ladder), which touches every existing identity-key row.

**Rolling back the code after a migration has run is not supported.** The migration ladder
refuses to start against a schema version newer than the running build understands, by design
(`server/db.py`) — there is no re-fetch for this database, so a rollback silently writing
through a schema it does not know is the failure mode that guard exists to prevent. Every
migration shipped so far is additive-only (new columns with defaults, new tables), so an older
build would in fact still function against a newer schema in practice, but the safer path if
you need to roll back is restoring a pre-migration snapshot (Supabase PITR), not fighting the
guard.

### 5.1 Backups, PITR and encryption at rest (Postgres/Supabase)

`zlcg.db`'s data lives in a Postgres database (Supabase in production), not a local SQLite
file, so this section used to describe a hand-rolled encrypted-backup script
(`server/backup_db.py`) — deleted, not ported, because Supabase does this natively:

- **Backups + point-in-time recovery**: configured in the Supabase dashboard under
  **Database → Backups**. PITR frequency and retention depend on your project's plan tier —
  check what your plan actually gives you rather than assuming continuous coverage.
- **Encryption at rest**: on by default for the underlying disk. This is what the old
  script's "what this does not cover" table said was the whole reason to consider a managed
  Postgres in the first place.
- **Offsite copy**: implicit — the database was never on this machine to begin with.

**What this still doesn't cover:** replication/PITR retention beyond what your Supabase plan
includes, and anything to do with `ferc.db`/`eia.db`/`puc.db`/`rag.db` — those remain local
SQLite caches with an upstream to re-fetch from, unaffected by this migration.

Session tokens (`sessions.token`) are still hashed (SHA-256) before they ever reach the
database, the same way passwords are — see `server/auth.py`'s `_hash_token`. Disk-level
encryption at rest protects against a stolen disk, not a database dump or a leaked connection
string; the hash is what makes *that* leak useless, independent of which database engine sits
underneath.

---

## 6. Routes

**A1 (docs/plans/AUTH-HARDENING-PLAN.md): every data route below now requires a session.**
This table used to show most of the left column blank (unauthenticated); that stopped being
true once the router-level `AUTHENTICATED` dependency landed in `server/main.py`. The
frontend already gated the whole terminal behind login before this — see
`zentinel-ai/src/routes/__root.tsx`'s `<LoginGate>` — so this closed a direct-API hole rather
than changing what a real user experiences. `tests/test_auth_authorization.py` is the
executable version of this table: it walks the OpenAPI schema and fails by name if a route
is ever added without a dependency.

| Route | Method | Auth | Purpose |
|---|---|:--:|---|
| `/` and any non-API path | GET | | The built React app, or a "not built" note (§1, `server/spa.py`) |
| `/api/universe` | GET | ✓ | All tickers in `config.UNIVERSE` (5,333 as of 2026-09-29) + all overlays. `X-As-Of` header. |
| `/api/alerts` | GET | ✓ | Movers |
| `/api/news` | GET | ✓ | Wire + ticker news (F10) |
| `/api/econ` | GET | ✓ | Yields, macro (F6) |
| `/api/world` | GET | ✓ | Indices, FX, commodities, crypto (F8) |
| `/api/history/{ticker}` | GET | ✓ | Chart series |
| `/api/sec/{ticker}` | GET | ✓ | Filings + company facts |
| `/api/ferc/{ticker}` | GET | ✓ | Entities, affiliates, fleet, Form 1 |
| `/api/eia/state/{state}` / `/api/puc/*` / `/api/options/*` | GET/POST | ✓ | EIA, state PUC dockets, options calculator |
| `/api/profile`, `/api/profile/suggestions` | GET/PUT/POST | ✓ | The adaptive-terminal profile (CLAUDE.md §6) |
| `/api/analysis/{ticker}`, `/api/analysis/{ticker}/ask` | GET/POST | ✓ | Stock Analyser report + follow-up |
| `/api/model/chat`, `/api/model/upload`, `/api/model/download/{token}` | POST/GET | ✓ | Modeling copilot. Upload/download are additionally owner-bound (A3) — a token from a different account 404s identically to an expired one. |
| `/api/stream/health` | GET | ✓ | Shard/tick diagnostics |
| `/api/copilot` | POST | ✓ | LLM. **Always 200**; failures in-band, now including the per-user budget message (A2). |
| `/api/auth/register` | POST | | 409 on duplicate. Gated by `ZLCG_REGISTRATION_MODE` (A5) unless the database is empty. |
| `/api/auth/login` | POST | | 401 for bad password *and* unknown user *and* a locked username (A6) — all identical, on purpose |
| `/api/auth/logout` | POST | | Reachable anonymously (a no-op then); destroys the session row when one exists |
| `/api/auth/me` | GET | ✓ | 401 when unauthenticated |
| `/api/auth/password` | POST | ✓ | Changes the password; signs out every OTHER session (A9) |
| `/api/auth/logout-all` | POST | ✓ | Signs out every session for this account |
| `/api/auth/sessions` | GET | ✓ | The caller's own sessions — created/last-seen/IP/user-agent, **never** the token |
| `/api/keys/publish` | POST | ✓ | camelCase: `identityCurve25519`, `oneTimeKeys[]`. Rate-limited; capped per call and cumulatively (D8). |
| `/api/keys/count` | GET | ✓ | Unclaimed OTK count |
| `/api/keys/claim/{user}` | GET | ✓ | Consumes one OTK; `null` when exhausted. Rate-limited and audited. |
| `/api/users` | GET | ✓ | **D5**: no `?q=` returns prior contacts only, not every username; `?q=` (2+ chars) searches by prefix, capped |
| `/api/messages/send` | POST | ✓ | `recipientUsername`, `msgType`, `ciphertext`. Rate-limited; the ciphertext is never audited. |
| `/api/messages/history/{user}` | GET | ✓ | Scoped to session user |
| `/ws/messages`, `/ws/quotes` | WS | ✓ | Live push; closes 4401 unauthenticated (checked before `accept()`, not via the router-level dependency — a WebSocket handshake has no clean way to raise one). `/ws/quotes` also caps concurrent connections at `ZLCG_STREAM_MAX_CLIENTS`, closing 4429 past it. |
| `/api/admin/invites`, `/api/admin/audit`, `/api/admin/users/{username}/role` | POST/GET/PUT | ✓ admin | 403 for a signed-in non-admin, 401 for nobody |
| `/docs`, `/openapi.json` | GET | ✓ admin | 404 unless `ZLCG_DOCS_ENABLED=true` (A11); admin-only even then |

**Schemas are camelCase.** Guessing snake_case yields 422 — this cost one full audit cycle.

### Command bar
`AI <question>` · `<TICKER>` · `BUY <T> <shares> <cost>` · `ALERT <T> > <price>` ·
`WATCH`/`UNWATCH <T>` · `DEMO` · panel names.
F1–F10 switch panels; **F11 opens the copilot** by priming the command line with `AI `.

---

## 7. Audit results — 2026-07-19

Cold boot of commit `828fd74`. **57 checks, all passing.**

(The audit script initially reported 4 E2EE failures. Those were the *script's* bug — it
guessed snake_case field names against camelCase endpoints. Re-tested with correct schemas:
15/15. The 4 bad checks are excluded from the count rather than counted as passes.)

| Area | Result |
|---|---|
| Market data (10 routes) | 10/10 |
| SEC + FERC overlays | 5/5 |
| Copilot | 1/1 |
| Auth + session security | 8/8 |
| E2EE messaging + WebSocket | 15/15 |
| Isolation / injection / edge cases | 6/6 |
| Frontend assets | 9/9 |
| Unit tests | 70/70 |

Field coverage measured 2026-07-19 on the then-524-ticker universe: price, market cap,
P/E, dividend, 52w range **100%**; beta/EPS 98.5%; revenue 97.3%; SEC 524/524 CIK coverage.
The universe has since grown to 1,513 (S&P Composite 1500); a full-universe bulk quote
sweep on 2026-07-24 priced **1,506/1,513** (99.5%), but the fundamentals/SEC field-coverage
figures above have **not** been re-measured against the larger set.

Security specifically verified: session dies on logout; no username-existence leak; OTKs
consumed exactly once then `null`; a third party reading another pair's thread gets `[]`;
SQL injection in a ticker path returns 200 empty; missing `ferc.db` returns 200 empty; no
LLM key returns in-band `COPILOT OFFLINE`.

---

## 8. Open gaps

| Gap | Impact | Effort |
|---|---|---|
| yfinance throttle feedback loop (§4.1) | **Prices stall during market hours** | Small |
| `rate_base` in `v_form1_annual` never populated | Empty UI column | Small |
| Form 1 verified on 5 PUDL tables, not a full `pudl.sqlite` | Inference, not tested | Medium |
| 29 of 34 FERC datasets not ingested | Missing PPAs, vertical assets, Form 556 | ~half day mechanical, days semantic |
| OpenRouter on 50 req/day free tier | Copilot exhausts quickly | $10 |
| Phase 7 (eLibrary documents) not started | No rate cases, settlements, orders | Large — deferred deliberately |

**`zlcg.db`'s migration system row was removed 2026-07-31** — it now has one (`server/db.py`),
at migration 5 as of the Postgres/Supabase move, tracked in a `schema_migrations` table rather
than SQLite's `PRAGMA user_version` (which Postgres has no equivalent of). Leaving the stale
claim here would have sent someone to rebuild a thing that already exists — the exact mistake
CLAUDE.md's audit discipline exists to catch.

**O4/B4 fixed 2026-08-01: a 429 from the SEC CIK-map fetch no longer aborts startup.**
`lifespan` used to await `sec_client.load_cik_map()` unwrapped; `load_cik_map` degrades
gracefully on its own (empty map, a warning) but the underlying `_get` *raises*
`SECRateLimitError` on an HTTP 429, which propagated straight out of `lifespan` and aborted the
whole process — dangerous under any auto-restart policy, since the restart itself re-triggers
the same rate limit. Now wrapped in `try`/`except` like the FERC/EIA/PUC/RAG inits beside it.

**O3/PLAT8 fixed 2026-08-01: the RAG doc-embedding background task no longer escapes shutdown.**
Its return value used to be discarded rather than tracked in the `tasks` list shutdown
cancels/awaits, so it ran undetected past process shutdown. It's tracked separately now (not
cancelled — `asyncio.to_thread` can't be interrupted mid-thread — but awaited with a
`ZLCG_RAG_SHUTDOWN_GRACE_SEC` grace period, default 10 s, before being abandoned). Separately,
in-flight `/ws/quotes` and `/ws/messages` sockets are now sent a close frame on shutdown instead
of silently dropped from their registries, so a client fails over immediately rather than
waiting up to `HEARTBEAT_TIMEOUT_SEC` (40 s) for the TCP connection to notice.

**O1 finished 2026-08-01: Redis-backed shared state, behind a flag that defaults to today's
behaviour.** `server/state_backend.py` (a `KVBackend` seam behind `cache.py`/
`modeling/store.py`) and `server/pubsub.py` (Redis pub/sub fan-out for the two WebSocket
registries, `stream.py`'s `CLIENTS` and `messages.py`'s `CONNECTIONS`) are both implemented
and tested against a real Redis instance -- not just the default path. Set
`ZLCG_STATE_BACKEND=redis` and `ZLCG_REDIS_URL=redis://...` to turn it on; unset (the default,
`memory`), every one of these behaves exactly as it did before either module existed.

**This closes the correctness gap `--workers 1` exists to route around, but does not retire
the constraint by itself** -- turning `STATE_BACKEND=redis` on is necessary, not sufficient,
for `--workers N` or N replicas to be safe: `DEPLOYMENT-READINESS-SHEET.md`'s `PLAT2` (replica
count pinned to exactly one) is a platform decision for whoever runs this, gated on actually
wanting to scale, not something this code change flips on its own. `STREAM_MAX_CLIENTS`
(§below) is also a **per-process** cap even under the redis backend -- a deliberate choice,
recorded in `server/routers/stream.py`'s own comment, over a cluster-wide counter that would
need its own crash-safe decrement story for a bound whose only job is protecting one worker's
own broadcast fan-out cost.

**O4/B1 finished 2026-08-01: the remaining deployment settings are env-driven.** `ZLCG_ENV`
(`development` default), `ZLCG_DATA_DIR` (below), `ZLCG_SEC_USER_AGENT`, `ZLCG_SPA_CLIENT_DIR`,
and all nine feature flags (`ZLCG_STREAM_ENABLED`, `ZLCG_SEC_ENABLED`, `ZLCG_FERC_ENABLED`,
`ZLCG_EIA_ENABLED`, `ZLCG_PUC_ENABLED`, `ZLCG_LLM_ENABLED`, `ZLCG_EMBEDDINGS_ENABLED`,
`ZLCG_ANALYSIS_ENABLED`, `ZLCG_MODELING_ENABLED`) can now be set without a code change — a
staging environment can turn LLM off, for instance, and not spend money on every smoke test.
`SESSION_COOKIE_SECURE` moved earlier, as part of the auth-hardening sweep; this closes the
rest of the same finding.

**O4/B2 finished 2026-08-01: `ZLCG_DATA_DIR` relocates the four remaining SQLite caches off
the source tree** (`ferc.db`, `eia.db`, `puc.db`, `rag.db`). Unset (the default), every store
resolves its path exactly as before — this changes nothing until an operator sets it. `zlcg.db`
is no longer part of this story at all: the Supabase migration this section used to say it
depended on has landed, so it now lives in Postgres, addressed by `DATABASE_URL`, not a path
under this directory — `db.get_db()`'s one-time `db_path` override fix, recorded here when it
shipped, is moot now that there is no path parameter left to override.

**On Phase 7:** every eLibrary reference in the codebase is a comment documenting its
*absence*. It requires scraping `elibrary.ferc.gov` with no official API, no rate-limit
contract and no stability guarantee, and reintroduces PDF storage (15–30 GB/year), OCR,
and the LLM classifier that v1 avoids. Deferred on purpose, not forgotten.

---

## 9. Deploying it

**The supported target is self-hosting: one uvicorn process serving both the API and the
built React app.** Everything below assumes that. See ARCHITECTURE §8 for why one origin.

**Corrected 2026-09-10 — see §11.** That single-origin description is no longer what
production actually serves, and nothing in this section said so until now. `app.zlinetech.online`
is a **Vercel** deployment (`zentinel-ai/vercel.json`) serving only the prerendered shell and
static assets — its own rewrite rule sends every non-`/assets` path, including `/api/healthz`,
to `_shell.html`, which reads as a confusing false-healthy response if you probe it expecting
a backend. The real API/WebSocket origin is a **separate** domain, `api.zlinetech.online`,
proxied by this VPS's own `nginx` to the container below — `vercel.json`'s own CSP
`connect-src` names it directly, so this was discoverable from the repo, just never written
down here. Everything from here through the container-image section still describes how the
**backend half** is built and run; it does not describe how or when the frontend moved to
Vercel, which nobody had recorded. §11 has how this was confirmed end-to-end against the real
domains.

`npm run build` produces exactly that: a client bundle and a prerendered shell in
`dist/client`, which `server/spa.py` serves.

The other target, `npm run build:cloudflare`, emits the Nitro/SSR worker the Lovable-hosted
preview expects. **Do not deploy it on its own.** Every frontend call is path-relative, so a
worker with no backend beside it renders the pages and 404s every request against the CDN.
It was the default until 2026-07-23, which meant the obvious command produced the artifact
that does not work here.

### The recipe

```bash
git pull
.venv/Scripts/pip install -r requirements.txt
cd zentinel-ai && npm ci && npm run build && cd ..     # emits dist/client
set -a && . ./.env && set +a                                  # nothing loads this for you
.venv/Scripts/python.exe -m uvicorn server.main:app \
    --host 127.0.0.1 --port 8000 \
    --workers 1 \
    --proxy-headers --forwarded-allow-ips='127.0.0.1' \
    --ws-max-size 65536
```

Then a TLS-terminating reverse proxy in front on 443, forwarding **everything** to
`127.0.0.1:8000` — one origin, no path carve-outs. It must pass the `Upgrade`/`Connection`
headers through, or `/ws/quotes` fails and the grid stops ticking while the rest of the app
looks fine.

### O4/B6: the container image, if self-hosting on a container platform instead

`Dockerfile` (repo root) is a two-stage build — a `node:22-slim` stage builds
`zentinel-ai/dist/client`, a `python:3.13-slim` stage runs uvicorn against it — both base
images pinned by digest. It bakes in `ZLCG_ENV=production` and expects everything else
(`OPENROUTER_API_KEY`, `FERC_API_KEY`, `EIA_API_KEY`, `ZLCG_DATA_DIR` pointed at a mounted
volume, `ZLCG_SESSION_COOKIE_SECURE=true` behind TLS, `ZLCG_FORWARDED_ALLOW_IPS` set to the
REAL reverse-proxy address once one exists, ...) from the environment, per the table below. It
runs as a non-root user (`zlcg`, created and given ownership of `/app` in the same build stage)
and ships `static/vendor/` and `docs/` (both required at import/runtime — see the Dockerfile's
own comments for exactly why) and excludes everything `.dockerignore` lists, most importantly
`.env` and any stray `*.db` — baking either into an image layer is a credential leak into every
registry that image reaches.

```bash
docker build -t zlcg-terminal --build-arg GIT_SHA="$(git rev-parse --short HEAD)" .
docker run -p 8000:8000 --env-file .env -e ZLCG_ENV=production zlcg-terminal
```

**Graceful shutdown can legitimately take a few minutes, not seconds — set your stop timeout
accordingly.** Measured, not guessed: `docker stop` a running container and it can take up to
~180s (a sweep loop's own retry/backoff, `FETCH_MAX_RETRIES` × `RATE_LIMIT_COOLDOWN_SEC`,
`server/config.py`) before the process exits on its own, even though uvicorn's own async
shutdown (cancelling background loops, draining WebSockets) completes within a second or two.
`server/main.py`'s `_DaemonThreadPoolExecutor` makes this *bounded* rather than an indefinite
hang, but it is not instant — see the Dockerfile's own "GRACEFUL SHUTDOWN TIMING" comment for
the full reasoning. `docker-compose.yml` sets `stop_grace_period: 240s` accordingly; the
equivalent Kubernetes setting is `terminationGracePeriodSeconds`. A shorter grace period isn't
a correctness bug (nothing here is a multi-step transaction a SIGKILL would corrupt), just a
lost clean exit on every restart.

`docker-compose.yml` is the same image plus a named volume for `ZLCG_DATA_DIR` and a
healthcheck against `/api/healthz` — local/staging parity, **not** a production recipe on its
own (no TLS termination, no replica pinning — those stay platform decisions, see the table in
`docs/plans/RELIABILITY-OPS-PLAN.md`'s O4 §6). Deliberately no Redis service in it by default:
O1's code is done (`STATE_BACKEND=redis` is real and tested), but adding a Redis service to
THIS file only matters once running more than one replica is an actual platform decision
someone has made, not something to wire in speculatively just because the code supports it —
see the file's own comment for how to try the redis path locally.

**`--workers 1` in the image's `CMD` is the same constraint as the bare recipe above** — see
the next section — and is not something to raise from an env var (`DEPLOYMENT-READINESS-SHEET.md`'s
`PLAT1`–`PLAT4`: an env var that must never be changed is an invitation).

### `--workers 1` is not a placeholder

The quote cache (`server/cache.py`) is a plain dict in the process by default, and so are the
modeling copilot's upload and workbook stores (`server/modeling/store.py`) -- "by default"
because as of O1 both now sit behind `server/state_backend.py`'s `KVBackend` seam, which
CAN be Redis (`ZLCG_STATE_BACKEND=redis`). With the default `memory` backend and two workers
you get:

- **a download token minted on worker A and redeemed on worker B → 404 "expired"**, at
  random, roughly half the time;
- two independent sets of background refresh loops hitting yfinance and SEC, doubling the
  request rate into sources that already rate-limit (see §4.1) -- **this one is unaffected by
  the redis backend**, since each worker's own sweep loops keep running independently either
  way; O1 fixes the shared-state disagreement, not the duplicated upstream polling;
- two caches disagreeing, so the same reload shows different prices;
- `/ws/quotes` and `/ws/messages` pushes only reaching whichever worker happens to hold the
  socket, since each worker's `CLIENTS`/`CONNECTIONS` registry only ever knew about its own
  sockets -- `server/pubsub.py`'s Redis fan-out is what fixes this specific one.

Scale by making one process bigger, not by adding workers, **unless** `ZLCG_STATE_BACKEND=redis`
is set with a real `ZLCG_REDIS_URL`, which closes the state-sharing half of this -- and even
then, replica count is a platform decision (`DEPLOYMENT-READINESS-SHEET.md`'s `PLAT2`) to make
deliberately, not something to flip because the code now supports it.

### Before the first TLS deploy

| Do this | Why |
|---|---|
| Set `SUPABASE_URL`, `SUPABASE_ANON_KEY` and `SUPABASE_SERVICE_ROLE_KEY` | **Nobody can log in without all three** (AUTH12). Sign-in is a server-side call to GoTrue, so the anon key authorises the password and refresh grants and the service-role key is needed to create an account. There is deliberately no fallback credential path: a deployment missing these has a terminal nobody can enter, rather than one quietly accepting something weaker. |
| Confirm the service-role key is **not** in the built bundle | `grep -r "$SUPABASE_SERVICE_ROLE_KEY" zentinel-ai/dist` must find nothing (AUTH14). It should be structurally impossible — AUTH12 keeps sign-in server-side precisely so no Supabase client exists in the SPA — but a key in a JS bundle is a full identity-store compromise no server-side control can catch after the fact, so check rather than trust. |
| Set `ZLCG_SESSION_COOKIE_SECURE=true` | Marks **both** auth cookies `Secure` (`zlcg_at` and `zlcg_rt`, AUTH12), so a plain-HTTP request to the same host cannot carry either. Off by default only because dev is on `http://127.0.0.1`, where a Secure cookie never comes back. Read at import (section 1) — needs a restart, not just an edited `.env`. Pinned by `tests/test_auth_session.py`, which asserts it per-cookie so the two cannot drift apart. |
| Set `ZLCG_WS_ALLOWED_ORIGINS` if the browser's origin differs from `Host` | AC11's Origin check is what makes a cookie-authenticated WebSocket safe against cross-site hijacking, and AUTH12 depends on it — `SameSite=Lax` does not stop a top-level-initiated cross-site upgrade. Get it wrong and both sockets refuse with 4403; since AUTH12 the frontend surfaces that in the console and stops retrying rather than looping silently, but it still means no grid. |
| Set `ZLCG_HSTS_ENABLED=true` | Own flag, not tied to the cookie setting — an HSTS header from a dev box would pin every other project on that host to HTTPS. |
| Enforce the CSP **only after checking it in a browser** | `ZLCG_CSP_MODE` defaults to `report`. The policy (`server/middleware.py`) was derived by reading the built shell, not by loading it — flip to `enforce` only after opening the terminal with the report-only header active, checking the MSG tab (Olm needs `'wasm-unsafe-eval'`) and a chart panel (Recharts needs `style-src 'unsafe-inline'`), and seeing a clean console. Record here once done: **not yet verified in a browser as of this writing.** |
| Set `ZLCG_TRUST_PROXY_IP=true` **only** if the reverse proxy in front sets `X-Forwarded-For` itself | An unconditionally trusted XFF defeats every per-IP rate limit (login, register) with one request header. Off by default for exactly that reason. |
| Decide `ZLCG_REGISTRATION_MODE` | `invite` (default) needs `admin_cli.py mint-invite` per person; `closed` once everyone is in; `open` only for a deployment that genuinely wants self-serve signup (see the Supabase-adoption trigger table below). |
| Confirm Supabase backups/PITR are actually configured for this project | §5.1 — accounts, sessions and E2EE key material live there now. Backups are a dashboard setting, not automatic just because the project exists. |
| **Upgrade the Supabase project to the Pro plan** | AUTH15. A free-tier project pauses after roughly a week of inactivity. Under the pre-AUTH1 architecture that only cost a rebuildable cache; now that Supabase Auth is the sole identity provider, a paused project means **nobody can log in, including the admin** — see §4.9 for the symptom. Free tier is fine during the build, where a pause is survivable and just means restarting it from the dashboard; it is not fine once this is the only door into the terminal. Do this before the first real user, not after the first support ticket. |
| **Disable every Supabase sign-in method except email+password** | AUTH3/AUTH4. Magic Link, every OAuth provider, phone/SMS OTP, and SAML SSO must be OFF in the Supabase project's Auth settings — each one either never puts the plaintext password in the browser at all or replaces it through a channel this app's code never sees, and the Olm pickle key (and everything it decrypts, permanently) is derived from that password. See ARCHITECTURE.md §9's AUTH3/AUTH4 entries. Not yet confirmed done as of this writing. **AUTH12 narrowed the exposure without removing this step**: sign-in now runs server-side and there is no Supabase client in the SPA bundle, so nothing in this application can *initiate* one of those flows. What the dashboard setting still guards is a flow started outside the app — a provider-hosted page, a reset email, a link someone is sent. Leave them off. |
| Bootstrap the first admin | The very first registration on an empty database becomes one automatically. On an EXISTING database, `python -m server.admin_cli grant-admin <username>` instead. |
| Confirm `/` returns HTML, not `{"service":"zlcg-api"}` | The latter means `npm run build` did not run; `dist/client` is gitignored and never arrives from `git pull`. |
| Check `/api/stream/health` and watch a WS frame arrive | Proves the proxy forwarded the upgrade. A broken upgrade is invisible in the HTML. |
| Check `/api/admin/audit` (as an admin) | The new place to look when something is wrong with access: failed logins, lockouts, rate-limit refusals, invite use, role changes, key claims. Alongside `/api/stream/health` as a health-check surface. |
| Confirm the rotation record below is current | AUTH14. Two top-severity secrets now exist (the Supabase service-role key, `DATABASE_URL`); a compromise of either is a full identity-store or full-application-data breach respectively. |

### The AUTH12 cutover, against the real deployment (measured 2026-08-12)

The credential moves from this app's bcrypt hashes to Supabase Auth. The two things that make
that dangerous are invisible from the code: how many accounts exist, and whether the schema is
where the incoming build expects. Both were measured directly against production on 2026-08-12,
so this section records the numbers rather than the method — **re-measure before acting, since
one registration changes the answer.**

```bash
# on the VPS. Uses the container's own POSTGRES_USER/POSTGRES_DB, so nothing is guessed.
docker exec srv-db-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT COUNT(*) FROM users;"'
docker exec srv-db-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT COALESCE(MAX(version),0) FROM schema_migrations;"'
```

`schema_migrations` is the real table — `init_db()` reads exactly that expression to decide what to
apply (`server/db.py`), so it is the same number the app itself computes. There is no
`schema_version` table, despite the name being the obvious guess.

| Measured 2026-08-12 | Value | What it means for the cutover |
|---|---|---|
| `SELECT COUNT(*) FROM users` | **1** | AUTH7's "production is empty" snapshot is no longer literally true, but one account does not justify an import path. See the re-registration step below. |
| `MAX(version) FROM schema_migrations` | **10** | Current with `main`. **Supersedes ARCHITECTURE.md §9's note that production was missing migrations 3, 8 and 9** — it has since caught up, so `invite_codes` and `auth_events` do exist and the AUTH12 deploy applies only migration 11. |
| Postgres data volume | `srv_zlcg-pgdata` | A *named* volume, so it survives the container being recreated. An anonymous one (64-hex name) would not, and is the trap to check for after any redeploy that recreates the DB container. |

**Take the backup first, and prove it restorable rather than merely written.** The app image
(`python:3.13-slim` plus `curl`) has no `pg_dump`; the Postgres container has both tools and
matching versions by definition:

```bash
docker exec srv-db-1 sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > ~/zlcg-prod-$(date +%F).dump
docker exec -i srv-db-1 pg_restore --list < ~/zlcg-prod-$(date +%F).dump | head -20   # must print a TOC
```

A `--list` that prints a table of contents is the check; file size alone proves nothing. Done
2026-08-12: 92 TOC entries, dumped from 16.14 by pg_dump 16.14.

**The one existing account cannot log in after the cutover, and that is expected.** Its password is
a bcrypt hash in `users.password_hash`; Supabase has never heard of it, and nothing in this
repository imports one — `admin_create_user` sends GoTrue a *plaintext* password, and writing a hash
into `auth.users` directly is forbidden by AUTH1. Three options, and for a single account the first
is the right one:

1. **Re-register it.** Check what it owns first, because this is what you lose:
   ```bash
   docker exec srv-db-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "
   SELECT u.username, u.app_role,
          (SELECT COUNT(*) FROM messages m WHERE m.sender_id=u.id OR m.recipient_id=u.id) AS msgs,
          (SELECT COUNT(*) FROM identity_keys k WHERE k.user_id=u.id) AS e2ee_keys
   FROM users u;"'
   ```
   With no messages and no keys, `DELETE FROM users;` after the cutover empties the table, and the
   next registration through the UI hits the virgin-database rule and becomes admin again — same
   username if you want it. The backup above is the undo.
2. **Lazy migration**, if there are ever enough accounts to matter: keep the bcrypt column, and on
   the next successful login verify against it and create the Supabase identity with the password
   the user just typed. The only option that preserves both passwords *and* Olm history, because the
   browser holds the plaintext at that moment and `rewrapPickleKey` can run. Not built.
3. **Force recovery for everyone.** Works, and by AUTH4 destroys every account's encrypted message
   history, since nobody holds the old password to re-wrap the pickle key with. Avoid.

**Deploying is not `git pull`.** Production runs a prebuilt image (`jesseingles/zline-api:latest`
on `srv-zlcg-1`), so the cutover is: build, push, pull, recreate. The `:latest` tag says nothing
about which commit is live — `curl /api/healthz` and read `gitSha`, which is baked in from the
`GIT_SHA` build arg.

**Still outstanding before this can go ahead**, and neither is a code change: a provisioned Supabase
project with all three keys reachable *inside the container* (see the compose/env note in the
checklist above — a variable set on the host but not forwarded is silently absent, and the symptom
is a 503 on every login while `/api/healthz` still reports `ok`), and one real browser login against
that project, which §3.8 of the AUTH12 plan has always required and which has never been done.

### Secrets & rotation record (AUTH14)

Two secrets carry the same severity, for different reasons, and each needs a named owner —
not because ownership changes how they're handled today, but because "someone should rotate
this" with no name attached is how a secret goes three years without ever being rotated.

| Secret | Why it's top severity | Owner | Last rotated | Next rotation |
|---|---|---|---|---|
| Supabase service-role key | Bypasses every RLS policy on the Supabase project outright — full identity-store compromise if it ever reaches a browser or the SPA bundle. **Never** the `anon`/publishable key, which is the only Supabase key any frontend code may hold. | Clinton | — | TBD before launch — no fixed cadence decided yet |
| `DATABASE_URL` | Grants read AND write on every user's application data (SEC2) — messages, keys, positions, profile, audit log, all of it, for every account at once. | Clinton | — | TBD before launch — no fixed cadence decided yet |

**This table is the record, not a formality — keep it current when either secret actually
rotates.** Both are the same category of secret DATABASE_URL always was (§9's "API keys" row:
environment only, read at call time or import time, never written to disk), just re-stated
here on their own because AUTH1/AUTH14 raise them to a severity the general API-keys row
never called out explicitly.

**Do not trust the convention that the service-role key never reaches the frontend — check
the built bundle.** No frontend code uses a Supabase client yet, so there is nothing to leak
today; the risk is the day a Supabase client is added to `zentinel-ai/` and someone reaches
for the wrong key out of habit (the service-role key is the one that "just works" locally with
none of RLS's friction, which is exactly the trap). **Not yet automated in CI** — the natural
place is a grep over `dist/client/` for the `sb_secret` prefix in the `frontend` job, right
after "Verify the build output" in `.github/workflows/tests.yml`, but this session's git
credentials lack the `workflow` OAuth scope needed to push a change to that file. Until
someone with that scope adds it, run it by hand before any deploy that touches frontend auth:

```bash
grep -r "sb_secret" zentinel-ai/dist/client/ --include="*.js"
```

A real service-role key set as a `VITE_*` build-time env var would show up the same way, since
Vite inlines any `VITE_*` variable directly into the built JS — which is also why the check
has to run against the built OUTPUT, not the source tree.

### Client-IP trust model (RL9)

This deployment is a single Hostinger VPS running its own reverse proxy (Caddy or nginx) in
front of uvicorn on the same machine — not a multi-node cloud load balancer with a rotating
address pool. That means the single-reverse-proxy model this repo already builds for is the
correct one:

- `ZLCG_FORWARDED_ALLOW_IPS` stays the reverse proxy's own loopback/local address (e.g.
  `127.0.0.1`, matching the Dockerfile default). **Never** `'*'`. A wildcard trusts
  `X-Forwarded-For` from anyone who can reach the port at all, which defeats every per-IP
  rate limit in `server/ratelimit.py` — the header becomes attacker-supplied.
- `ZLCG_TRUST_PROXY_IP=true` only once the reverse proxy in front is confirmed to overwrite
  (not append to) `X-Forwarded-For` on every request — an append lets a client prepend its own
  forged hops in front of the real one, though `client_ip()` already defends against exactly
  that by reading the **last** hop, which is the one closest to the trusted proxy.
- If this deployment ever moves behind an actual multi-node load balancer, re-open this
  decision — the wildcard-vs-lock-ingress tradeoff the register originally raised applies
  then, not now.

### The OpenRouter free-to-paid cutover

No code change — four environment variables, then a restart (all read at import):

```bash
export OPENROUTER_API_KEY=sk-or-v1-...            # the paid key
export ZLCG_LLM_MODEL=openai/gpt-4o-mini          # or whatever is chosen; drop the :free suffix
export ZLCG_LLM_MODEL_FALLBACK=openai/gpt-oss-20b
export ZLCG_LLM_DAILY_REQUEST_BUDGET=1000         # OpenRouter's paid daily allowance
export ZLCG_LLM_DAILY_REQUEST_BUDGET_PER_USER=100
```

Three things worth being explicit about:

- **There is no "unlimited" sentinel.** A `0`-means-unlimited convention is one typo away
  from removing a spend ceiling on a metered API. To lift a ceiling, set a large number.
- **Dropping the `:free` suffix changes model behaviour.** `config.py`'s comment above
  `LLM_MODEL` records why the current free-tier model order was chosen (it actually emits
  tool calls; the alternative tried did not). After changing the model, re-run the live
  smoke test that comment describes — drive the modeling copilot's `build_comps` prompt over
  HTTP and open the resulting workbook. CLAUDE.md §3.8 and the "free model fabricates
  fields" lesson both apply: a paid model is *likely* better at tool calls, but "likely" is
  not this repo's bar.
- **`server/llm.py` and `server/llm_budget.py` need no further changes for this.** The only
  files the cutover touches are `.env` (or the deployment's env-var mechanism) and, if the
  numbers above ever change, this file.

### Known runtime dependency on the public internet

`src/routes/__root.tsx` loads Inter and JetBrains Mono from `fonts.googleapis.com`. On a
firewalled host the app still works — text falls back to system fonts and the layout holds —
but the request is attempted on every cold load. Self-host the two families if that matters;
it is cosmetic, not functional. The CSP (`server/middleware.py`) allows this host by name for
exactly this reason.

### Password recovery email (U4)

`/api/auth/forgot-password` mails a six-digit code through [Resend](https://resend.com). Two
environment variables, both optional in the sense that the app starts without them, and both
required for a real user to ever recover an account:

- `RESEND_API_KEY` — the bearer token. It is in `TRACKED_SECRETS`, so
  `admin_cli.py rotate-secret RESEND_API_KEY` knows about it.
- `ZLCG_MAIL_FROM` — the sender. Defaults to Resend's shared `onboarding@resend.dev`.

**The deliverability trap, verified against the live API rather than read off the docs.** With
the default shared sender and no verified domain, Resend accepts a send ONLY to the address
that owns the Resend account and refuses everything else with:

```
403 validation_error: You can only send testing emails to your own email address (...).
To send emails to other recipients, please verify a domain at resend.com/domains,
and change the `from` address to an email using this domain.
```

So on a fresh key the flow appears to work end to end — the endpoint answers 200, the code is
issued, the audit row lands — and no user other than the account owner ever receives anything.
Nothing in the app can detect this on their behalf: `forgot-password` **must** answer
identically whether or not mail went out, or it becomes a membership oracle. The only signal
is `mail provider rejected the send (HTTP 403)` in the server log.

To reach real users: verify a domain in the Resend dashboard, then set `ZLCG_MAIL_FROM` to an
address on it. That is a config change; no code changes.

**With no `RESEND_API_KEY` set at all**, the code is written to the server log instead
(`reset code for this request is ...`) so the flow can be exercised locally. That fallback is
deliberately narrow — absent key only, never a configured provider that merely failed — so a
real deployment whose provider is down cannot start printing live codes.

**What a reset costs the user.** The Olm pickle key is PBKDF2-derived from the password, so
after a reset the E2EE material on every one of their devices is permanently unopenable — by
them, by their contacts, and by this server. The MSG tab detects it and offers a new identity,
which routes through `POST /api/keys/rotate-identity` (`publish` refuses a changed identity
key with 409). Their contacts will then see a TOFU key-change warning, which is D3 working
correctly: the identity really did change.

---

## 10. Throttle re-measurement (2026-08-31)

D6: re-run of §4.1's measurement against the current `QUOTES_TIMEOUT_SEC = 420` (raised
2026-08-01 from 180s against a ~216s measured sweep cost; never re-run against real load until
now). `tests/load/locustfile.py`, headless, 20 concurrent users (`-u 20 -r 2`), one full hour
(08:38–09:38 UTC, 2026-08-31), against a local instance with a throwaway Postgres and an
in-process fake identity provider standing in for Supabase Auth (no real Supabase project is
provisioned for local use — see AUTH12's ledger entry) so the three simulated user classes could
actually register and authenticate. Registration/login per-IP rate limits were raised for this
run only (`ZLCG_RL_REGISTER_PER_IP`/`ZLCG_RL_LOGIN_PER_IP`) — with 20 simulated users all
originating from one loopback IP, the real per-IP limits (5/hour, 10/15min) would otherwise have
refused most of them outright, which is not the thing this table measures.

| | Fresh process | After ~1 hour |
|---|---:|---:|
| Quote sweep failures | 0 | **0** |
| Stream reconnects | 0 | **0** |

**The feedback loop did not reproduce.** Zero `"refresh loop quotes failed"` log lines across
the ~12 sweep cycles the hour contained, and `GET /api/stream/health` read `reconnects: 0` on
all 18 shards at the end of the run (confirmed independently — zero `"stream shard ... dropped"`
log lines either). The 420s timeout, set against the ~216s measured cost, appears to have fully
resolved what the 2026-07-19 measurement caught at 180s: 3 of 9 sweeps failing and 63 reconnects
in an hour, down to 0 and 0 here.

**Per §4.1's own decision gate: no backoff is added.** The numbers say the timeout fix already
closed the loop; backoff logic would be defending against a problem that no longer reproduces,
which is exactly what that section warns against adding speculatively.

**One caveat on comparability, stated plainly rather than left implicit:** this run was outside
NYSE trading hours (NYSE opens 13:30 UTC; the run finished at 09:38 UTC, and the *previous*
attempt at this measurement was run on a Sunday, market closed all day — see the run history
below). `/api/stream/health` read `symbols_live: 896` of 1,549 at the end, consistent with
pre-market trading feeding a subset of names rather than a full session. Quote sweep failures
should still be a fair comparison regardless of market hours — the mechanism is Yahoo throttling
under sustained *request volume* from this process's own bulk pulls, not tick volume — but the
reconnect count is the more market-hours-sensitive of the two, and a live-session re-run would
be the stronger confirmation if this ever needs re-checking after a future change to the sweep
or stream code.

**A second, unrelated signal surfaced by this run, worth recording but excluded from the table
above because it is not what the table tracks:** the server logged 594
`"closing /ws/quotes client -- no heartbeat in 40s"` closures against Locust's own
`QuoteStreamUser` connections (1.98% of 30,042 tick events — matching Locust's own report of 594
WS-tick failures exactly). This is a *downstream* client-heartbeat closure, distinct from the
*upstream* shard-to-Yahoo reconnects the table's "Stream reconnects" row has always meant (see
§4.1's mechanism description, which is entirely about the upstream sweep-vs-throttle loop). It
started within the first 10 seconds of the run and stayed roughly constant for the full hour
rather than escalating alongside anything sweep-related, which is not the shape a throttle
feedback loop would produce — the more likely explanation is Locust and the server sharing one
machine's CPU under 20 concurrent greenlet-scheduled sockets, a test-harness artifact rather than
a server-side degradation. Recorded here rather than silently dropped, since a green "0 and 0"
table next to an unexplained 594 in the raw log would be exactly the kind of gap-analysis a
future reader would rightly distrust.

**Run history, for anyone re-running this:** two earlier attempts this session were lost to the
background process being killed by the environment (once overnight during an idle stretch with
zero output produced, once mid-run at ~55 minutes with Docker/session churn) — neither produced
usable data. The result above is from the third attempt, which completed its full scheduled hour
end-to-end.

### 10.1 Partial re-measurement, 2026-09-28, after the universe grew to 5,536 tickers

**Read this against the corrected count.** The universe measured here (5,536) was reduced to
**5,333** the following day by a data-quality pass that removed 203 closed-end funds/bonds the
original filter missed (§2's note above has the full explanation). The numbers below were not
re-run against 5,333 — they remain valid as a safe upper bound, since 5,333 is strictly less
load than what was actually measured.

**Not a repeat of the full protocol above.** This session had no local Postgres/Docker
available to boot the full app, so `tests/load/locustfile.py` could not be run — what follows
is a narrower, real measurement of the one number this repo has twice been bitten by getting
wrong (§4.1's own two incidents): `server.yf_client.fetch_bulk_quotes`, called directly and
standalone (the same function `main.py`'s sweep loop calls, called the same way — a plain
ticker list plus a progressively-filled sink dict), against the real, live, un-mocked
5,536-ticker universe.

| | Measured |
|---|---:|
| Tickers | 5,536 (up from 1,513) |
| Elapsed | 482.6 s (up from ~216 s) |
| Priced | 5,526/5,536 = 99.8% (up from 99.5%) |

`QUOTES_TIMEOUT_SEC` raised from 420 s to 900 s accordingly (`config.py`), keeping roughly the
same ~1.9x headroom-over-cost ratio the 420/216 cap had.

**What this does NOT cover, stated plainly so it isn't mistaken for the full protocol:**
- No hour-long soak run of the quote sweep itself — this is a single sweep, not a repeated-cycle
  throttle/degradation check the way §10's headline table above is.
- Fundamentals/earnings/SEC/news sweep timing was extrapolated (§2's note above this table), not
  measured.
- The live-streaming shard count **was not exercised at the time this note was first written** —
  see §10.2 below, which closes that gap the same day once Docker became available.

### 10.2 Live-streaming shard soak, 2026-09-28 (closes §10.1's stream-health gap)

`stream_client.py` opens one persistent WebSocket to Yahoo per `STREAM_SHARD_SIZE` (90) tickers
over the entire ticker list — at 5,536 tickers that's ~62 concurrent shards, up from ~18 at the
old scale. This is the risk §10.1 named as most likely to surprise an operator, since RUNBOOK's
own §4.1/§10 history shows Yahoo throttling is a real, previously-observed failure mode at far
fewer concurrent connections.

**Method:** `server.stream_client.start(config.TICKERS)` called directly and standalone (same
function, same call shape `main.py`'s lifespan uses) — no FastAPI/DB needed, since the shard
tasks and `stream_client.stats()` (the exact dict `/api/stream/health` reports) are both
independent of the HTTP/auth layer. Ran the full hour, matching §10's protocol, against the
real, live, un-mocked 62-shard set.

| | Result |
|---|---:|
| Shards | 62/62 connected throughout |
| Symbols live at end | 5,477/5,536 = 98.9% |
| Total ticks over the hour | 2,768,130 |
| Reconnects | 66, all in one ~60s window at elapsed≈3480s (58 min) |
| Reconnects elsewhere in the hour | 0 |

**What happened at the 58-minute mark:** ~30 shards dropped within the same few seconds with
`sent 1011 (internal error) keepalive ping timeout; no close frame received`, and the first
reconnect attempts then hit `[WinError 64] The specified network name is no longer available`
and `timed out during opening handshake`. The exponential backoff already built into
`_run_shard` (1s → 2s → 4s → ...) carried every affected shard back to `connected=True` within
that same one-minute status window — `connected=62/62` and fresh ticks (`last_tick_age_sec=0.1`)
both confirmed on the very next status line, and zero further drops for the rest of the hour.

**Read this as a local network blip, not a Yahoo throttle, stated with the reasoning rather
than just the conclusion:** a real Yahoo-side rate limit would be expected to show as a 429 or a
clean server-initiated close on the specific connections it's rejecting, and to persist or
escalate under continued load the way §4.1's original incident did (sweep failures *and*
reconnects, sustained over the whole hour). What was observed instead was ~30-40 of 62 shards
failing within the same few seconds with an OS-level socket error (`WinError 64`), followed by
full, permanent recovery inside one minute with no recurrence — the shape of a local network
interruption (this machine's own connection), not a server-side rejection tied to request
volume. Recorded as an observation, not a certainty: the exact cause wasn't independently
confirmed, and a future run showing the same signature should be treated as real evidence for
either explanation rather than dismissed on this note's say-so.

**What this proves and doesn't:** 62 concurrent shards against Yahoo's live-streaming endpoint
held for a full hour with no sustained degradation, and the existing reconnect/backoff logic
recovered cleanly from a real, unplanned disruption without intervention — the two things §10.1
flagged as unverified. It does **not** prove Yahoo will never throttle 62 shards under different
conditions (heavier market-hours tick volume, a longer window, concurrent bulk-quote sweeps
running at the same time) — this run did not exercise the quote sweep and the stream
simultaneously, which is what the real app does continuously. Re-running the full app together
(§10's original protocol, quote sweep + streaming + `tests/load/locustfile.py`) is still the
stronger confirmation before a production deploy; this closes the specific gap of "has anyone
even tried 62 shards," not the broader one.

### 10.3 The real app, together, 2026-09-30 -- this is where the guess in §10.1/§10.2 breaks

§10.1 and §10.2 each measured one sweep in isolation, nothing else competing for the network.
Docker became available, so this ran the **actual app** (`uvicorn server.main:app`, real
Postgres via `docker`, real `ZLCG_SEC_USER_AGENT`) against the corrected 5,333-ticker universe
for ~41 minutes straight -- quotes, fundamentals, earnings, SEC facts, SEC filings, news and 60
live-stream shards all running at once, from one IP, the way production actually runs it. The
headline finding: **isolated measurement significantly understates real cost once everything
competes for the same upstream at the same time.**

| Sweep | Isolated (§10.1/§10.2) | Together, real app |
|---|---|---|
| SEC filings | not measured this way | **5,333/5,333 (100%) in ~16.3 min** |
| SEC facts | not measured this way | **5,333/5,333 (100%) in ~17.5 min** |
| Quotes | 482.6 s | **1st cycle: TIMED OUT at 900 s and was cancelled** (competing head-on with both SEC sweeps); 2nd cycle 643 s, 3rd cycle 732 s, both succeeding once SEC finished |
| Fundamentals | ~1.5-2 min at 1,513 tickers (not re-measured at scale) | **did not complete in 41+ minutes** -- far past even a naive 3.5x extrapolation (~5-7 min) |
| Earnings | ~6-8 min at 1,513 tickers | started only after hitting its own 30-min `EARNINGS_START_MAX_WAIT_SEC` cap (fundamentals hadn't finished); 100+ tickers logged `earnings scrape throttled ... leaving it for the next sweep` rather than completing this pass |
| News | not previously measured under load | 300+ `Failed to retrieve the news` errors logged (degraded, not silent -- but real) |

**Why SEC held and Yahoo didn't: two different upstreams with two different amounts of
headroom.** SEC's facts/filings sweeps hit `data.sec.gov`, which is not the host under strain
here, and both completed cleanly at 100% within ~17 minutes -- a real, solid number, not an
extrapolation. Quotes, fundamentals, earnings and news all hit Yahoo, and **all four** showed
real degradation once they ran concurrently with each other and with 60 live-stream shards on
one IP: quotes barely recovered (succeeding at 643s/732s, close to its own 900s cap), and
fundamentals/earnings did not converge in any reasonable window. This is `RUNBOOK.md` §4.1's
"yfinance throttles under sustained load" failure mode, reproduced empirically at the new,
larger scale under genuine full-app concurrent load -- not a new failure mode, the same one,
worse, because there is simply more concurrent demand on the same one IP than there was at
1,513 tickers.

**A separate, real bug found and fixed during this run, not a scale artifact:** `fetch_insider_tables`
(Form 4 insider trades, fetched on-demand per ticker, never swept for the whole universe in the
background) returned **zero** rows for JPM, BAC, GS, MS and C -- verified live -- because its
40-row filing-window cache was entirely consumed by each bank's own routine 8-K/FWP/424B
volume within a single day. Fixed by reusing `filing_series`'s existing full-window-plus-atom-
feed technique (already proven for 10-Ks). See the `sec_client.py`/`test_sec_client.py` commit
for the full writeup; unrelated to the concurrent-load finding above, but found while
investigating it.

**Not yet answered by this run:** whether `FETCH_CONCURRENCY` (8) is now too aggressive for this
universe size and needs lowering, whether the sweeps should be staggered/sequenced rather than
all starting at once, and whether `QUOTES_TIMEOUT_SEC` needs raising further given real
contention (900s barely held on cycles 2-3). These are real tuning questions this run surfaces
but does not answer -- they need a deliberate decision, not a reflexive number bump, the same
way §5.4/§10 have insisted on measurement over guessing throughout this section.

---

## 11. Deploy log — 2026-09-10 (`main` @ `3e66b42`)

A routine code deploy, not an identity cutover — pre-flight confirmed `schema_migrations` was
already at version **12**, matching `main`'s head, and `SUPABASE_URL`/`SUPABASE_ANON_KEY`/
`SUPABASE_SERVICE_ROLE_KEY` were already set inside the running container, so AUTH12 was
already fully live in production before this deploy started (§9's "still outstanding" note
about that was stale — it has since landed). `users` count was **5** (up from the 1 recorded
2026-08-12).

**What this run confirmed about the actual deployment shape, none of which was written down
anywhere before:**

- Production is `srv1886360`, a Hostinger VPS. `/root/srv/docker-compose.yml` + `/root/srv/.env`
  is the real compose stack — matching the repo's own `docker-compose.yml` in shape but living
  outside the repo entirely, so `git pull`ing the repo never updates it. There was **no git
  checkout of the source anywhere on the VPS** before this deploy.
- The frontend/backend split described in the correction at the top of §9: `app.zlinetech.online`
  (Vercel) and `api.zlinetech.online` (this VPS, via its own standing `nginx`) are two separate
  origins. Confirmed by `dig`: `app.zlinetech.online` resolves to Vercel's own nameservers/IPs;
  `api.zlinetech.online` resolves separately. Post-deploy verification has to target
  `api.zlinetech.online` — hitting `app.zlinetech.online/api/healthz` returns Vercel's cached
  static shell with HTTP 200, which looks like a healthy-but-wrong response rather than an
  obvious error.
- The running image had `gitSha: "unknown"` in `/api/healthz` — built at some point without
  `--build-arg GIT_SHA=$(git rev-parse --short HEAD)`. There was no way to confirm which commit
  was actually live before this deploy. Fixed for this build; keep passing the build-arg on
  every future one or this regresses silently again.
- Rollback here is **local Docker tags on the VPS**, not registry tags — `jesseingles/zline-api`
  is pulled from Docker Hub in the compose file, but the actual rollback mechanism in use is
  `docker tag jesseingles/zline-api:latest jesseingles/zline-api:rollback-pre-<date>` taken
  immediately before overwriting `:latest`, then retagging back and
  `docker compose up -d --no-deps zlcg` to revert. A `rollback-2026-08-19-1056` tag already
  existed from a prior deploy, so this is an established (if undocumented) local convention, not
  invented for this run.

**Build:** no repo checkout existed on the VPS, so one was cloned fresh into `/root/build/zline`.
Cloning as a collaborator (not the repo owner) needs a **classic** GitHub PAT with the `repo`
scope — a **fine-grained** PAT against this repo returned `403: Write access to repository not
granted` on a plain clone (a read operation), for reasons not fully diagnosed; classic worked
immediately with the same account's actual collaborator access. Built directly on the VPS with
`docker build . -t jesseingles/zline-api:latest -t jesseingles/zline-api:$GIT_SHA --build-arg
GIT_SHA=$GIT_SHA` — no Docker Hub push needed at all, since `docker compose up` uses a matching
local image tag without pulling.

**Smoke test needs the real database, not just the feature flags CI's own smoke step
disables.** `server/main.py`'s `lifespan` calls `init_db()` unconditionally, with no
try/except unlike the SEC/FERC/EIA/PUC inits beside it — a container started without
`DATABASE_URL` crashes on startup instead of serving a degraded `/api/healthz`, so a plain
`docker run` smoke test (matching `.github/workflows/deploy.yml`'s own smoke-test step, which
also sets no `DATABASE_URL`) never actually starts. That workflow's `deploy` job has never
completed a real deploy (its own last step is a permanent placeholder that exits 1, per that
job's comment), so this gap in its smoke-test step has likely never been exercised — worth
fixing there before this workflow is ever finished, or the "smoke-tested before pushing
anything" claim in its own comments is not true. The working fix here: run the smoke container
attached to the compose stack's network (`--network srv_default`) with
`--env-file /root/srv/.env`, pointed at the real production database. Safe to do — at schema
version 12, matching head, `init_db()` is a no-op read against it, no writes.

**The actual swap** (`cd /root/srv && docker compose up -d --no-deps zlcg`) drained the old
container in under 7 seconds, well inside the documented up-to-180s worst case (§9's graceful-
shutdown note) — it wasn't mid-retry-backoff when cycled. Confirmed live via
`curl https://api.zlinetech.online/api/healthz` returning `gitSha: "3e66b42"`, and the
service-role key confirmed absent from the built frontend bundle (`grep sb_secret
zentinel-ai/dist/client/**/*.js`, inside the image, before the swap).

**Found along the way, recorded because each is a real fact rather than an assumption:**

- **A departed team member (`JoelIngles`, the original bootstrap admin from 2026-08-14) still
  holds an active admin account** (`app_role='admin'`, `is_active=true`). Raised during this
  deploy; the deliberate decision, made by the account owner, was to leave it as-is. Not a
  technical constraint — an access-control decision, recorded here since the next person to
  look at `/api/admin/users` will otherwise wonder whether it was missed rather than decided.
- Two secrets are flagged by the app's own housekeeping log as **"overdue for rotation (or
  never recorded)": `EIA_API_KEY` and `RESEND_API_KEY`**. Not rotated as part of this deploy.
- Five secrets (`SUPABASE_SERVICE_ROLE_KEY`, `DATABASE_URL`, `OPENROUTER_API_KEY`,
  `FERC_API_KEY`, `EMBEDDINGS_API_KEY`) were incidentally exposed in a support/chat transcript
  during this deploy (via a `docker inspect` run to reconstruct the container's env before
  recreating it) and **still need rotating as of this writing** — not done as part of this
  deploy. A prior rotation of the same four non-Supabase keys is on record from 2026-08-14
  (`secret_rotated` audit events), so the mechanism for doing this exists; it just hasn't been
  run since.
- **`/admin` in the frontend only mints invite codes.** `GET /api/admin/audit` and
  `GET /api/admin/users` — both live and correct — have no frontend page at all; verified by
  calling them directly with `fetch(url, {credentials:"include"})` from the browser console
  while signed in, which is the only way to reach them today. `admin.tsx`'s own code comment
  already says this was deliberate ("Only invites... Those are worth surfacing too... not
  something to bundle into the page that mints a code"), so this is confirmation of a known,
  named gap, not a new finding — recorded here because it came up operationally during this
  deploy. Building those two pages was offered and not yet taken up as of this writing.
