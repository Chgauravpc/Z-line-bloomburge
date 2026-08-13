# Architecture

## 1. What this system is

A single-process market terminal. A FastAPI server aggregates several public data sources
into an in-memory cache, serves them over a JSON API, and renders them in one static HTML
file styled as a Bloomberg-like console.

Two things break that simple description, and both are deliberate:

1. **Encrypted messaging.** There is a real user/session/E2EE layer backed by Postgres
   (Supabase in production; Olm client-side, via `vendor/olm.js`). The server stores
   ciphertext and public keys only.
2. **FERC regulatory data.** Everything else is a read-through cache of a live API. FERC
   is an *accumulating record*, so it has its own database and its own ingestion pipeline.

## 2. Process model

One uvicorn process. One event loop. Inside it:

```
                     ┌──────────────────── uvicorn / FastAPI ────────────────────┐
                     │                                                           │
  HTTP request ─────►│  routers/*.py  ──reads──►  cache (plain dict)             │
                     │       │                          ▲                        │
                     │       │                          │ writes                 │
                     │       │                    background loops               │
                     │       │                    (asyncio tasks)                │
                     │       │                          │                        │
                     │       │                          ▼                        │
                     │       └──reads──►  ferc.db (SQLite)  /  zlcg.db (Postgres)  │
                     └───────────────────────────────────────────────────────────┘
```

**The concurrency rule that makes this safe:** background loops are the *only* writers to
the cache; request handlers only read. Because everything runs on one event loop, and
neither side awaits in the middle of a mutation, a plain dict needs no lock.

Blocking work (`yfinance`, `requests`) is pushed to a threadpool via
`asyncio.to_thread`, never awaited inline. `routers/copilot.py` is a sync `def` on
purpose — FastAPI runs sync handlers in the threadpool, so a slow LLM call cannot stall
the loop that streams quotes.

**yfinance calls run concurrently — there is no serialization lock.** They used to: a
single process-wide `threading.Lock` (`_YF_LOCK`) wrapped every yfinance call, on the belief
the shared session was not thread-safe. That was removed 2026-07-24 after measuring that it
is safe on **yfinance 1.5.1** (curl_cffi backend): 8 concurrent `get_info` calls ran **8×
faster than serial with zero value discrepancies**, and a mixed workload (bulk `yf.download`
+ `get_info` + `history` overlapping, concurrency 12) returned clean. Per-ticker concurrency
is now bounded only by the `FETCH_CONCURRENCY` semaphore in `_sweep` (8), so the cold-start
fundamentals/earnings sweeps fill in ~1–2 min instead of the ~13/~60 min they took while
serialized. The remaining ceiling is Yahoo's per-IP rate limit, which `_Throttle` +
`FETCH_MAX_RETRIES` back off against; do not raise `FETCH_CONCURRENCY` without re-measuring,
or a sweep tips into throttling and gets *slower*. SEC runs the same way on its own session.

Because there is no lock, an interactive chart request (`routers/history.py` →
`yf_client.fetch_history`) never queues behind a sweep — this is what fixed charts timing out
as *"backend not responding"* once the universe grew to 1,513 tickers (before, the chart
waited out the whole ~100 s bulk quote download that held the lock). The bulk quote sweep
still downloads in `config.BULK_QUOTE_CHUNK` (100-name) batches, now purely to publish
prices progressively and bound memory, not for locking.

## 3. Module map

### Core
| Module | Lines | Responsibility |
|---|---|---|
| `main.py` | 362 | Lifespan, background loop registry, refresh functions |
| `config.py` | 1371 | All tunables and the 1,513-ticker universe (S&P Composite 1500 + headline 100). No secrets. |
| `cache.py` | 34 | The dict, plus `updated_at` timestamps used for staleness headers |
| `db.py` | 321 | `zlcg.db` connection helper (Postgres/Supabase — see its module docstring) |
| `auth.py` | ~150 | Verifies the Supabase access token from a cookie and resolves the local `users` projection (AUTH12). No password handling — there is no bcrypt call left in this application |
| `models.py` | 107 | Pydantic response models |

### Data clients (one per upstream)
| Module | Lines | Upstream |
|---|---|---|
| `yf_client.py` | 215 | yfinance — quotes, fundamentals, earnings, history |
| `stream_client.py` | 171 | yfinance WebSocket — live ticks, sharded |
| `sec_client.py` | 869 | SEC EDGAR — CIK map, company facts, filings |
| `fred_client.py` | 71 | FRED — treasury yields, macro series |
| `news_client.py` | 173 | RSS wires + per-ticker news |
| `ferc_client.py` | 473 | `api.data.ferc.gov` bulk datasets |
| `llm.py` | 261 | OpenRouter chat-completions + hand-rolled tool loop |
| `embeddings.py` | 126 | OpenAI-compatible `/v1/embeddings` + pure-Python cosine |

### RAG layer (copilot retrieval)
| Module | Lines | Responsibility |
|---|---|---|
| `docs_index.py` | 168 | Keyword TF search over `docs/*.md`; the fallback when embeddings are off |
| `rag_store.py` | 118 | `rag.db` — migration-versioned cache of chunk embeddings |
| `rag_index.py` | 330 | Build/search: doc embeddings + query-time SEC-filing retrieval (raw cache → keyword pre-filter → embed few), cosine ranking, keyword fallback |

### FERC pipeline (see §6)
| Module | Lines | Responsibility |
|---|---|---|
| `ferc_store.py` | 376 | `ferc.db` — migrations, upserts, queries |
| `ferc_project.py` | 555 | Raw rows → curated tables; the ticker map |
| `ferc_form1.py` | 349 | PUDL → `form1_facts` (CLI, not a loop) |

### Modeling engine (see [MODELING.md](MODELING.md))
| Module | Responsibility |
|---|---|
| `modeling/schema.py` | Model shapes — sections, relationships, required assumptions. **No line items.** |
| `modeling/builder.py` | openpyxl layer: writes caller figures as literals, everything else as formulas |
| `modeling/templates.py` | One builder per model type, plus the DCF bridge and sensitivity grid |
| `modeling/uploads.py` | In-memory `.xlsx`/`.csv` parsing |
| `modeling/store.py` | TTL buffers for uploads and built workbooks — no disk |

### Routers
Full list in [RUNBOOK.md](RUNBOOK.md).

## 4. The cache

`cache.py` defines a class named `TTLCache` that **has no TTL and no eviction**. The name
is a lie inherited from an earlier design. It is a dict plus a timestamp per key.

This is correct for the workload — the key set is fixed and small (about a dozen keys,
each holding a dict of ~1,513 tickers), and background loops overwrite each key wholesale on
a fixed cadence. There is nothing to evict. But **do not add user-controlled keys to it**;
it would become an unbounded memory leak with no eviction path.

Keys in use: `quotes`, `fundamentals`, `earnings`, `world`, `econ`, `news:ticker`,
`news:wire`, `sec:facts`, `sec:filings`, `ferc:coverage`, `yield:10Y`, `yield:2Y`, `vix`,
`dxy`.

**A cold cache is not a cold system for FERC.** A restart loses the FERC summary key for
one interval and loses no FERC data, because the data lives in `ferc.db`. That distinction
is the entire reason the persistence layer exists.

## 5. Background refresh loops

Registered in `main.py:264-285`, started in `lifespan`.

| Loop | Interval | Notes |
|---|---|---|
| `quotes` | 120 s | Bulk sweep of 1,513 tickers; takes ~216 s when healthy (measured 2026-07-24) |
| `fundamentals` | 30 min | Market cap, P/E, dividend, 52w range, beta |
| `earnings` | 24 h | EPS estimates and next earnings date |
| `world` | 15 s | Indices, FX, commodities, crypto |
| `econ` | 60 min | FRED yields and macro |
| `ticker_news` | 10 min | Per-ticker news, ~1,513 tickers (at `FETCH_CONCURRENCY` a full pass can now approach the interval; the loop awaits completion before sleeping, so it never overlaps — it just refreshes less often under throttle) |
| `wire_news` | 5 min | Broad RSS wires |
| `sec_facts` | 24 h | Registered separately, gated on `SEC_ENABLED` + CIK map |
| `sec_filings` | 24 h | Same gate |
| `ferc` | 24 h | Registered separately, gated on `FERC_ENABLED` + API key |

`_loop` (`main.py:288`) catches every exception, logs it, and sleeps the interval. **One
failing source cannot stop another.** SEC and FERC loops are registered conditionally so a
missing key leaves the rest of the terminal untouched.

### The interval is a sleep, not a period
`QUOTES_REFRESH_SEC = 120` is the sleep *between* cycles. A full cycle is therefore
`sweep_duration + 120s`. This matters for the timeout below.

