# Industry readiness

A line-by-line audit of `server/` (15,466 lines) and `zentinel-ai/src/` (12,487 lines),
read on 2026-07-29 at `619b5f2`, against what a paying customer's security review would
ask for. Every finding below carries the file and line it was read from.

45 findings and 48 remediation items in four phases. The **supply chain and release
engineering** section was added on 2026-07-30, after review pointed out that the first pass
audited the code tree and skipped the pipeline around it — branch protection, token scope,
action pinning, dependency locking, release artefacts. That section is checked against the
GitHub API rather than inferred from the tree, and it corrected one earlier finding: O7
understated what CI already does.

This is an assessment plus a feature backlog, not a plan of work. Nothing here is
implemented.

## What is already right

Worth stating first, because it changes what the gaps mean and several of them are
deliberate:

- Passwords are bcrypt-hashed with a per-password salt (`server/auth.py:20-28`), never
  stored or logged in the clear.
- Session tokens are 256 bits from `secrets.token_urlsafe` (`server/auth.py:32`), server-side
  in a table, and the cookie is `HttpOnly` + `SameSite=Lax` with a `Secure` flag pinned by
  test (`tests/test_auth_session.py:34-52`). `SameSite=Lax` is what carries most of the CSRF
  weight today, and it is a real defence, not an accident.
- The browser login gate does not fake a session — it asks `/api/auth/me` and trusts only the
  server's answer (`zentinel-ai/src/lib/session-auth.ts:40-49`). The comment there records that
  it used to be a hardcoded `root`/`root` in the bundle. That regression is fixed.
- Messaging is genuinely end-to-end encrypted with Olm; the server stores ciphertext and
  never holds a private key (`server/db.py:38-46`, `zentinel-ai/src/lib/olm/messenger.ts`).
- The model-generated SQL gateway is properly sandboxed: default-deny authorizer, `ATTACH`
  denied so a query cannot reach `zlcg.db`, an allowlist of readable objects, a row cap and a
  wall-clock watchdog (`server/ferc_sql.py:31-50`). This is the strongest security code in the
  repo and it has a test.
- One origin by design, so no CORS-with-credentials surface and no `SameSite=None`
  (`server/spa.py:1-16`). Static path resolution is traversal-checked (`server/spa.py:52-63`).
- Uploaded workbooks are parsed in memory and never written to disk
  (`server/modeling/uploads.py:1-11`, `server/modeling/store.py:1-9`).
- Every data surface has explicit loading / error / empty states rather than mock data
  (`zentinel-ai/src/components/panel-state.tsx`), and staleness is modelled in the API
  (`server/models.py:69-84`).
- `.env` and all five `.db` files are correctly gitignored; nothing sensitive is tracked.
- `docs/RUNBOOK.md` §8 and §9 already document the single-worker constraint, the absent
  migration system, the `SESSION_COOKIE_SECURE` pre-TLS step, the Google Fonts dependency and
  the backup requirement. Those are known, not discoveries — they are folded into the backlog
  below with that noted.

---

## Findings

Severity is judged against a hosted, multi-customer deployment. On a laptop behind localhost
most of the Blocking items look harmless — which is exactly why none of them has bitten yet.

### Authentication and authorization

**A1 — BLOCKING. Thirteen of sixteen routers require no authentication at all.**
`get_current_user` appears in exactly three routers: `auth`, `keys`, `messages`. Everything
else registered at `server/main.py:373-388` — `universe`, `feed`, `history`, `world`, `econ`,
`news`, `sec`, `copilot`, `model_copilot`, `ferc`, `eia`, `puc`, `stream` — answers any caller
on the network. The login gate at `zentinel-ai/src/components/login-gate.tsx:12` hides the UI,
not the data: `curl http://host:8000/api/universe` returns the full payload with no cookie.
So "there is no authentication" is accurate for the entire data plane. The gate is a curtain.

**A2 — BLOCKING. The LLM endpoints are unauthenticated and spend a shared key.**
`POST /api/copilot` and `POST /api/model/chat` (`server/routers/model_copilot.py:1095`) reach
OpenRouter with one server-side key (`server/llm.py:25`) against a daily budget that is a
single global counter with no per-caller dimension (`server/llm_budget.py:11,42`;
`LLM_DAILY_REQUEST_BUDGET = 50`, `config.py:1708`). One anonymous script drains every user's
quota for the day in seconds, and on a paid tier spends real money. `.env.example` already
warns the quota is per-account and shared; nothing enforces a share.

