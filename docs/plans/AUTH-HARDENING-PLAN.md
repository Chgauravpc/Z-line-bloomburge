# Authentication & Authorization Hardening — Implementation Plan

**Save this file as `docs/plans/AUTH-HARDENING-PLAN.md`.** The directory does not exist yet; create it. It must not go in `docs/` directly — `server/docs_index.py` globs `docs/*.md` non-recursively into the AI console's retrieval corpus, and a new top-level doc there has previously shifted ranking and broken `tests/test_docs_search.py`. (`docs/CI-HARDENING-PLAN.md` is already misfiled at top level. Leave it; it is indexed and the suite is green around it. Moving it is a separate change with its own ranking risk.)

Audited against `HEAD 7934ce4` on `ci/hardening-and-security-scanning`. Every claim below was checked by reading the code or executing it, not inferred from the audit document. Where I measured something, the measurement is stated.

> **A9's session layer is superseded — read this before implementing anything in it (AUTH12/AUTH8, 2026-08-12).** This document is a historical record of a plan that shipped, kept unedited for that reason. But **A9's own mechanism no longer exists**: AUTH12 handed session lifetime to Supabase Auth and deleted `create_session`, `user_for_token`, `delete_sessions_for_user` and the `sessions`-row lookup they shared, and AUTH8 then removed the settings that outlived them (`SESSION_IDLE_TIMEOUT_DAYS`, `SESSION_TOUCH_INTERVAL_SEC`, `SESSION_TTL_DAYS`). Everything below about `last_seen_at`, the throttled touch and the idle-expiry sweep describes code that is gone. Revocation is now `users.tokens_valid_after` plus `pending_signout_at` — see `server/auth.py` and docs/ARCHITECTURE.md §9. The rest of the plan (A1–A8, A10, A11, D5, D8, O2, O6, O8) still describes live code.

---

## 0. How to use this document

This plan remediates findings **A1–A11** from `docs/INDUSTRY-READINESS.md`, and folds in **D5**, **D8**, **O2**, **O6** and **O8** because they share implementation surface. **A12 is already fixed and O5 is already fixed** — do not reintroduce work for either.

Phases are ordered so that no phase depends on a later one. Work them in order. Each phase ends with a **Tests** block naming the exact files to add or change, and each phase must leave `.venv/Scripts/python.exe -m pytest -q` green before you start the next. Phase 3 is the one that breaks existing tests; §9 lists them by name so it does not surprise you mid-implementation.

Two things to keep in front of you throughout:

- **`server/config.py` currently reads zero environment variables.** Every one of its ~1800 lines is a hardcoded constant. There is no `os.environ` in it at all (grepped). "Make it env-overridable" therefore means introducing the mechanism, which is Phase 0 and is a prerequisite for the free-to-paid work in §6.
- **Tests build their own mini-apps.** Every `TestClient` in `tests/` does `app = FastAPI(); app.include_router(x.router)`. **Nothing in `tests/` imports `server.main`** (grepped). That is why applying auth at `include_router` in `server/main.py` breaks almost nothing — and also why the new authorization suite must import `server.main.app`, or it will pin nothing. I verified `from server.main import app` works from a test (11.1s import, 26 routes, and `TestClient(app)` without a `with` block does **not** run `lifespan`, so no background sweeps start).

---

## 1. Decision: no Supabase. Hand-roll on SQLite, with a written trigger for revisiting.

**The call: option (b), plus a documented adoption trigger. Do not add Supabase, Postgres, or any external identity service in this plan — not even the narrow "email delivery only" variant of option (c).**

The reason is not architectural purity, it is that Supabase does not solve the findings. Walk A1–A11 and ask which ones an identity provider fixes. A1 is router dependencies in `server/main.py`. A2 is a per-user counter around `llm.run_tools`. A3 is binding a `TTLStore` token to an owner. A4 is one column and a `require_admin` dependency. A6 is a limiter on five routes. A7 is a middleware. A10 is an append table. A11 is two constructor kwargs. **Every one of those is local enforcement code that Supabase would leave exactly as it is.** The subset Supabase genuinely gives you for free — email verification, password reset with expiring tokens, MFA/TOTP, refresh-token rotation, SSO — is precisely the subset that is a deferred non-goal for a pre-launch product with no customers and no sending domain (§11).

The strongest argument for adopting it was email verification (A5). That argument dissolves once A5 is answered the way this plan answers it: **registration closes behind invite codes** (`ZLCG_REGISTRATION_MODE=invite`, default). An invite code you minted for a named person is a stronger admission control than a verified email address, and it needs no SMTP, no sending domain, no deliverability work, and no third-party account. With registration closed, there is nothing left in this plan that wants an email pipeline.

Against adoption, three concrete costs. First, the join key. `identity_keys`, `one_time_keys` and `messages` all reference `users.id` as an `INTEGER`, and the Olm E2EE flow in `zentinel-ai/src/components/messaging/` and `server/routers/keys.py` is built on it. Moving `users` to Postgres means either a cross-database join that SQLite cannot do, or rewriting the key across four tables in the one database this repo documents as unrebuildable ("`zlcg.db` holds password hashes and Olm identity keys, and losing it loses every account" — `server/db.py:3-7`). That is the single highest-risk change available, for zero movement on any audit finding. Second, latency. `auth.user_for_token` runs once per authenticated request; after A1 that is *every* request, including the polling that feeds the grid. Today it is an in-process SQLite read. Against Supabase it becomes a network round trip on the hot path, in a codebase whose §3.4 rule is that timeouts sit above *measured* cost — and there is no measurement for a service that does not exist yet. Third, `--workers 1` and one event loop is a stated design invariant (`docs/RUNBOOK.md` §9, "`--workers 1` is not a placeholder"); the horizontal-scale problem that makes a shared session store necessary does not exist here yet.

**Do not add a speculative `users.external_id` column now.** It is tempting — one nullable column would give a future Supabase UUID a home — but this repo has a written rule about exactly that mistake. `role="debt"` sat in `schema.ROLES` for six months as a declared-and-unread field, and CLAUDE.md §5.3 calls it "a promise to a caller that nothing keeps." The migration ladder is append-only and adding a column later is one string in `MIGRATIONS`; there is no cost to waiting and a real cost to shipping a field nothing reads.

### Adoption trigger — revisit when any one of these becomes true

| Trigger | Why it changes the answer |
|---|---|
| Self-serve registration by external customers | Invite codes stop scaling; email verification becomes mandatory, and hand-rolled verification/reset is the classic place to reintroduce the vulnerabilities this audit exists to catch |
| MFA required by a customer or contract | TOTP enrolment, recovery codes and rate-limited verification are a genuinely large surface to build well |
| SSO/SAML/SCIM asked for by a buyer | Not worth building at any team size |
| More than one uvicorn worker or more than one host | Sessions, rate-limit counters and the LLM budget all become cross-process problems; a shared Postgres is the natural answer |
| Password reset by email becomes a support burden | Today it is `python -m server.admin_cli reset-password <user>` for a handful of known people |

At that point, what moves is **`users` + `sessions` only**, and the migration is: add `users.external_id TEXT UNIQUE` (a new ladder entry), backfill it by creating one Supabase user per existing row, keep `users.id` as the local integer PK so `identity_keys`/`one_time_keys`/`messages`/`user_profiles` are untouched, and reduce `user_for_token` to "verify the Supabase JWT, look up the local row by `external_id`." What never moves: FERC/EIA/PUC/RAG databases (caches with an upstream), the quote cache, Olm ciphertext and key material (moving E2EE ciphertext to a third party is a downgrade in the one place this product has a real confidentiality story), and the modeling upload/workbook stores (`server/modeling/store.py` documents why they are deliberately not persisted at all).

Write this table into `docs/ARCHITECTURE.md` §9 as part of Phase 7, so the decision is revisitable rather than forgotten.

---

## 2. Findings the audit missed — read before you start

These were found while verifying the audit and they change the work.

**There are FOUR LLM-spending entry points, not two.** The audit's A2 names `/api/copilot` and `/api/model/chat`. It misses both of these:

- `POST /api/analysis/{ticker}/ask` (`server/routers/analysis.py:263`) — **no auth dependency at all**, not even the optional one, and it calls `llm.run_tools(messages, TOOL_SCHEMAS, TOOL_FNS)` at `:297` and `llm_budget.soft_limit_reached()` at `:269`.
- `GET /api/analysis/{ticker}` (`:239`) — also no auth dependency, and it spends budget indirectly: `_build_report` (`:177`) calls `_narrate` (`:117`), which is "one metered LLM request" and checks `llm_budget.soft_limit_reached()` at `:124`.

So an unauthenticated caller can exhaust the day's 50 requests through a route the audit never looked at. All four sites must be converted in Phase 4.

**`_narrate`'s output is cached per ticker.** `analysis_store.reports` (`KeyedTTLStore`, bounded, oldest-first eviction) holds the finished report including the narrative, so the *first* requester of a ticker pays for the narration and everyone after reads it free. Per-user accounting for the analyser is therefore approximate by construction. That is acceptable and must be stated in the code comment rather than papered over.

**The frontend already gates the entire terminal behind login.** `zentinel-ai/src/routes/__root.tsx:136` wraps the whole shell in `<LoginGate>`, which renders a "Terminal Access Required" screen until `GET /api/auth/me` returns a username (`zentinel-ai/src/components/login-gate.tsx:6-14`, `zentinel-ai/src/lib/session-auth.ts`). **This is the single most important fact for A1**: enforcing auth server-side on the data routers is a no-op for every real user, because no panel ever fetches before login. A1 is not a product change, it is the server finally enforcing what the client already assumes. It also means CLAUDE.md §6.2's "Everything except MSG works logged-out today" was already only true of the *API*, never of the product.

**The built SPA shell contains exactly one inline `<script>`** — 607 bytes, TanStack Start's `self.$_TSR` stream barrier, `id="$tsr-stream-barrier"` — and **loads Google Fonts from two external hosts** (`fonts.googleapis.com`, `fonts.gstatic.com`). Measured by parsing `zentinel-ai/dist/client/_shell.html`. There are zero `<style>` tags and zero `style=` attributes in it. This determines the CSP in §8 and is why the CSP ships report-only first.

**`/vendor/olm.wasm` means CSP needs `'wasm-unsafe-eval'`.** `static/vendor/` contains `olm.js` and `olm.wasm`; instantiating WebAssembly is blocked by `script-src` without `'wasm-unsafe-eval'`. A CSP that omits it will break the MSG tab and nothing else, which is the hardest kind of breakage to notice.

**`spa.RESERVED` already lists `docs`, `redoc`, `openapi.json`.** Turning the docs off must not remove those entries: they exist so the SPA catch-all does not answer `/docs` with the HTML shell and a 200. With the docs disabled, reserved means a clean 404, which is the correct answer.

**`GET /openapi.json`, `GET /docs` and `GET /api/universe` all return 200 to an anonymous caller right now.** Executed against `server.main.app`, not assumed.

---

## 3. Schema changes

### 3.1 Migration 3 — append to `server/db.py`