### Known failure mode: timeout below cost
`refresh_quotes` wraps the sweep in `asyncio.wait_for(..., QUOTES_TIMEOUT_SEC)`.
`main.py:32-36` records that this cap was once set to 45 s against a 60–70 s healthy
sweep, so **every healthy cycle was cancelled and the quote cache never populated at
all.** It rode at 180 s for the 524-ticker universe, and when that universe grew to 1,513
tickers the same trap reopened: the healthy sweep now measures ~216 s (2026-07-24), *above*
the old 180 s cap. The cap is now **420 s** — re-measured against the larger universe, not
scaled by guess.

The same shape can recur: under sustained polling, yfinance throttles, the sweep slows past
the cap, gets cancelled, and retries straight back into the throttle. Measured on
2026-07-19 (at 524 tickers): 0 failures on a fresh process, 3 failures in 9 cycles after
~1 hour. A 1,513-ticker universe puts more sustained load on yfinance, so expect throttling
to bite sooner; see [RUNBOOK.md](RUNBOOK.md) §Degradation.

**Rule when tuning any of these caps: the timeout must sit above the measured cost of the
call it guards, not above a guess.**

## 6. The FERC pipeline

The one part of the system that is not a read-through cache.

```
  api.data.ferc.gov
        │
        │  ferc_client.py — resolve dataset id BY NAME, check row_count, pull rows
        ▼
  dataset_rows  (raw JSON, content-hashed)          ← ferc.db
        │
        │  ferc_project.py — parse columns, apply semantics, map tickers
        ▼
  ferc_entities / entity_affiliates /
  mbr_authorizations / gen_assets                   ← ferc.db
        │
        │  routers/ferc.py — query views
        ▼
  GET /api/ferc/{ticker}  →  index.html panel

  data.catalyst.coop (manual download)
        │
        │  ferc_form1.py — CLI, on demand
        ▼
  form1_facts                                       ← ferc.db
```

### Why raw rows are landed before projection

The projection layer encodes assumptions about column names and meaning. **On first
contact with the live API, nearly every one of those assumptions was wrong.** Because the
raw rows were already in `dataset_rows`, each correction was a re-run of
`ferc_project.py` against local data — no re-fetching, no rate limit, seconds per
iteration. Landing raw first is what made a wrong data model cheap to fix.

Do not remove `dataset_rows` to save space. It is the reason the pipeline is repairable.

### Why a separate database

`ferc.db` is not tables in `zlcg.db`. Three independent reasons, one of them changed by the
move to Postgres (D1):

1. **Writer contention.** SQLite allows one writer per file. A bulk load holds it for
   seconds; `sessions` writes on every authenticated request would have hit `SQLITE_BUSY`.
   Moot for `zlcg.db` specifically now that it runs on Postgres, which allows real
   concurrent writers — but still the reason `ferc.db`, `eia.db`, `puc.db` and `rag.db`
   (still SQLite) each get their own file rather than sharing one.
2. **Different durability classes.** `zlcg.db` holds password hashes and E2EE key
   material and is irreplaceable. `ferc.db` is 100% rebuildable — you should feel free to
   delete it.
