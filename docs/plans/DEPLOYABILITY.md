# Making this deployable

What has to change before this application can run somewhere that is not a developer's laptop.

Written 2026-07-31 against `main` @ `00958c1`. Every claim was re-read out of the code at that
commit. The audit in [INDUSTRY-READINESS.md](../INDUSTRY-READINESS.md) is the source of the O- and
S-series findings this closes, but it was taken at `619b5f2` and **its CI section is now largely
out of date** — see §1. Several of the real blockers below are not in it at all, because they only
appear once the process is expected to survive an orchestrator restarting it.

**Nothing here is implemented.** This is the design and the sequence.

---

## 0. Three different meanings of "deployable"

They need separating, because conflating them is how this turns into a three-month project when the
first tier is about three weeks.

| Tier | Question it answers | State |
| --- | --- | --- |
| **1 · Deployable at all** | Can a machine that is not this laptop serve this, reproducibly, without a human following prose? | **No.** §2 |
| **2 · Deployable safely** | Can it be restarted, health-checked, rolled back, and observed when it breaks? | **No.** §3, §4, §5 |
| **3 · Scalable / highly available** | Can it run more than one instance? | **No, and out of scope.** §7 |

Tier 3 is finding **O1** — the quote cache, both modeling stores, both WebSocket registries and the
LLM budget counter are all process-local (verified: `cache.py:30`, `modeling/store.py:53-54`,
`routers/stream.py:12`, `routers/messages.py:15`, `llm_budget.py:9-11`, plus
`analysis_store.py:48`, `stream_client.py:13-19`, `sec_client.py:26,74,965`, `docs_index.py:30`).
`docs/RUNBOOK.md:480-491` has a section titled "`--workers 1` is not a placeholder" listing the
three failure modes. **That does not block deploying.** A single container running `--workers 1` is
a legitimate deployment. It blocks *scaling*, which is a different project (backlog 3.1, ~2 weeks).

**This document delivers tiers 1 and 2.** It says so up front because the most expensive mistake
available here is deciding that "deployable" requires fixing O1 first.

---

## 1. What is already done — do not redo it

The audit's CI findings have largely been closed by PRs #78–#81 and `docs/CI-HARDENING-PLAN.md`.
Verified against `.github/` at `00958c1`:

| Finding | Audit said | Actually |
| --- | --- | --- |
| **O7 / S7** — no security scanning | "no pip-audit, no Dependabot, no SAST, no secret scanning" | **Closed.** `tests.yml` has 7 jobs: pytest (3.10 + 3.13), ruff (**blocking**), pip-audit, bandit `-lll` (**blocking**), gitleaks (**blocking**), frontend (tsc + eslint + build + shell assertion), coverage. Plus `.github/dependabot.yml` for github-actions. |
| **S2** — actions pinned by tag | "`actions/checkout@v4`" | **Closed.** Every `uses:` is a full commit SHA with a version comment. gitleaks is a release tarball verified by `sha256sum`. |
| **S3** — no `permissions:` block | "inherits the repository default" | **Closed.** Workflow-level `contents: read`; `codeql.yml` scopes `security-events: write` to one job. |
| **S8** — no workflow hygiene | "no `concurrency`, no `timeout-minutes`" | **Closed.** `concurrency` with `cancel-in-progress` gated to PRs only; `timeout-minutes` on all 7 jobs. |
| **S4** — no Python lockfile | "declares floors only" | **Partial, deliberately.** Exact pins on all direct deps across three files (`requirements.txt` / `-dev` / `-ci`). No hashes — blocked on generating a *Linux* lock (a Windows-generated one drops `uvloop` and adds `colorama`). Reasoning at `CI-HARDENING-PLAN.md:103-106`. |
| **S6** — no quality gates | "no ruff, no mypy, no coverage" | **Partial, deliberately.** ruff blocking with a pinned rule set (`ruff.toml:34`) so an upgrade cannot widen the gate; coverage **measured, not gated** (74% of 7,810 statements) with the reasoning that "a threshold is a separate decision and a worse one to take blind"; mypy explicitly declined. |