Add one new migration string. **Do not touch `_BASELINE` or `_PROFILES`.** Append `_AUTH_HARDENING` to the module and add it to `MIGRATIONS`:

```python
MIGRATIONS = [
    _BASELINE,
    _PROFILES,
    _AUTH_HARDENING,
]
```

The migration, verbatim:

```python
# Append only. Migration N moves the schema from user_version N-1 to N.
_AUTH_HARDENING = """
-- Authorization, session forensics, an audit trail, registration control and counters.
--
-- Plain ALTER/CREATE, following _PROFILES rather than _BASELINE: _BASELINE uses
-- IF NOT EXISTS because it had to absorb databases that already had the tables. None of
-- what follows has ever existed anywhere, so if it is somehow already present something is
-- wrong and erroring is the honest response.

-- `app_role`, deliberately NOT `role`. `user_profiles.role` already exists and means a
-- personalisation persona ("analyst", "trader") that selects prompt text -- it is not and
-- must never become an authorization decision. Two columns named `role` in one database,
-- one load-bearing for security and one not, is a confusion waiting to be exploited.
-- Values: 'user' | 'admin'. Everyone existing becomes 'user' via the DEFAULT, which means
-- no admin exists after this migration -- see server/admin_cli.py.
ALTER TABLE users ADD COLUMN app_role TEXT NOT NULL DEFAULT 'user';

-- Deactivation without deletion (A8's half that needs no email). Enforced in
-- auth.user_for_token and auth router login(), so flipping this to 0 both refuses new
-- logins and kills live sessions on their next request.
ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1;

-- Session forensics (A9). Nullable: rows created before this migration have no IP or
-- user-agent and inventing one would be worse than an honest NULL.
ALTER TABLE sessions ADD COLUMN ip TEXT;
ALTER TABLE sessions ADD COLUMN user_agent TEXT;
ALTER TABLE sessions ADD COLUMN last_seen_at TEXT;

-- Carry existing rows over: a session that has never been touched is treated as last seen
-- when it was created, which is the only defensible reading and keeps the idle-timeout
-- check from firing on every pre-migration session at once.
UPDATE sessions SET last_seen_at = created_at WHERE last_seen_at IS NULL;

-- delete_sessions_for_user and sweep_expired_sessions both scan on these.
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);

-- The audit trail (A10). Append-only in practice; pruned by age, never updated.
--
-- `username` is stored alongside `user_id` on purpose: a failed login against a username
-- that does not exist has no user_id, and that is exactly the event worth counting. It is
-- also what survives if the user row is ever deleted.
--
-- What must NEVER be written here: passwords, password hashes, session tokens, invite
-- codes, and message ciphertext. A message event records sender, recipient and message id
-- and stops there -- the server cannot read the ciphertext and an audit log is not the
-- place to start keeping a copy of it.
CREATE TABLE auth_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         TEXT NOT NULL,
    event      TEXT NOT NULL,
    user_id    INTEGER REFERENCES users(id),
    username   TEXT,
    ip         TEXT,
    user_agent TEXT,
    detail     TEXT
);
CREATE INDEX idx_auth_events_at ON auth_events(at);
CREATE INDEX idx_auth_events_user_at ON auth_events(user_id, at);
CREATE INDEX idx_auth_events_username_at ON auth_events(username, at);

-- Closed registration (A5). A code is a row: it can expire, it can be multi-use, and it
-- carries a note so the person who minted it remembers who it was for.
CREATE TABLE invite_codes (
    code       TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id),
    expires_at TEXT,
    max_uses   INTEGER NOT NULL DEFAULT 1,
    used_count INTEGER NOT NULL DEFAULT 0,
    note       TEXT
);

-- One table for two jobs: rate-limit windows (A6) and the per-user daily LLM budget (A2).
-- Both are "count events against a key inside a window", so they get one implementation
-- (server/ratelimit.py) rather than two that can drift.
--
-- SQLite rather than a process dict, for the reason cache.py's TTLCache warns about: the
-- key set here is user- and IP-derived, so an in-process dict is unbounded by construction.
-- It is also why a restart must not clear a lockout. Bounded by ratelimit.prune(), which
-- the housekeeping loop calls -- a table that only grows is the same bug one layer down.
CREATE TABLE usage_counters (
    bucket        TEXT PRIMARY KEY,
    window_start  TEXT NOT NULL,
    count         INTEGER NOT NULL,
    blocked_until TEXT,
    updated_at    TEXT NOT NULL
);
CREATE INDEX idx_usage_counters_updated ON usage_counters(updated_at);
"""
```

### 3.2 Data carry-over for existing rows — there is no separate script, and that is the point

Everything an existing `zlcg.db` needs is inside the migration string above:

- `users.app_role` → `'user'` for every existing row via the column DEFAULT. **Nobody becomes admin.**
- `users.is_active` → `1` for every existing row via the DEFAULT, so no live account is locked out by the migration.
- `sessions.last_seen_at` → backfilled from `created_at` by the `UPDATE` statement, which runs in the same `executescript` as the `ALTER`s and therefore in the same migration step. Every existing session keeps working.
- `invite_codes`, `auth_events`, `usage_counters` start empty, which is their correct initial state.

**Bootstrapping the first admin** is the one thing a migration cannot do, and it needs a real answer because A11's docs gate and the whole `/api/admin/*` surface are admin-only. Two doors, both in this plan:

1. **Virgin-database rule** (Phase 6, in `register()`): if `SELECT COUNT(*) FROM users` is 0, registration is permitted with no invite code regardless of `REGISTRATION_MODE`, and that user is created with `app_role='admin'`. Logged to `auth_events` as `bootstrap_admin`. This can only ever fire once per database and is what makes a fresh clone usable.
2. **`server/admin_cli.py`** (Phase 1, so an admin can exist as soon as the column does): `python -m server.admin_cli grant-admin <username>`, `revoke-admin <username>`, `mint-invite [--uses N] [--days N] [--note TEXT]`, `reset-password <username>`, `deactivate <username>`. Direct SQLite writes against `db.DB_PATH`, every action written to `auth_events` with `event='admin_cli'`. This is the door for an existing deployment, where the users table is not empty.

Back up `zlcg.db` before running migration 3 on anything real. It is the one file here that cannot be rebuilt (`server/db.py:3`, CLAUDE.md §6.7).

---

## 4. Inventory of new and changed files

New:

| File | Purpose |
|---|---|
| `server/ratelimit.py` | Window counters on `usage_counters`; `client_ip()`; used by A2 and A6 |
| `server/audit.py` | `record()` / `recent()` / `prune()` on `auth_events`; never raises |
| `server/middleware.py` | `SecurityHeadersMiddleware` (plain ASGI) + `shell_script_hashes()` |
| `server/admin_cli.py` | `python -m server.admin_cli` — bootstrap and break-glass admin operations |
| `server/routers/admin.py` | `/api/admin/invites`, `/api/admin/audit`, `/api/admin/users/{username}/role` |
| `tests/test_config_env.py` | Phase 0 |
| `tests/test_security_headers.py` | Phase 2 |
| `tests/test_auth_authorization.py` | Phase 3 — the O8 matrix, the centrepiece |
| `tests/test_llm_budget_per_user.py` | Phase 4 |
| `tests/test_model_artifact_ownership.py` | Phase 5 |
| `tests/test_registration_gate.py` | Phase 6 |
| `tests/test_login_lockout.py` | Phase 6 |
| `tests/test_ratelimit.py` | Phase 6 |
| `tests/test_session_lifecycle.py` | Phase 7 |
| `tests/test_admin_surface.py` | Phase 7 |
| `tests/test_user_directory.py` | Phase 7 |

Changed: `server/config.py`, `server/db.py`, `server/auth.py`, `server/llm.py`, `server/llm_budget.py`, `server/main.py`, `server/modeling/store.py`, `server/routers/auth.py`, `server/routers/analysis.py`, `server/routers/copilot.py`, `server/routers/model_copilot.py`, `server/routers/keys.py`, `server/routers/messages.py`, `server/routers/stream.py`, `.env.example`, `docs/RUNBOOK.md`, `docs/ARCHITECTURE.md`, `CLAUDE.md`, `zentinel-ai/src/lib/repositories/messages-repository.ts` and the MSG contact-list component that calls it, `tests/test_auth_session.py`, `tests/test_llm_budget.py`, `tests/test_db_migrations.py`.

---

## 5. Phases

### Phase 0 — env-driven config and SQLite durability. Zero behaviour change.

Nothing else can be configured per-deployment until this lands, and A1's per-request session read plus the new counter writes make WAL a prerequisite rather than an opportunistic extra (O6).

- [ ] **`server/config.py`** — add at the very top of the file, above `UNIVERSE`:

```python
import os

# The only environment reads in this file. Everything else here is a constant, and that is
# deliberate: a value that can differ between two deployments is a value that can differ
# between a bug report and a reproduction. These are the exceptions -- deployment-shaped
# settings (which model, what quota, is there TLS) that must change without a code change.
#
# Read at IMPORT, not at call time, unlike the API keys in llm.py and ferc_client.py. That
# is a real difference and RUNBOOK section 1 must say so: nothing loads .env for you, so an
# env var set after uvicorn started has no effect until a restart.
_TRUE = {"1", "true", "yes", "on"}


def _env_str(name: str, default: str) -> str:
    raw = os.environ.get(name)
    return raw.strip() if raw and raw.strip() else default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        # Loud, not silent. A typo'd quota that quietly reverts to the default is how a
        # deployment ends up with a limit nobody chose.
        raise RuntimeError(f"{name}={raw!r} is not an integer")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    return raw in _TRUE if raw else default
```

- [ ] Convert exactly these existing constants to env-driven, keeping today's values as the defaults so this phase is provably behaviour-preserving:

```python
LLM_MODEL = _env_str("ZLCG_LLM_MODEL", "openai/gpt-oss-20b:free")
LLM_MODEL_FALLBACK = _env_str("ZLCG_LLM_MODEL_FALLBACK", "nvidia/nemotron-3-super-120b-a12b:free")
LLM_MAX_TOKENS = _env_int("ZLCG_LLM_MAX_TOKENS", 4000)
LLM_DAILY_REQUEST_BUDGET = _env_int("ZLCG_LLM_DAILY_REQUEST_BUDGET", 50)
SESSION_COOKIE_SECURE = _env_bool("ZLCG_SESSION_COOKIE_SECURE", False)
```

- [ ] Add these new constants (all consumed in later phases; each one lands in the phase that reads it — add the whole block now so there is one place to read the security posture from):