**A3 — CRITICAL. Anonymous financial-document upload and download.**
`POST /api/model/upload` (`server/routers/model_copilot.py:1058-1073`) accepts a spreadsheet
of someone's financials from any caller. `GET /api/model/download/{token}` (`:1083-1085`)
serves a built workbook to whoever presents the token, with no check that the presenter is
who created it. The token is 128 bits (`server/modeling/store.py:33`) so it is not guessable,
but it is a pure bearer capability: no owner, no expiry beyond the 30-minute TTL, no
revocation, and it appears in a URL path where proxies and browser history record it.

**A4 — CRITICAL. No authorization model exists.** No roles, no permissions, no organizations,
no tenancy. `server/db.py:8-13` gives `users` an id, username, hash and timestamp; there is no
`role`, `is_admin`, `org_id` or `tenant_id` anywhere in the schema or the code. Every account
is identical and there is no administrator concept at all.

**A5 — CRITICAL. Registration is open to anyone who can reach the port.**
`POST /api/auth/register` (`server/routers/auth.py:41`) needs only a 3–24 character username
and an 8-character password. No invite, no allowlist, no email verification, no approval. A
public host means a public signup form.

**A6 — CRITICAL. No rate limiting anywhere.** There is no middleware of any kind on the app
(`server/main.py:371-390` registers routers and one static mount, nothing else). `/api/auth/login`
accepts unlimited attempts with no lockout, no backoff and no CAPTCHA, and no failed attempt is
recorded, so a brute-force leaves no trace. The `*RATE_LIMIT*` constants in `config.py` all
govern *outbound* calls to Yahoo, FERC and EIA — none of them protect this server.

**A7 — CRITICAL. No security headers.** No CSP, HSTS, `X-Content-Type-Options`,
`X-Frame-Options`/`frame-ancestors`, or `Referrer-Policy`. The absence of CSP matters more than
usual here: the messaging feature keeps decrypted plaintext in the browser (see D4), so any
injected script reads it.

**A8 — HIGH. Account lifecycle is missing entirely.** No `UPDATE users` or `DELETE FROM users`
exists in the codebase. That means no password change, no password reset, no account deletion,
no deactivation. The `users` table has no email or any other contact column (`server/db.py:8-13`),
so a reset flow cannot be built without a schema change. There is no MFA/TOTP, and no SSO —
no OIDC, SAML or SCIM, which is the first thing an enterprise buyer asks for.

**A9 — HIGH. Session hygiene.** 30-day TTL (`server/auth.py:12`) with: no rotation on login, so
a token captured once stays valid for a month; no absolute lifetime cap and no idle timeout; no
"sign out of all devices" (`delete_session` takes one token, `server/auth.py:43`); no record of
IP, user-agent or device, so a user cannot see or audit their own sessions; and expired rows are
never swept — the only `DELETE FROM sessions` in the repo is logout (`server/auth.py:45`), so
the table grows forever.

**A10 — HIGH. No audit log.** Nothing records a login, a failed login, a logout, a key
publication, a message send, a model build or a document download. After an incident there is
no way to establish what happened, and no way to answer a customer asking who accessed what.

**A11 — MEDIUM. The API schema is public.** `/docs`, `/redoc` and `/openapi.json` are reserved
and served (`server/spa.py:29`), handing an anonymous visitor a complete, accurate map of every
endpoint. That is the right default for development and the wrong one in production.

**A12 — LOW, but a live 500.** `register` validates a password minimum of 8 characters and no
maximum (`server/routers/auth.py:45-46`). With the installed `bcrypt` 5.0.0, `hashpw` raises
`ValueError: password cannot be longer than 72 bytes` — verified by running it — so a 73-byte
password returns HTTP 500 instead of a 400. `requirements.txt` pins only `bcrypt>=4.0`, and
older 4.x truncates silently instead of raising, so the behaviour also varies by install. There
is likewise no complexity requirement and no breached-password check.

### Data protection and privacy