**The one thing that undermines all of it is unchanged: `S1`, no branch protection.** `/branches/main/protection`
returns 404 and `/rulesets` returns 403 — the repository is private on a free plan, so required
reviews and required status checks are unavailable. Four blocking gates exist and **none of them can
physically prevent a merge.** `CI-HARDENING-PLAN.md:118-119` states this and it stays true. It is a
billing decision, not a configuration task.

So: **CI is not the gap.** The gap is that nothing consumes CI's output. There is no artefact, no
version, no image, no deploy job, and no environment.

---

## 2. Tier 1 — the blockers

Six things, and five of them are small. They are ordered by dependency, not by size.

### B1 · `config.py` reads no environment at all (2 d)

`server/config.py` is 1,819 lines and 120 top-level assignments, of which **zero read the
environment** (`os.environ` / `os.getenv` / `dotenv`: 0 matches in that file). `UNIVERSE` occupies
`config.py:2-1516`; the ~105 scalar tunables live in `1602-1819` and are all Python literals.

The sharpest instance, because it makes a TLS deployment require a source edit that a test forbids:

> `config.py:1806` — `SESSION_COOKIE_SECURE = False`, consumed at `routers/auth.py:36`. The comment
> at `1803-1805` says "Set it True for any deployment behind TLS". `docs/RUNBOOK.md:498` lists
> editing `config.py` as a manual pre-deploy step. And `tests/test_auth_session.py` pins the flag.
> **So the documented production procedure is to edit a constant that a test asserts.**

Making it env-driven resolves the contradiction rather than working around it: the default stays
`False`, the test keeps asserting the default, and production sets an environment variable.

**Do not env-ify all 105.** Env-ify the set that must differ per environment, keep `config.py` as
the defaults, and read at import through three small helpers (`_env_bool`, `_env_int`, `_env_str`)
so the shape stays greppable:

| Variable | Default | Why it must be settable |
| --- | --- | --- |
| `ZLCG_ENV` | `development` | selects production behaviour (§5) |
| `PORT` | `8000` | platform-assigned |
| `ZLCG_DATA_DIR` | repo root | B2 |
| `SESSION_COOKIE_SECURE` | `false` | TLS |
| `SEC_USER_AGENT` | *(none)* | `config.py:1651` is currently the literal `"ZLCG Terminal zlinecapital@gmail.com"`. SEC mandates a real monitored contact and returns 403 without one (`sec_client.py:43`) |
| `SPA_CLIENT_DIR` | `zentinel-ai/dist/client` | the image layout differs from the repo layout |
| The 9 feature flags | `true` | `STREAM_ENABLED` `1644`, `SEC_ENABLED` `1650`, `FERC_ENABLED` `1655`, `EIA_ENABLED` `1662`, `PUC_ENABLED` `1686`, `LLM_ENABLED` `1691`, `EMBEDDINGS_ENABLED` `1731`, `ANALYSIS_ENABLED` `1749`, `MODELING_ENABLED` `1775` — a staging environment that cannot turn off the LLM spends real money on every smoke test |
| `LLM_MODEL`, `LLM_MODEL_FALLBACK`, `LLM_DAILY_REQUEST_BUDGET` | current | cost control per environment |
| `APP_VERSION`, `GIT_SHA` | `unknown` | §4, injected at image build |
| `DATABASE_URL` | *(none)* | after the Supabase migration — see [DATA-PROTECTION-SUPABASE.md](DATA-PROTECTION-SUPABASE.md) |

`.env.example` also needs two variables it is currently missing: **`EIA_API_KEY`** (read at
`eia_client.py:23`, and `EIA_ENABLED` is `True` by default) and the Socrata app token, whose
variable *name* is instance data (`puc/socrata_adapter.py:32`) so it is not greppable.

**Watch for:** an import-time env read means tests must monkeypatch `config.X`, not the environment.
That is already the established pattern in this suite, so no test strategy changes.

### B2 · Every database path is hardcoded into the source tree (1 d)

