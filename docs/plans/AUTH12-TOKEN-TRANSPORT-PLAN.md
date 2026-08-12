# AUTH12 — where the Supabase access token lives, and how both WebSockets keep working

> **✅ BUILT, 2026-08-11.** This document was written as a plan and is kept as the record of why
> the transport is what it is. What shipped follows the plan below with **five corrections**, each
> found by building it and each marked inline with **⟢ BUILT:**. Read §10 first if you only want
> the differences. The ledger row in `CLAUDE.md` and the decision write-up in
> `docs/ARCHITECTURE.md` §9 ("AUTH12 — how the token reaches the server") are the durable records;
> this file keeps the reasoning and the rejected options.

Audited at `origin/main` @ `a8cbee2` (2026-08-11). Every state claim below was checked against the
code in this repository, not read off the register — the register's own status column is stale in
both directions and two of the corrections change what AUTH12 has left to do.

AUTH12's row, in full, from `docs/Z-Line-Readiness-Register-v2.docx`:

> Decide where the access token lives, and keep both WebSockets working. A browser WebSocket
> cannot send an Authorization header, which is why `stream.py:39` and the messages socket read
> the session from a COOKIE. If the Supabase token lives only in JS memory or localStorage, both
> sockets break — and the ticking grid is the product. Either the server sets an httpOnly cookie
> holding the access token and owns its refresh, or the handshake carries a short-TTL token in a
> subprotocol. Write down the CSRF consequence of whichever you pick: AC11's Origin check is what
> makes a cookie-authenticated WebSocket safe, and it is only Part today.
>
> **Breaks without it:** The grid and the messenger both stop working the moment auth changes, and
> the obvious fix — putting the token in a query string — writes it into every access log.
>
> **Done when:** both sockets connect after a fresh login and after a token refresh; the token
> appears in no log line; AC11's Origin check is enforced on the upgrade.
>
> Wave 2 — closes A1 O2 — correctness trap. Open · Critical · T1 Deploy · 1 d · phase 3 ·
> depends on AUTH2.

---

## 1. Where the AUTH register actually stands on `main`

The register lists all fifteen AUTH rows as Open. Twelve of them have landed since it was
written. Verified by commit and by reading the code each one claims to have changed:

| Row | Register says | On `main` | Evidence |
| --- | --- | --- | --- |
| AUTH1 identity-provider decision | Open | ✅ Landed | `5703484`; `ARCHITECTURE.md` §9 "Identity provider — reversed 2026-08-09", including the which-database-owns-which-identifier table |
| AUTH2 verify the JWT locally | Open | 🟡 **Half** | `57fb166`. `server/supabase_auth.verify_supabase_jwt` exists, is tested, and **is called by nothing** — its own docstring says the cutover waits on AUTH12 |
| AUTH3 password is key material | Open | ✅ Landed | `1baee40`; `ARCHITECTURE.md` names every sign-in method that must stay disabled |
| AUTH4 pickle-key survival | Open | ✅ Landed | `22acd3f`; password-only sign-in decided, re-wrap primitive in `messenger.ts`, `messenger.test.ts` added with vitest |
| AUTH5 re-key to the Supabase UUID | Open | ✅ Landed | `d064372`, `155d895`; migration 9 re-keyed all twelve user foreign keys |
| AUTH6 never `auth.uid()` | Open | ✅ Landed | `de4c932`; policies read `current_setting('app.user_id', true)` |
| AUTH7 import existing accounts | Open | ✅ Landed | `940ada8`; production `users` is **empty** — nothing to import, checked read-only against the real database |
| AUTH8 delete the duplicate of AC5/AC7/AC8 | Open | ❌ **Open** | no commit; `routers/auth.py` still owns bcrypt, sessions, lockout, password change |
| AUTH9 two-phase erasure | Open | ❌ **Open** | no commit |
| AUTH10 reconcile anonymous access | Open | ✅ Landed | `1ab7ec5` |
| AUTH11 keep the suite offline | Open | ✅ Landed | `14f75bf`; a test fails outright if `requests.get` is called during verification |
| **AUTH12 token transport** | Open | ❌ **Open** | this document |
| AUTH13 outage posture | Open | ✅ Landed | `797c63a`; `RUNBOOK.md` §4.10 |
| AUTH14 two top-severity secrets | Open | ✅ Landed | `f76fa94`, `e52966d` |
| AUTH15 Supabase billing plan | Open | ✅ Landed | `ec037df` |

**Three rows are open: AUTH8, AUTH9 and AUTH12.** AUTH12 is the one everything else waits behind —
AUTH2's verifier, AUTH4's re-wrap primitive and AUTH13's outage state are all *written and unused*,
each explicitly deferred to this row in its own commit message.

### Two corrections that change AUTH12's scope

**AC11 is Done, not Part — one third of AUTH12's "Done when" is already satisfied.** The register's
evidence line reads "the WS-upgrade check is not confirmed for `/ws/quotes`". It is confirmed now:
`server/routers/stream.py`'s `ws_quotes` and `server/routers/messages.py`'s `ws_messages` both call
`middleware.websocket_origin_allowed(...)` and close with `4403` **before** `accept()` and before
the cookie check, deliberately in that order so a cross-site handshake is refused whether or not it
carried a valid session. `ZLCG_WS_ALLOWED_ORIGINS` exists for the reverse-proxy case. So the CSRF
control the row names as a precondition is in place, and AUTH12 must *not regress it* rather than
build it.