**D1 — BLOCKING. Everything is on one local disk with no backup.** Five SQLite files sit beside
the code: `zlcg.db` (`server/db.py:5`), plus `ferc.db`, `eia.db`, `puc.db`, `rag.db`. `zlcg.db`
holds every account, every session and all E2EE identity key material, and `RUNBOOK.md` §5
correctly calls it the only unrecoverable file. There is no automated backup, no replication,
no point-in-time recovery, no offsite copy and no encryption at rest. One disk failure or one
ransomware event is total, permanent loss of all user accounts and all message key material.
The other four are rebuildable from upstream, which is why they are gitignored — that part is
sound.

**D2 — CRITICAL. Decrypted message plaintext is stored unencrypted in the browser.**
`logMessage` writes the cleartext straight into IndexedDB (`zentinel-ai/src/lib/olm/messenger.ts:207-223`,
`text` field of `MessageRow` at `idb.ts:6-14`). So the server holds only ciphertext while the
browser holds a permanent, unencrypted transcript readable by any XSS (and there is no CSP —
A7) or by anyone with access to the machine's profile. The encryption is strong on the wire and
absent at the endpoint.

Related: the pickle key that protects the Olm account is derived from the login password
(`messenger.ts:17-36`, PBKDF2-SHA256, 150k iterations — a reasonable derivation), but that is
the same secret the server receives in plaintext at every login (`server/routers/auth.py:64`).
The at-rest protection and the server-side credential are therefore not independent, and the
README's claim that keys are "encrypted at rest in IndexedDB with a key derived from your
password" (`README.md:93`) is true of the account pickle and *not* of the message log beside it.
A password change, once one exists (A8), would also orphan the keys with no re-key path.

**D3 — CRITICAL. No device verification, so the server can MITM the E2EE.**
`GET /api/keys/claim/{username}` hands the caller the peer's identity keys
(`server/routers/keys.py:64-90`) and the client uses the curve25519 key immediately
(`messenger.ts:169-177`). The ed25519 signing key is fetched and stored but never used to verify
anything: there is no fingerprint or safety-number UI, no cross-signing, and the one-time keys
are unsigned. A compromised or malicious server substitutes its own keys and reads everything,
undetectably. End-to-end encryption without a verification path authenticates the server's
claims about identity, not identity.

**D4 — HIGH. No retention, no deletion, no erasure.** No `DELETE FROM messages` exists.
Messages are kept forever, with no expiry, no delete-for-me, no delete-for-everyone and no
retention policy. There is no data export, no account deletion (A8) and no consent record, so
GDPR/CCPA subject-access and erasure requests cannot be served at all. Note also a real personal
email address hardcoded as a constant, not configuration (`server/config.py:1651`).

**D5 — HIGH. The user directory is public to every account.** `GET /api/users` returns every
username on the deployment to any authenticated caller (`server/routers/messages.py:33-39`),
with no privacy setting and no scoping. On a multi-customer deployment that leaks the client
list to every client.

**D6 — HIGH. Client-side-only portfolio state.** Positions, orders and the watchlist live solely
in `localStorage` (`zentinel-ai/src/lib/positions.ts:29`, `orders.ts:30`, `watchlist.ts:8`).
Clearing browser data destroys them, they do not follow the user to a second device or browser,
they are never backed up, and the server cannot see them — so nothing server-side can alert,
report or reconcile against a portfolio.

**D7 — MEDIUM. Unbounded writes.** `ciphertext` is an unconstrained `str`
(`server/routers/messages.py:20`) and no request body size limit is configured anywhere, so any
account can fill the disk cheaply. The modeling upload is properly capped at 2 MB
(`server/modeling/uploads.py:78`) — that path got it right.

**D8 — MEDIUM. One-time-key exhaustion.** `claim_keys` marks a prekey consumed per call
(`server/routers/keys.py:76-83`) with no rate limit, so any account can drain another user's
prekeys in a loop. Once drained, new conversations with that user fail until they reopen the app
(`messenger.ts:170-174` raises), and replenishment only triggers when the *owner* next loads
Messages (`messenger.ts:88-100`).