Five paths, all `Path(__file__).resolve().parent.parent / "*.db"`, none configurable:
`db.py:21`, `ferc_store.py:8`, `eia_store.py:7`, `puc_store.py:10`, `rag_store.py:8`. A container
filesystem that is read-only or ephemeral breaks all five. `DOCS_DIR` (`docs_index.py:7`) is
likewise the repo's own `docs/` directory, so **`docs/` must ship inside the image** or the
copilot's retrieval corpus is empty.

There is also a live inconsistency worth fixing while in here: `init_db(db_path=...)` accepts an
override (`db.py:103`) but **`get_db()` ignores it and always opens the module constant**
(`db.py:131`).

**The Supabase migration is what makes this tractable, and that is a sequencing fact rather than a
preference.** Today one of the five files is irreplaceable — `zlcg.db`, holding every account and
all E2EE key material, which `RUNBOOK.md:354` calls unrecoverable. You cannot put that on an
ephemeral container disk. Once it moves to managed Postgres, **the four that remain are all
rebuildable from upstream**, so an ephemeral disk becomes merely expensive rather than fatal:

- `ferc.db` is 62 MB and rebuilds through an ingestion pipeline (`SCHEMA.md` §3) — expensive.
- `rag.db` rebuilds by calling a paid embeddings API — expensive.
- `eia.db`, `puc.db` are small.

So: `ZLCG_DATA_DIR` on a persistent volume is the recommendation, but after Supabase it is a
cost-and-cold-start decision, not a data-loss one.

### B3 · Nothing binds a host or a port, and every documented command binds the wrong one (0.5 d)

There is no `uvicorn.run(...)` call anywhere in `server/`, no `if __name__ == "__main__"` in
`main.py`, and no port constant in `config.py` — which is correct. The problem is that **every
documented invocation uses `127.0.0.1` or the uvicorn default**: `RUNBOOK.md:470-473`,
`README.md:59,69,137`, `CLAUDE.md:43`. A container needs `--host 0.0.0.0 --port $PORT`, and that
string does not exist anywhere in the repo.

`RUNBOOK.md:471-472` also documents `--proxy-headers --forwarded-allow-ips='127.0.0.1'`, which
assumes the reverse proxy shares the host. Behind a cloud load balancer the proxy IP is different
and often not stable, so this has to become `--forwarded-allow-ips='*'`.

**State the consequence rather than just flipping it:** trusting `X-Forwarded-For` from any source
means the client IP is attacker-controlled unless the app is reachable *only* through the balancer.
That matters specifically because the rate limiting that D8 and A6 need is the obvious thing to key
on IP. Either bind the app so only the balancer can reach it, or key rate limits on the account
rather than the address. Do not do neither.

### B4 · A network call before `yield` turns a cold start into a crashloop (0.5 d)

`main.py:336` awaits `sec_client.load_cik_map()` **synchronously, before the app accepts traffic**,
fetching `www.sec.gov/files/company_tickers.json` (`sec_client.py:52`).

**The code plainly intends to degrade here, and one status code defeats the intent.** There is a
graceful path: `load_cik_map` returns `0` on a bad response, logging "SEC features will be empty this
run" (`sec_client.py:54-55`), and the lifespan takes an `else` branch logging "SEC CIK map empty --
SEC refresh loops not started" (`main.py:340`). That path works because `_get` catches request
exceptions and returns `None` (`sec_client.py:36-37`).

But `_get` **raises** `SECRateLimitError` on HTTP 429 (`sec_client.py:40`), `load_cik_map` does not
catch it — its only `try/except` covers row parsing (`KeyError, TypeError`) — and the exception is
caught in exactly **one** place in the codebase, `main.py:79`, which is inside the fetch helper and
not on this path. The lifespan call is also **not wrapped in `try/except`**, unlike the FERC, EIA,
PUC and RAG inits at `main.py:296-325` which all catch and log. So a 429 propagates out of
`lifespan` and **startup aborts**.

