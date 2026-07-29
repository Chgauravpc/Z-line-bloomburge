# Industry readiness — problem list

Findings only — 45 of them. Read line by line across `server/` (15,466 lines) and
`zentinel-ai/src/` (12,487 lines) on 2026-07-29 at `619b5f2`, plus the repository's own
supply-chain posture checked against the GitHub API on 2026-07-30. Severity is judged against a
hosted, multi-customer deployment — on a laptop behind localhost most of the Blocking items look
harmless, which is why none of them has bitten yet.

The remediation backlog, the effort estimates and the full reasoning behind each finding are
in [INDUSTRY-READINESS.md](INDUSTRY-READINESS.md).

## Authentication & authorization

| # | Severity | Problem |
|---|---|---|
| A1 | **Blocking** | **13 of 16 routers require no auth.** `get_current_user` is wired only into `auth`, `keys`, `messages`. Open to anyone: `universe`, `feed`, `history`, `world`, `econ`, `news`, `sec`, `copilot`, `model_copilot`, `ferc`, `eia`, `puc`, `stream` (`server/main.py:373-388`). The login gate (`login-gate.tsx:12`) hides the UI, not the data. |
| A2 | **Blocking** | **LLM endpoints open and spend a shared key.** `/api/copilot` and `/api/model/chat` reach OpenRouter on one server key against a *global* 50/day counter with no per-caller dimension (`llm_budget.py:11,42`). One anonymous loop drains every user's quota; costs real money on a paid tier. |
| A3 | Critical | **Anonymous financial-document upload and download.** `model_copilot.py:1058` accepts anyone's financials; `:1083` serves the built workbook to whoever holds the token — no owner, no revocation, and the token sits in a URL path that proxies and browser history record. |
| A4 | Critical | **No authorization model.** No roles, permissions, organizations or tenancy. `users` is id/username/hash/timestamp (`db.py:8-13`). No administrator concept at all. |
| A5 | Critical | **Open registration.** A 3–24 character username and an 8-character password is the whole gate (`routers/auth.py:41`). No invite, allowlist, approval or email verification. |
| A6 | Critical | **No rate limiting anywhere.** Zero middleware on the app. `/api/auth/login` takes unlimited attempts with no lockout, no backoff, no CAPTCHA, and no failed attempt is recorded. The `*RATE_LIMIT*` constants in `config.py` all govern *outbound* calls to Yahoo/FERC/EIA. |
| A7 | Critical | **No security headers.** No CSP, HSTS, `X-Content-Type-Options`, `X-Frame-Options`/`frame-ancestors` or `Referrer-Policy`. The missing CSP matters more than usual because of D2. |
| A8 | High | **No account lifecycle.** No `UPDATE users` or `DELETE FROM users` exists anywhere → no password change, no reset, no deletion, no deactivation. The table has no email column to build a reset on. No MFA/TOTP, and no SSO (OIDC, SAML, SCIM). |
| A9 | High | **Session hygiene.** 30-day TTL (`auth.py:12`) with no rotation on login, no absolute lifetime cap, no idle timeout, no "sign out of all devices", and no IP/user-agent/device record. Expired rows are never swept — the only `DELETE FROM sessions` is logout (`auth.py:45`). |
| A10 | High | **No audit log.** Nothing records a login, failed login, logout, key publication, message send, model build or document download. After an incident there is no way to establish what happened. |
| A11 | Medium | **The API schema is public.** `/docs`, `/redoc` and `/openapi.json` are served to anonymous callers (`spa.py:29`), handing over a complete map of every endpoint. |
| A12 | Low | **Password-length 500.** `register` validates a minimum of 8 and no maximum (`routers/auth.py:45`); on the installed bcrypt 5.0.0 `hashpw` raises above 72 bytes, so a long password returns HTTP 500 instead of 400. `requirements.txt` pins only `bcrypt>=4.0`, and older 4.x truncates silently instead — so the behaviour varies by install. No complexity or breached-password check. |

## Data protection & privacy