**D9 — MEDIUM. No secret management.** Keys are read from the process environment at call time
(`server/llm.py:25`, `ferc_client.py:21`, `eia_client.py:23`, `embeddings.py:22`), which is the
right pattern and keeps them off disk in the app. But there is no secret manager, no rotation
procedure, no expiry tracking, and an unencrypted `.env` in the repo root is the documented
delivery mechanism (`RUNBOOK.md` §1). There is also no per-user API key concept, which is what
would make A2's quota problem solvable.

### Reliability and operations

**O1 — BLOCKING for scale. The architecture is single-process by construction.** Documented at
`RUNBOOK.md` §9 and accurate: the quote cache is a process dict (`server/cache.py:30`), so are
the modeling upload and workbook stores (`server/modeling/store.py:53-54`), the two WebSocket
registries (`server/routers/stream.py:12`, `messages.py:15`) and the LLM budget counter
(`server/llm_budget.py:11`). `--workers 2` breaks downloads roughly half the time and doubles
the outbound request rate. Consequence: no horizontal scaling, no high availability, no
zero-downtime deploy, and every restart drops all sessions' in-flight state.

**O2 — CRITICAL. `/ws/quotes` is unauthenticated and unbounded.** `server/routers/stream.py:31-34`
accepts every socket and adds it to `CLIENTS` with no session check (contrast `/ws/messages`,
which does check — `messages.py:105-109`) and no cap on connections. Each client then receives a
broadcast every 250 ms (`config.py:1648`). An anonymous client opening sockets in a loop is a
cheap, effective denial of service against the tick feed every other user depends on.

**O3 — HIGH. No observability.** `logging.basicConfig(level=logging.INFO)` to stderr
(`server/main.py:22`) and nothing else: no structured logs, no log shipping or retention, no
metrics endpoint, no tracing, no uptime monitoring, no alerting. The only error-reporting hook in
the frontend calls `window.__lovableEvents` (`zentinel-ai/src/lib/lovable-error-reporting.ts:23`),
a leftover from the Lovable scaffold that does not exist in a self-hosted deployment — so every
production frontend crash is reported to nothing and lost. `/api/stream/health` is the only
health surface and it does not distinguish liveness from readiness.

**O4 — HIGH. No deployment automation.** No Dockerfile, no compose file, no IaC, no deploy
pipeline. The documented procedure is a manual `git pull`, `pip install`, `npm ci && npm run
build`, source `.env`, run uvicorn (`RUNBOOK.md` §9). Reproducing the host is a human following
prose, and there is no rollback.

**O5 — HIGH. No `zlcg.db` migration system.** Already in `RUNBOOK.md` §8. The schema is
`CREATE TABLE IF NOT EXISTS` only (`server/db.py:7-51`), so any column change on live account
data is a manual intervention. The three data DBs do have versioned init (`init_ferc_db` returns
a schema version, `main.py:295`) — the one holding irreplaceable data is the one that does not.

**O6 — MEDIUM. SQLite write contention will surface as 500s.** `get_db` opens a connection per
call with no `timeout=` argument and no WAL pragma for `zlcg.db` (`server/db.py:61-72`), so
concurrent writers hit the 5-second default and raise `OperationalError: database is locked`,
which no handler catches. `ferc.db` runs in WAL mode (its `-wal`/`-shm` files are on disk);
`zlcg.db`, the one taking user writes, does not.

**O7 — MEDIUM. No security scanning in CI.** The workflow does more than a first read suggests —
pytest on 3.10 and 3.13, `npx tsc --noEmit`, `npx eslint .`, `npm run build`, and an assertion
that the build actually emitted a shell (`.github/workflows/tests.yml:66-78`). What it has none of
is *security* scanning: no `pip-audit`, no Dependabot, no CodeQL/SAST, no secret scanning, no
container scan, no license check — and `npm ci --no-audit` (line 64) switches off the one check
that came for free. See S6 and S7.

**O8 — MEDIUM. Authorization is untested because there is none.** The suite is 41 files and
genuinely good on modeling correctness and no-fabrication, and `tests/test_auth_session.py`
covers the cookie flags carefully. But no test anywhere asserts that an endpoint rejects an
anonymous caller — consistent with A1. Once auth is added, that is the regression surface that
matters most, and it is currently empty.

**O9 — MEDIUM. Long-session degradation is the known top operational risk.**
`RUNBOOK.md` §4.1 names the yfinance throttle feedback loop and says prices stall during market
hours. There is no load test, no soak test and no capacity model, so the ceiling is unknown.