On a laptop that is a startup failure you read and retry. Under an orchestrator it is worse: startup
aborts → the container exits → the platform restarts it → it fetches SEC again → the rate limit gets
deeper. **The restart policy manufactures the exact condition that causes the failure**, and 429 is
the one response for which the intended degradation does not run. This is not a bug today only
because nothing restarts the process automatically.

Fix: wrap it like the other four inits, or move the first fetch into the SEC refresh loop's first
iteration so a cold CIK map degrades the SEC overlay instead of preventing boot.

`init_db()` at `main.py:293` is also unwrapped, and that one is **correct** — serving with an
unmigrated account database is worse than not serving. But it has a deployment consequence: a bad
migration becomes a crashloop, so migrations must run as a **separate release step before the new
image rolls**, not at boot. With Supabase CLI migrations that is `supabase db push` in the pipeline.

### B5 · There is no health endpoint, and the SPA makes a fake one look healthy (1 d)

The entire app has one health-ish route: `GET /api/stream/health` (`routers/stream.py:23-25`),
returning `stream_client.stats()` plus a client count. It reports only the Yahoo WebSocket
subsystem — nothing about the database, the migration version, or cache coverage — and on a cold
process it returns 200 with `symbols_live: 0, ticks: 0`, a state `RUNBOOK.md:148` documents as
*correct* when the market is closed. So it cannot serve as a readiness gate.

**The trap is worse than the absence.** `spa.py:82-94` answers every unreserved path with the HTML
shell and HTTP 200, and `RESERVED` is `("api", "ws", "vendor", "docs", "redoc", "openapi.json")`
(`spa.py:29`), matched on the first path segment only. So **a probe configured against `/healthz`
or `/readyz` returns 200 HTML unconditionally** — a load balancer would report the instance healthy
with the API completely broken.

Two endpoints, deliberately under `/api/` so the existing reservation covers them and `spa.py` needs
no change:

- **`GET /api/healthz` — liveness.** Process up, event loop responsive, and **nothing else**. It must
  not touch the database or any upstream: a liveness probe that fails when Yahoo is down converts a
  data outage into a restart loop.
- **`GET /api/readyz` — readiness.** Database reachable, schema at the expected migration version,
  and the SPA shell present. **Not data freshness.**

That last exclusion is the load-bearing decision. A cold sweep of 1,513 tickers measures ~216 s
(`config.py:1603-1608`) and `RUNBOOK.md:89-90` says a cold terminal "looks broken for the first
several minutes, and fills over the first hour." **Gate readiness on quote coverage and the container
never becomes ready before the platform kills it.** Data freshness is an alert (§5), not a probe. Use
a startup probe with a window above the *measured* cold start, which is the same discipline as
CLAUDE.md §3.4's rule about timeouts sitting above measured cost — a rule this repo has already
broken twice by guessing.

### B6 · No container image, and nothing to build one from (2 d)

> **Superseded by the O4 deployment work (`Dockerfile`, `docker-compose.yml`, `deploy.yml`) and
> by CD3 (`docs/plans/CONFIG-HARDENING-PLAN.md`).** The list below was true against `00958c1`
> and is not true of the tree anymore: `Dockerfile`, `.dockerignore` and `docker-compose.yml`
> all exist now. `vercel.json` briefly was **not** absent either — `21a4f3b` added it after this
> was written, describing a serverless split this single-process application cannot run and
> contradicting the owner-confirmed Hostinger VPS decision (register `PLAT1`); CD3 deleted it
> once confirmed no live Vercel project pointed at this repo. Kept here as history rather than
> rewritten, since the two-stage build design a few paragraphs down is still the reasoning
> `Dockerfile` actually followed.

Verified absent at `00958c1`: `Dockerfile`, `.dockerignore`, `docker-compose*`, `Procfile`,
`fly.toml`, `render.yaml`, `railway.json`, `vercel.json`, `netlify.toml`, `app.yaml`,
`wrangler.toml`, any Helm chart, any `k8s/`, any `*.tf`, any ansible playbook, any systemd unit, any
`Makefile`, `.nvmrc`, `.python-version`, `pyproject.toml`, and any entrypoint script. The deploy
procedure is prose at `RUNBOOK.md:448-507` with Windows-venv paths in it and no rollback step.