```python
# --- Sessions (A9) ---------------------------------------------------------------------
# SESSION_TTL_DAYS stays in auth.py where it already lives (30).
SESSION_IDLE_TIMEOUT_DAYS = _env_int("ZLCG_SESSION_IDLE_TIMEOUT_DAYS", 7)
# A write per request would be a write per grid poll. 300s means a live session is touched
# at most twelve times an hour, which is far below the idle timeout's resolution.
SESSION_TOUCH_INTERVAL_SEC = 300

# --- Registration (A5) -----------------------------------------------------------------
# 'invite' | 'closed' | 'open'. Defaults to invite: an open endpoint on a pre-launch
# product is an account-creation surface with no owner.
REGISTRATION_MODE = _env_str("ZLCG_REGISTRATION_MODE", "invite")

# --- Authorization ---------------------------------------------------------------------
# Deliberately absent: there is no env var that disables authentication. A kill switch for
# auth is a switch that will be found flipped.

# --- Rate limits (A6). Each is (limit, window_seconds). -------------------------------
RL_LOGIN_PER_IP = (_env_int("ZLCG_RL_LOGIN_PER_IP", 10), 15 * 60)
RL_LOGIN_FAILS_PER_USERNAME = (_env_int("ZLCG_RL_LOGIN_FAILS_PER_USERNAME", 5), 15 * 60)
RL_LOGIN_LOCKOUT_SEC = _env_int("ZLCG_RL_LOGIN_LOCKOUT_SEC", 15 * 60)
RL_REGISTER_PER_IP = (_env_int("ZLCG_RL_REGISTER_PER_IP", 5), 60 * 60)
RL_KEYS_PUBLISH_PER_USER = (12, 60 * 60)
RL_KEYS_CLAIM_PER_USER = (60, 60 * 60)
RL_MESSAGE_SEND_PER_USER = (120, 60 * 60)
# Trusting X-Forwarded-For unconditionally makes every per-IP limit above bypassable with
# one header. Off by default; turn it on only when a reverse proxy you control sets it.
TRUST_PROXY_IP = _env_bool("ZLCG_TRUST_PROXY_IP", False)

# --- One-time keys (D8) ----------------------------------------------------------------
KEYS_MAX_PER_PUBLISH = 100
KEYS_MAX_UNCLAIMED_PER_USER = 200

# --- User directory (D5) ---------------------------------------------------------------
USER_DIRECTORY_MIN_QUERY = 2
USER_DIRECTORY_MAX_RESULTS = 25

# --- Live quote socket (O2) ------------------------------------------------------------
STREAM_MAX_CLIENTS = _env_int("ZLCG_STREAM_MAX_CLIENTS", 64)

# --- Housekeeping ----------------------------------------------------------------------
HOUSEKEEPING_REFRESH_SEC = 6 * 60 * 60
AUTH_EVENT_RETENTION_DAYS = _env_int("ZLCG_AUTH_EVENT_RETENTION_DAYS", 90)
USAGE_COUNTER_RETENTION_SEC = 3 * 24 * 60 * 60

# --- Interactive API docs (A11) --------------------------------------------------------
# Default OFF. FastAPI's defaults were publicly reachable, and a flag that defaults on
# leaves production insecure until somebody remembers. When on, the docs are additionally
# behind require_admin -- see server/main.py.
DOCS_ENABLED = _env_bool("ZLCG_DOCS_ENABLED", False)

# --- Security headers (A7) -------------------------------------------------------------
# 'off' | 'report' | 'enforce'. Report-only by default because the CSP that this SPA needs
# was derived from the built shell and has not been verified in a browser yet; enforcing an
# untested CSP breaks the terminal in a way that looks like a backend outage.
CSP_MODE = _env_str("ZLCG_CSP_MODE", "report")
# HSTS gets its own flag rather than riding SESSION_COOKIE_SECURE: a max-age sent from a
# dev server pins http://localhost to HTTPS for every other project on that host.
HSTS_ENABLED = _env_bool("ZLCG_HSTS_ENABLED", False)
HSTS_MAX_AGE_SEC = 63072000
```

- [ ] **`server/db.py`** — in `init_db`, after the migration loop and before returning, set WAL once (it is persistent in the file, so once is enough):

```python
conn.execute("PRAGMA journal_mode = WAL")
```

  and in `get_db()`, after `PRAGMA foreign_keys = ON`, add `conn.execute("PRAGMA busy_timeout = 5000")` (per-connection, so it must be here). Document why in the module docstring: after A1 every request reads `sessions`, and the housekeeping loop plus session touches plus counter writes now contend with those reads. Without WAL a writer blocks every reader; without `busy_timeout` a contended write raises `database is locked` instead of waiting.

**Tests that must pass:**
- New `tests/test_config_env.py`: with the env unset, assert `config.LLM_MODEL == "openai/gpt-oss-20b:free"`, `config.LLM_DAILY_REQUEST_BUDGET == 50`, `config.SESSION_COOKIE_SECURE is False`, `config.DOCS_ENABLED is False`, `config.CSP_MODE == "report"`. Then, using `monkeypatch.setenv` + `importlib.reload(config)`, assert each of `ZLCG_LLM_MODEL`, `ZLCG_LLM_DAILY_REQUEST_BUDGET`, `ZLCG_SESSION_COOKIE_SECURE`, `ZLCG_DOCS_ENABLED` takes effect. Add a test that `ZLCG_LLM_DAILY_REQUEST_BUDGET=fifty` raises `RuntimeError` on reload — a bad quota must not silently become the default. **Reload `config` back to a clean state in a fixture teardown**, or every later test in the session sees your monkeypatched module.
- `tests/test_db_migrations.py`: add `test_wal_is_enabled_after_init` asserting `PRAGMA journal_mode` returns `wal` on a fresh database.
- Full suite green, unchanged.

---

### Phase 1 — schema, primitives and the admin CLI. Still no enforcement.

Everything here is additive. No route behaviour changes, so nothing can break.

- [ ] **`server/db.py`** — append `_AUTH_HARDENING` per §3.1.

- [ ] **`server/ratelimit.py`** — new. Windows are anchored, not sliding; the date-in-the-bucket trick gives the LLM budget a UTC-midnight reset with no extra machinery.

```python
"""Window counters on zlcg.db's usage_counters table.

One implementation for two callers: the auth rate limits (A6) and the per-user daily LLM
budget (A2). Both are "count events against a key inside a window", and two copies of that
is two places for the window arithmetic to drift.

**SQLite rather than a process dict, deliberately.** cache.py's TTLCache is documented as
safe only because its key set is fixed; the keys here are IP- and user-derived, so a dict
is unbounded by construction -- the exact failure CLAUDE.md section 3.7 names. It is also
why a lockout must survive a restart: an attacker cannot restart the process, but a deploy
can, and a lockout that a deploy clears is not a lockout.

Bounded by prune(), which the housekeeping loop calls. A table that only grows is the same
bug one layer down.
"""
```

  Public API — implement exactly this:

```python
@dataclass(frozen=True)
class Decision:
    allowed: bool
    used: int
    limit: int
    retry_after_sec: int   # 0 when allowed


def take(bucket: str, *, limit: int, window_sec: int, block_sec: int = 0) -> Decision:
    """Count one event against `bucket`. Increments only when it allows.

    On the attempt that crosses `limit`, sets blocked_until = now + block_sec when
    block_sec is non-zero, so a lockout outlives the window it was earned in.
    """


def peek(bucket: str, *, limit: int, window_sec: int) -> Decision:
    """The same answer without incrementing. For a check that runs before the work."""


def clear(bucket: str) -> None:
    """Forget a bucket. Called on a successful login to drop the failure count."""


def prune(max_age_sec: int) -> int:
    """Delete counters not updated inside max_age_sec. Returns rows deleted."""


def client_ip(request: Request) -> str:
    """The caller's address. Honours X-Forwarded-For only when config.TRUST_PROXY_IP.

    Untrusted by default: an unconditionally trusted XFF makes every per-IP limit in this
    module bypassable with one request header. When trusted, take the LAST hop, which is
    the one the proxy you control appended -- earlier entries are attacker-supplied.
    """
```

  Implement `take` as a single atomic statement so two concurrent requests cannot both pass the limit:

```sql
INSERT INTO usage_counters (bucket, window_start, count, blocked_until, updated_at)
     VALUES (?, ?, 1, NULL, ?)
ON CONFLICT(bucket) DO UPDATE SET
     count = CASE WHEN usage_counters.window_start <= ? THEN 1 ELSE usage_counters.count + 1 END,
     window_start = CASE WHEN usage_counters.window_start <= ? THEN excluded.window_start
                        ELSE usage_counters.window_start END,
     updated_at = excluded.updated_at
RETURNING count, window_start, blocked_until
```

  where the `?` compared against `window_start` is `now - window_sec` in ISO form. Read `blocked_until` from the `RETURNING` row and refuse (with `retry_after_sec`) before considering `count`. `keys.py:76-83` already uses `RETURNING`, so the SQLite build supports it.

- [ ] **`server/audit.py`** — new.

```python
def record(event: str, *, user_id: int | None = None, username: str | None = None,
           ip: str | None = None, user_agent: str | None = None,
           detail: str | None = None) -> None:
    """Write one row to auth_events. **Never raises.**

    Same doctrine as profile.profile_for: a login must not fail because the audit table
    would not open. The honest degradation is a WARNING in the log and a served request --
    an audit trail that can 500 the thing it audits is a denial-of-service on yourself.

    `detail` is a short free-text note. What must never appear in it: passwords, password
    hashes, session tokens, invite codes, message ciphertext. Truncated to 500 chars.
    """


def recent(*, limit: int = 100, event: str | None = None,
           user_id: int | None = None) -> list[dict]:
    """Newest first. Read by GET /api/admin/audit."""


def prune(older_than_days: int) -> int:
    """Delete events older than N days. Returns rows deleted."""
```

  Event vocabulary — a module constant `EVENTS`, so a typo'd event name is catchable:
  `register`, `bootstrap_admin`, `login_ok`, `login_fail`, `login_locked`, `logout`, `logout_all`, `password_change`, `session_idle_expired`, `rate_limited`, `invite_used`, `invite_minted`, `role_changed`, `deactivated`, `keys_published`, `keys_claimed`, `message_sent`, `model_built`, `model_downloaded`, `llm_budget_declined`, `admin_cli`.

- [ ] **`server/auth.py`** — additions and one change:

```python
def create_session(user_id: int, *, ip: str | None = None,
                   user_agent: str | None = None) -> str:
```
  Writes `ip`, `user_agent` and `last_seen_at = created_at`. Keyword-only and defaulted, so the two existing call sites in `server/routers/auth.py` keep working before Phase 6 updates them.

```python
def user_for_token(token: Optional[str]):
```
  Change the query to select `users.id, users.username, users.app_role, sessions.last_seen_at` and add `AND users.is_active = 1` to the WHERE. Then, after the row is fetched:
  - if `last_seen_at` is older than `config.SESSION_IDLE_TIMEOUT_DAYS`, delete the session row, `audit.record("session_idle_expired", ...)`, and return `None`;
  - otherwise, if `last_seen_at` is older than `config.SESSION_TOUCH_INTERVAL_SEC`, `UPDATE sessions SET last_seen_at = ?`.

  The throttled touch is the whole reason `SESSION_TOUCH_INTERVAL_SEC` exists: after Phase 3 this function runs on every request including the grid polls, and an unconditional write there would be a write per poll.