### UI and UX

**U1 — HIGH. The product is desktop-only in practice.** The viewport meta tag is correct
(`__root.tsx:82`), but: the right sidebar is `hidden` until the `xl` breakpoint
(`terminal-sidebar.tsx:26`) with no mobile equivalent; only 3 of 12 routes carry any responsive
classes at all (`econ`, `portfolio`, `world`); the universe grid is a fixed `max-h-[720px]`
scroll box (`universe-table.tsx:124`); `useIsMobile` exists but is consumed only inside the
unused shadcn `sidebar.tsx`. On a phone this renders as a desktop layout, and the primary
navigation is unreachable.

**U2 — HIGH. The F1–F12 bar advertises shortcuts that do not exist.** `function-key-bar.tsx`
renders twelve buttons labelled `F1 UNIVERSE` … `F12 AI CONSOLE`, but no handler binds any
function key: the only global key listeners in the app are Escape (`ai-console.tsx:37`), Cmd/Ctrl-K
(`command-bar.tsx:70`) and Cmd/Ctrl-J (`top-nav-controls.tsx:13`). Pressing F5 reloads the page and
F12 opens devtools, as always. The bar reads as a Bloomberg keypad and works only as a row of
click targets — the affordance it presents is the one thing it does not do.

**U3 — HIGH. Accessibility is close to absent.** Across every hand-written component: 14
`aria-label`s, 2 `aria-busy`, 1 `aria-hidden`. Data tables have no `caption`, no `scope` on
headers and no row semantics for a screen reader; there is no skip-to-content link, no focus trap
or focus restoration on the AI console slide-over, and colour is load-bearing for up/down with no
non-colour cue. This fails WCAG 2.1 AA broadly, which blocks public-sector and most enterprise
procurement outright.

**U4 — MEDIUM. Login and account UX has no recovery path.** No forgot-password link (nothing to
link to — A8), no password strength meter, no show-password toggle, no caps-lock hint, and no
distinct feedback for a rate-limited attempt (nothing rate-limits — A6). Backend `detail` strings
are shown to the user verbatim (`login-gate.tsx:47-51`), which is a deliberate and defensible
choice for usability but leaks validation specifics.

**U5 — MEDIUM. No first-run experience.** No onboarding, no empty-state guidance for a new
account, no in-app help or keyboard-shortcut reference, no product tour. A new user lands in a
dense twelve-route terminal with no orientation. The panel-level empty states
(`panel-state.tsx:73-89`) are good and are the foundation to build this on.

**U6 — LOW. No internationalization.** All copy is hardcoded English; currency and number
formatting assume USD (`lib/format.ts`); no locale, timezone or RTL support.

**U7 — LOW. Google Fonts on every cold load.** Already documented (`RUNBOOK.md` §9,
`__root.tsx:102-107`). Cosmetic on a firewalled host, but it is a third-party request on every
visit — a privacy-policy line item and a CSP complication.

### Supply chain and release engineering

The repository's own posture rather than the code inside it. This section was added on 2026-07-30
after review pointed out that the first pass audited the tree and skipped the pipeline around it.
Checked against the GitHub API, not inferred.

**S1 — CRITICAL. There is no branch protection on `main`, and none is available on this plan.**
`GET /repos/:owner/:repo/branches/main/protection` returns 404, and `/rulesets` returns 403
*"Upgrade to GitHub Pro or make this repository public"* — the repository is private on a free
plan. So: no required reviews, no required status checks, no restriction on who can push, no
signed-commit requirement, no force-push block. CI runs on every pull request and **cannot block a
merge**, which reduces it to advice. Anyone with write access can push directly to `main` or
rewrite its history, and `CLAUDE.md` §7's "never push to `main`" is a convention with nothing
enforcing it. This ranks above everything else in this section because it is the control that makes
the other controls durable: a rule that can be bypassed silently is not a rule. Resolving it needs
a plan change (Pro, or public) — worth knowing before it is filed as a config task.

**S2 — HIGH. Actions are pinned by mutable tag, not commit SHA.** `actions/checkout@v4`
(`tests.yml:23,48`), `actions/setup-python@v5` (`:25`), `actions/setup-node@v4` (`:50`). A tag is
a moving pointer: a retagged or compromised upstream release executes inside a workflow that holds
a repository-scoped `GITHUB_TOKEN`, with no review and no signal.