**One genuinely helpful property, verified:** the frontend needs **no build-time environment
variables**. The only `process.env` in the frontend is the dev-proxy target
(`vite.config.ts:3`), there are zero `import.meta.env` uses in `src/`, and every API call is
path-relative against the same origin (`repositories/api-client.ts`). So **one image is valid in
every environment** — build once, promote the same artefact. That is unusual and it simplifies the
pipeline considerably.

Two-stage build:

```
Stage 1  node:22 (pinned by digest)
         cd zentinel-ai && npm ci && npm run build   ->  dist/client
Stage 2  python:3.13-slim (pinned by digest)
         pip install -r requirements.txt
         COPY server/  static/vendor/  docs/  + dist/client from stage 1
         non-root user, no .env in the image
         CMD uvicorn server.main:app --host 0.0.0.0 --port $PORT --workers 1 --proxy-headers
```

Five specifics that will otherwise be found the hard way:

1. **`static/vendor/` is not optional.** `main.py:394` mounts it with `StaticFiles(directory=...)`
   **unguarded** — unlike the SPA mount, which checks and degrades (`spa.py:72-74`). A missing
   `static/vendor` raises at import and the app does not start. Both files are committed
   (`olm.js`, `olm.wasm`), so this is purely a "do not let `.dockerignore` eat it" problem.
2. **`docs/` must ship** (B2) or `docs_index` has an empty corpus.
3. **`.dockerignore` must exclude `.venv`, `node_modules`, `*.db`, `.env`, `dist`.** A stray `.env`
   or a copied `zlcg.db` baked into an image is a credential leak into every registry that image
   reaches — and `zlcg.db` is 53 KB, small enough to be copied without anyone noticing the layer
   grow.
4. **Pin base images by digest**, matching the SHA-pinning discipline CI already applies to actions.
   Also add `.python-version` / `runtime.txt`: nothing in the repo declares a Python version today,
   though `X | None` syntax requires ≥3.10 and CI tests 3.10 and 3.13.
5. ~~Two lockfiles coexist — `zentinel-ai/bun.lock` (169 KB) and `package-lock.json` (343 KB),
   plus `bunfig.toml`. Delete `bun.lock` or the image build is one careless `bun install` away
   from a different dependency tree.~~ **Done.** `bun.lock` was deleted in `5384545`, and
   `bunfig.toml` in CD4 (`docs/plans/CONFIG-HARDENING-PLAN.md`, register `IMG7`). Only
   `package-lock.json` remains. CI uses npm, and `run-dev.sh:2-16` hard-requires node because
   bun's `net.Socket` shim lacks `destroySoon()`.

**Do not deploy the Cloudflare target.** `package.json:9` has `build:cloudflare` and
`src/server.ts:45-59` is a Workers-shaped fetch handler, but there is no `wrangler.toml`, and
`RUNBOOK.md:456-459` says explicitly not to: every frontend call is path-relative, so a worker
without the backend behind it 404s everything.

### B7 · `--workers 1` has to be enforced, and so does one replica (0.5 d)

`RUNBOOK.md:480-491` explains why `--workers 1` is architecturally mandatory: a download token
minted on worker A and redeemed on worker B is a random 404, background sweeps duplicate and double
the outbound request rate, and the caches disagree.

Baking `--workers 1` into `CMD` handles workers. **It does not handle replicas, and that is the
more likely incident.** Two containers fail exactly the same way as two workers, and most platforms
default to an autoscaler or a minimum of two instances for zero-downtime rollouts. So:

- Pin `min = max = 1` in whatever deployment config is chosen, with a comment pointing at
  `RUNBOOK.md:480`.
- **Do not expose a `WORKERS` environment variable.** An env var that must never be changed is an
  invitation.
- Accept that this means **restart-with-downtime rollouts** until O1 is fixed. A few seconds of
  downtime is honest; a rolling deploy across two instances silently corrupts downloads.