```python
def delete_sessions_for_user(user_id: int, *, except_token: str | None = None) -> int:
    """Sign out everywhere. A9's missing DELETE ... WHERE user_id = ?."""

def sweep_expired_sessions() -> int:
    """DELETE FROM sessions WHERE expires_at <= now. Called by the housekeeping loop."""

def require_admin(user=Depends(get_current_user)):
    """403 for a signed-in non-admin, 401 for nobody. Reads users.app_role -- NOT
    user_profiles.role, which is a personalisation persona and carries no authority."""
```

  Keep `get_current_user` and `get_current_user_optional` under their existing names and signatures. Renaming them would touch every router for no gain.

- [ ] **`server/admin_cli.py`** — new, per §3.2. Five subcommands via `argparse`, direct `db.get_db()` writes, each one `audit.record("admin_cli", detail=...)`. `reset-password` reads the new password from stdin with `getpass`, never from `argv` (a password in a shell history is a password on disk).

- [ ] **`server/main.py`** — add a housekeeping loop:

```python
async def refresh_housekeeping():
    swept = await asyncio.to_thread(auth.sweep_expired_sessions)
    counters = await asyncio.to_thread(ratelimit.prune, config.USAGE_COUNTER_RETENTION_SEC)
    events = await asyncio.to_thread(audit.prune, config.AUTH_EVENT_RETENTION_DAYS)
    log.info("housekeeping: %d expired sessions, %d counters, %d audit events removed",
             swept, counters, events)
```
  Add `("housekeeping", config.HOUSEKEEPING_REFRESH_SEC, refresh_housekeeping)` to `BACKGROUND_TASKS`, and call `await refresh_housekeeping()` once inside `lifespan` right after `init_db()` so a restart also cleans up.

**Tests that must pass:**
- `tests/test_db_migrations.py`: add `test_migration_three_adds_the_authorization_columns` (fresh db → `app_role`, `is_active`, `sessions.ip/user_agent/last_seen_at` present; `auth_events`, `invite_codes`, `usage_counters` present), and — the one that matters — `test_a_version_two_database_adopts_migration_three_without_losing_data`: build a db by running `MIGRATIONS[0]` and `MIGRATIONS[1]`, stamp `user_version = 2`, insert a user and a session, run `init_db`, then assert the user survives, `app_role == 'user'`, `is_active == 1`, and `last_seen_at == created_at`.
- New `tests/test_ratelimit.py`: allow up to the limit then refuse; `retry_after_sec > 0` when refused; the window rolls over when `window_start` ages out; `block_sec` keeps refusing after the window rolls; `clear()` forgets; `prune()` removes stale rows and leaves fresh ones; `client_ip` ignores `X-Forwarded-For` with `TRUST_PROXY_IP=False` and takes the **last** hop when True.
- New `tests/test_audit_log.py`: `record` writes a row; `recent` filters by event and by `user_id` and orders newest-first; **`record` against a `DB_PATH` pointing at an unwritable path logs and returns rather than raising**; `prune` deletes by age.
- Full suite green.

---

### Phase 2 — security headers (A7) and the docs gate (A11).

Both purely additive and independent of everything else. Doing them before Phase 3 means the cheap Critical items are shipped before the risky one.

Details are in §8. Checklist:

- [ ] **`server/middleware.py`** — new: `shell_script_hashes(base_dir)` and `SecurityHeadersMiddleware`.
- [ ] **`server/main.py`** — change the constructor and add the middleware:

```python
app = FastAPI(title="ZLCG Terminal API", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SecurityHeadersMiddleware, base_dir=BASE_DIR)
```
- [ ] **`server/main.py`** — when `config.DOCS_ENABLED`, re-add the docs behind `require_admin` (see §8.3). Leave `spa.RESERVED` exactly as it is.

**Tests that must pass:**
- New `tests/test_security_headers.py`, against `server.main.app`: `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Opener-Policy` present on an API response; `Cache-Control: no-store` on `/api/*` but **not** clobbering the `immutable` header `spa.py` sets on hashed assets; no `Strict-Transport-Security` by default and present when `HSTS_ENABLED` is monkeypatched True; `Content-Security-Policy-Report-Only` present and `Content-Security-Policy` absent under the default `CSP_MODE="report"`, and the reverse under `"enforce"`; neither present under `"off"`; the enforced CSP contains `'wasm-unsafe-eval'`, `frame-ancestors 'none'`, `object-src 'none'` and at least one `'sha256-` token when a built shell exists.
- Same file: `GET /docs`, `GET /redoc`, `GET /openapi.json` all return **404** with `DOCS_ENABLED` False. This is the A11 pin, and it is the assertion that would have caught the current state.
- `tests/test_spa.py` must stay green — check it does not assert on response headers in a way the middleware changes.

---

### Phase 3 — A1 and O2: actually enforce authentication. **This is the phase that breaks tests.**

Blocking severity, and the one everything else assumes. Read §9 before starting.

- [ ] **`server/main.py`** — one shared list, applied at `include_router`:

```python
from fastapi import Depends
from server.auth import get_current_user

# A1. Applied at the router rather than per-endpoint, because a per-endpoint decorator is a
# thing somebody forgets on the next endpoint they add. The frontend has always gated the
# whole terminal behind login (zentinel-ai/src/routes/__root.tsx wraps the shell in
# <LoginGate>), so this changes nothing for a real user -- it stops a direct API caller from
# reading the terminal without an account, which was possible on eleven routers.
AUTHENTICATED = [Depends(get_current_user)]
```

  Apply to exactly these sixteen: `universe`, `feed`, `history`, `world`, `econ`, `news`, `sec`, `copilot`, `model_copilot`, `analysis`, `ferc`, `eia`, `puc`, `options`, `profile`, `keys`.

```python
app.include_router(universe.router, dependencies=AUTHENTICATED)
```
  …and so on. **`profile` and `keys` already enforce per-endpoint; add the router-level dependency anyway** — it costs one extra resolution of a cached dependency and it means the enforcement matrix has no exceptions to remember.

  **Three routers are deliberately excluded:**
  - `auth.router` — `register`/`login`/`logout` must be reachable anonymously or nobody can ever log in, and `/api/auth/me` already uses the strict dependency (the frontend depends on its 401 to render the login screen).
  - `stream.router` — it contains a WebSocket. A router-level HTTP dependency that raises `HTTPException` during a WebSocket handshake is not a clean 401; handle it per-route, below.
  - `messages.router` — same reason (`/ws/messages`), and all three of its HTTP routes already use `Depends(get_current_user)`.

  Add a comment naming all three and why, next to `AUTHENTICATED`. A future reader will otherwise "fix" the omission and break the login page.

- [ ] **`server/routers/stream.py`** — O2, both halves:
  - `stream_health` gains `user=Depends(get_current_user)`.
  - `ws_quotes` gains a manual cookie check, copied from `messages.ws_messages:105-109`, **before `accept()`**:

```python
if user_for_token(websocket.cookies.get(SESSION_COOKIE)) is None:
    await websocket.close(code=4401)
    return
```
  - and a connection cap, which is O2's other half:

```python
if len(CLIENTS) >= config.STREAM_MAX_CLIENTS:
    await websocket.close(code=4429)
    return
```
  Cap before `accept()` and before adding to `CLIENTS`. `broadcast_loop` fans out to every member of `CLIENTS` on every tick, so an uncapped set is an amplifier.

- [ ] **Leave `get_current_user_optional` in place inside `copilot.ask`, `model_copilot.chat` and `news.get_alerts`.** The router-level dependency now guarantees a caller exists, so the optional dependency always resolves — but keeping it means those handlers' bodies and their existing unit tests (which mount the bare router) are untouched, and the §6.4 property "a user who set no profile gets a byte-identical prompt" still holds.

- [ ] **`server/routers/analysis.py`** — add `user=Depends(get_current_user)` explicitly to both `get_analysis` and `ask`. The router dependency already covers them; the handlers need the user object in Phase 4 for the budget subject, and doing it now means Phase 4 touches only the budget call.

- [ ] **Documentation, in the same commit** — this changes a stated product property and three documents assert the old one:
  - `CLAUDE.md` §6.2 P1-c and §6.1's table: note that as of this change the API requires a session on every data router, that P1-c's constraint was about the *personalisation* layer not forcing a login (which still holds — the copilots still resolve an optional user and still answer identically for a user with no profile), and that the *security* layer does require one, deliberately, for a different reason.
  - `docs/ARCHITECTURE.md` §9: add a "Route authorization" row naming the sixteen routers, the three exclusions and the WebSocket pattern.
  - `docs/RUNBOOK.md` §6 (Routes): mark which routes are public.

**Tests that must pass:**
- New `tests/test_auth_authorization.py` — **this is O8, and it is the most valuable file in this plan.** It must import `server.main.app` (nothing else in `tests/` does, so it is the only test that pins production wiring) and use `db.DB_PATH` monkeypatched to `tmp_path`.

  Structure it as a table, not as one test per route, so a newly added router cannot slip through:

```python
# (method, path) -> every route the terminal serves, and whether a session is required.
PUBLIC = [
    ("POST", "/api/auth/register"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
]
PROTECTED = [
    ("GET",  "/api/universe"),
    ("GET",  "/api/feed"),
    ("GET",  "/api/history/AAPL"),
    ("GET",  "/api/world"),
    ("GET",  "/api/econ"),
    ("GET",  "/api/news"),
    ("GET",  "/api/alerts"),
    ("GET",  "/api/sec/AAPL"),
    ("GET",  "/api/ferc/AAPL"),
    ("GET",  "/api/eia/state/TX"),
    ("GET",  "/api/puc/states"),
    ("GET",  "/api/puc/CA/search"),
    ("GET",  "/api/puc/CA/DOCKET-1"),
    ("GET",  "/api/options/inputs/AAPL"),
    ("POST", "/api/options/price"),
    ("GET",  "/api/analysis/AAPL?capital=1000&horizonMonths=12"),
    ("POST", "/api/analysis/AAPL/ask"),
    ("POST", "/api/copilot"),
    ("POST", "/api/model/chat"),
    ("POST", "/api/model/upload"),
    ("GET",  "/api/model/download/whatever"),
    ("GET",  "/api/profile"),
    ("PUT",  "/api/profile"),
    ("POST", "/api/profile/suggestions"),
    ("POST", "/api/keys/publish"),
    ("GET",  "/api/keys/count"),
    ("GET",  "/api/keys/claim/someone"),
    ("GET",  "/api/users"),
    ("POST", "/api/messages/send"),
    ("GET",  "/api/messages/history/someone"),
    ("GET",  "/api/auth/me"),
    ("GET",  "/api/stream/health"),
]
```

  Then:
  1. `test_every_protected_route_401s_without_a_cookie` — parametrised over `PROTECTED`, asserting `401`. Send a syntactically valid body for the POSTs so a 422 cannot be mistaken for a pass; **assert `!= 422` explicitly** in the message, because a 422 from Pydantic before the dependency runs would make the test lie.
  2. `test_every_protected_route_answers_with_a_cookie` — register once, then assert none of them returns 401. Do **not** assert 200: several legitimately return 404 (unknown ticker, expired download token) or an in-band error. The property being pinned is "not refused for lack of a session".
  3. `test_public_routes_do_not_require_a_cookie`.
  4. `test_the_route_table_covers_every_route_the_app_serves` — walk `app.routes`, collect every `APIRoute` path/method pair, subtract the SPA catch-all, `/assets`, `/vendor` and `HEAD`/`OPTIONS`, and assert the remainder is exactly `set(PUBLIC) | set(PROTECTED)`. **This is the test that makes the file self-maintaining**: add a router and forget the dependency, and this fails with the new path named. It is the same device `tests/test_modeling_no_fabrication.py::test_the_audit_covers_every_model_type` uses.
  5. `test_ws_quotes_refuses_an_anonymous_client` — `with pytest.raises(WebSocketDisconnect)` around `client.websocket_connect("/ws/quotes")`, and a companion asserting it connects and receives a `snapshot` frame with a cookie.
  6. `test_ws_quotes_refuses_past_the_client_cap` — monkeypatch `config.STREAM_MAX_CLIENTS` to 1.
  7. `test_docs_are_not_reachable_anonymously` — belt and braces with Phase 2.