**AUTH2 is half-landed, and the half that is missing is the half AUTH12 needs.** The verifier
takes a token and returns claims. Nothing reads a cookie, nothing reads a header, no dependency
calls it. `auth.get_current_user` still does a `sessions`-table lookup. AUTH12 is therefore not
"decide a transport" in the abstract — it is **the cutover**, and the transport decision is the
part of it that cannot be reversed cheaply afterwards.

---

## 2. What is in place today, exactly

| Thing | Where | Detail that matters here |
| --- | --- | --- |
| Session credential | `auth.py` | Opaque `secrets.token_urlsafe(32)`; only its SHA-256 is stored (`_hash_token`), 30-day TTL, idle timeout, `last_seen_at` touch |
| Cookie | `routers/auth.py:41` `_set_session_cookie` | `zlcg_session`, `httponly=True`, `samesite="lax"`, `secure=config.SESSION_COOKIE_SECURE`, `max_age=30d` |
| HTTP auth | `auth.get_current_user` / `_optional` | A single `Cookie(default=None)` parameter. 23 routers and both copilots reach auth through these two functions |
| WS auth | `stream.py`, `messages.py` | Origin check → `user_for_token(websocket.cookies.get(SESSION_COOKIE))` → `close(4401)`. Manual, before `accept()`, because a WebSocket route cannot use an HTTP dependency |
| Frontend transport | `lib/repositories/api-client.ts` | Every call is `fetch(..., { credentials: "include" })`; `wsUrl()` builds `ws(s)://host/path` with **no** token anywhere |
| Frontend session model | `lib/session-auth.ts` | Two states only: `checking` \| `ready`, plus `username: string \| null`. Source of truth is `GET /api/auth/me` |
| Supabase in the browser | — | **Nothing.** No `@supabase/supabase-js` in `zentinel-ai/package.json`. The single mention of Supabase in the whole frontend is a comment in `messenger.ts` pointing at this row |
| Verifier | `server/supabase_auth.py` | ES256 by default, pinned algorithm list, issuer/audience/exp/nbf with 60 s skew, JWKS cached 3600 s with a one-shot refresh on an unseen `kid` |

Two frontend facts that decide the design, both read from the code rather than assumed:

- **Both sockets reconnect blindly, ignoring the close code.** `quotes-stream.ts`'s `ws.onclose`
  schedules a reconnect on a backoff; `messages-stream.ts`'s schedules one at a flat 3000 ms.
  Neither inspects `ev.code`. Today that is merely untidy. After the cutover it is the failure
  mode: an expired access token means `4401` forever, at a fixed interval, with an empty grid and
  nothing on screen saying why. `CLAUDE.md`'s AC11 entry already records this exact symptom from
  the Origin-allowlist misconfiguration — same loop, different cause.
- **There is no third session state to put AUTH13's "sign-in unavailable" into.** `SessionState`
  is `checking` \| `ready`; a failed `me()` collapses to `username: null`, which renders the login
  screen. A Supabase outage would therefore present as *you are signed out*, which is precisely
  the "silent logout" RUNBOOK §4.10 forbids.

---

## 3. The options, and the one to take

The row names two. There is a third worth writing down because it is the one a reader will propose
in review, and it deserves a real answer rather than a reflex.

| | **1 · Server-owned httpOnly cookies** (recommended) | **2 · Token in JS, ticket in a subprotocol** | **3 · Exchange: Supabase verifies the password, the app keeps its own session** |
| --- | --- | --- | --- |
| Where the access token lives | httpOnly cookie the server sets; browser JS can never read it | `supabase-js` memory + localStorage refresh token | Nowhere in the browser — swapped for the existing opaque session at login |
| Both sockets | **Unchanged.** Cookie travels on the handshake exactly as today | Every socket needs `new WebSocket(url, [ticket])` and a `/api/ws-ticket` mint | **Unchanged** |
| HTTP call sites | Unchanged (`credentials: "include"`) | `api-client.ts` gains an `Authorization` header on 5 helpers | Unchanged |
| XSS exposure | Token unreadable by script | Token exfiltratable by any XSS | Nothing to steal but the httpOnly cookie |
| CSRF | Cookie-borne ⇒ relies on `SameSite=Lax` + AC11 Origin on WS + an Origin check on state-changing HTTP | Immune (no ambient credential) | Same as today |
| Refresh | Server owns it; browser never sees a refresh token | `supabase-js` owns it | Not in the request path at all |
| Survives a Supabase outage | ≤ 1 h (until access-token expiry) | ≤ 1 h | Indefinitely for anyone already signed in |
| Forecloses magic-link / OAuth | **Structurally** — no client library exists to call them | No — a one-line frontend change enables them | Structurally |
| AC6 suspend-kills-live-session | Survives via the local `users.is_active` read | Survives the same way | Survives exactly as today |
| AC7 list-my-sessions, sign-out-everywhere | Lost as built; recoverable with one column (§5.6) | Same | Untouched |
| New npm dependency | None | `@supabase/supabase-js` | None |

### Take option 1: the server proxies sign-in to GoTrue and sets httpOnly cookies

The register frames option 1 as "the server sets an httpOnly cookie holding the access token and
owns its refresh". Owning the refresh means owning the refresh token, and owning the refresh token
means sign-in itself goes through our server: the browser posts username and password to
`POST /api/auth/login` exactly as it does today, and the server calls GoTrue's
`POST {SUPABASE_URL}/auth/v1/token?grant_type=password`. There is no Supabase client in the
browser at any point.