---

## 3. Tier 2 — release engineering (2 d)

Nothing exists: zero git tags, zero GitHub releases, no `version` field in
`zentinel-ai/package.json` (the name is still the scaffold default `"tanstack_start_ts"`), no
`__version__` in `server/`, no `pyproject.toml`, no CHANGELOG, and no retained build artefact — the
`frontend` CI job builds `dist/client`, asserts it exists, and discards it.

Consequence: there is no way to say what is deployed, diff two deployments, or return to a
known-good build.

1. **The image is the artefact and its tag is the version.** Tag every image with the commit SHA and
   push to a registry from CI on `main`. No new file needs to stay in sync with anything.
2. **Bake identity in at build time** — `GIT_SHA` and `APP_VERSION` as build args → environment
   variables → returned by `/api/healthz` (B5). "What is running?" becomes one HTTP request.
3. **Human-readable releases on top:** annotated git tags, a CHANGELOG, a GitHub release per tag.
4. **Rollback is redeploying a previous image tag** — but **migrations are the thing that does not
   roll back.** CLAUDE.md §3.6 and `RUNBOOK.md:353` already require append-only migrations; the
   deployment consequence is that **every migration must be backward-compatible with the previous
   release**, because rolling code back onto a newer schema has to keep working. Expand-then-contract
   across two releases, never a rename in one.
5. Add `actions/upload-artifact` for the frontend build so a failed image build is still diagnosable.

---

## 4. Tier 2 — observability (4 d)

`server/main.py:23` is `logging.basicConfig(level=logging.INFO)` and that is the entirety of it:
no format string, no timestamps, no request IDs, no JSON, no shipping, no metrics, no tracing. There
is **no middleware in the app at all** (`add_middleware`: 0 occurrences) — so there is no access log
and no way to correlate a user's report with a log line.

Cheap, because the groundwork is there:

1. **Structured JSON logs via `dictConfig`.** The named-logger hierarchy already exists and is used
   consistently — `zlcg.main`, `zlcg.db`, `zlcg.sec`, `zlcg.stream`, `zlcg.stream.ws`,
   `zlcg.messages`, `zlcg.llm.budget`, `zlcg.puc`, `zlcg.ferc.form1`. Nothing consumes it. A JSON
   formatter and per-logger levels turn that into filterable telemetry for a day's work.
2. **A request-ID middleware.** This would be the app's first middleware — combine it with the
   body-size middleware that finding D7 needs, so the pattern is introduced once.
3. **Replace the dead error hook.** `zentinel-ai/src/lib/lovable-error-reporting.ts:23` calls
   `window.__lovableEvents?.captureException?.()`; **nothing in the repo ever assigns
   `__lovableEvents`**, so every optional chain short-circuits and the call is a no-op. Its one
   caller is the TanStack root error boundary (`__root.tsx:44`), so **every React root-level crash
   in production is reported to nothing.** Point it at a real sink or delete it — a hook that
   silently discards is worse than no hook, because it reads as coverage.
4. **Metrics.** `stream_client.stats()` is already the right shape; add cache coverage, sweep
   duration and LLM budget consumption, and expose them.
5. **Alert on data staleness, not on probe failure** (B5). The `X-As-Of` response header already
   exists on `feed`, `news` and `universe` as the established freshness pattern; `RUNBOOK.md:153`
   names it as the real ingestion-health check.

One shutdown gap to close while in here: `main.py:366-369` cancels and gathers everything in
`tasks`, but the RAG build task at `main.py:320` is created with its return value **discarded** — it
is never appended to `tasks` and holds no reference, so it escapes cancellation and is subject to GC.
Cancelling it would not help anyway (`asyncio.to_thread` cannot interrupt its thread), so the honest
fix is to track it and wait for it with a timeout. In-flight WebSockets are also never closed — the
registries are only discarded from — so clients learn about a deploy when TCP drops, up to
`HEARTBEAT_TIMEOUT_SEC = 40.0` later (`routers/stream.py:28`).

---

## 5. Tier 2 — the production toggles (2 d)