- Existing suite: see §9. Expect `tests/test_auth_session.py` to need nothing yet (it mounts only `auth.router`), and expect nothing else to break in this phase *because* no test imports `server.main`. Verify that claim by running the suite rather than trusting it.
- **Manual verification, required, and do not skip it:** `cd zentinel-ai && npm run build`, then `uvicorn server.main:app`, load the terminal, register, and confirm the grid populates and the MSG tab still establishes an Olm session. A green suite here proves the API contract, not that the app works — CLAUDE.md §3.8's "test the agent, not just the engine" applies to the login gate too.

---

### Phase 4 — A2: per-user LLM budget, and the free-to-paid seam.

Depends on Phase 1 (`ratelimit`) and reads better after Phase 3 (every LLM route now has a user).

- [ ] **`server/config.py`** — add:

```python
# Per-user ceiling, enforced alongside the account-wide one. On the free tier the account
# gets 50/day, so a single caller must not be able to spend all of it: 12 is two full
# LLM_MAX_TOOL_ROUNDS tool loops, enough for real work, and leaves room for at least three
# other people to do the same. Raise it with the env var when the key goes paid -- see
# RUNBOOK section 9.
LLM_DAILY_REQUEST_BUDGET_PER_USER = _env_int("ZLCG_LLM_DAILY_REQUEST_BUDGET_PER_USER", 12)
```

- [ ] **`server/llm_budget.py`** — rewrite on top of `ratelimit`, deleting `_day`, `_count` and `_lock`. Keep the module name and the log channel.

```python
def subject_for(user, request) -> str:
    """Who this request is charged to. `user:<id>` for a signed-in caller.

    After A1 every route that reaches the LLM requires a session, so the IP fallback is
    defence in depth rather than a live path -- and it is bounded, because ratelimit.prune
    reaps the buckets.
    """
    try:
        if user is not None:
            return f"user:{user['id']}"
    except (TypeError, KeyError, IndexError):
        pass
    return f"ip:{ratelimit.client_ip(request)}"


def note_request(subject: str) -> None:
    """Charge one upstream request to `subject` AND to the account.

    Two buckets, both incremented: the account-wide one is what OpenRouter actually meters,
    and the per-user one is what stops one caller spending it all.
    """


def decline_reason(subject: str) -> str | None:
    """None when work may start; otherwise the sentence to show the user.

    Says WHICH ceiling was hit, because "you have used your share of today" and "the
    deployment's day is spent" are different problems with different fixes, and a message
    that cannot tell them apart sends the user to the wrong one.
    """


def used(subject: str | None = None) -> int:   # None = the account-wide count
def remaining(subject: str | None = None) -> int
def reset() -> None                            # test helper: clears today's llm buckets
```

  Bucket names, with the UTC date embedded so midnight rollover needs no extra machinery and `prune` reaps yesterday:
  - account: `f"llm:day:{utc_date}:account"`, limit `config.LLM_DAILY_REQUEST_BUDGET`
  - per-user: `f"llm:day:{utc_date}:{subject}"`, limit `config.LLM_DAILY_REQUEST_BUDGET_PER_USER`

  `decline_reason` uses `peek` (no increment) against both, applying `config.LLM_DAILY_SOFT_STOP_HEADROOM` to the **account** ceiling only. The headroom exists so a turn that will spend up to `LLM_MAX_TOOL_ROUNDS` requests is not started with fewer than that left (`tests/test_llm_budget.py` documents this); the per-user ceiling is already sized at two full loops, so applying headroom to it as well would waste a sixth of it.

- [ ] **`server/llm.py`** — thread the subject explicitly. **Not a `contextvar`**: an unset contextvar fails open and charges nobody, which is silent degradation of the exact kind CLAUDE.md §3.3 exists to prevent. A required keyword argument fails at import-time in the tests instead.

```python
def _post(payload: dict, subject: str, _retrying: bool = False):
    llm_budget.note_request(subject)
    ...
    # the retry path at :48 also calls note_request(subject) -- it is a second upstream
    # request and OpenRouter charges for it, so the budget must see it too

def run_tools(messages: list, tools: list, tool_fns: dict, *, subject: str,
              model: str | None = None, max_rounds: int | None = None) -> str | None:
```
  Keyword-only and with no default, so every call site is forced to answer the question.

- [ ] **Four call sites.** In each, replace `llm_budget.soft_limit_reached()` with `decline_reason` and pass `subject` into `run_tools`:
  - `server/routers/copilot.py:707-709` and `:725` — `ask(body, request: Request, user=Depends(get_current_user_optional))`; add `request: Request` to the signature.
  - `server/routers/model_copilot.py:1216-1218` and its `run_tools` call — same shape.
  - `server/routers/analysis.py:268-271` and `:297` (`ask`).
  - `server/routers/analysis.py:117` (`_narrate`) — add a `subject: str` parameter, thread it from `_build_report(ticker, subject)` (`:177`, `:187`) up to `get_analysis`, which after Phase 3 has `user` and needs `request: Request` added. Keep `_narrate`'s existing "returns None and the report still serves every server-computed number" behaviour when declined. Add a comment stating that `analysis_store.reports` caches the narrative per ticker, so the first requester pays and later readers do not — per-user accounting here is approximate by design, not by accident.

  Message wording: keep the existing `COPILOT BUSY:` / `MODELING BUSY:` / `ANALYSER BUSY:` prefixes and the HTTP-200 in-band convention. Only the sentence after the prefix changes, and it must name the ceiling that was hit.

- [ ] **`server/main.py`** — no change; the housekeeping loop from Phase 1 already prunes the LLM buckets.

**Tests that must pass:**
- `tests/test_llm_budget.py` — **rewrite, do not extend.** Two of its tests now assert the opposite of the new behaviour and must be replaced, not deleted quietly:
  - `test_a_restart_resets_the_count` inverts: rename to `test_the_count_survives_a_restart` and assert that reloading the module (a fresh process, standing in) still sees the count, because the counter is now a row rather than a global. Rewrite its docstring — the old one describes the process-local under-count as deliberate, and that reasoning is now void.
  - Every remaining test needs a `subject` argument and a `tmp_path` database fixture.
- New `tests/test_llm_budget_per_user.py`: two subjects, one spends its per-user ceiling and is declined while the other is still allowed (this is the A2 regression, and it must fail against the current global-counter code); a subject exhausting its share gets a message naming the per-user ceiling; a third subject that pushes the *account* past `BUDGET - HEADROOM` is declined with the account message even with per-user room left; the count resets when the UTC date in the bucket changes (monkeypatch the date helper); `subject_for` returns `user:<id>` for a row and `ip:<addr>` for `None`.
- `tests/test_llm_loop.py` — will fail to call `run_tools` without `subject=`. Update every call.
- `tests/test_copilot_identity.py`, `tests/test_model_copilot.py`, `tests/test_profile_in_prompts.py` — any place that stubs `llm.run_tools` needs a signature accepting `subject`; any place that stubs `llm_budget.soft_limit_reached` must stub `decline_reason` instead. Grep for both names.

---

### Phase 5 — A3: bind modeling uploads and workbooks to their owner.

- [ ] **`server/modeling/store.py`** — `TTLStore.put(value, *, owner: int)` stores `(expiry, owner, value)`; `TTLStore.get(token, *, owner: int)` returns `None` when the stored owner differs. Both parameters **required**, not defaulted: a defaulted `owner=None` that matches everything is a hole that looks like a guard. `clear()` unchanged. `server/analysis_store.py` has its own `KeyedTTLStore` class and is untouched.

- [ ] **`server/routers/model_copilot.py`**:
  - `upload` (`:1170`) gains `user=Depends(get_current_user)` and calls `store.uploads.put(parsed, owner=user["id"])`.
  - `download` (`:1195`) gains `user=Depends(get_current_user)` and calls `store.workbooks.get(token, owner=user["id"])`. **A token owned by someone else must return the same 404 body as an expired one** — a distinguishable response is an oracle telling an attacker which tokens exist. Add `audit.record("model_downloaded", ...)` on success.
  - `Session` gains `owner_id`; `chat` passes `user["id"]` into it; `_get_uploaded_inputs` and every other `store.uploads.get(...)` inside the module passes `owner=session.owner_id`. Grep the file for `store.uploads.get` and `store.workbooks.put` — there is more than one site.
  - `audit.record("model_built", detail=model_type)` where the workbook is stored.

  Note in the docstring that the token was never guessable (`secrets.token_urlsafe(16)`, 128 bits, `store.py:33`) — what this fixes is a *shared* URL, which is a different and much more likely leak.

**Tests that must pass:**
- New `tests/test_model_artifact_ownership.py`: user A uploads and builds, user B gets 404 on A's download token with a body identical to the expired-token body; A gets the workbook; an anonymous caller gets 401 (Phase 3); `get(token, owner=wrong)` returns `None` at the store level.
- `tests/test_model_copilot.py` and `tests/test_modeling_deliverable.py` — grep for `store.uploads.put` / `store.workbooks.get`; every call needs `owner=`.

---

### Phase 6 — A5 registration control and A6 rate limiting.

- [ ] **`server/routers/auth.py`** — `Credentials` gains `inviteCode: str | None = None`. `register(creds, request: Request, response: Response)`:
  1. `ratelimit.take(f"register:ip:{ip}", limit=..., window_sec=...)` from `config.RL_REGISTER_PER_IP` → 429 with `Retry-After` when refused, plus `audit.record("rate_limited", detail="register")`.
  2. Bootstrap: `SELECT COUNT(*) FROM users` — if 0, skip the invite check and set `app_role='admin'`, then `audit.record("bootstrap_admin", ...)`.
  3. Otherwise dispatch on `config.REGISTRATION_MODE`: `closed` → `HTTPException(403, "registration is closed on this deployment")`; `invite` → require `inviteCode` and, **inside the same `get_db()` transaction as the `INSERT INTO users`**, `UPDATE invite_codes SET used_count = used_count + 1 WHERE code = ? AND used_count < max_uses AND (expires_at IS NULL OR expires_at > ?)` and treat `rowcount == 0` as `HTTPException(400, "that invite code is not valid")`. One transaction, so a race cannot spend a single-use code twice. `open` → today's behaviour.
  4. `create_session(user_id, ip=ip, user_agent=request.headers.get("user-agent"))`, `audit.record("register", ...)` and `audit.record("invite_used", ...)`.

  Keep the existing username regex, the 8-character minimum and the 72-byte check exactly as they are — A12 is fixed and the comment at `:49-53` explains a real migration hazard.