3. **Blast radius.** A text-to-SQL agent pointed at `ferc.db` holds no user data even if
   its query goes wrong.

   ⚠️ **This point used to read "structurally unable to reach password hashes… a security
   property of the file split." That was false, back when both were SQLite files on the
   same disk.** A `mode=ro` connection to `ferc.db` could `ATTACH` `zlcg.db` and read the
   `users` table — measured, 8 rows, before `server/ferc_sql.py`'s authorizer began denying
   `SQLITE_ATTACH`. See [SCHEMA.md §2.5](SCHEMA.md#25-access-safety-for-model-generated-sql--serverferc_sqlpy)
   for that defense, which still matters for `eia.db`/`puc.db`/`rag.db`. The move to
   Postgres makes this specific attack categorically impossible rather than merely denied
   for `zlcg.db`: there is no SQLite `ATTACH` statement that reaches a separate Postgres
   instance over the network, authorizer or not.

### Migrations

`PRAGMA user_version`, append-only, `ferc_store.py:55`. Migration *N* moves the schema
from version *N−1* to *N*. Currently at **version 3**.

**Never edit a shipped migration** — a database that already ran it will not re-run it. To
fix a bad migration, append another. `init_ferc_db()` refuses to start if the database
version is *higher* than the build knows about (`ferc_store.py:324`), which prevents a
rollback from silently corrupting newer data.

## 7. The LLM layer

`llm.py` talks to OpenRouter with plain `requests`. The `openai` SDK was rejected: it adds
a dependency and a second HTTP stack with its own retry semantics, and removes the test
seam. The only seam needed is "patch the module-level `_session`". Net dependency change
from dropping `anthropic`: **−1**.

**The tool loop is hand-rolled** because Anthropic's `tool_runner`/`until_done` has no
OpenAI-shape equivalent. The failure-prone part is message accumulation: the assistant
message containing `tool_calls` must be appended *verbatim* before the tool results, and
each result must carry its matching `tool_call_id`. Get either wrong and the next request
fails with an opaque 400. `tests/test_llm_loop.py` pins this contract.

`max_rounds` replaces `until_done()` deliberately — an unbounded loop against a metered
API is an unbounded bill.

**The final round withholds the tools.** Observed live on 2026-07-20: a question spent all
six rounds calling tools, hit the bound, and returned `None` — a `COPILOT ERROR` *after*
six metered requests had already been spent. Discarding work the user paid for in order to
report a generic failure is the worst of both outcomes. Omitting `tools` on the last
iteration means the model cannot request another call and answers from what it has, and it
costs nothing: that request was going to be made anyway.

**Transport failures are retried exactly once.** A `ConnectionError` or `Timeout` says
nothing about whether the request was valid, and not retrying turned a network blip into a
user-visible error. Any *other* exception is not retried — that is a bug in how the request
was built, and a second attempt spends another metered request to fail identically. The
retry is counted against the daily budget, or the guard would under-count precisely when
the network is worst.

Two non-obvious behaviours:
- **HTTP 200 can still be an error.** OpenRouter returns `{"error": ...}` in a 200 body on
  upstream provider failure. Status code alone is insufficient.
- **The key is read at call time**, never at import. This keeps a future per-user key a
  one-function change rather than a rewrite.

### Tool schemas are prompt text
`routers/copilot.py` hand-writes JSON schemas whose `description` fields are what the
model reads to decide whether a tool can answer a question. An understated description is
a silent capability loss. This already happened: `get_quote` advertised only "the live
cached quote" after being widened to return fundamentals, so the copilot refused P/E
questions it had the data to answer. `tests/test_copilot_tools.py` now asserts every
schema description matches its function docstring.

### The tool roster

Up to ten tools (two before 2026-07-20). Every data surface the terminal renders to a human
is reachable by the copilot, plus these documents themselves and — when embeddings are
configured — the text of SEC filings.

| Tool | Reads | Notes |
|---|---|---|
| `get_quote(ticker)` | `quotes`, `fundamentals`, `earnings`, `sec:facts`, `UNIVERSE` | same precedence as `/api/universe`, so panel and copilot cannot disagree |
| `get_macro()` | all 9 `yield:*` tenors, 4 `macro:*` tiles, `vix`, `dxy` | one call returns the whole curve — chaining calls to assemble one costs metered rounds |
| `get_world()` | `world` | expands the terse `{"v","c"}` wire keys; those names are prompt input here, not UI payload |
| `get_news(ticker?)` | `news:ticker`, `news:wire`, `sec:filings` | with a ticker, folds in that company's filings; without, adds the day's biggest movers |
| `get_sec_detail(ticker, section)` | `sec:filings` + on-demand segments/Ex-21/Form 4 | one enum tool, not four — these are variants of one question |
| `get_ferc_overview(ticker)` | `ferc.db` via `ferc_store.company_overview` | shares its query with `/api/ferc/{ticker}` |
| `get_history(ticker, period)` | `hist:*` then `yf_client.fetch_history` | **aggregates only**, never bars — see below |
| `query_ferc_sql(sql)` | `ferc.db` via `ferc_sql.run_query` | model-generated SQL; see `docs/SCHEMA.md §2.5` |
| `search_docs(query)` | `docs/*` via `rag_index` (semantic) → `docs_index` (keyword fallback) | questions about the system itself; every result carries a `file#section` citation |
| `search_filings(ticker, query)` | SEC 10-K/10-Q text via `rag_index`, cached raw then embedded per-query into `rag.db` | the company's own as-filed words; gated on `SEC_ENABLED` (degrades to keyword ranking without embeddings) |

The two FERC tools are gated on `config.FERC_ENABLED`; `search_filings` is gated on
`config.SEC_ENABLED` alone. Unlike before, it does **not** require an embeddings key: without
one it keyword-ranks the cached filing text instead of embedding it, so it still returns real
passages. A tool whose *source* is disabled is worse than a missing one — the model calls it,
gets a refusal string, and has spent a metered round — which is why the gate tracks the data
source, not the optional embeddings key.

**The RAG layer.** `search_docs` retrieves by *meaning*, not keyword overlap: `server/
embeddings.py` embeds the query (OpenAI-compatible `/v1/embeddings`, pure-Python cosine — no
numpy), and `server/rag_index.py` ranks it against section vectors cached in `rag.db` (its own
migration-versioned SQLite file, mirroring `ferc_store`). The doc corpus is embedded at
startup. **SEC filings are handled query-first to bound cost**: `search_filings` caches a
company's filing text *raw* (one fetch, no embedding tokens) on first mention, then per query
keyword-pre-filters to `RAG_SEC_PREFILTER_K` (~8) candidate chunks and embeds **only those**,
persisting the vectors so overlapping questions reuse them. Embedding a whole 10-K up front
(~22K tokens) exceeds a free embeddings tier's per-request budget; embedding a handful of
query-relevant chunks does not. With no embeddings key the whole layer degrades to keyword
ranking — `docs_index` for docs, an in-filing TF rank for filings — so the copilot still
answers, just without semantic matching. Embeddings hit a different provider than the
OpenRouter chat budget, so they are not charged against the 50/day cap.

**Two sizing rules that are easy to get wrong.** Tool schemas are re-sent on *every round*
of the agent loop (`llm.run_tools` rebuilds `payload["tools"]` each iteration), and so are
prior tool *results*. So:
- Result caps (`config.*_TOOL_MAX`) are far tighter than the equivalent UI caps — 15
  headlines against `NEWS_MAX_ITEMS=200`, 50 SQL rows against the panel's 200. A UI payload
  is rendered once and scrolled; a tool result re-enters the context on every round.
- `get_history` returns a summary, never bars. A 1Y series is ~252 points and nobody asks a
  copilot to list bars — they ask how something has done.

### Grounding lives in the system prompt, not in tool schemas

`_build_system_prompt()` is assembled per request from three parts: the base instruction,
the **data caveats**, and — when FERC is enabled — the **schema brief** rendered live from
`schema_tables`/`schema_docs` by `ferc_store.ferc_schema_brief()`.

This placement is the point. The prompt is sent once per question; tool schemas are sent
every round. Shipping the schema in the prompt rather than behind a `get_schema()` tool
also saves a whole metered round before the model can write any SQL. And reading it from
the database rather than a string constant means a migration that adds a column updates the
prompt automatically — the alternative drifts silently, and the failure mode is a model
inventing column names and reporting "no data" for questions the database could answer.

The brief is filtered to `FERC_SQL_ALLOWED_OBJECTS`. `schema_tables` documents
`dataset_rows` for human readers, but the SQL gateway denies it, and advertising a denied
object would walk the model into a refusal.

The **data caveats** are the four wrong answers this system has produced or come one step
from producing, each caught by a human reading output rather than by any guard: Form 1 is
not GAAP; an `LEI`/`GID` affiliate row is an institutional holder or a natural person, not
a parent company; FERC coverage is uneven by design; capacity is an attributed share, not
nameplate. Nothing in the code prevents the model asserting any of these — only the prompt
does, which is why they are pinned by `tests/test_copilot_tools.py`.

### Request budget

`server/llm_budget.py` counts outbound OpenRouter requests per UTC day and declines new
questions once fewer than `LLM_DAILY_SOFT_STOP_HEADROOM` remain, so an exhausted quota
reads as an exhausted quota rather than a generic `COPILOT ERROR`. It is explicitly a
**heuristic**: OpenRouter publishes no remaining-quota header, so it counts our own
attempts, and a restart zeroes it. Both errors run in the safe direction (a few extra
requests through), with HTTP 429 → `LLMRateLimitError` unchanged as the real backstop.

## 8. Frontend

`zentinel-ai/` — a TanStack Start (React 19 + Vite + Tailwind) app, file-based routing under
`src/routes/`, data access isolated in `src/lib/repositories/` and surfaced through
`src/hooks/`. This replaced the single-file vanilla-JS `index.html` terminal in mid-2026 —
anything in these docs still describing global `MKT`/`PF`/`CS` state or an `mdToHtml`
renderer refers to that removed file.

### How the two halves connect

Every request the frontend makes is **same-origin and path-relative** (`apiGet`/`apiPost` in
`src/lib/repositories/api-client.ts` take `/api/...`, never a host). That is deliberate: the
session cookie `server/auth.py` sets is host-scoped and `HttpOnly`, and `/ws/quotes` is a
WebSocket upgrade. A split origin would mean CORS with credentials, `SameSite=None`, and a
proxy that knows how to upgrade — three things to get wrong for no gain. So both topologies
below put the whole app on one origin, and neither needs CORS.

| | Dev | Self-hosted |
|---|---|---|
| Command | `npm run dev` in `zentinel-ai/` + uvicorn | `npm run build`, then uvicorn alone |
| Serves the UI | Vite on `:8080`, with HMR | FastAPI, from `zentinel-ai/dist/client` |
| Reaches the API | Vite proxies `/api`, `/ws`, `/vendor` → `:8000` | Same process |
| Set the backend | `ZLCG_BACKEND_URL` (default `http://localhost:8000`) | n/a |

`server/spa.py` is the second row. It mounts `/assets` and adds a catch-all that returns the
prerendered shell for anything left over, because the router runs in the browser and the
server cannot know which paths are real. The catch-all explicitly **refuses** `api`, `ws`,
`vendor`, `docs`, `redoc` and `openapi.json`: without that a misspelled endpoint would come
back as a 200 HTML page, which the frontend would read as success and fail to parse. If no
build is present the API still starts and `/` reports how to produce one — a missing
frontend must never stop the backend.

`npm run build` emits that client bundle and prerendered shell. `npm run build:cloudflare`
emits the Nitro/SSR worker the Lovable-hosted preview expects — kept, but no longer the
default, because a worker deployed without a backend beside it 404s every path-relative
call it makes.

### Auth

`LoginGate` (`components/login-gate.tsx`) authenticates against `/api/auth/{login,register}`
and holds no credential of its own; `lib/session-auth.ts` asks `/api/auth/me` on load so a
live cookie skips the gate. Until mid-2026 this gate was a hardcoded `root`/`root` check in
the browser — the credentials shipped in the bundle, and passing it established no server
session, so everything behind it still answered 401.

**The two modes land in different places, on purpose.** Logging in navigates to `/`; registering
navigates to `/profile`, because a brand-new account has no profile and nothing in the tab strip
would send it looking for one — §6.3's missing onboarding step, closed by routing rather than by
a modal tour. `lib/just-registered.ts` carries the difference: an in-memory flag (no
`localStorage`, deliberately) that tells `/profile` to present itself as the last step of signing
up — "Welcome" eyebrow, a line saying none of it is required, and a `Continue to terminal` button
— instead of as the settings page it is on every other visit. It is not persisted because
surviving a reload would show a finish-signing-up affordance to someone opening their settings a
week later. One consequence worth knowing: both branches navigate explicitly, so a deep link is
not resumed after login — a shared `/company/NVDA` link lands the user on the overview.

The MSG tab asks for the password a second time on purpose. The server session proves *who
you are*; the Olm identity in IndexedDB is encrypted under a PBKDF2 key derived from the
password, which the server never has and cannot supply. See §9.

The AI copilot is a slide-over console (`components/ai-console.tsx`, F12) posting to
`/api/copilot` with the prior turns as `history`, so a follow-up resolves its referent —
without it, "and what is its market cap?" comes back as "which company?".

**The MODEL tab (`12·MODEL`, F11, `routes/model.tsx`) is the modeling copilot** — a separate
surface from the AI console, because it is a different job: it holds a multi-turn
conversation over `/api/model/chat`, accepts a dragged `.xlsx`/`.csv`, and renders a download
button on the turn where a workbook was actually built. It keeps its own history and posts
the trimmed prior turns as `history`; the server re-caps at `MODELING_HISTORY_MAX_MSGS` as a
backstop. See [MODELING.md](MODELING.md).

**Wire format vs. display names.** The universe/quote payloads use terse keys (`t`, `n`,
`p`, `chg`, `mc`) because they are bandwidth-sensitive and sent for 1,513 tickers on every
poll (`src/lib/repositories/types.ts` `UniverseItem`). The FERC tables use full names
(`legal_name`, `capacity_mw`) because those are read by a model writing SQL. Do not unify
these conventions; they optimise for different readers.

### Data access layer

Three layers, each with one job. `src/lib/repositories/*.ts` wrap the raw HTTP calls
(`universe-repository.ts`, `sec-repository.ts`, …) — the only files that call `apiGet`/
`apiPost` directly. `src/hooks/use-*.ts` wrap a repository call in a TanStack Query
`useQuery`/`useMutation`. Components consume the hooks and never touch a repository or
`fetch` directly. `api-client.ts` defines `ApiError` (status + message, thrown by `handle()`
on any non-OK response) — every repository and the code below narrows on it, notably to
tell a 4xx from a network failure.

### Error handling — no mock/demo fallback

There used to be a fourth layer under the hooks: `withFallback` (`hooks/with-fallback.ts`)
tried the repository call and, on any failure, silently returned generated mock data
(`lib/mock-data.ts`) and flipped the header to `DEMO DATA`. That hid outages behind
plausible numbers and made every route's error branch dead code. Both files, and
`lib/mock-fallback.ts`, are deleted (`e301a72`).

In their place:

- `hooks/tracked-query.ts` exports `tracked()`, which wraps a repository call, pings
  `backend-status.ts`'s `setOnline()`/`setOffline()`, and **re-throws** rather than
  swallowing the error. Every read hook — `use-universe.ts`, `use-world.ts`,
  `use-econ.ts`, `use-news.ts`, `use-sec.ts`, `use-history.ts` — wraps its `queryFn` in it.
  The copilot mutations (`use-copilot.ts`, `use-model-copilot.ts`) call their repositories
  directly and are not wrapped in `tracked()` — a failed LLM turn is not a backend-offline
  signal, it is answered in-band by the server (`COPILOT ERROR`/`COPILOT OFFLINE`, see §7).
- The same file's `retryPolicy(failureCount, error)` is passed to every one of those hooks
  as `retry:` — it retries a transient failure up to three times but never a 4xx
  (`ApiError` with `status` 400–499), since a bad request or an expired session won't
  succeed on a second try.
- `components/panel-state.tsx` gives every panel three explicit states instead of the old
  silent fourth one: `PanelLoading` (spinner or skeleton rows), `PanelError` (a message
  derived from the thrown error, plus a `Retry` button when `onRetry` is passed), and
  `PanelEmpty` (a real "nothing here" state, not a placeholder built to look occupied).
  Eleven files consume them: `universe-table.tsx`, `chart-panel.tsx`, `sec-panel.tsx`,
  `news-feed.tsx`, and the `world`/`econ`/`news`/`earnings`/`heatmap` routes.
- The status pill (`components/top-nav-controls.tsx` `StatusPill`) reads `useBackendOnline()`
  from `lib/backend-status.ts` and renders `LIVE` or `OFFLINE` — the same store `tracked()`
  updates, so any read hook's failure is what flips it, not a fetch a component runs itself.

### Live quotes: one shared WebSocket

`lib/repositories/quotes-stream.ts` owns a single `WebSocket` to `/ws/quotes`, fanned out to
every subscriber through `useQuoteStream()` (`hooks/use-quote-stream.ts`), rather than one
socket per component. Two bugs in the connection lifecycle were fixed together because they
shared one symptom — `Insufficient resources` in the console, the feed dying, client count
climbing across navigations (`25ed1e6`):

1. **Identity-guarded handlers.** A socket's `onclose` used to null `this.ws` unconditionally;
   because `close()` is async, a new socket opened by the next route could already be
   installed by the time the old one's `onclose` fired, so it nulled the *new* socket's
   reference and cleared its heartbeat. Every handler now closes over the socket it belongs
   to and checks `isCurrent()` before touching shared state.
2. **Deferred teardown across navigation.** Unsubscribing no longer closes the socket
   immediately — React unmounts the old route before mounting the new one, so listener count
   passes through zero on every navigation. `subscribe()`'s cleanup starts a
   `IDLE_CLOSE_MS` (10 s) timer instead; the next page's subscription during that window
   cancels it, so a route change costs nothing and a closed tab still stops streaming.

A 15 s heartbeat (`ws.send("ping")`) and a 3 s reconnect delay round out the store; both are
module-level constants at the top of the file.

### LLM output rendering

Both copilots render their answers through `components/markdown.tsx`'s `Markdown` component
(`ai-console.tsx`, `routes/model.tsx`) — `react-markdown` + `remark-gfm`, replacing plain
`whitespace-pre-wrap` text that used to show `**bold**` and table pipes literally
(`25ed1e6`). `rehype-raw` is deliberately not installed: this text comes from a model, so raw
HTML must stay inert rather than becoming an injection vector. The one custom renderer,
`SafeLink`, keeps only `http(s)://` hrefs and renders anything else (`javascript:`, `data:`,
a relative path the model invented) as plain text — the model can describe a link but cannot
make the browser follow one it wrote itself.

### User-owned local data

Three browser-local stores, all following the same `useSyncExternalStore` + `localStorage`
shape (subscribe/persist/list), all empty until the user acts:

- `lib/watchlist.ts` — a `Set<string>` of tickers, toggled from the grid.
- `lib/positions.ts` — the portfolio book (`routes/portfolio.tsx`). Adding a symbol already
  held averages into the lot rather than duplicating it. There is no positions backend; this
  replaced a fixed six-holding, ~$479K book every new account used to open to.
- `lib/orders.ts` — a local log of demo tickets (`components/order-ticket.tsx`, the
  `Blotter` tab). Nothing is routed anywhere — the button reads "Log demo ticket" and the
  header says "Demo ticket · not routed" — it replaced a hardcoded blotter of invented fills.

The screener was the fourth surface Category-A work touched: it filtered/sorted the same
1,513-row universe the Universe tab shows (search, sector, market-cap band, day move, P/E),
re-pricing every row from `useQuoteStream()` the same way the portfolio does. It replaced
eight hardcoded rows with an invented "AI signals" column (`1d3be8d`); there was no signals
column even then, because there is no sentiment/flow pipeline behind one.

It no longer exists as a separate route. Once its filter vocabulary and the Universe tab's had
converged completely (both offering cap band/day move/P-E/sector over the same data), the
separate tab read as a redundant copy rather than a distinct surface, so `routes/screener.tsx`
was removed and its filters merged into `universe-table.tsx` -- see `lib/market-filters.ts`
and `components/market-table-bits.tsx` for the shared pieces both tabs now draw from (Universe
being the only one left). `server/profile.py`'s `screener_defaults` became `universe_defaults`
for the same reason.

### Sector taxonomy and the sector filter

Each universe row carries a **GICS sector** (`UniverseItem.s`), one of the 11 standard GICS
sectors, tagged in `server/config.py`. The values were sourced from the S&P 500/400/600
constituent tables (with yfinance as the fallback for the handful of non-index names), not
hand-assigned — see the generation note in that file's history.

Four tabs filter by sector through the shared `components/sector-filter.tsx` control, whose
option list is always derived from the live rows (`sectorsOf()` → `new Set(rows.map(r => r.s))`),
never a hardcoded constant, so it reflects exactly what the backend tags and cannot drift
out of sync with `config.py`:

- **Earnings** and **Heatmap** filter their tiles directly on `r.s` through `SectorFilter`.
  **Universe** (`universe-table.tsx`) filters on the same field but through its own
  `LabeledSelect` (`market-table-bits.tsx`) instead, paired with the Cap/Move/P-E filters it
  absorbed from the former Screener tab -- a richer control for a page that needs more than
  one filter, not a second implementation of the same one.
- **News** (`routes/news.tsx`) is not a universe grid — its rows are headlines, not
  tickers — so it maps to a sector *through* the universe: it keeps a headline when any
  ticker it is tagged with is in the chosen sector (wire headlines with no ticker drop out
  of a specific-sector view, which is intended). The News price-move alerts filter directly
  on `AlertItem.s`, which the backend already fills from the universe (`routers/news.py`).

The Portfolio tab consumes the same field for its sector-concentration panel (no filter — a
book is small enough to read whole).

### What is still sample data

Nothing, as of this writing. Two surfaces used to fabricate numbers and were removed rather
than kept behind a label: `server/routers/feed.py`'s `_synthetic_bid_ask(price)` (the Live
Feed tab's bid/ask spread, a formula around the live price, not a real quote) and
`components/depth-ladder.tsx` (the company page's "Simulated Depth (L2)" panel, a seeded PRNG
generating an order book around the live price). Both were honestly labeled while they
existed — the depth ladder said "Synthetic order book — real L2 data requires a paid
market-data feed" directly in the UI — but honest labeling of a fake number is still a
narrower guarantee than not showing one, and neither panel's real content (as opposed to its
fabricated part) was distinguishable from what Overview and the company page already show
from real data. Real L2 and real NBBO remain out of scope without a paid market-data feed;
if that is ever bought, wire it here rather than reintroducing a synthetic version of it.