Four things that are correct defaults for development and wrong for a deployment:

1. **`/docs`, `/redoc` and `/openapi.json` are public** (finding **A11**). `main.py:372` is a bare
   `FastAPI(title=..., lifespan=...)` with no `docs_url`/`redoc_url`/`openapi_url` override, and
   `spa.py:29` reserves those paths so they resolve to FastAPI's own handlers. Disable them when
   `ZLCG_ENV == "production"`.
2. **`SESSION_COOKIE_SECURE`** → `true` behind TLS (B1).
3. **Security headers middleware** — CSP, HSTS, `X-Content-Type-Options`, `frame-ancestors`,
   `Referrer-Policy` (finding **A7**). Verified: **zero** occurrences of `Content-Security-Policy`
   anywhere in the repo. This is also a prerequisite for the D2 work in
   [DATA-PROTECTION-SUPABASE.md](DATA-PROTECTION-SUPABASE.md), so the two should land together.
4. **Self-host the two fonts** (finding **U7**). `__root.tsx:102-107` still preconnects to
   `fonts.googleapis.com`/`fonts.gstatic.com` and loads Inter + JetBrains Mono from Google on every
   cold load. It is a third-party request on every visit, a privacy-policy line item, and a
   complication for the CSP in item 3 — which is the practical reason to do it now rather than
   filing it as polish.

**Egress allowlisting**, if the host restricts it. The server calls: `*.finance.yahoo.com` over
HTTPS **and WSS** (`streamer.finance.yahoo.com`, 17 concurrent shards at `STREAM_SHARD_SIZE=90`),
`data.sec.gov`, `www.sec.gov`, `api.data.ferc.gov`, `api.eia.gov`, `fred.stlouisfed.org`,
`openrouter.ai`, `api.voyageai.com`, and five RSS hosts (`config.py:1813-1819`).

Two notes on that list. The Yahoo hosts are **inside `yfinance`**, not config constants, so they
cannot be repointed or proxied without patching the library. And the outbound **WebSocket** is the
one most likely to be blocked by a proxy that only permits HTTP CONNECT — in which case
`stream_client.py:62-87` reconnects forever with a 60 s cap, logging a warning per shard
indefinitely, ×17, while everything else degrades quietly. Almost nothing surfaces an upstream
failure as a status: `_loop` swallows per-cycle exceptions (`main.py:270-274`), as do
`sec_client._get` and `refresh_econ`. **The app boots and serves an empty grid forever with no signal
that anything is wrong**, which is exactly what §4 item 5 exists to fix.

---

## 6. Sequencing

```
  B1 config env-driven ──┬─► B6 container image ──► CI build+push ──► deploy job ──► §3 release eng
  B2 data dir paths    ──┤        (needs B1..B5)
  B3 host/port + proxy ──┤
  B4 no abort on boot  ──┤
  B5 healthz + readyz  ──┘
                                                   §4 observability  ─┐  parallel with the
                                                   §5 prod toggles   ─┘  pipeline work

  Supabase / D1  ─────────────────────────────────► precedes B2's "ephemeral disk is fine"
  S1 branch protection ───────────────────────────► gates nothing technically, invalidates every gate
```

**Hard constraints, as distinct from preferences:**

- **B1 through B5 all precede B6.** An image built before the app can take a port, a data directory
  and a health check from its environment is an image you immediately rebuild.
- **The Supabase migration precedes treating the disk as ephemeral** (B2). Until `zlcg.db` is off
  the local filesystem, a container restart can destroy every account and all E2EE key material.
  This is the one place the two plans genuinely interlock.
- **B4 before the first automated deploy**, not after. The failure mode only appears once something
  restarts the process for you, so it will first be observed in production.
- **§5 item 3 (CSP) and D2 share a prerequisite** and should land together.
- **S1 is not a technical dependency and it invalidates everything anyway.** Four blocking CI gates
  cannot block a merge, so nothing added here is enforced either. Worth settling in the same
  conversation as the Supabase plan tier, since both are billing decisions.