- [ ] **`server/routers/auth.py`** — `login(creds, request: Request, response: Response)`:
  1. Per-IP: `take(f"login:ip:{ip}", *config.RL_LOGIN_PER_IP)` → 429.
  2. Per-username lockout: `peek(f"login:user:{creds.username.lower()}", *config.RL_LOGIN_FAILS_PER_USERNAME)`; if blocked, `audit.record("login_locked", ...)` and **return the same 401 "invalid username or password"**, not a distinguishable 429. `docs/ARCHITECTURE.md` §9 already claims "Login returns 401 for both bad password and unknown user" as an anti-enumeration property; a 429 that only appears for real usernames hands that back. The per-IP limit above is what does return 429, and it carries no per-account information.
  3. On failure: `take(f"login:user:{...}", ..., block_sec=config.RL_LOGIN_LOCKOUT_SEC)` and `audit.record("login_fail", username=..., ip=...)`.
  4. On success: `ratelimit.clear(f"login:user:{...}")`; **session rotation (A9)** — if the incoming request already carries a valid cookie for this same user, `delete_session` that token before minting the new one, so a re-login on the same device does not leave a second live token behind; then `create_session(..., ip=..., user_agent=...)` and `audit.record("login_ok", ...)`; also refuse with 401 when `is_active = 0`.
  5. `logout` gains `audit.record("logout", ...)`.

- [ ] **Rate limits on the remaining abusable routes**, each with `audit.record("rate_limited", detail=<route>)` on refusal:
  - `keys.publish_keys` — `RL_KEYS_PUBLISH_PER_USER`; **plus D8's real fix**: reject when `len(body.oneTimeKeys) > config.KEYS_MAX_PER_PUBLISH`, and reject when the caller's unclaimed count would exceed `config.KEYS_MAX_UNCLAIMED_PER_USER`.
  - `keys.claim_keys` — `RL_KEYS_CLAIM_PER_USER`, plus `audit.record("keys_claimed", detail=f"target={username}")`. Exhausting a victim's one-time keys cannot be prevented (claiming one is the protocol), but it can be slowed and it can be made *visible*, and today it is neither.
  - `messages.send_message` — `RL_MESSAGE_SEND_PER_USER`, plus `audit.record("message_sent", detail=f"to={recipient_id} id={msg_id}")`. **Never the ciphertext.**

- [ ] **`server/routers/admin.py`** — new, all three behind `Depends(require_admin)`:
  - `POST /api/admin/invites` — body `{uses: int = 1, days: int | None = None, note: str | None = None}`; mints `secrets.token_urlsafe(12)`; returns the code **once**; `audit.record("invite_minted", ...)`.
  - `GET /api/admin/invites` — list with `used_count`, `max_uses`, `expires_at`, `note`.
  - `GET /api/admin/audit?limit=&event=` — `audit.recent(...)`.
  Register it in `main.py` with `dependencies=AUTHENTICATED` as well (the strict dependency inside is what enforces admin; the router dependency keeps the matrix exceptionless).

**Tests that must pass:**
- New `tests/test_registration_gate.py`: with `REGISTRATION_MODE="invite"` and a non-empty users table, registration without a code → 400; with a valid code → 200 and `used_count` incremented; a single-use code cannot be used twice; an expired code → 400; `"closed"` → 403 even with a code; `"open"` → today's behaviour; **the first-ever registration on an empty database succeeds with no code and lands `app_role='admin'`**, and the second does not.
- New `tests/test_login_lockout.py`: N failures lock the username for `RL_LOGIN_LOCKOUT_SEC`; **the locked response is 401 with the same body as a wrong password, never 429** (the anti-enumeration pin); a successful login clears the failure count; the per-IP limit returns 429 with `Retry-After`; the lockout survives a simulated restart (new connection to the same database file); `is_active = 0` refuses login.
- New `tests/test_ratelimit_routes.py`: `keys/publish` refuses past `KEYS_MAX_PER_PUBLISH` in one call and past `KEYS_MAX_UNCLAIMED_PER_USER` cumulatively; `keys/claim` 429s past its hourly limit and writes a `keys_claimed` event per claim; `messages/send` 429s past its limit and its audit `detail` contains **no ciphertext** (assert the ciphertext string is absent from every `auth_events.detail`).
- New `tests/test_admin_surface.py`: a non-admin signed-in user gets 403 on all three admin routes; anonymous gets 401; an admin can mint an invite and read the audit; a minted code registers a user exactly once.
- `tests/test_auth_session.py` — **will break.** Its fixture creates a fresh empty database and registers `cookie_probe`, which under the bootstrap rule now succeeds as an *admin*. Every existing assertion still passes, but add `test_the_first_account_on_an_empty_database_is_an_admin` and a second fixture that pre-seeds a user so the invite path is exercised. Also note the fixture mounts only `auth.router`, so `request.client` is present and `ratelimit` will write to the monkeypatched `db.DB_PATH` — confirm `db.init_db()` is called in the fixture (it is, line 24).

---

### Phase 7 — A4 surfaces, A8-lite, D5, and the documentation.

- [ ] **`server/routers/auth.py`** — three additions, none of which needs email:
  - `POST /api/auth/password` — body `{currentPassword, newPassword}`; verifies the current password, applies the same 8-char/72-byte validation, `UPDATE users SET password_hash = ?` (**the first `UPDATE users` in the repo**), then `delete_sessions_for_user(user["id"], except_token=<this token>)` so a password change signs out every other device, and `audit.record("password_change", ...)`.
  - `POST /api/auth/logout-all` — `delete_sessions_for_user(user["id"])`, clears the cookie, `audit.record("logout_all", ...)`.
  - `GET /api/auth/sessions` — the caller's own sessions: `created_at`, `last_seen_at`, `ip`, and `user_agent` truncated to 120 chars. **Never the token, not even a prefix** — a prefix narrows a brute force and buys the user nothing they can act on.

- [ ] **`server/routers/messages.py`** — D5. `GET /api/users` currently returns every username to any authenticated caller. Replace with `GET /api/users?q=`:
  - no `q` → only usernames this caller has exchanged messages with (`SELECT DISTINCT` over `messages` in both directions), which is the contact list the MSG tab actually wants;
  - `q` shorter than `config.USER_DIRECTORY_MIN_QUERY` → 400;
  - otherwise prefix match, `LIMIT config.USER_DIRECTORY_MAX_RESULTS`, ordered by username.
  Update `zentinel-ai/src/lib/repositories/messages-repository.ts:11` (`listUsers`) to `listUsers(q?: string)` and the MSG contact-list component that calls it to search rather than enumerate. Run `npm run build` — `server/spa.py` serves `zentinel-ai/dist/client`, and CI's frontend job is not decorative.

- [ ] **`server/routers/admin.py`** — `PUT /api/admin/users/{username}/role` with body `{appRole: "user"|"admin"}`, `audit.record("role_changed", ...)`. Refuse when it would remove the last admin (`SELECT COUNT(*) FROM users WHERE app_role='admin'`), so nobody can lock the deployment out of its own admin surface.

- [ ] **Documentation, all four files:**
  - `.env.example` — add a section for every new `ZLCG_*` variable, in the existing house style (what it is for, what happens without it). State plainly that unlike `FERC_API_KEY`/`OPENROUTER_API_KEY`, these are read at **import**, so a change needs a restart.
  - `docs/RUNBOOK.md` — extend the §1 Environment table with every new variable; add §4.x entries for `429 Too Many Requests`, `403 registration is closed` and `401 after being logged in for a week` (the idle timeout, which will otherwise be reported as a bug); add the free-to-paid recipe (§6 below) to §9; add "back up `zlcg.db` before migration 3" to §5 Recovery; add the first-admin bootstrap and `server/admin_cli.py` to §1.
  - `docs/ARCHITECTURE.md` §9 — rewrite the table: add rows for route authorization, security headers, rate limiting, the audit trail, per-user LLM budget, owner-bound modeling artefacts and the docs gate. Replace the "**Not yet addressed:** the LLM key is server-side and shared… `llm_budget.py` makes exhaustion legible but does not fix it" paragraph — after Phase 4 it *is* fixed at the per-user level, and the remaining exposure is the account ceiling and free-tier prompt logging. Add the Supabase decision table from §1.
  - `CLAUDE.md` — add an "Authentication and authorization" row set to the §8 ledger, and correct §6.1's "Auth plumbing … used by exactly three routers" and §6.2 P1-c (see Phase 3).

**Tests that must pass:**
- New `tests/test_session_lifecycle.py`: password change signs out other sessions but not the current one; wrong current password → 401 and no change; the 72-byte rule applies to the new password too; `logout-all` kills every session; `GET /api/auth/sessions` lists the caller's own only and **contains no session token substring**; a session whose `last_seen_at` is older than `SESSION_IDLE_TIMEOUT_DAYS` is rejected and its row deleted; `last_seen_at` advances after `SESSION_TOUCH_INTERVAL_SEC` and **does not** advance on a request inside that interval (this is the pin that stops a well-meaning "just always touch it" edit turning every grid poll into a write); logging in twice from the same client leaves exactly one live session for that user.
- New `tests/test_user_directory.py`: no `q` returns only prior contacts and **not** every username (the D5 regression); a one-character `q` → 400; results capped at `USER_DIRECTORY_MAX_RESULTS`.
- `tests/test_admin_surface.py`: add the role endpoint and the last-admin refusal.
- Full suite green; `cd zentinel-ai && npm run build` succeeds.

---

## 6. The OpenRouter free-to-paid transition

**Today's regime.** `LLM_MODEL = "openai/gpt-oss-20b:free"` with a `:free` fallback, `LLM_DAILY_REQUEST_BUDGET = 50`. `.env.example:22-24` already records the constraint correctly: the free tier is **50 requests per day per account**, and because the key is server-side that quota is shared by everyone using the deployment. There are four routes that spend it (§2), and until Phase 4 any one anonymous caller can spend all of it.