| # | Severity | Problem |
|---|---|---|
| D1 | **Blocking** | **One local disk, no backup.** `zlcg.db` holds every account, every session and all E2EE identity key material (`db.py:5`). No automated backup, replication, point-in-time recovery, offsite copy or encryption at rest. One disk failure or ransomware event is permanent, total loss. |
| D2 | Critical | **Decrypted message plaintext stored unencrypted in the browser.** `logMessage` writes cleartext straight into IndexedDB (`olm/messenger.ts:207-223`). The server holds only ciphertext while the browser holds a permanent unencrypted transcript, readable by any XSS (no CSP — A7) or by anyone with the machine's profile. The pickle key also derives from the login password, the same secret the server receives in plaintext at login. |
| D3 | Critical | **No device verification, so the server can MITM the E2EE.** `claim_keys` hands over the peer's identity keys (`keys.py:64-90`) and the ed25519 signing key is stored but never used to verify anything. No fingerprint or safety-number UI, no cross-signing, unsigned one-time keys. |
| D4 | High | **No retention, deletion or erasure.** No `DELETE FROM messages` exists — messages are kept forever with no expiry, no delete-for-me and no delete-for-everyone. No export, no account deletion, no consent record, so GDPR/CCPA subject-access and erasure requests cannot be served. A real personal email is hardcoded as a constant (`config.py:1651`). |
| D5 | High | **Public user directory.** `GET /api/users` returns every username on the deployment to any authenticated caller (`messages.py:33-39`), with no privacy setting or scoping — on a multi-customer host that leaks the client list to every client. |
| D6 | High | **Portfolio state is client-side only.** Positions, orders and the watchlist live solely in `localStorage` (`positions.ts:29`, `orders.ts:30`, `watchlist.ts:8`). Clearing browser data destroys them, they do not follow the user to another device, they are never backed up, and the server cannot alert or report against them. |
| D7 | Medium | **Unbounded writes.** `ciphertext` is an unconstrained `str` (`messages.py:20`) and no request body size limit is configured, so any account can fill the disk cheaply. The 2 MB modeling upload cap (`uploads.py:78`) got this right. |
| D8 | Medium | **One-time-key exhaustion.** `claim_keys` consumes a prekey per call with no rate limit (`keys.py:76-83`), so any account can drain another's in a loop. New conversations with that user then fail until they reopen Messages. |
| D9 | Medium | **No secret management.** Call-time env reads are the right pattern and keep keys off disk in the app, but there is no secret store, no rotation procedure, no expiry tracking, and an unencrypted `.env` in the repo root is the documented delivery mechanism. No per-user API key concept. |

## Reliability & operations

| # | Severity | Problem |
|---|---|---|
| O1 | **Blocking for scale** | **Single-process by construction.** The quote cache (`cache.py:30`), modeling stores (`modeling/store.py:53-54`), both WebSocket registries (`stream.py:12`, `messages.py:15`) and the LLM budget (`llm_budget.py:11`) are process dicts. `--workers 2` breaks downloads roughly half the time and doubles the outbound request rate. No horizontal scaling, no HA, no zero-downtime deploy. *Known — RUNBOOK §9.* |
| O2 | Critical | **`/ws/quotes` is unauthenticated and uncapped.** Every socket is accepted with no session check and no connection limit (`stream.py:31-34`), then fed a broadcast every 250 ms. A loop of anonymous sockets is a cheap DoS on the tick feed. `/ws/messages` does check (`messages.py:105-109`); this one does not. |
| O3 | High | **No observability.** `logging.basicConfig` to stderr and nothing else (`main.py:22`) — no structured logs, shipping, retention, metrics, tracing, uptime monitoring or alerting. The only frontend error hook calls `window.__lovableEvents` (`lovable-error-reporting.ts:23`), a scaffold leftover absent in self-hosted deployments, so every production frontend crash is lost. `/api/stream/health` does not distinguish liveness from readiness. |
| O4 | High | **No deployment automation.** No Dockerfile, compose file, IaC or deploy pipeline. The documented procedure is a manual pull, pip install, npm build, source `.env`, run uvicorn — a human following prose, with no rollback. |
| O5 | High | **No `zlcg.db` migration system.** `CREATE TABLE IF NOT EXISTS` only (`db.py:7-51`), so any column change on live account data is a manual intervention. The three rebuildable data DBs have versioned init; the irreplaceable one does not. *Known — RUNBOOK §8.* |
| O6 | Medium | **SQLite write contention surfaces as 500s.** A connection per call with no `timeout=` and no WAL pragma for `zlcg.db` (`db.py:61-72`), so concurrent writers raise `OperationalError: database is locked`, which nothing catches. `ferc.db` runs in WAL; the one taking user writes does not. |
| O7 | Medium | **No security scanning in CI.** The workflow is more thorough than it first appears — pytest on 3.10 and 3.13, `tsc --noEmit`, `eslint .`, the build, and an assertion that the build emitted a shell — but none of it is *security* scanning: no `pip-audit`, Dependabot, SAST, secret scanning, container scan or license check, and `npm ci --no-audit` (line 64) explicitly turns off the one check that was available. See also S6, S7. |
| O8 | Medium | **Authorization is untested, because there is none.** The suite is strong on modeling correctness and covers the session cookie flags carefully, but no test anywhere asserts that an endpoint rejects an anonymous caller — consistent with A1. |
| O9 | Medium | **Long-session degradation is the known top operational risk.** RUNBOOK §4.1 names the yfinance throttle feedback loop and says prices stall during market hours. No load test, soak test or capacity model, so the ceiling is unknown. |

## UI / UX