**Rough total: 3 weeks** for tiers 1 and 2 — about a week of application changes (B1–B5), half a week
of image and pipeline (B6), and a week and a half of observability, release engineering and
production toggles. Tier 3 (O1) is a separate ~2-week project.

---

## 7. Explicitly out of scope

- **O1 — moving shared state out of process.** Backlog 3.1, ~2 weeks. Required for horizontal
  scaling, HA and zero-downtime rollouts; **not** required to deploy. §0 and B7.
- **The Cloudflare / edge target.** Half-built (`src/server.ts`, `build:cloudflare`) and documented
  as not deployable standalone (`RUNBOOK.md:456-459`).
- **Moving `ferc.db` to Postgres.** Would destroy the `sqlite3.set_authorizer` sandbox that
  `ferc_sql.py:31-50` uses for model-generated SQL — the strongest security code in the repo.
  Reasoned out in [DATA-PROTECTION-SUPABASE.md](DATA-PROTECTION-SUPABASE.md) §2.1.
- **mypy, and hashed Linux lockfiles.** Both declined with written reasoning in
  `CI-HARDENING-PLAN.md:101-106`. Nothing here changes that.
- **Multi-region, CDN, autoscaling.** All downstream of O1.

---

## 8. Verification

1. **`docker build` succeeds from a clean checkout** with no `.venv`, no `node_modules` and no
   `dist/` — which is the state of a fresh clone, and is the state of this worktree right now
   (`zentinel-ai/dist` does not exist, so `spa.mount()` returns `False` and `/` serves the JSON
   stub at `main.py:403-408`).
2. **The container starts with no `.env` present**, taking every setting from the environment, and
   `GET /api/readyz` returns 200 while `GET /api/universe` is still empty. That is the specific
   behaviour B5 exists to produce.
3. **Kill SEC egress and restart.** The container must still reach ready. This is B4's regression
   test and it fails today.
4. **Probe negative test:** `GET /api/readyz` with the database unreachable must return non-200 —
   and `GET /healthz` (no `/api` prefix) must **not** return 200 HTML, which is the trap in B5.
5. **`pytest -q` still passes** with the config changes, including `tests/test_auth_session.py`'s
   cookie-flag assertions, which are the ones B1 touches.
6. **Deploy, then roll back to the previous image tag**, and confirm the rolled-back code runs
   against the newer schema (§3 item 4).
7. **Confirm replicas are pinned to 1** and that scaling to 2 is not merely undocumented but
   configured against. Then verify the failure honestly: scale to 2 in a scratch environment,
   generate a modeling download, and observe the intermittent 404 that `RUNBOOK.md:480-491`
   predicts — so the constraint is a measured fact in this repo, not inherited prose.
8. **Grep the built image for secrets** — no `.env`, no `*.db`, no `.git`.

---

## 9. Decisions needed from a human

1. **Where does it run?** The choice is mostly about the persistent volume (B2) and whether replicas
   can be pinned to 1 (B7). A single small instance with one attached disk is sufficient and cheap;
   any platform whose zero-downtime story requires two instances is actively wrong for this app
   until O1 is fixed.
2. **Persistent volume, or rebuild the four caches on every deploy?** After Supabase this is a
   cold-start cost question — `ferc.db` is 62 MB behind an ingestion pipeline and `rag.db` costs
   embeddings API calls. Recommendation: **a volume**, because a deploy that costs an hour of
   degraded data discourages deploying.
3. **`SEC_USER_AGENT` contact address** (B1). SEC requires a real monitored contact and 403s
   without one, so this is "who receives the complaint", not a config move. Same question the
   data-protection plan raises for D4.
4. **`ZLCG_ENV=production` semantics.** Recommendation: it turns off `/docs`, turns on the Secure
   cookie, and enables the security headers — and nothing else, so there is exactly one switch to
   reason about rather than a matrix.
5. **Branch protection (S1).** Still a billing decision, still gating nothing technically, still
   the reason every gate in CI and every constraint in this document is advisory. Worth deciding
   alongside the Supabase plan tier.