**Exactly these config values become env-driven** (all in Phase 0, all defaulting to today's values):

| Constant | Env var | Default |
|---|---|---|
| `LLM_MODEL` | `ZLCG_LLM_MODEL` | `openai/gpt-oss-20b:free` |
| `LLM_MODEL_FALLBACK` | `ZLCG_LLM_MODEL_FALLBACK` | `nvidia/nemotron-3-super-120b-a12b:free` |
| `LLM_MAX_TOKENS` | `ZLCG_LLM_MAX_TOKENS` | `4000` |
| `LLM_DAILY_REQUEST_BUDGET` | `ZLCG_LLM_DAILY_REQUEST_BUDGET` | `50` |
| `LLM_DAILY_REQUEST_BUDGET_PER_USER` | `ZLCG_LLM_DAILY_REQUEST_BUDGET_PER_USER` | `12` |

`LLM_TIMEOUT_SEC`, `LLM_MAX_TOOL_ROUNDS` and `LLM_DAILY_SOFT_STOP_HEADROOM` stay hardcoded. The first two sit above measured cost and measured model behaviour (`config.py:1691-1698` records the measurement that chose the model order); the third is derived from `LLM_MAX_TOOL_ROUNDS` and has no deployment-shaped reason to differ.

**The budget formula, free tier.** Two ceilings, both enforced, the tighter one deciding:

```
account:  peek(llm:day:<utc>:account)  vs  LLM_DAILY_REQUEST_BUDGET - LLM_DAILY_SOFT_STOP_HEADROOM
                                            = 50 - 6 = 44
per user: peek(llm:day:<utc>:user:<id>) vs  LLM_DAILY_REQUEST_BUDGET_PER_USER = 12
```

12 is `LLM_MAX_TOOL_ROUNDS × 2` — two complete tool loops, which is enough for a real modeling turn plus a follow-up, and it means at least three other people can each get the same before the account's 44 is gone. The headroom applies to the account ceiling only, for the reason in Phase 4.

**The cutover, once a paid key is in `OPENROUTER_API_KEY`.** No code change, no redeploy of new code. Set four environment variables and restart:

```bash
export OPENROUTER_API_KEY=sk-or-v1-...            # the paid key
export ZLCG_LLM_MODEL=openai/gpt-4o-mini          # or whatever is chosen; drop the :free suffix
export ZLCG_LLM_MODEL_FALLBACK=openai/gpt-oss-20b
export ZLCG_LLM_DAILY_REQUEST_BUDGET=1000         # OpenRouter's paid daily allowance
export ZLCG_LLM_DAILY_REQUEST_BUDGET_PER_USER=100
```

Three things to be explicit about, all of which go in `docs/RUNBOOK.md` §9:

- **Nothing loads `.env` for you.** `config.py` reads these at *import*, unlike the API keys, which are read at call time. `set -a && source .env && set +a` before uvicorn, and a change needs a restart, not just an edited file.
- **There is no "unlimited" sentinel.** A `0`-means-unlimited convention is one typo away from removing a spend ceiling on a metered API. To lift a ceiling, set a large number. If a genuinely uncapped mode is ever wanted it gets its own explicitly named variable, not an overloaded value.
- **Dropping the `:free` suffix changes model behaviour, and the comment at `config.py:1692-1698` is the record of why the current order exists.** After a model change, re-run the live smoke test that comment describes (drive the modeling copilot's `build_comps` prompt over HTTP and open the workbook) — CLAUDE.md §3.8 and the "free model fabricates fields" note both point at this. A paid model is likely to be *better* at tool calls, but "likely" is not the standard this repo uses.

After this plan ships, no further edit to `server/llm.py` or `server/llm_budget.py` is required for the transition. The only files the cutover touches are `.env` and, if the RUNBOOK's recorded numbers change, `docs/RUNBOOK.md`.

---

## 7. Rate limiting design

**Backed by SQLite (`usage_counters` in `zlcg.db`), not a process dict.** Three reasons, in order:

1. The keys are IP- and user-derived, so an in-process dict is **unbounded by construction** — precisely the failure `server/cache.py`'s `TTLCache` is documented as vulnerable to and CLAUDE.md §3.7 forbids. The alternative (a bounded `TTLStore`-style dict) would work, but it evicts *oldest-first*, and an attacker generating fresh IP buckets would evict their own lockout. A bound that the attacker controls is not a bound.
2. **A lockout must survive a restart.** The existing `llm_budget` documents its process-local under-count as deliberate and safe because the 429 backstop catches the overshoot. There is no equivalent backstop for a login lockout — a deploy during an attack would simply clear it.
3. The limited routes are all low-frequency. Login, register, key publish, key claim, message send. **The polling routes that feed the grid are not rate-limited at all**, so the per-request SQLite write cost lands only where it is irrelevant.

**No global per-IP limiter.** After Phase 3 every data route requires a session, and the grid polls hard enough that a global limit would have to be set so high it protects nothing — while being the single easiest thing in this plan to get wrong. Bound the expensive and abusable routes; say so in the module docstring so the omission reads as a decision rather than an oversight.

**What triggers a 429, exactly:**

| Route | Bucket | Limit | Window | On refusal |
|---|---|---|---|---|
| `POST /api/auth/login` | `login:ip:<ip>` | 10 | 15 min | 429 + `Retry-After` |
| `POST /api/auth/login` | `login:user:<lower(username)>` | 5 failures | 15 min | **401**, body identical to a wrong password, lockout 15 min |
| `POST /api/auth/register` | `register:ip:<ip>` | 5 | 60 min | 429 + `Retry-After` |
| `POST /api/keys/publish` | `keys_publish:user:<id>` | 12 | 60 min | 429 + `Retry-After` |
| `GET /api/keys/claim/{username}` | `keys_claim:user:<id>` | 60 | 60 min | 429 + `Retry-After` |
| `POST /api/messages/send` | `message_send:user:<id>` | 120 | 60 min | 429 + `Retry-After` |
| the four LLM routes | `llm:day:<utc>:*` | §6 | UTC day | **HTTP 200** with an in-band `… BUSY:` message |

Two deliberate inconsistencies, both principled. The username lockout returns **401, not 429**, because `docs/ARCHITECTURE.md` §9 claims non-enumerability as a security property and a 429 that only ever appears for accounts that exist hands it straight back. The LLM routes return **200 with an in-band message**, because that is the established convention for those endpoints (`copilot.py:707`, `model_copilot.py:1216`) and the frontend renders whatever comes back; changing them to 429 would surface as a broken panel rather than a readable explanation.

Every refusal writes `audit.record("rate_limited", detail=<route>)`, which is what makes an attack visible in `GET /api/admin/audit` instead of only in stderr.

**IP extraction.** `request.client.host` by default. `X-Forwarded-For` is honoured only when `ZLCG_TRUST_PROXY_IP=true`, and then only its **last** hop — earlier entries are attacker-supplied. An unconditionally trusted XFF makes every per-IP row above bypassable with one header, which is a pin in `tests/test_ratelimit.py`.

**Bounding the table.** `ratelimit.prune(config.USAGE_COUNTER_RETENTION_SEC)` runs in the housekeeping loop every six hours and at startup, deleting counters untouched for three days. Without it the table is the same unbounded-growth bug one layer down, and this plan would have replaced an in-memory leak with a durable one.

---

## 8. Security headers (A7) and the docs gate (A11)

### 8.1 The middleware

**`server/middleware.py`, a plain ASGI middleware — not `BaseHTTPMiddleware`.** `BaseHTTPMiddleware` buffers and re-wraps responses, which is the wrong shape for `/ws/quotes` (which pushes at `STREAM_PUSH_MS`) and for the `FileResponse`s `spa.py` returns. A plain ASGI class can mutate the `http.response.start` message and pass every non-`http` scope straight through:

```python
class SecurityHeadersMiddleware:
    def __init__(self, app, base_dir: Path):
        self.app = app
        self.csp = build_csp(base_dir)   # computed once; see 8.2

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)   # websockets have no response headers
            return
        path = scope.get("path", "")

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for k, v in self.static_headers():
                    headers.setdefault(k, v)
                if path.startswith("/api/") and "cache-control" not in headers:
                    headers["cache-control"] = "no-store"
            await send(message)

        await self.app(scope, receive, send_wrapper)
```

`setdefault`, not assignment, and the `cache-control` guard: `spa.py:89` sets `Cache-Control: public, max-age=31536000, immutable` on hashed assets and `no-cache` on the shell, and clobbering either would break asset caching or serve a stale shell pointing at bundles the next build deleted.

### 8.2 Exact header values

Always sent:

```
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Referrer-Policy: no-referrer
Permissions-Policy: geolocation=(), camera=(), microphone=(), payment=(), usb=()
Cross-Origin-Opener-Policy: same-origin
Cross-Origin-Resource-Policy: same-origin
```

On `/api/*` only, and only when not already set:

```
Cache-Control: no-store
```

When `config.HSTS_ENABLED` (default false):

```
Strict-Transport-Security: max-age=63072000; includeSubDomains
```

`preload` is deliberately omitted — it is effectively irreversible and this deployment has no domain strategy yet.

**The CSP, derived from the actual built shell.** `build_csp(base_dir)` assembles:

```
default-src 'self';
base-uri 'self';
object-src 'none';
frame-ancestors 'none';
form-action 'self';
img-src 'self' data:;
font-src 'self' https://fonts.gstatic.com;
style-src 'self' 'unsafe-inline' https://fonts.googleapis.com;
script-src 'self' 'wasm-unsafe-eval' <sha256 hashes from the shell>;
connect-src 'self'
```

Every term is there for a measured reason:

- **`fonts.gstatic.com` / `fonts.googleapis.com`** — `_shell.html` loads a Google Fonts stylesheet (Inter, JetBrains Mono). Without these two the terminal renders in a fallback font. This is also a live third-party dependency worth adding to `docs/RUNBOOK.md` §"Known runtime dependency on the public internet".
- **`'wasm-unsafe-eval'`** — `/vendor/olm.wasm` is instantiated by `olm.js`. Without it the MSG tab breaks and nothing else does, which is the hardest breakage to notice. If Emscripten still fails after this, the next step is `worker-src 'self' blob:` — not `'unsafe-eval'`.
- **`style-src 'unsafe-inline'`** — the shell has zero `<style>` tags and zero `style=` attributes (measured), but Recharts and similar libraries inject `<style>` elements at runtime. React's `style={{}}` prop sets `element.style.*` through the CSSOM and is *not* CSP-governed, so this allowance is for the chart libraries only. Revisit if the chart panel is ever proven not to need it.
- **`shell_script_hashes(base_dir)`** — the shell contains one inline `<script>`, the 607-byte TanStack Start stream barrier (`id="$tsr-stream-barrier"`). Hash it rather than allowing `'unsafe-inline'`, and **compute the hash at startup from the file on disk**, not from a constant: the hash changes on every frontend build, and a baked-in constant would silently break hydration after the next `npm run build`. Implementation: read the shell bytes, regex `<script[^>]*>(.*?)</script>` with DOTALL, and for each non-empty body emit `'sha256-' + base64(sha256(body_bytes))` — hashing the exact bytes between the tags with no normalisation, because CSP hashes the source text verbatim. No built shell (an API-only dev checkout) means no hashes and a plain `script-src 'self'`.

**`CSP_MODE` defaults to `report`,** emitting `Content-Security-Policy-Report-Only`. The CSP above was derived by reading the built shell, not by loading the app in a browser, and CLAUDE.md's standard is measured rather than assumed. Flipping to `enforce` is a one-variable change *after* someone has loaded the terminal with the header enforced, opened the MSG tab, opened a chart panel, and confirmed a clean console. Record that verification in `docs/RUNBOOK.md` §9 when it is done, the way the XSS row in ARCHITECTURE §9 records its browser check.

### 8.3 The docs gate

```python
app = FastAPI(title="ZLCG Terminal API", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
```

Unconditionally disabled at the constructor. Then, only when `config.DOCS_ENABLED`, re-add them behind admin auth in `server/main.py` — register these **before** `spa.mount(app, BASE_DIR)`, since the catch-all claims whatever is left:

```python
if config.DOCS_ENABLED:
    from fastapi.openapi.docs import get_swagger_ui_html
    from server.auth import require_admin

    @app.get("/openapi.json", include_in_schema=False)
    def openapi_json(user=Depends(require_admin)):
        return app.openapi()

    @app.get("/docs", include_in_schema=False)
    def swagger_ui(user=Depends(require_admin)):
        return get_swagger_ui_html(openapi_url="/openapi.json", title="ZLCG Terminal API")
```

Behind auth *and* behind a default-off flag, because the schema is a map of the attack surface and a signed-in non-admin has no reason to hold one. `/redoc` is not re-added; one docs UI is enough. `spa.RESERVED` stays exactly as it is — with the docs disabled, its `docs`/`redoc`/`openapi.json` entries turn those paths into clean 404s instead of the HTML shell with a 200, which is the behaviour that tuple was written for.

---

## 9. Testing strategy, and the tests that will break

### 9.1 O8 — the authorization suite

`tests/test_auth_authorization.py` (Phase 3) is the answer to O8, and its shape matters more than its assertions. It is the only test in the repo that imports `server.main.app`, so it is the only place production wiring is pinned; and its fourth test — walking `app.routes` and asserting the route table is exactly `PUBLIC | PROTECTED` — is what makes it survive contact with future work. Add a router without a dependency and it fails, naming the path. That device is borrowed from `tests/test_modeling_no_fabrication.py::test_the_audit_covers_every_model_type`, which is why the repo's audits have not silently stopped covering things.

Two traps to avoid in it. First, `422` is not `401`: send valid bodies to the POSTs and assert the status is not 422, or a Pydantic validation error that fires before the dependency will make the test pass for the wrong reason. Second, do not assert `200` on the authenticated pass — several protected routes legitimately 404 (unknown ticker, expired download token) or return an in-band error string. The property is "not refused for lack of a session".

### 9.2 Tests that will break, by phase — expect these

Grep before you start each phase; do not discover these one red test at a time.

**Phase 0** — none expected. If `tests/test_config_env.py` reloads `config` without restoring it, later tests in the same session will see your monkeypatched values. Restore in a fixture.

**Phase 3** — **probably none, and verify that rather than assuming it.** Every `TestClient` in `tests/` mounts a bare router (`tests/test_auth_session.py:26`, `test_copilot_identity.py:31`, `test_ferc_router.py:33`, `test_model_copilot.py:33`, `test_options_api.py:24`, `test_profile_in_prompts.py:37`, `test_profile_store.py:28`), so a dependency added at `include_router` in `server/main.py` does not reach them. That is why this phase is far less disruptive than the audit implies — and also why the new suite must import `server.main.app`. Run `grep -rn "include_router\|TestClient" tests/` and confirm the list has not grown.

**Phase 4** — several, all mechanical:
- `tests/test_llm_budget.py` — **rewrite.** `test_a_restart_resets_the_count` now asserts the opposite of the truth and its docstring documents reasoning that is void. Every other test needs a `subject` and a `tmp_path` database.
- `tests/test_llm_loop.py` — every `llm.run_tools(...)` call needs `subject=`.
- `tests/test_copilot_identity.py`, `tests/test_model_copilot.py`, `tests/test_profile_in_prompts.py` — grep for `run_tools` and `soft_limit_reached`. Any stub of `run_tools` needs to accept `subject`; any stub of `soft_limit_reached` becomes `decline_reason` returning `None`.

**Phase 5** — `grep -rn "store.uploads\|store.workbooks" tests/ server/`. Every `put`/`get` needs `owner=`. Expect hits in `tests/test_model_copilot.py` and `tests/test_modeling_deliverable.py`.

**Phase 6** — `tests/test_auth_session.py`. Its fixture registers into an empty database, which the bootstrap rule now makes an admin; existing assertions survive, but the file needs a second fixture that pre-seeds a user so the invite path is covered. Also check `tests/test_profile_store.py:28` and `tests/test_copilot_identity.py:45`, which both register a user through `auth.router` — they will hit the bootstrap path on the first registration and the invite gate on any second one.

**Phase 7** — any test asserting `GET /api/users` returns a full list. Plus the frontend: `npm run build` must pass after the `messages-repository.ts` change.

### 9.3 Standing requirements

- The suite stays **fully offline**. `tests/conftest.py`'s autouse fixture already refuses live consensus fetches; nothing new here goes to the network, and nothing new needs a secret.
- Every new test that touches the database monkeypatches `db.DB_PATH` to `tmp_path` and calls `db.init_db()`, exactly as `tests/test_auth_session.py:22-27` does. Do not let a test write to the real `zlcg.db`.
- `ratelimit` and `audit` are stateful across tests within a session because they persist. Add an autouse fixture in each new test file that points `db.DB_PATH` at a per-test `tmp_path`, or a lockout earned in one test will fail an unrelated one later.
- Run the whole suite, not the file you are working on, before moving to the next phase.

---

## 10. Rollout and operations

**New environment variables** — all listed in Phase 0, all defaulted to today's behaviour, all documented in `.env.example` and `docs/RUNBOOK.md` §1 (both files are explicit deliverables of Phase 7). The set a real deployment will actually set:

```bash
ZLCG_SESSION_COOKIE_SECURE=true      # behind TLS. RUNBOOK section 9 already says why.
ZLCG_HSTS_ENABLED=true               # behind TLS, and not before
ZLCG_CSP_MODE=enforce                # only after the browser check in section 8.2
ZLCG_REGISTRATION_MODE=invite        # the default; set 'closed' once everyone is in
ZLCG_DOCS_ENABLED=false              # the default
ZLCG_TRUST_PROXY_IP=true             # only with a reverse proxy you control
ZLCG_LLM_DAILY_REQUEST_BUDGET=1000   # after the paid key lands
ZLCG_LLM_DAILY_REQUEST_BUDGET_PER_USER=100
```

Note in the RUNBOOK that these are read at **import**, so a change means a restart — a real difference from `FERC_API_KEY`/`OPENROUTER_API_KEY`/`EMBEDDINGS_API_KEY`, which are read at call time and can be rotated without one.

**Deployment order, once.** Back up `zlcg.db`. Deploy the code. `init_db()` runs migration 3 in `lifespan` before any router serves a request. Then either register the first account (empty database → admin, automatically) or run `python -m server.admin_cli grant-admin <existing_username>`, then `mint-invite` for everyone else. There is no window in which the app serves with a half-applied schema: the ladder commits each migration before the next and refuses outright against a `user_version` it does not understand (`db.py:114-118`).

**Rollback.** The ladder refuses to run against a newer schema, by design and for good reason — so rolling the *code* back to a build that knows two migrations will refuse to start against a database at version 3. Migration 3 is additive-only (new columns with defaults, new tables), so an older build would in fact function against it; refusing anyway is the correct trade for a database with no re-fetch (`db.py:105-109`). Practically: to roll back, restore the pre-migration backup. Say this in `docs/RUNBOOK.md` §5 rather than letting someone find it during an incident.

**Backups (D1, mentioned and not expanded).** This plan adds three tables to the one database that cannot be rebuilt, which sharpens an already-open item. Two things belong in `docs/RUNBOOK.md` §5 now, and the rest of D1 stays out of scope: (1) WAL is enabled from Phase 0, so `cp zlcg.db` alone is no longer sufficient — use `sqlite3 zlcg.db ".backup zlcg-YYYYMMDD.db"` or `Connection.backup()`, which is consistent under concurrent writes; (2) the migration-3 backup step above. If the Supabase adoption trigger in §1 ever fires, managed Postgres brings point-in-time recovery with it and that is a genuine part of the case for adopting — noted here so the connection is not lost, not planned here.

**CI.** `.github/workflows/tests.yml` runs pytest on 3.10 and 3.13 plus a frontend `npm ci && npm run build`. Nothing in this plan needs a CI change: every new test is offline and secret-free, and no new runtime dependency is added — no `slowapi`, no rate-limiting library, no Supabase client. `requirements.txt` is untouched, which keeps its exact-pin discipline intact.

**Operational surfaces this creates.** `GET /api/admin/audit` is the new place to look when something is wrong with access: failed logins, lockouts, rate-limit refusals, invite use, role changes, key claims. Add a §3 Health-checks entry pointing at it, alongside the existing `/api/stream/health`.

---

## 11. Explicit non-goals

Do not build these. Each is deferred for a stated reason, and scope-creeping into any of them will stall the phases above.

- **Multi-tenancy / `org_id` / row-level security.** A4 is answered with `users.app_role ∈ {user, admin}` and nothing more. There is exactly one tenant, no customer has asked for org scoping, and an org column threaded through `messages`, `user_profiles` and every query is a large change with no current consumer — the `role="debt"` mistake at scale.
- **SSO, SAML, SCIM, MFA/TOTP.** A8's advanced half. All three are the strongest part of the case for Supabase, which is why §1's adoption trigger names them explicitly. Building TOTP enrolment, recovery codes and rate-limited verification by hand for a product with no users would be effort spent in the one place a managed provider is clearly better.
- **Password reset by email, and any email at all.** No `email` column, no sending domain, no SMTP. `ZLCG_REGISTRATION_MODE=invite` removes the need for verification, and reset for a handful of known people is `python -m server.admin_cli reset-password <user>`. Adding an `email` column is a one-line ladder entry whenever it is genuinely needed; adding one now with nothing reading it is not.
- **An audit-log UI.** A10 is answered with the table plus `GET /api/admin/audit` returning JSON. A React admin surface is a separate piece of work with its own design, and the operational need — "show me the failed logins" — is met by an endpoint and `curl`.
- **A global per-IP rate limiter on every route.** Argued against in §7. Bounding the abusable routes is the fix; a global limiter high enough not to break the grid protects nothing and is the easiest thing here to get subtly wrong.
- **Moving anything to Postgres or Supabase.** §1, with the trigger conditions that would reopen it.
- **CSP enforcement without a browser check.** Ship `report` and verify. An enforced CSP that breaks the MSG tab will be reported as a backend outage and cost more to diagnose than the header is worth.
- **Session revocation per individual session.** `GET /api/auth/sessions` lists them and `POST /api/auth/logout-all` kills them all. Revoking one specific session needs a stable public handle for it, and a token prefix is the obvious candidate and the wrong one — it narrows a brute force for no benefit the user can act on.
- **Rate limiting the four LLM routes with a burst window on top of the daily budget.** The per-user daily ceiling of 12 already bounds them. Two mechanisms guarding one resource is two places for the limits to disagree — the same argument CLAUDE.md §5.7 makes against a second sweep implementation.