| # | Severity | Problem |
|---|---|---|
| U1 | High | **Desktop-only in practice.** The viewport meta tag is correct, but the sidebar is `hidden` until the `xl` breakpoint (`terminal-sidebar.tsx:26`) with no mobile equivalent, only 3 of 12 routes carry any responsive classes, the universe grid is a fixed `max-h-[720px]` scroll box (`universe-table.tsx:124`), and `useIsMobile` is consumed only inside unused shadcn code. On a phone the primary navigation is unreachable. |
| U2 | High | **The F1–F12 bar advertises shortcuts that do not exist.** Twelve buttons labelled `F1 UNIVERSE` … `F12 AI CONSOLE`, but no handler binds any function key — the only global listeners are Escape, Cmd/Ctrl-K and Cmd/Ctrl-J. F5 still reloads and F12 still opens devtools. The bar reads as a Bloomberg keypad and works only as click targets. |
| U3 | High | **Accessibility is close to absent.** Across every hand-written component: 14 `aria-label`, 2 `aria-busy`, 1 `aria-hidden`. Data tables have no `caption`, no `scope` on headers and no row semantics; there is no skip link, no focus trap or restoration on the AI console slide-over, and colour is load-bearing for up/down with no non-colour cue. Fails WCAG 2.1 AA broadly, which blocks public-sector and most enterprise procurement. |
| U4 | Medium | **No login or account recovery UX.** No forgot-password link (nothing to link to — A8), no strength meter, no show-password toggle, no caps-lock hint, and no distinct feedback for a rate-limited attempt (nothing rate-limits — A6). Backend `detail` strings are shown verbatim (`login-gate.tsx:47-51`) — defensible for usability, but it leaks validation specifics. |
| U5 | Medium | **No first-run experience.** No onboarding, no empty-state guidance for a new account, no in-app help or shortcut reference, no product tour. A new user lands in a dense twelve-route terminal with no orientation. |
| U6 | Low | **No internationalization.** All copy is hardcoded English; currency and number formatting assume USD; no locale, timezone or RTL support. |
| U7 | Low | **Google Fonts on every cold load.** *Known — RUNBOOK §9.* Cosmetic on a firewalled host, but a third-party request on every visit: a privacy-policy line item and a CSP complication. |

## Supply chain & release engineering

The repository's own posture, as opposed to the code in it. Checked against the GitHub API on
2026-07-30, not inferred from the tree.

| # | Severity | Problem |
|---|---|---|
| S1 | Critical | **No branch protection on `main`, and none is available on the current plan.** `GET /repos/:owner/:repo/branches/main/protection` returns 404 and `/rulesets` returns 403 *"Upgrade to GitHub Pro or make this repository public"* — the repo is private on a free plan. So there are no required reviews, no required status checks, no push restriction, no signed-commit requirement and no force-push block: CI runs on every PR but **cannot gate a merge**, and anyone with write access can push straight to `main` or rewrite its history. This is the control that makes every other control durable, so it ranks above the rest of this table. |
| S2 | High | **Actions pinned by mutable tag, not commit SHA.** `actions/checkout@v4`, `actions/setup-python@v5`, `actions/setup-node@v4`. A retagged or compromised upstream action executes inside a workflow holding a repository-scoped token. |
| S3 | High | **No `permissions:` block on the workflow,** so `GITHUB_TOKEN` inherits the repository default scope instead of least privilege (`contents: read` is all this workflow needs). |
| S4 | High | **No Python lockfile.** `requirements.txt` declares floors (`fastapi>=0.115`, `bcrypt>=4.0`) with nothing pinned, so two installs a week apart are different software and CI cannot reproduce a past run. This is the *cause* of A12 — the password-length behaviour varies because the bcrypt major does. The frontend gets this right: a committed `package-lock.json` plus `npm ci`, added after an unpinned float broke an unrelated PR. |
| S5 | High | **No release engineering.** No version scheme (`package.json` carries no `version`), no changelog, no git tags, no GitHub releases, no build artefact retained. There is no way to say what is deployed, diff two deploys, or roll back to a known-good state — a gap that matters more once anything in Phase 1 has shipped. |
| S6 | Medium | **No Python quality gates.** No ruff, flake8, black or mypy; no coverage measurement and no threshold; no pre-commit hooks; no `pyproject.toml` or `setup.cfg`. The asymmetry is the point: the frontend is typechecked *and* linted in CI, and the 15,466-line backend is neither. |
| S7 | Medium | **`npm ci --no-audit` disables the one dependency check that was wired up** (workflow line 64). Defensible as a speed and flake decision, but it means no dependency vulnerability signal exists on either side of the stack. |
| S8 | Low | **Workflow hygiene.** No `concurrency` group, so pushes in quick succession run redundantly and can finish out of order; no `timeout-minutes`, so a hung job runs to the platform ceiling; no environment protection rules (there are no environments). |

---

**Not on this list, deliberately.** Several things are already right and the gaps above should not
be read as a verdict on the whole codebase: bcrypt password hashing with per-password salts,
256-bit server-side session tokens with `HttpOnly`/`SameSite=Lax` pinned by test, a genuinely
sandboxed model-SQL gateway (`ferc_sql.py:31-50` — default-deny authorizer, `ATTACH` denied, row
cap, wall-clock watchdog), one-origin-by-design so there is no CORS-with-credentials surface,
traversal-checked static serving, in-memory-only document parsing, and the explicit
loading/error/empty panel states that replaced mock data.