**The decisive argument is not convenience, it is AUTH3.** AUTH3 and AUTH4 concluded that only
`signInWithPassword` may ever be enabled, because the Olm pickle key is PBKDF2 over the user's
password and a magic-link or OAuth sign-in produces a session with no password in the browser —
which makes the account and the entire message history undecryptable. That decision currently
rests on a Supabase dashboard setting and a line in `ARCHITECTURE.md`. Under option 2 it also
rests on nobody ever adding `supabase.auth.signInWithOAuth(...)` to a React component, which is a
one-line change that looks like a feature and is silent cryptographic data loss. **Option 1
removes the ability to make that mistake**: there is no client library in the bundle to call.
A structural guarantee beats a documented one, and this repo already prefers that trade — it is
the same reasoning `supabase_auth.py` uses for `alg=none` ("structurally unrepresentable, never
merely rejected by a check").

Three smaller arguments in the same direction:

- **It is the only option that touches neither socket.** The grid is the product; the row says so.
  Under option 1 `stream.py` and `messages.py` keep reading a cookie, and the diff to both files
  is a one-line change of *which* function validates it.
- **AUTH14 comes for free.** No key of any kind reaches the bundle, so the "grep the built dist
  for the service key" check cannot fail for a reason introduced here. Under option 2 the anon
  key is in the bundle by design, which is safe but makes the check a judgement call instead of a
  grep.
- **The refresh token is never written to our database.** It goes in an httpOnly, path-scoped
  cookie and lives only in the victim's own browser. Storing it server-side would reintroduce
  exactly what `_hash_token`'s docstring argues against — a replayable long-lived bearer secret in
  a table that a dump would hand over — and unlike a session token it *cannot* be hashed, because
  it has to be replayed verbatim.

**Option 3 is the honest runner-up, and it is what to fall back to if the owner values AUTH13
resilience over AUTH2's per-request verification.** It keeps the terminal working through an
arbitrarily long Supabase outage for anyone already signed in, keeps AC7's per-session controls
intact, and reduces Supabase to a password oracle called once per login. It is rejected here only
because AUTH1 and AUTH2 have already been decided in writing and merged, and option 3 quietly
walks AUTH2 back to "verify at login" — which is a decision to make deliberately in the register,
not to arrive at sideways inside AUTH12.

### The CSRF consequence, written down as the row requires

Option 1 is cookie-authenticated, so it is CSRF-exposed by construction and three controls carry
it:

1. **WebSocket upgrades: AC11's `Origin` check**, already enforced before `accept()` on both
   sockets. `SameSite=Lax` does not stop a top-level-initiated cross-site upgrade, so this is the
   only thing standing between a third-party page and an authenticated socket. AUTH12 must not
   move it, weaken it, or add a third socket without it.
2. **State-changing HTTP: `SameSite=Lax` is load-bearing and is not sufficient alone.** Lax
   suppresses cookies on cross-site POST/PUT/DELETE, which covers the whole mutating surface —
   but it is a browser default that a future `SameSite=None` (needed the day the API and the SPA
   are served from different origins) would silently remove. Add the same `Origin`-versus-`Host`
   comparison `websocket_origin_allowed` already implements to unsafe HTTP methods, as its own
   middleware, so the protection is a property of the server rather than of a cookie attribute.
3. **The access-token cookie is `Path=/`; the refresh cookie is `Path=/api/auth/refresh`.** The
   refresh token then simply is not attached to the other several hundred requests a terminal
   session makes, which is worth the two lines it costs.

---

## 4. Two prerequisites nothing in the register owns

Both are discovered immediately by anyone implementing AUTH12's "both sockets connect after a
fresh login", and neither has a row.

**4.1 · Supabase has no concept of a username, and `users` has no email column.** GoTrue's
password grant takes an `email` (or a phone). This deployment's identity is a username —
`USERNAME_RE = ^[a-zA-Z0-9_]{3,24}$` — and the register itself notes twice that `users` has no
email column and that nothing here sends mail. So the cutover needs a mapping, and it is a
decision, not a detail:

> **Recommendation.** A deterministic synthetic address, `<username>@<ZLCG_IDENTITY_EMAIL_DOMAIN>`,
> on a subdomain the deployment owns and never sends mail to (e.g. `users.zlinecapital.internal`).
> Accounts are created through the admin API with `email_confirm: true`, because there is no
> mailbox to confirm from and invite codes (AC5) are what actually gates registration. Record the
> mapping as a row in `ARCHITECTURE.md` §9's identifier table — it is exactly the kind of fact
> that table exists to stop the next reader re-deriving. Never show the synthetic address in the
> UI, and never treat it as a contact address: the day real email arrives (CMP-tier work), it
> arrives as a *new, verified* column, not by reinterpreting this one.

**4.2 · A GoTrue call from `POST /api/auth/register` is a network call, and 21 test files
register.** `git grep -l "api/auth/register" tests` returns 21 test files plus `tests/load/locustfile.py`,
all of which authenticate by registering a user against the real app and reusing the cookie. If the
register/login routes call Supabase directly, every one of those files needs a live project and a
secret — which destroys the offline guarantee AUTH11 was specifically landed to protect, and
`CI7` asserts.

> **This is the single biggest risk to the "1 d" estimate, and it is fully avoidable by putting
> every GoTrue call behind one seam** — see §5.1. Get that wrong and AUTH12 is a 22-file change;
> get it right and those 22 files are untouched.

---

## 5. Implementation

Seven steps. Steps 1–2 are the transport; 3–4 are the sockets; 5–6 are the frontend; 7 is the
audit-and-logging rule the "Done when" pins.

### 5.1 · One module for every GoTrue call, with one injectable transport

New `server/supabase_client.py`. It is the only file in the repository allowed to make an HTTP
request to `SUPABASE_URL`, and it exposes four functions:

```python
def sign_in_with_password(email: str, password: str) -> TokenSet: ...     # grant_type=password
def refresh(refresh_token: str) -> TokenSet: ...                          # grant_type=refresh_token
def sign_out(access_token: str, *, scope: str = "global") -> None: ...    # POST /auth/v1/logout
def admin_create_user(email: str, password: str) -> str: ...             # returns the `sub` UUID
```

`admin_create_user` is the one call that needs the **service-role** key; the other three need only
the anon/publishable key. Keep them in one module anyway, so AUTH14's "the service key never
reaches the browser" is a property of a single server-side file rather than of a convention.

**The seam, stated as a requirement rather than left to taste:** every function dispatches through
one module-level `_transport` that `tests/conftest.py` replaces with an in-process fake GoTrue.
The fake mints ES256 tokens against the locally generated key pair `tests/test_supabase_auth.py`
already builds, and keeps a dict of users. Then `POST /api/auth/register` keeps working in all 22
test files with no change to any of them, and no test ever opens a socket to Supabase.

**AUTH2's verifier needs a matching seam, and today it does not have one.** `verify_supabase_jwt`
takes `fetch_jwks` as a keyword argument whose default is `_default_fetch_jwks`, bound at
definition time. A dependency in `auth.py` will call it without that argument, so
`monkeypatch.setattr(supabase_auth, "_default_fetch_jwks", fake)` from a test **will not take
effect** — the default is already captured. Change the default to `None` and resolve a
module-level `_fetch_jwks` at call time:

```python
def verify_supabase_jwt(token: str, *, fetch_jwks: Callable[[], dict] | None = None) -> dict:
    fetch = fetch_jwks or _fetch_jwks
```

Two lines, behaviour-preserving, and `tests/test_supabase_auth.py` must stay green unchanged —
that is what proves it.

### 5.2 · Two cookies, and one dependency that verifies instead of looking up

`POST /api/auth/login` keeps its request and response shape (`{username, password}` → `MeResponse`),
keeps its per-IP and per-username rate limiting and its audit records, and changes only what it
does in the middle: map username → synthetic email, call `sign_in_with_password`, and set

| Cookie | Contents | Flags |
| --- | --- | --- |
| `zlcg_at` | Supabase access token | `HttpOnly`, `SameSite=Lax`, `Secure=config.SESSION_COOKIE_SECURE`, `Path=/`, `Max-Age = expires_in` |
| `zlcg_rt` | Supabase refresh token | `HttpOnly`, `SameSite=Strict`, `Secure=...`, `Path=/api/auth/refresh`, `Max-Age` = the project's refresh-token lifetime |

`auth.get_current_user` / `get_current_user_optional` keep their signatures — the register is
right that this is a one-file change if the contract holds and a 23-file change if it does not —
and their body becomes:

1. `claims = verify_supabase_jwt(zlcg_at)`; on `SupabaseJWTError` → `None` (optional) or `401`.
2. `SELECT id, username, app_role FROM users WHERE id = claims["sub"] AND is_active = 1`.
3. Return the same row shape every caller already expects.

Step 2 is not optional and not a regression: `ARCHITECTURE.md` §9 already settled that the local
`users` row survives as a projection, because `username`, `app_role` and `is_active` live nowhere
else on this side of the boundary. It is also what keeps **AC6's suspension working** — a
suspended account is refused on its next request, exactly as the shipped test asserts, without
depending on token expiry.

`POST /api/auth/refresh` is new: read `zlcg_rt`, call `refresh()`, re-set both cookies, return
`204`. It is the only route the refresh cookie is ever sent to.

### 5.3 · The sockets: same cookie read, plus a scheduled close at `exp`

Both handshakes change by one line — `user_for_token(...)` becomes the same verify-then-project
call as §5.2, factored into `auth.user_for_access_token(token)` so there is exactly one
implementation. The Origin check stays first, untouched, for the reason its own comment gives.

Then the part that is genuinely new. A cookie is read once, at the handshake; a socket then lives
for hours; the access token expires in one. Three candidate answers, and the middle one is right:

- *Never re-check.* A token expires, is refused for refresh, or belongs to a suspended account,
  and its socket keeps streaming for as long as the tab is open. Not acceptable for `/ws/messages`.
- *Re-check periodically over the socket.* Needs the client to push a fresh token in a frame,
  which means the token is in the browser's JS — the thing option 1 exists to avoid.
- **Bound the socket by the token's own lifetime.** At `accept()`, compute
  `ttl = claims["exp"] - now` and schedule `close(code=4402)` at that moment. The client sees a
  distinct code, calls `POST /api/auth/refresh`, and reconnects with a fresh cookie.

That is consistent with AUTH13 to the letter ("an already-signed-in session keeps working until
its access token actually expires"), needs no new frame type, is trivially testable with a
short-`exp` token, and bounds a live socket's authority to one token lifetime. The reconnect is
invisible: `quotes-stream.ts` sends a snapshot on open, so a reconnect re-seeds the whole grid.

Close codes, all in the existing `44xx` scheme: `4403` cross-origin (AC11, unchanged), `4401` no
or invalid token, `4429` client cap (unchanged), **`4402` token expired — refresh and reconnect**.

### 5.4 · Frontend: make the close code mean something

This is the register's "the grid and the messenger both stop working the moment auth changes",
and it is the part that will actually be observed by a user, so it is not optional polish.

Both `ws.onclose` handlers gain a `switch` on `ev.code`:

| Code | Action |
| --- | --- |
| `4402` | `await POST /api/auth/refresh` → reconnect immediately. On failure, fall through to `4401`. |
| `4401` | One `POST /api/auth/refresh` attempt; on success reconnect; on failure **stop reconnecting** and put `sessionAuth` into the signed-out or unavailable state. |
| `4403` | **Stop reconnecting** and surface it. A misconfigured `ZLCG_WS_ALLOWED_ORIGINS` is a deployment fault; an endless 3-second loop against it is the symptom `CLAUDE.md` already records as "an empty grid and an endless reconnect loop". |
| `4429` | Keep the existing backoff — this one genuinely is retryable. |
| anything else | Existing behaviour. |

`SessionState` gains a third status for AUTH13:

```ts
status: "checking" | "ready" | "unavailable";
```

`unavailable` is set when a refresh or a sign-in fails with a network error or a 502/503 from the
refresh route — *not* on a 401, which is an ordinary signed-out state. `LoginGate` renders an
explicit "sign-in unavailable" screen for it, distinct from both `Checking` and `LoginScreen`.
This is the RUNBOOK §4.10 decision being built, and it is the reason that row was written before
this one: never a blank terminal, never a silent logout.

### 5.5 · What the token must never touch

The row's second "Done when" clause is *the token appears in no log line*. Concretely:

- **Never a query string.** Not on the WebSocket URL, not on the refresh route. `wsUrl()` stays
  exactly as it is — it takes a path and builds an origin, with nowhere for a token to be added.
  uvicorn's access log records method, path and query; a token in a query string is a token in
  every access log, every proxy log and every browser history entry. Add a test that asserts no
  `?`-parameter named `token`/`access_token`/`jwt` is accepted by either socket.
- **Never in an audit record.** `audit.record(...)`'s `detail` field is free text; the login and
  refresh paths must record the event and the username, never the token or the GoTrue response.
- **Never in an exception.** `SupabaseJWTError` messages are already safe (PyJWT does not embed
  the token in `DecodeError`), and the unhandled-exception logger must not start dumping cookies —
  `tests/test_unhandled_exception_logging.py` is the file to extend.
- `Set-Cookie` response headers are not logged by uvicorn and must not be added to any log
  formatter.

### 5.6 · Sign-out, and the one column that keeps "sign out everywhere" honest

`POST /api/auth/logout` deletes both cookies and calls GoTrue's logout with `scope=local`.
`POST /api/auth/logout-all` calls it with `scope=global`, which revokes every refresh token — but
**already-issued access tokens stay valid until they expire**, up to an hour. Shipping that
silently would be a regression against a control that currently works instantly.

The cheap, honest fix, and it costs one column: `users.tokens_valid_after timestamptz`.
`logout-all` sets it to `now()`; the §5.2 projection read refuses any token whose `iat` is older.
The lookup is already happening, so this is free at runtime, and it restores immediate global
revocation — for HTTP on the next request, and for a live socket within one token lifetime by
§5.3's scheduled close. Whether `GET /api/auth/sessions` (list my sessions) survives at all is
**AUTH8's** decision, not this row's.

### 5.7 · Order of commits

1. The two-line `fetch_jwks` seam in `supabase_auth.py`, with `test_supabase_auth.py` green and
   unchanged. Proves the refactor is behaviour-preserving before anything depends on it.
2. `supabase_client.py` plus the fake GoTrue transport in `conftest.py`, wired to nothing. New
   tests only; the suite stays green.
3. The identifier mapping (§4.1) and the `ARCHITECTURE.md` §9 table row.
4. The cutover: cookies, the two dependencies, `/api/auth/refresh`, `users.tokens_valid_after`
   (migration 10). **This is the commit where the 22 register-based test files either keep
   passing untouched or the seam was wrong.**
5. The sockets: shared `user_for_access_token`, the `exp`-scheduled `4402` close.
6. The frontend: close-code handling on both sockets, the `unavailable` state, the gate screen.
7. Docs: `ARCHITECTURE.md` §9, `RUNBOOK.md` §4.10's verification step, `CLAUDE.md`'s ledger, and
   `.env.example` for the new vars.

---

## 6. Tests

Everything below runs offline against the fake GoTrue and locally signed ES256 tokens — AUTH11's
guarantee is a hard constraint on this work, not an aspiration.

| Test | Asserts |
| --- | --- |
| `test_auth_authorization.py` **stays green unchanged** | The 23-router contract held. This is the single most important signal in the change |
| The 22 register-based test files **stay green unchanged** | The GoTrue seam is in the right place (§4.2) |
| `ws_quotes` / `ws_messages` with a valid cookie | Both accept, snapshot arrives |
| Both sockets with an expired token | `4401` before `accept()`, and the DB was never touched on the refusal path |
| Both sockets with a foreign-key-signed token | `4401` — AUTH2's verifier is genuinely in the path, not bypassed for sockets |
| Both sockets cross-origin **with a valid cookie** | `4403`, and it is checked *first* (AC11 must not regress) |
| A token with `exp` two seconds out | Socket accepts, then closes `4402` — not `4401`, and not left open |
| `POST /api/auth/refresh` with a valid `zlcg_rt` | `204`, both cookies re-set, and the socket reconnects afterwards ("after a token refresh" in the row's own words) |
| Refresh with no cookie / a rejected refresh token | `401`, cookies cleared, no 500 |
| Refresh while GoTrue is unreachable | A distinguishable 503, which is what the frontend's `unavailable` state keys off |
| A suspended account (`is_active = 0`) holding a still-valid token | Refused on the next HTTP request — AC6's shipped guarantee survives the cutover |
| `logout-all`, then the old token | Refused via `tokens_valid_after` |
| No token in any log | Assert the access token substring appears in neither the captured log output nor any `auth_events.detail` for a full login → socket → refresh → logout cycle |
| Query-string rejection | `?token=...` on either socket does not authenticate |
| Offline proof | The AUTH11 pattern — replace `requests.get` with something that fails the test if called, then run a full login + socket + refresh cycle |

And the rule this repo learned the hard way (`CLAUDE.md` §3.8, "test the agent, not just the
engine"): **drive it in a real browser against a real Supabase project once.** Green tests over a
fake GoTrue cannot tell you that Safari drops a `SameSite=Strict` cookie on the refresh route, or
that the Vite dev proxy rewrites `Host` and trips AC11's allowlist — which is a confirmed live
behaviour, already documented in the AC11 ledger entry, and will bite the moment the dev server is
used.

---

## 7. Scope, effort, and what this drags in

**AUTH12 cannot land without making AUTH8's decision for three features.** The moment
`/api/auth/login` proxies to GoTrue, the app's own bcrypt verification, its `sessions` table and
its password-change route are a second implementation of things Supabase now owns — which is
exactly the "two different answers to *is this session valid*" AUTH8 exists to delete. The
register puts both rows in phase 3, so this is consistent with the plan, not a surprise. The
recommendation is to land them as one branch, or AUTH8 immediately after, and specifically:

- **AC5 registration:** the app's invite gate **wins** and stays (Supabase has no concept of an
  invite code); `admin_create_user` replaces the bcrypt insert.
- **AC7 session lifecycle:** Supabase **wins** for issuance and expiry; `sessions`, the idle
  timeout and the `last_seen_at` touch become dead and are deleted, with `tokens_valid_after`
  (§5.6) carrying "sign out everywhere" forward.
- **AC8 password change/reset:** Supabase **wins** for the credential, but the app must own the
  flow, because AUTH4's re-wrap needs both the old and the new password in the browser at the same
  moment. A provider-side reset screen is what destroys the Olm store.
- **Rate limiting stays app-side.** `ratelimit.py`'s per-IP window and per-username lockout are
  not something GoTrue's limits substitute for, and A6's username-enumeration property (a 401, not
  a 429, for a locked-out username) is a local behaviour worth keeping.

**Effort: 3 days, not 1** — and the difference is all in §4.2. Roughly: 0.5 d for the seams
(§5.1), 1 d for the cutover and the fake GoTrue, 0.5 d for the sockets, 0.5 d for the frontend
states, 0.5 d for docs and the live browser pass. The register's 1 d is a fair estimate of the
transport decision alone and does not price the cutover it implies.

**Out of scope, deliberately:** AUTH9's two-phase erasure (it needs this row's boundary to exist
first); any non-password sign-in method (AUTH3/AUTH4 — and option 1 forecloses it structurally);
per-session revocation, which `CLAUDE.md` §9 already argues against; and moving the application
database to the Hostinger VPS, which is the `DB*` rows' job.

**The thing to be most careful about, if only one:** the token must never become a query
parameter. It is the one mistake in this row that cannot be undone by a later commit, because by
then it is in log files, proxy logs and browser histories that nobody in this repository controls.

---

## 10. What the build changed about this plan

Seven corrections, all discovered by writing the code rather than by re-reading the plan. Recorded
here because a plan that quietly diverges from what shipped is worse than no plan.

**10.1 · The one-second `iat` problem, which this plan missed entirely.** §5.6 proposed
`tokens_valid_after` and compared it against the token's `iat`. Both are timestamps, but `iat` has
**one-second resolution** and `now()` has microseconds — so a cutoff of `date_trunc('second',
now())` under `iat < cutoff` leaves every token minted during that same second still valid,
including one an attacker obtained a few hundred milliseconds before the victim pressed "sign out
everywhere". The cutoff rounds **up** to the next second instead, and `change_password` — the one
caller that revokes and then wants to stay signed in — waits for that boundary before asking for
its replacement token, or it hands the caller a token its own revocation refuses. Two tests pin the
two halves and fail in opposite directions if either is dropped.

**10.2 · `register()` needed a three-phase shape, not a two-phase one.** §5 assumed registration
was "create the identity, insert the row". It spans two databases with no transaction across them,
so the order decides what an interrupted registration leaves behind: identity-first means every
refused registration (closed mode, bad invite, taken username) orphans an account at the provider
that permanently blocks its own username, because `admin_create_user` refuses a duplicate email.
Shipped as: refuse cheaply against the local database → create the identity → consume the invite
and insert the projection atomically, with a compensating `delete_user` if the last phase fails.
This is also why `tests/test_registration_gate.py`'s advisory-lock source pin now targets the
**last** `SELECT COUNT(*)` rather than the first.

**10.3 · Raising an `HTTPException` discards cookies set on the injected `Response`.** §5.2's
refresh route was written as `_clear_auth_cookies(response)` followed by `raise HTTPException(401)`.
FastAPI's exception handler builds a *fresh* response, so that clears nothing — the browser keeps a
refresh cookie that can never work again and retries it on every reconnect. The route returns a
`JSONResponse` directly instead. Nothing about the original code reads wrong, which is exactly why
`test_a_spent_refresh_token_is_401_and_clears_both_cookies` exists; it is the one bug the new tests
caught rather than confirmed.

**10.4 · The synthetic email domain defaults to `.invalid`, not to a domain the deployment owns.**
§4.1 recommended an owned subdomain. RFC 2606 reserves `.invalid` as permanently non-resolvable,
which is strictly safer for an address that must never receive mail: nothing here needs
deliverability (accounts are created pre-confirmed, and AUTH4 requires the reset flow to be
app-owned rather than emailed), so an owned domain only adds a way to accidentally send to a real
mailbox. `ZLCG_IDENTITY_EMAIL_DOMAIN` still overrides it.

**10.5 · The mid-socket-expiry close needed a heartbeat interaction on `/ws/quotes`.** §5.3
described scheduling a close at `exp`. The quotes socket already had a 40-second heartbeat timeout,
so the two deadlines had to be merged into one `wait_for` — and a timeout firing now means either
"the client stopped heartbeating" (close normally) or "the token expired" (close 4402). Conflating
them would have made a routine hourly rotation look like a dead client, which is a silent
reconnect rather than a refresh. The messages socket has no heartbeat and needed a `wait_for`
introduced purely to wake the loop at the deadline — a client that sends nothing for an hour is
normal there and must not be treated as gone.

**10.6 · The cutover silently turned two `admin_cli.py` commands into no-ops, and this plan never
looked at that file.** §7 listed what AUTH8 features the cutover would force a decision on and
stopped at the HTTP routes. `admin_cli.py reset-password` wrote `users.password_hash` and deleted
`sessions` rows — after the cutover nothing reads either, so the break-glass password reset printed
its success message and changed nothing at all. `deactivate` was half-broken the same way. Both now
go where the thing they change actually lives, `hash_password`/`verify_password` are deleted
outright (there is no bcrypt call left anywhere in the application), and
`tests/test_admin_cli_credentials.py` covers a path that previously had no tests at all. **The
lesson worth carrying: "which code paths read this column?" is a better cutover checklist than
"which routes did I change?"**

**10.7 · The CSRF answer in §3 was written and not built.** §3's "the CSRF consequence, written
down as the row requires" named three controls, one of which was an `Origin` check on unsafe HTTP
methods. Both `routers/auth.py`'s docstring and `ARCHITECTURE.md` §9 then described it as though it
existed. It did not, until a self-review caught the gap; `middleware.CrossOriginWriteGuard` is now
real and wired into `server.main.app`, with a positive control in its tests so a guard that refused
*everything* could not pass. A comment asserting a control that does not exist is worse than no
comment — it is what the next reviewer trusts instead of checking.

**What did NOT change:** the transport decision itself (§3), its reasoning, the CSRF analysis, the
GoTrue seam that kept the 21 register-based test files untouched (§4.2 — the single most valuable
call in this document), and the effort estimate. Three days was right.

---

## 11. Merging U4 (emailed password recovery), which landed on `main` mid-branch

`67b8ca5` shipped password recovery by emailed one-time code while this branch was open. It touches
the same three things AUTH12 does — the password, `users`, and the auth router — so the merge was
not textual. Recorded here because two of the three collisions are the *same* failure §10.6 already
caught once, and the third is an open decision rather than a resolved one.

**11.1 · Migration renumbering. AUTH12's is 11, not 10.** U4's `_ACCOUNT_EMAIL` reached `main`
first and has therefore already run somewhere, so it keeps index 10 and `_SUPABASE_IDENTITY` goes
after it — append-only, never reorder (rule §3.6). Any comment on this branch still saying
"migration 10" of the token work predates the merge. §5.7 above is the plan as written and is left
alone for that reason.

**11.2 · Three of U4's routes would have become silent no-ops, and one would have failed closed
forever.** Every one of them wrote or read `users.password_hash`, the column the cutover orphaned:

| Route | What the naive merge produced | Ported to |
| --- | --- | --- |
| `POST /api/auth/reset-password` | `UPDATE users SET password_hash` → **200 and nothing changed**. The user receives a code, sets a password, is told it worked, and their password is untouched. | `supabase_client.admin_set_password` + `revoke_tokens_for_user` |
| `PUT /api/auth/email` | `verify_password(..., password_hash)` against a NULL column → **401 "current password is incorrect" to everybody, forever**, so no address can ever be attached and recovery is unreachable end to end | a real `sign_in_with_password`, which is strictly stronger than a local hash compare |
| `reset_password`'s session kill | called `delete_sessions_for_user`, deleted with the sessions table → `NameError` | `revoke_tokens_for_user` |

This is §10.6's lesson for the third time, so it is worth stating as a rule rather than an
anecdote: **after a cutover, grep for readers of the column you orphaned, not for the routes you
edited.** The routes that break are the ones written by someone who never saw the cutover.

**11.3 · bcrypt comes back, for one job that is not a credential.** U4 hashes its six-digit code at
rest, which is a real requirement — a `password_resets` table read out of a backup must not hand
over live codes. So `bcrypt` returns to `requirements.txt` and the claim "no bcrypt call left
anywhere in this application" narrows to **no bcrypt password path**, which is the property AUTH8
actually wanted. The helpers are named `hash_reset_code` / `verify_reset_code` rather than
`hash_password` / `verify_password` precisely so the next person cannot reach for them as a password
check — the seed-of-a-second-credential-path hazard `auth.py`'s docstring describes is avoided by
the naming, not by the absence.

**11.4 · Unresolved, and deliberately not decided here: U4's flow contradicts AUTH4 in writing.**
A reset by emailed code means the browser never holds the old password, so `rewrapPickleKey` cannot
run and the account's entire Olm message history becomes permanently undecryptable. AUTH4 decided
reset must be app-owned for exactly this reason, and `supabase_client.admin_set_password`'s
docstring already spells out the same consequence for the operator path. U4 shipped the emailed
flow anyway.

The merge makes the consequence **visible** rather than resolving it: `reset_password` returns
`encryptedMessagesLost: true`, the repository method documents it, and the route's docstring says
what AUTH4 says. That is the most a merge should do. Whoever owns AUTH4 has three real options —
accept the loss and warn on the reset screen before the code is sent; gate emailed reset to
accounts with no message history; or withdraw the emailed flow in favour of the app-owned one AUTH4
specified — and picking one is a product decision, not a conflict resolution.

---

## 12. What a review of the built code found

Four things, on a suite that was green. Two were confirmed by running them rather than by reading,
which is the only reason they are here: each one is a case every existing test walked past.

**12.1 · `logout-all` and `change_password` did not revoke, whenever the provider's `/logout`
failed.** §5.6 reasoned that `tokens_valid_after` plus a global sign-out covered revocation, and it
does — but only if both halves happen. `supabase_client.sign_out` was written never to raise
(correct for `POST /api/auth/logout`, where the cookies are cleared either way), both routes
returned `{"ok": true}` regardless, and **§5.2's refresh route consulted no local state at all**.
So a held `zlcg_rt` answered `POST /api/auth/refresh` with 204 and `/api/auth/me` with 200 two
seconds later. `tokens_valid_after` cannot catch this even in principle: the re-minted token's
`iat` is *newer* than the cutoff. Worse for `change_password`, which is what a user reaches for
after a suspected compromise — the thief cannot sign in with the old password, but the refresh
grant never asks for a password at all.

Fixed with `users.pending_signout_at` (migration 11) and a `strict=` flag on `sign_out`: the
*intent* to revoke is now durable, the refresh route refuses an account carrying it and retries the
sign-out with the token it just obtained, and the flag clears only when that succeeds — never on a
login, which would hand the chain back. `logout-all` answers 502 instead of 200 when the remote leg
fails. **The lesson: a "never raises" helper is a decision about one caller, and it silently
becomes a decision about every later one.**

**12.2 · A suspended account put both sockets into a hot reconnect loop — the exact symptom §5.4
was written to end, reached from the other direction.** The handshake refuses with 4401;
`actionForCloseCode` maps 4401 to `refresh`; the refresh *succeeds*, because it checked no local
state; the reconnect is refused again. `refreshTokens()` clears its own single-flight in a
`finally`, and both `onclose` handlers call `connect()` immediately on that path, so there was no
backoff anywhere in the cycle: one GoTrue call and one handshake per turn, on two sockets, for as
long as the tab stayed open. §5.4's table did say "**One** `POST /api/auth/refresh` attempt" —
nothing enforced the "one", and `ws-close.ts` had written the wrong premise into a comment
("the refresh call failing is what turns this into a stop"), which is what made it look finished.

Fixed at both ends, deliberately: `RefreshGate` bounds it to one attempt per failure episode,
re-armed by a socket *opening* rather than by a refresh succeeding; and the refresh route now
refuses a suspended account outright, so an old bundle cannot loop either.

**12.3 · A missing `SUPABASE_ANON_KEY` presented as "invalid username or password", and locked
accounts out.** `_default_transport` guarded only `SUPABASE_URL` for emptiness and mapped only
`>= 500` to `SupabaseUnavailable`. An empty `apikey` comes back 401 from the API gateway →
`SupabaseAuthError` → `login`'s `_refusal()`, which is the indistinguishable 401 **plus an
increment of the per-username lockout counter**. One unset variable therefore told every user their
password was wrong and then progressively locked their usernames — inside the code path that goes
to the most trouble anywhere in this repository to keep an outage from reading as a bad credential.
The RUNBOOK checklist line ("nobody can log in without all three") was true and did not price
this. Nothing caught it because `fake_gotrue` ignores the apikey header, which is a reasonable
fake and an unreasonable amount of trust to place in a checklist.

**12.4 · Migration 10's own comment described the cutoff as truncated DOWN**, i.e. as the
vulnerability rather than the design, while §10.1 above, `auth.revoke_tokens_for_user` and
`ARCHITECTURE.md` §9 all correctly said *next* second. It was the sole outlier, and it is the
artefact a reader hits while looking at the column itself — so the next person to "fix" the
`+ interval '1 second'` as an off-by-one would have reopened the same-second window `wait_until`
exists to close. Now corrected, and pinned by a test that reads the migration text and both
writers' source, so it cannot drift back. This is §10.7's lesson a second time: a comment
asserting something untrue is what the next reviewer trusts instead of checking.

**Also corrected, minor:** `routers/auth.py` claimed its advisory lock was "the only
`pg_advisory_xact_lock` use in this codebase" when `routers/admin.py` has two (AC6) — the keys
share one namespace and must stay distinct, which is exactly what a reader would go there to
verify.

**What the review did NOT find, worth recording so it is not re-audited:** no way to get a token
into a log line or an audit row, no query-string path into either socket, no bypass of the Origin
check, and no case where the `iat`/`wait_until` reasoning of §10.1 is wrong. The transport decision
and the GoTrue seam both held up under it.