**S3 — HIGH. The workflow declares no `permissions:` block,** so `GITHUB_TOKEN` inherits the
repository default rather than least privilege. Nothing in this workflow needs more than
`contents: read`. Combined with S2, a compromised action inherits whatever the default grants.

**S4 — HIGH. There is no Python lockfile.** `requirements.txt` declares floors only —
`fastapi>=0.115`, `bcrypt>=4.0`, `uvicorn[standard]>=0.32` — so two installs a week apart are
different software, CI cannot reproduce a past run, and an upstream release can turn the build red
with no change on this side. This is not a separate problem from A12; it is A12's **cause**. The
password-length behaviour varies by install precisely because the bcrypt major floats: 5.0.0 raises
where 4.x truncates. The frontend already solved this and the comment at `tests.yml:59-62` records
why — a committed `package-lock.json` and `npm ci`, added after an unpinned float broke an
unrelated backend PR. The backend never got the same treatment.

**S5 — HIGH. No release engineering.** No version scheme (`zentinel-ai/package.json` carries no
`version` field at all), no changelog, no git tags, no GitHub releases, no retained build artefact.
There is no way to state what is deployed, diff two deployments, or return to a known-good build.
That is tolerable while the only deployment is a laptop; it stops being tolerable the moment
Phase 1 ships something a user depends on.

**S6 — MEDIUM. The backend has no quality gates.** No ruff, flake8, black or mypy; no coverage
measurement and no threshold; no pre-commit hooks; no `pyproject.toml` or `setup.cfg`. The
asymmetry is the finding rather than the absence: the frontend is both typechecked and linted in CI
(`tests.yml:66-70`), and the 15,466-line Python backend is neither. A codebase whose central rule
is "never let a wrong number reach a cell" has no static analysis on the half that computes.

**S7 — MEDIUM. `npm ci --no-audit` disables the one dependency check that was wired up**
(`tests.yml:64`). Defensible as a speed and flake decision — `npm audit` fails on transitive
advisories with no fix available — but the effect is that neither side of the stack emits a
dependency vulnerability signal.

**S8 — LOW. Workflow hygiene.** No `concurrency` group, so pushes in quick succession run
redundantly and can complete out of order; no `timeout-minutes`, so a hung job runs to the platform
ceiling and consumes the runner budget; no environments, so no environment protection rules exist
to attach a deploy gate to later.

---

## The backlog

Grouped by what has to be true before the next group matters. Effort is engineering time for
one developer familiar with this codebase.

### Phase 1 — Cannot host this for anyone but yourself (2–3 weeks)

Everything here is a precondition for a second user existing.

| # | Feature | Addresses | Effort |
|---|---|---|---|
| 1.1 | **Require a session on every data router.** Add `dependencies=[Depends(get_current_user)]` at `include_router` for all thirteen, with a deliberate, documented public allowlist (health only). | A1 | 1 d |
| 1.2 | **Authorization test suite.** One test per router asserting 401 without a cookie, run in CI. This is what stops 1.1 from silently regressing. | O8 | 1 d |
| 1.3 | **Rate limiting.** Per-IP and per-account, strictest on `/api/auth/*`, `/api/copilot`, `/api/model/*`, `/api/keys/claim`. Progressive lockout and failed-attempt logging on login. | A6, D8 | 2 d |
| 1.4 | **Security headers middleware.** CSP (tight — D2 depends on it), HSTS, `X-Content-Type-Options`, `frame-ancestors`, `Referrer-Policy`. | A7 | 1 d |
| 1.5 | **Own the download token.** Bind upload and workbook tokens to the creating session; reject a mismatch; move the token out of the URL path. | A3 | 1 d |
| 1.6 | **Per-user LLM budget.** Replace the global counter with per-account accounting, a per-user daily cap, and a visible remaining-quota indicator. | A2 | 2 d |
| 1.7 | **Authenticate `/ws/quotes`** and cap connections per account. | O2 | 0.5 d |
| 1.8 | **Close registration.** Invite codes or an admin-approval queue; email on the user record; verification before first login. | A5 | 3 d |
| 1.9 | **Automated encrypted backups of `zlcg.db`,** offsite, with a documented and *rehearsed* restore. Nothing else in Phase 1 matters if this file is lost. | D1 | 2 d |
| 1.10 | **Session hardening.** Rotate the token on login, add an absolute cap and an idle timeout, sweep expired rows on a schedule, record IP/user-agent, and add "sign out everywhere". | A9 | 2 d |
| 1.11 | **Fix the password-length 500** and pin `bcrypt` to a single major version. | A12 | 1 h |
| 1.12 | **Turn off public API docs** in production, and set `SESSION_COOKIE_SECURE` from the environment rather than a source constant. | A11 | 2 h |
| 1.13 | **Branch protection on `main`** — required PR review, required status checks, no force-push, restricted push access. Needs a plan change first (Pro, or public), so raise it now rather than filing it as a toggle. Without this, every rule in Phases 1–4 is bypassable and unenforced. | S1 | 0.5 d + plan |
| 1.14 | **Least-privilege workflow token.** Add `permissions: contents: read` to the workflow. | S3 | 1 h |
| 1.15 | **Pin the Python dependencies.** A lockfile (`pip-compile`/`uv`) or exact pins, so an install is reproducible. Do this with 1.11 — it is the same defect at two altitudes, and pinning bcrypt is what stops A12 recurring. | S4, A12 | 0.5 d |