## 9. Security posture

| Concern | Handling |
|---|---|
| Passwords | **Supabase Auth holds them** (AUTH1/AUTH12). This application never stores, hashes or compares one; sign-in is a server-side call to GoTrue (`server/supabase_client.py`), which is also what keeps the provider's API keys out of the browser. `users.password_hash` still exists as a nullable column for AUTH7's import path to read, and nothing writes it |
| Sessions | A Supabase access token in an `HttpOnly` cookie (`zlcg_at`, `Path=/` so it reaches both WebSocket handshakes) plus a path-scoped `SameSite=Strict` refresh cookie (`zlcg_rt`). Verified locally on every request — signature, pinned algorithm, issuer, audience, `exp` — against a cached JWKS. Expiry is the provider's (one hour by default); immediate revocation, which a stateless token cannot do on its own, is `users.tokens_valid_after` (§9's AUTH12 entry). The `sessions` table is no longer part of the credential path |
| Username enumeration | Login returns 401 for both bad password and unknown user, **and** for a locked-out username (A6) — a 429 that only ever appeared for real accounts would hand the property back |
| Message content | E2EE via Olm; the server stores ciphertext only and cannot read it |
| One-time keys | Consumed exactly once, then claims return `null`. Publishing is capped per call and cumulatively per account (D8); claiming is rate-limited and audited — exhausting a victim's keys cannot be prevented (claiming one is the protocol) but is now slowed and visible |
| Cross-user reads | Message history is scoped to the session user; a third party gets `[]`. `GET /api/users` with no query returns only prior contacts, not every registered username (D5) |
| Route authorization (A1) | Every data router requires a session, applied once at `include_router()` in `server/main.py` via a shared `AUTHENTICATED` dependency list — not per endpoint, so a new route cannot forget it. Three routers are excluded by design: `auth` (register/login/logout must be reachable anonymously), and `stream`/`messages` (each carries a WebSocket, where a router-level HTTP dependency cannot cleanly refuse a handshake — both check the cookie manually before `accept()` instead). `tests/test_auth_authorization.py` walks the OpenAPI schema and fails by name if a route is ever added without a dependency |
| Live quote socket (O2) | `/ws/quotes` refuses an unauthenticated handshake (close code 4401) and caps concurrent connections at `ZLCG_STREAM_MAX_CLIENTS` (close code 4429) — `broadcast_loop` fans out to every connected client on every tick, so an uncapped set is an amplifier |
| Security response headers (A7) | `server/middleware.py`, a plain ASGI middleware (not `BaseHTTPMiddleware`, which buffers responses — wrong shape for a WebSocket or a `FileResponse`). Adds `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, a restrictive `Permissions-Policy`, `Cross-Origin-Opener-Policy`/`Cross-Origin-Resource-Policy: same-origin`, and `Cache-Control: no-store` on `/api/*` (via `setdefault`, so it never overrides `spa.py`'s asset-immutable or shell-no-cache headers). A Content-Security-Policy is built from the ACTUAL built shell (its one inline script is hashed, not `'unsafe-inline'`'d) and ships as `Content-Security-Policy-Report-Only` by default — see RUNBOOK §9 for the enforce-only-after-a-browser-check rule |
| Rate limiting (A6) | `server/ratelimit.py`: Postgres-backed window counters (`usage_counters` in `zlcg.db`), not a process dict — the keys are IP/user-derived, so a dict would be the unbounded-key-set leak `cache.py`'s `TTLCache` warns against, and a lockout backed by a dict would not survive a restart. Bounds login (per-IP window + per-username lockout), registration (per-IP), key publish/claim, and message send. The four LLM-spending routes are NOT additionally rate-limited here — the per-user daily budget below already bounds them, and two mechanisms guarding one resource is two places for the limits to drift |
| Audit trail (A10) | `server/audit.py` writes to `auth_events` — login/logout, lockouts, registrations, invite use, role changes, rate-limit refusals, key claims, message sends (sender/recipient/id, **never ciphertext**), model builds/downloads. `record()` never raises (same doctrine as `profile.profile_for`): an audit log that can 500 the thing it audits is a denial-of-service on yourself. Read via `GET /api/admin/audit`, admin-only |
| Per-user LLM budget (A2) | `server/llm_budget.py`, rewritten on `ratelimit.py`. Two ceilings: the account-wide daily budget (what OpenRouter actually meters) and a per-USER daily budget (`ZLCG_LLM_DAILY_REQUEST_BUDGET_PER_USER`, 12 on the free tier — two full tool loops), so one signed-in caller cannot spend the whole account's day alone. The decline message names which ceiling was hit. Survives a restart (a row in `zlcg.db`, not a process dict) — the old process-local counter's under-counting was documented as safe only because the 429 backstop caught the overshoot, reasoning that does not survive a ceiling sized at exactly two tool loops |
| Owner-bound modeling artefacts (A3) | `server/modeling/store.py`'s `TTLStore` binds every upload/workbook to the `users.id` that created it; `get()` returns `None` for a token owned by someone else, identical to an expired token, so a caller cannot use the response to learn which tokens exist. The token itself was already unguessable (128 bits) — this closes the *shared-URL* leak, which is far more likely |
| Interactive API docs (A11) | `/docs` and `/openapi.json` are disabled at the FastAPI constructor and only re-added, behind `require_admin`, when `ZLCG_DOCS_ENABLED=true` (default false) — the schema is a map of the attack surface and a signed-in non-admin has no reason to hold one |
| SQL injection | Parameterised everywhere; an injection string in a ticker path returns 200 with an empty result. The one user-controlled `LIKE` pattern (`/api/users?q=`) escapes `%`/`_` before it reaches SQL, so a literal percent sign in a search term cannot become a wildcard |
| API keys | Environment only, read at call time, never written to disk. `.env*` gitignored. (The auth-hardening variables above are a deliberate exception — read at *import* — see RUNBOOK §1) |
| XSS in LLM output | `components/markdown.tsx`: `react-markdown` with no `rehype-raw`, so raw HTML in a model's answer renders as inert text, never `innerHTML`. Links are re-rendered through `SafeLink`, which drops anything but `http(s)://` to plain text. (This row described the pre-React `index.html` terminal, which used `textContent`; the React rewrite's equivalent guarantee is above.) |
| Model-generated SQL | `ferc_sql.py`: SQLite authorizer (default-deny, **`ATTACH` denied**), object allowlist, `SELECT`-only, 50-row cap, 3s watchdog, audit log. `tests/test_ferc_sql.py` proves the attack works without the authorizer and fails with it |
| Copilot ↔ `zlcg.db` | No copilot code path imports `server.db`. Backstopped by the `ATTACH` denial above — **the file split alone was not sufficient**, see §6 |
| Copilot ↔ filesystem | No file-read tool exists. The copilot reaches cache keys, `ferc.db`'s curated objects, and `sec_client`'s public fetches — nothing else |

**AUTH3 — the password is key material, not just a credential, and AUTH1 just made that
constraint live rather than hypothetical.** The Olm pickle key wrapping every local session
(`messenger.ts:79-98`, `derivePickleKey`) is PBKDF2-SHA256 over the user's **password**,
150,000 iterations, and since HRD4 that same key also unlocks the encrypted IndexedDB message
log. There is no way to decrypt local message history except by re-deriving this key from the
plaintext password — the server holds ciphertext only, by design (Message content row above),
so there is nothing there to recover from either. AUTH1 has just introduced a provider that
can authenticate a user **without** the password ever passing through anything that could
re-derive it.

**The following Supabase sign-in methods are disabled and must stay disabled, permanently —
not just until AUTH4, since AUTH4 is now decided (below) and this is the decision, not an
interim measure:** Magic Link, every OAuth provider (Google, GitHub, etc.), phone/SMS OTP, and
SAML SSO. Only `signInWithPassword` (email + password) may be enabled in the Supabase
project's Auth settings. Each disabled method either never puts the plaintext password in the
browser at all (magic link, OAuth, SSO) or replaces it through a channel this app's code never
sees (a provider-side password reset) — any of them succeeding is cryptographic data loss, not
an inconvenience. **Disabling them in the Supabase dashboard's Auth settings is a manual step,
not yet confirmed done as of this writing** — add it to the "Before the first TLS deploy"
checklist in RUNBOOK.md and check it off there once verified, the same way AUTH15's Pro-plan
upgrade is tracked.

**The failure mode is silent, which is why this was written down before it could happen rather
than after.** A user whose message history has gone dark because of a sign-in method looks,
from every angle the terminal exposes, identical to a user with ordinary empty history — no
error, no warning, nothing to click, and nothing to point at afterward.

**AUTH4 — decided: password-only sign-in, with an app-owned password-reset flow that re-wraps
the key.** The two options this section used to leave open: restrict sign-in to
`signInWithPassword` and own the reset flow end to end (cheaper, permanently forecloses SSO),
or move the pickle key off the password entirely onto a device-held key with a recovery phrase
(more work, keeps passwordless/SSO options open). **Chosen: the first** — password-only,
app-owned reset. The primitive that flow will call already exists and is tested:
`OlmMessenger.rewrapPickleKey(oldPassword, newPassword)` in `messenger.ts` re-pickles the Olm
account, every peer session, and re-encrypts every stored message under a key derived from the
new password — all in one atomic IndexedDB transaction (`idbPutMany`), so an interrupted or
failed call leaves every local key exactly as it was under the OLD password, never a mix of
old and new. Covered by `messenger.test.ts` against real Olm WASM and a real (in-memory)
IndexedDB: a full round trip (old messages and an existing session both survive and remain
usable after re-wrap, verified by a second peer actually decrypting a post-rewrap message), a
wrong-old-password refusal that mutates nothing on disk, and a legacy plaintext row passed
through untouched.

**Updated 2026-08-12, after AUTH12 landed.** The paragraph here used to say "no frontend code
calls into Supabase for sign-in at all"; that is no longer true, and the two password paths
now differ in a way worth stating precisely, because only one of them can preserve the store:

- **`POST /api/auth/password` (change password) — re-wrap is possible and REQUIRED.** The route
  deliberately re-verifies the current password with a real sign-in rather than trusting the
  access token, and its own docstring names AUTH4 as a reason: that is what puts *both*
  passwords in hand at the same moment. **`rewrapPickleKey` has no callers yet and there is no
  change-password UI** — so the requirement is unbuilt rather than built wrong. Whoever builds
  that page must call `rewrapPickleKey(old, new)` **before** posting, and treat a failure there
  as a reason not to post at all. Skipping it silently destroys every local message, and
  nothing in the current code will stop them.
- **`POST /api/auth/reset-password` (emailed recovery, U4) — re-wrap is impossible, so it is
  disclosed.** No old password exists on that path by construction, so the key cannot be
  re-derived. The route returns `encryptedMessagesLost: true` unconditionally and
  `auth-repository.ts` documents it as an expected outcome rather than a failure. That is the
  honest version of AUTH4's rule: where the store cannot be saved, say so out loud rather than
  let the user discover an empty thread later.

The primitive itself is unchanged and still proven standalone (`messenger.test.ts`), the same
way AUTH2's verifier was — so the change-password page is "call this", not "invent this".

**AUTH7 — decided in writing: there are no existing accounts to import, as of 2026-08-10.**
AUTH7's own text poses this as a real choice — import existing bcrypt hashes into Supabase
Auth and keep every password working, or force a reset (expensive, since per AUTH4 a forced
reset with no old password in hand cannot re-wrap the Olm store). Checked directly against
the real production database (`DATABASE_URL`, read-only): `users` is empty, and so is every
identity-adjacent table that would show otherwise if it weren't — `identity_keys`,
`one_time_keys`, `messages`, `sessions`, `user_profiles`. **There is currently nothing to
migrate and nothing that a forced reset could destroy.**

**This is a snapshot, not a permanent fact, and must be re-checked at the moment of actual
cutover, not assumed from this paragraph.** `ZLCG_REGISTRATION_MODE=invite` means registration
is open to anyone holding a minted invite code right now — a real account could exist by the
time AUTH7's actual migration work happens. Re-run the same check (`SELECT COUNT(*) FROM
users`) immediately before that cutover; if it comes back non-zero, this section's "nothing to
migrate" conclusion no longer holds and the import-vs-reset choice AUTH7 originally posed has
to be made for real, reading AUTH4 first as its own text says.

**A separate finding from the same check, unrelated to AUTH7 but worth recording here since it
surfaced while checking:** the real production database is missing several tables two already-
merged migrations created — `invite_codes` and `auth_events` (migration 3, the auth-hardening
plan) and `watchlist_items`/`positions`/`demo_orders` (migration 8, D6). **AUTH5's migration 9
now adds a third gap.** Production's schema is behind what the deployed code expects;
registration and D6's features would fail against it as of this writing. Not fixed here —
`server.db.init_db()` run against production is the fix, and AUTH1 already means this database
is being replaced by a self-hosted Hostinger Postgres, so whether it is worth migrating in place
versus simply standing up the replacement correctly from the start is a deployment-sequencing
call, not a code change.

### Row-level security: `app.user_id`, never `auth.uid()` (AUTH6)

**The rule, in one line:** every RLS policy on the application database scopes on
`current_setting('app.user_id', true)`, and never on `auth.uid()`, `auth.jwt()` or
`request.jwt.claims`. Those are Supabase-project functions; per AUTH1 the application database
is a self-hosted Postgres that is not a Supabase project, so they do not exist there and no
extension supplies them. The single spelling lives in `server/db.py` as `RLS_USER_ID_SETTING`.

**The canonical predicate, and why exactly this shape:**

```sql
USING (user_id = current_setting('app.user_id', true)::uuid)
```

The `true` second argument makes an unset setting return `NULL` rather than raising. `user_id =
NULL` evaluates to `NULL`, not true, so a connection that never set the claim matches **zero**
rows. It fails closed. `tests/test_rls_policy_shape.py` proves that against a real Postgres
rather than leaving it as a claim about SQL semantics — including the positive control (a
scoped connection sees exactly its own rows, so the fail-closed test cannot be passing merely
because the policy returns nothing to anybody) and an empty-string claim, which is what a bug
formatting a missing user produces.

**Why AUTH6 is a mechanical ban rather than a review convention.** The failure mode is a chain,
and every link looks like progress: a copied Supabase policy errors on an unknown function →
someone stubs the function so the migration applies → the stub returns `NULL` → a `NULL`
comparison matches no rows, so the app appears broken → the fix for *that* is `USING (true)` →
which enables RLS and enforces nothing, while reading as protection in `pg_policies` and in
review. The test scans every migration for all of it, so the chain cannot start.

**Measured, and the reason none of this is switched on yet: the role the application connects
as has `rolbypassrls = true`.** A role with BYPASSRLS ignores every policy on every table, even
with `FORCE ROW LEVEL SECURITY` set. So policies added to the current managed instance today
would be decorative in exactly the sense DB6 warns about. Enabling RLS on real tables is DB5's
job, and DB5 depends on DB1 (Postgres self-hosted on the VPS, which does not exist yet) and on
PG8's three separate roles — the application role being a non-superuser, non-BYPASSRLS one is a
prerequisite for DB5 meaning anything, not a tidiness measure after it.
`tests/test_rls_policy_shape.py` pins the decorative case as a fact, so it is recorded rather
than rediscovered.

**The trap waiting for whoever writes DB5's policies: the shape must be PER TABLE, not one
blanket owner-only rule.** `messages` is participant-scoped (`sender_id` OR `recipient_id`, not
one owner column). And `users`, `identity_keys` and `one_time_keys` need deliberate
**cross-user READ** policies, because `routers/keys.py` has to read the *target's* row to
establish an Olm session — a blanket "you may only see your own rows" policy makes `GET
/api/keys/claim/{username}` return nothing, and no new E2EE conversation can ever start. That
is a product outage with a security-shaped cause, which is the hardest kind to diagnose.

All verified 2026-07-19, except the SQL gateway rows (2026-07-20), the XSS row (updated
2026-07-24), and the auth-hardening rows above (added 2026-07-31, docs/plans/AUTH-HARDENING-PLAN.md).
The XSS guarantee was checked in a real browser: an `<img onerror=…>` in a
model answer rendered as inert text (no element created) and a `javascript:` link was
dropped to plain text, while an `https://` link survived. See [RUNBOOK.md](RUNBOOK.md)
§Audit. The CSP row has **not** been checked in a real browser yet — that is why it ships
report-only; see RUNBOOK §9.

**Addressed by the per-user LLM budget above, replacing the prior gap:** the LLM key is
still server-side and shared, so the OpenRouter rate limit is still per-account at its
outer bound, but a single caller can no longer exhaust it alone — `llm_budget.py` now
enforces a per-user ceiling, not merely logs the account-wide one.

**Still not addressed:** free-tier models may route through providers that log prompts.
Since 2026-07-20 the copilot also sends *tool results* — SEC filings, FERC entity and
affiliate data, news, query results. All of it is public-domain or public-wire content, so
the confidentiality delta is ~zero; the exposure that matters is the model asserting
something the data warns against, which the prompt caveats mitigate but cannot guarantee.
Still needs a privacy disclosure or a no-training tier before any public launch.

### Identity provider (Supabase/Auth0/etc.) — decided against, for now

> **Reversed 2026-08-09 (AUTH1).** The owner has decided the opposite: Supabase Auth is now
> the identity provider. See the new section immediately below this one for the boundary
> that decision requires. This section is kept, unedited, because the reasoning it contains
> is exactly what AUTH1's own text argues was *wrong in its conclusion, right in its fact* —
> the cross-database-join objection below is real, and the fix is not to pretend it isn't but
> to make sure the join never has to happen (no FK between the two databases, ever). Read
> this section for that fact; read the one below for the corrected conclusion.

Considered and rejected during the auth-hardening plan. Walk findings A1–A11: A1 is router
dependencies, A2 is a per-user counter, A3 is an owner check on a `TTLStore`, A4 is one
column and a dependency, A6 is a limiter on five routes, A10 is an append table — **every
one of those is local enforcement code an identity provider would leave exactly as it is.**
The subset such a provider genuinely gives for free — email verification, password reset,
MFA, SSO — is precisely the subset this deployment does not need yet (A5 is answered with
invite codes instead, which need no email pipeline at all).

Against adoption: moving `users` to a different database means either a cross-database join
`identity_keys`/`one_time_keys`/`messages` cannot do, or rewriting that join across four
tables in the one file this document already calls unrebuildable; `auth.user_for_token` runs
on every request after A1, so a network round trip there replaces an in-process read with
one, in a codebase whose rule is that timeouts sit above *measured* cost; and `--workers 1`
plus one event loop (RUNBOOK §9) is a stated invariant, so the horizontal-scale problem a
shared session store solves does not exist here yet.

Revisit when any ONE of these becomes true:

| Trigger | Why it changes the answer |
|---|---|
| Self-serve registration by external customers | Invite codes stop scaling; email verification becomes mandatory, and hand-rolled verification is the classic place to reintroduce what this hardening pass exists to catch |
| MFA required by a customer or contract | TOTP enrolment, recovery codes and rate-limited verification are a genuinely large surface to build well |
| SSO/SAML/SCIM asked for by a buyer | Not worth building at any team size |
| More than one uvicorn worker or more than one host | Sessions, rate-limit counters and the LLM budget all become cross-process problems |
| Password reset by email becomes a support burden | Today it is `python -m server.admin_cli reset-password <user>` for a handful of known people |

If that day comes, what moves is **`users` + `sessions` only**: add `users.external_id TEXT
UNIQUE` (a new ladder entry), keep `users.id` as the local integer PK so every other table is
untouched, and reduce `user_for_token` to "verify the provider's JWT, look up the local row
by `external_id`." What never moves: FERC/EIA/PUC/RAG (caches with an upstream), the quote
cache, Olm ciphertext and key material (moving E2EE ciphertext to a third party is a
downgrade in the one place this product has a real confidentiality story), and the modeling
stores (deliberately unpersisted, `server/modeling/store.py`).

**Not to be confused with the separate decision below (D1) to host `zlcg.db` on Supabase's
managed Postgres.** This section is about outsourcing *identity* — SSO, MFA, email
verification, a third-party auth flow replacing `auth.py`'s own bcrypt/session code. D1 is
about *where the bytes live* — the app's own accounts/sessions/E2EE-key/message/profile tables,
schema and all, running on a managed Postgres instance instead of a local SQLite file, purely
for the backup/PITR/encryption-at-rest that instance provides natively. The "cross-database
join" objection above does not apply to D1: all six tables move together as one unit, not just
`users` split out from the rest. Every line of `auth.py`'s own bcrypt/session/rate-limit logic
is unchanged and still runs in this process — nothing here is Supabase Auth, SSO, or an
identity provider. The two decisions are independent; this section's rejection stands
unmodified.

> **This paragraph describes D1 as originally shipped. AUTH1 (below) reverses D1's hosting
> half too** — `zlcg.db`'s application tables are moving off Supabase-managed Postgres onto a
> self-hosted Hostinger VPS, as part of the same identity overhaul, not a separate decision.
> Left here for the historical record of why D1 chose Supabase's Postgres in the first place;
> that reasoning (backup/PITR/encryption-at-rest) still stands on its own merits, it is just
> outweighed now by the boundary requirement below.

### Identity provider — reversed 2026-08-09 (AUTH1): Supabase Auth owns identity, a self-hosted VPS Postgres owns application data

**The decision, stated once so nothing downstream has to re-derive it:** Supabase Auth is the
identity provider. Every other application table — `identity_keys`, `one_time_keys`,
`messages`, `user_profiles`, `watchlist_items`, `positions`, `demo_orders`, the audit log,
model-upload/workbook ownership — lives in PostgreSQL on a self-hosted Hostinger VPS.
Hostinger is the deployment target for the application itself. **These are two separate
database instances, and there is no foreign key between them.**

**Why the previous rejection above got its conclusion wrong.** That section reasoned that
self-hosting Postgres removes Supabase Auth as an option, because `auth.users` is a table
inside a Supabase project and a self-hosted database cannot join to a table it does not
contain. The fact is correct — a cross-database join really doesn't exist here — but the
conclusion does not follow. Nothing requires the join. The Supabase project keeps existing
and keeps running Postgres under the hood; this deployment simply **keeps nothing of its own
in that instance**. Supabase's Postgres holds `auth.users`, `auth.sessions`, and nothing else
of ours. The Hostinger VPS's Postgres holds everything in the table list above, and nothing
resembling an identity or a credential. What the reversal removes is not the Auth product —
it's the join.

**Which database owns which identifier.**

| Identifier | Owned by | How the other side sees it |
| --- | --- | --- |
| Password, credential verification, session/JWT issuance and refresh | Supabase Auth (`auth.users`, `auth.sessions`) | The VPS never stores a password or verifies one. It verifies a JWT's signature (AUTH2). |
| `sub` claim (a UUID) — the durable identity | Supabase Auth | **Is `users.id` on the VPS since AUTH5** (migration 9), and the key every application table references. Plain `uuid` columns with no foreign key to Supabase, because there cannot be one. |
| Everything a user has done, sent, saved, or been assigned in this product | VPS Postgres | Supabase never sees it. There is nothing in the Supabase project a VPS query could join to it even by accident. |
| **The email address GoTrue signs in with** (AUTH12) | Derived, owned by neither | `<username>@ZLCG_IDENTITY_EMAIL_DOMAIN`, computed by `supabase_client.email_for_username`. GoTrue's password grant requires an email; this deployment's identity is a username and `users` has no email column. It is an internal identifier, **never a contact address and never shown in the UI** — the default domain is a `.invalid` one (RFC 2606, permanently non-resolvable) so a mistake cannot mail a real person. |

### AUTH12 — how the token reaches the server, decided 2026-08-11

**The server proxies sign-in to GoTrue and sets two `HttpOnly` cookies.** `zlcg_at` carries the
access token at `Path=/`, so it travels on every request *and* on both WebSocket handshakes;
`zlcg_rt` carries the refresh token, `SameSite=Strict` and path-scoped to `/api/auth/refresh`.
A browser WebSocket cannot send an `Authorization` header, and the ticking grid is the product,
so the credential has to live in something a handshake carries.

**Why that, rather than a Supabase client in the browser with a short-TTL ticket in the socket
subprotocol.** The deciding argument is AUTH3, not convenience. Only `signInWithPassword` may
ever be enabled here, because the Olm pickle key is PBKDF2 over the user's password and an
OAuth or magic-link session makes every stored message permanently undecryptable. With
`@supabase/supabase-js` in the bundle, breaking that is a one-line frontend change that looks
like a feature. With sign-in behind `server/supabase_client.py` there is no client library to
call — a structural guarantee rather than a documented one, the same shape of argument
`verify_supabase_jwt` uses for `alg=none`. It also keeps both API keys server-side (AUTH14) and
left `stream.py` and `messages.py` reading a cookie exactly as they already did.

**The CSRF consequence, since the credential is now ambient.** Three controls carry it: AC11's
`Origin` check before `accept()` on both sockets (`SameSite=Lax` does not stop a
top-level-initiated cross-site upgrade — this is the only thing that does); `SameSite=Lax` plus
the server-side Origin check on unsafe HTTP methods, so the protection survives a future
`SameSite=None`; and the refresh cookie's path scope, so it is absent from every request except
the one route that needs it.

**A socket's authority is bounded by its token's `exp`.** The cookie is read once, at the
handshake, and the socket then outlives the token. Rather than never re-checking (a suspended
account would keep receiving message frames for as long as its tab is open) or pushing a fresh
token over the socket (which would require the token to be readable by browser JS, defeating
`HttpOnly`), the handshake schedules a close at `exp` with code **4402**, distinct from 4401 so
the client refreshes and reconnects silently instead of showing a login screen. That is AUTH13's
decision — "keeps working until its access token actually expires" — expressed in code.

**Revocation is `users.tokens_valid_after` (migration 11).** A verified JWT has no row to delete,
and Supabase's global sign-out only stops *new* tokens being minted, so on its own it would have
silently downgraded a control that works instantly today (AC6's suspend, AC7's sign-out-
everywhere). The cutoff is stored as the **start of the next second**: `iat` has one-second
resolution, so an exactly-now cutoff would leave every token minted during that same second
valid — including one an attacker obtained moments before the victim pressed the button.
`change_password` therefore waits for that boundary before minting the caller's replacement, or
it would hand back a token its own revocation refuses.

**That column is only half of revocation, and a review found the other half silently optional.**
It refuses the access tokens already issued; only the provider can kill a *refresh* token, and
`supabase_client.sign_out` deliberately never raised. So when that remote call failed,
`logout-all` and `change_password` still reported success while a held refresh cookie re-minted a
working access token — whose `iat` is newer than the cutoff, and therefore not refusable by it
even in principle. Measured, not theorised: `/api/auth/me` answered 200 two seconds after "sign
out everywhere", and the same after a password change, which is the canonical remedy for a stolen
session.

The intent to revoke is now durable (`users.pending_signout_at`, migration 11). Those two callers
pass `strict=True`, and a failure is recorded rather than logged and forgotten:
`POST /api/auth/refresh` refuses every refresh for an account carrying the flag **and** retries
the global sign-out with the access token it has just obtained — the one moment a valid token for
that account is back in our hands. Succeeding there kills every refresh chain for the account, so
the flag comes off only then, never on a successful login (clearing it on login would hand the
attacker's chain straight back). The result converges: as soon as the provider is reachable, the
revocation lands, and the legitimate owner pays at most one extra sign-in. `logout-all` returns
**502** rather than `{"ok": true}` when the remote leg fails, because the one thing it promises is
the part that did not happen.

**`POST /api/auth/refresh` therefore reads the local projection, and must keep doing so.** Before
that review it consulted no local state at all, which was two bugs rather than one: the second was
that a *suspended* account refreshed forever, and since the handshake filters on `is_active`, both
sockets' `4401 → refresh → reconnect` became an unbounded loop with no backoff — one GoTrue call
and one handshake per turn, for as long as the tab stayed open. The client half of that fix is
`RefreshGate` in `zentinel-ai/src/lib/ws-close.ts`: one refresh attempt per failure episode,
re-armed by a socket actually opening and *not* by a refresh succeeding, because only the first is
evidence that the server accepts this account.

**What this settled of AUTH8, per feature.** AC5's invite gate **wins and stays** (GoTrue has no
concept of an invite code). AC7's session table **loses**: `create_session`, `delete_session`,
`delete_sessions_for_user`, `user_for_token` and `GET /api/auth/sessions` are deleted, because a
route that could only ever return `[]` is rule §3.3's `withFallback` failure in a new costume.
AC8's password change **stays app-owned**, because AUTH4 needs both passwords in the browser at
one moment to re-wrap the pickle key. Rate limiting and the per-username lockout stay app-side:
GoTrue's limits are per-project and give neither A6's per-username lockout nor its
401-not-429 anti-enumeration property.

**Registration spans both databases, so its order is load-bearing.** Refuse cheaply against the
local database first, then create the identity, then consume the invite and insert the projection
atomically — with a compensating delete if that last phase fails. Creating the identity first
would leave an orphan behind on every refused registration, and because `admin_create_user`
refuses a duplicate email, that orphan would permanently block its own username. Account deletion
runs the same boundary in AUTH9's order: application data first, identity last.

**AUTH5 — the local `users` row survives, as a projection.** AUTH5 poses this as a decision;
the answer is forced. `routers/messages.py` joins `users` to turn sender/recipient ids into
the usernames the MSG tab renders, and the username lives nowhere else on this side of the
boundary — the Supabase project has it, but reaching for it would be the cross-database join
this whole section exists to avoid. So `users` stays, and what it stops being is the source of
truth for *who someone is*; what it keeps being is where `username`, `app_role` and
`is_active` live. Migration 9 re-keyed all twelve user foreign keys (`sessions`,
`identity_keys`, `one_time_keys`, `messages.sender_id`/`recipient_id`, `user_profiles`,
`auth_events`, `invite_codes.created_by`, `identity_key_history`, `watchlist_items`,
`positions`, `demo_orders`) from the integer to that UUID in one data-preserving pass.

`users.id` carries `DEFAULT gen_random_uuid()`, which is what lets `auth.py` keep registering
accounts unchanged while it still owns sign-in. Once a Supabase sign-in flow exists, that path
writes the verified `sub` explicitly and the default stops being reached — the column type
does not change again. **The one thing to be careful of:** a locally-minted UUID is not a
Supabase identity, so any account registered before that cutover has an `id` that matches no
`auth.users` row. AUTH7 established production has zero accounts, so today the set of such
rows is empty and this costs nothing; if that stops being true before the cutover, those rows
need reconciling rather than assuming the `id` is already a `sub`.

**`server/migrate_to_postgres.py` is version-pinned to this, not broken by it.** It copies
SQLite's integer ids across verbatim, so it now migrates the destination to version 8 (the
last integer-keyed schema), copies and verifies, and only then lets migration 9 re-key the
result. `init_db(..., up_to=N)` exists for exactly that and for nothing else — the app always
wants head.

**The rule this table exists to enforce: no migration or query on the VPS Postgres may
reference `auth.users`, `auth.jwt()`, `auth.uid()`, or any other Supabase-schema object.**
Those functions and tables live in a database this deployment does not operate and, per the
table above, does not connect to. A row-level-security policy that needs the caller's
identity reads it from `current_setting('app.user_id', true)`, set by `SET LOCAL` from the
JWT claim AUTH2 already verified in-process — never from a Supabase-side function that does
not exist outside a Supabase project (this is AUTH6, and it exists specifically because a
copied Supabase RLS policy is the most likely way this rule gets violated by accident).

**What this changes about D1 and about the identity-provider rejection above.** Both stand as
correct records of decisions made at the time, and both are superseded by this one:

- The identity-provider rejection immediately above this section was right about every local
  finding it walked (A1–A11 were enforcement code an outsourced identity provider would have
  left untouched) and wrong only in treating self-hosted Postgres and Supabase Auth as
  mutually exclusive. They are not — see above.
- D1 moved `zlcg.db` onto Supabase-managed Postgres for backup/PITR/encryption-at-rest. That
  reasoning is sound on its own; it is outweighed now by the requirement that application
  data and identity have no shared project to accidentally join across. The re-hosting onto
  the Hostinger VPS is tracked as its own piece of work outside the 15-item AUTH register
  (the `DB*`-prefixed rows several AUTH tasks depend on), not part of AUTH1 itself — AUTH1 is
  the decision and the boundary; moving the bytes is separate.

**What does not move.** Same list D1 and the rejection above both already named, for the same
reasons: FERC/EIA/PUC/RAG caches, the quote cache, Olm ciphertext and key material (AUTH3
covers why the *password* specifically stays load-bearing even after this move), and the
unpersisted modeling stores.

## 10. Design decisions worth preserving

1. **Land raw before projecting.** Makes a wrong data model cheap to fix. §6.
2. **Resolve FERC dataset IDs by name, every run.** FERC states IDs change over time.
   A hardcoded ID is a silent wrong-data bug, not an error.
3. **Separate databases by durability class.** §6.
4. **Read keys at call time, not import time.** Keeps per-user keys a small change.
5. **Timeouts above measured cost.** §5.
6. **Fail loudly rather than aggregate wrongly.** Throughout the FERC and PUDL layers, a
   missing column skips the metric with a warning instead of summing across the dimension
   it meant to pin. A missing number is recoverable; a plausible wrong number is not.