### Phase 2 — Cannot hold anyone's confidential data (3–4 weeks)

| # | Feature | Addresses | Effort |
|---|---|---|---|
| 2.1 | **Roles and permissions.** At minimum user/admin; an admin surface to list, suspend and delete accounts. | A4 | 1 w |
| 2.2 | **Account lifecycle.** Password change (with key re-wrap for D2's pickle key), reset by email, self-service deletion, deactivation. | A8, D2 | 1 w |
| 2.3 | **Encrypt the local message log**, or drop it and re-derive from the server on demand. A plaintext transcript beside an E2EE wire is the weakest link in the feature. | D2 | 3 d |
| 2.4 | **Device verification UI.** Show and compare ed25519 fingerprints, sign the one-time keys, warn loudly on an identity-key change. Until this exists, the E2EE claim should be stated with the caveat. | D3 | 1 w |
| 2.5 | **Audit log.** Append-only, covering auth events, key operations, message metadata, model builds and downloads; queryable by an admin; retained on a stated schedule. | A10 | 4 d |
| 2.6 | **Server-side portfolio, orders and watchlist.** Per-user tables, so state survives a browser and follows the user. | D6 | 4 d |
| 2.7 | **Retention and erasure.** Message retention policy, delete-for-me and delete-for-everyone, data export, and an account-deletion path that actually erases. | D4 | 1 w |
| 2.8 | **Request and body size limits;** cap `ciphertext` length. | D7 | 0.5 d |
| 2.9 | **Scope the user directory** — opt-in discoverability or org-scoped listing instead of returning everyone. | D5 | 2 d |
| 2.10 | **Migrations for `zlcg.db`** (Alembic or a versioned script runner), applied on startup. Required before any Phase 2 schema change touches live accounts. | O5 | 3 d |
| 2.11 | **WAL plus a busy timeout on `zlcg.db`,** and handle `OperationalError` rather than 500. | O6 | 0.5 d |
| 2.12 | **Secret management.** A real store, documented rotation, and no long-lived `.env` on the host. | D9 | 3 d |

### Phase 3 — Cannot run it as a service (3–4 weeks)

| # | Feature | Addresses | Effort |
|---|---|---|---|
| 3.1 | **Move shared state out of process.** Redis (or Postgres) for the quote cache, modeling stores, WS registry and LLM budget. This is the single unlock for everything else in this phase. | O1 | 2 w |
| 3.2 | **Postgres for `zlcg.db`.** Managed, replicated, with PITR — the durability answer that backups alone are not. | D1, O6 | 1 w |
| 3.3 | **Containerize and automate the deploy.** Dockerfile, compose or Helm, CI/CD with migrations and rollback. | O4 | 1 w |
| 3.4 | **Observability.** Structured JSON logs with shipping and retention, Prometheus metrics, distributed tracing, real error tracking to replace the dead Lovable hook, uptime alerting, and separate `/healthz`/`/readyz`. | O3 | 1 w |
| 3.5 | **Security scanning in CI.** `pip-audit`, Dependabot, SAST, secret scanning, on every PR — and re-enable `npm audit` with a documented allowlist rather than the blanket `--no-audit`. | O7, S7 | 2 d |
| 3.8 | **SHA-pin every action,** with Dependabot raising the bumps so pinning does not mean going stale. | S2 | 0.5 d |
| 3.9 | **Release engineering.** A version scheme, a changelog, tagged releases, a retained build artefact, and a documented rollback to the previous tag. Pairs with 3.3 — a pipeline with nothing to roll back to is half a pipeline. | S5 | 3 d |
| 3.10 | **Backend quality gates.** ruff plus mypy in CI, coverage measured with a floor that ratchets, and pre-commit hooks so it is cheap locally. Start non-blocking and tighten. | S6 | 3 d |
| 3.11 | **Workflow hygiene** — `concurrency` group, `timeout-minutes`, and environments to hang deploy gates on. | S8 | 2 h |
| 3.6 | **Load and soak testing,** and fix the §4.1 yfinance feedback loop the runbook already names. | O9 | 1 w |
| 3.7 | **Zero-downtime deploys and HA** — follows from 3.1 and 3.3. | O1 | 3 d |

### Phase 4 — Cannot sell it (4–6 weeks)

| # | Feature | Addresses | Effort |
|---|---|---|---|
| 4.1 | **Multi-tenancy.** Organizations, per-org data isolation enforced at the query layer, org-scoped admin. | A4 | 2 w |
| 4.2 | **SSO and enterprise identity.** OIDC and SAML, SCIM provisioning, enforced MFA/TOTP with recovery codes. | A8 | 2 w |
| 4.3 | **Accessibility to WCAG 2.1 AA.** Table semantics, focus management, skip links, non-colour cues, keyboard coverage, screen-reader pass, then an audit. Procurement-blocking, so it belongs here rather than in "polish". | U3 | 2 w |
| 4.4 | **Responsive and mobile layouts** for all twelve routes, with a real mobile navigation to replace the F-key bar. | U1 | 2 w |
| 4.5 | **Bind the F-keys** (or relabel the bar honestly), and publish a shortcut reference. Cheap, and it removes a promise the UI currently breaks. | U2 | 1 d |
| 4.6 | **Compliance posture.** Privacy policy, terms, DPA, records of processing, a documented incident-response plan, and a SOC 2 readiness assessment. Move the hardcoded personal email in `config.py:1651` to configuration. | D4 | 3 w |
| 4.7 | **Onboarding.** First-run tour, per-route empty-state guidance, in-app help and a shortcut cheatsheet. | U5 | 1 w |
| 4.8 | **Login and account UX.** Forgot-password, strength meter, show-password, lockout feedback. Depends on 2.2. | U4 | 3 d |
| 4.9 | **Self-host the two font families;** remove the third-party request. | U7 | 1 h |
| 4.10 | **Internationalization scaffolding** — extract strings, locale-aware number, currency and date formatting. | U6 | 1 w |

---

## The three things to do first

If only a few things get done, these:

1. **Put `Depends(get_current_user)` on the thirteen open routers** (1.1) and add the tests that
   hold it (1.2). It is a day of work and it is the difference between a private tool and a
   public API serving your data and spending your LLM quota to anyone who finds the port.
2. **Get `zlcg.db` backed up offsite, encrypted, with a restore you have actually performed**
   (1.9). It holds every account and all E2EE key material, it is on one disk, and its loss is
   unrecoverable by design.
3. **Rate-limit `/api/auth/login` and the LLM endpoints** (1.3, 1.6). Today an unauthenticated
   loop brute-forces passwords without leaving a log line, or empties the shared model quota
   before anyone else gets a turn.

And one that is not engineering work but gates all of it: **get branch protection onto `main`**
(1.13). It currently cannot be turned on — the repository is private on a free plan, so required
reviews and required status checks are unavailable, CI cannot block a merge, and nothing stops a
direct push or a history rewrite. Every convention in `CLAUDE.md` §7 and every gate added in
Phases 1–4 is advisory until this exists. It needs a billing decision before it needs a
configuration change, which is why it belongs in the same conversation as the three above.
