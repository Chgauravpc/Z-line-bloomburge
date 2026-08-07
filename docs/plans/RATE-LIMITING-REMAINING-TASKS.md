# Rate limiting — remaining tasks

> **Implemented.** RL9 (docs), RL7, RL8 (WS frame cap), RL10 (replenish timer) all landed.
> Evidence: `docs/RUNBOOK.md`'s "Client-IP trust model (RL9)" section;
> `server/routers/messages.py`'s `SendRequest` field bounds + `server/db.py`'s
> `_MESSAGE_LENGTH_BOUND` migration, pinned by `tests/test_messages_pubsub.py`;
> `Dockerfile`/`docs/RUNBOOK.md`'s `--ws-max-size 65536` plus `ws_messages()`'s app-level
> frame check; `zentinel-ai/src/lib/olm/messenger.ts`'s `startReplenishTimer()`.
> `docs/plans/DEPLOYMENT-READINESS-SHEET.csv`'s RL3/RL7/RL8/RL9/RL10 rows updated to `Done`.
> Kept below as the record of what was built and why — see "Do not touch" at the end for what
> RL1/RL2/RL4/RL5/RL6 still guard.
>
> **RL7 landed in two independent pieces — read this before touching the middleware or
> `SendRequest` again.** This doc originally scoped RL7 as three new layers built from
> scratch. Mid-implementation, `origin/main` moved forward under a *different* backlog ID —
> PR #99 (`D7: bound ciphertext length and add a global request-body size cap`, commit
> `0090015`) — and independently shipped layer 1 (`server/middleware.py`'s
> `BodySizeLimitMiddleware`, taking `max_bytes` as a constructor arg, registered in
> `server/main.py` as `app.add_middleware(BodySizeLimitMiddleware,
> max_bytes=config.MAX_REQUEST_BODY_BYTES)`) and half of layer 2 (`ciphertext`'s
> `Field(max_length=config.MAX_MESSAGE_CIPHERTEXT_BYTES)`), with its own test file
> (`tests/test_body_size_limit.py`). Two people working the same underlying issue under two
> different tracker IDs (`D7` vs `RL7`) is exactly the "two sweeps drift apart" risk
> CLAUDE.md's ledger discipline exists to prevent — resolved here by merging D7's version in
> as canonical (it also handles chunked transfer encoding with no `Content-Length`, which the
> version originally written for this doc did not) and building only the genuinely remaining
> increment on top: `recipientUsername`/`msgType` field bounds, and layer 3 (the Postgres
> `CHECK` constraint, `_MESSAGE_LENGTH_BOUND`, appended to `MIGRATIONS` **after** D6's
> `_PORTFOLIO` migration since that had already landed too). If you're reading this because
> you found duplicate-looking rate-limiting work again, check `git log --all --oneline
> --grep=D7` and the D-tracker rows in `CLAUDE.md`'s ledger before rebuilding anything.
>
> **Left undone, and worth saying explicitly:** RL10's own "Tests" section asks for a
> `messenger.test.ts` exercising the timer with fake timers. `zentinel-ai` has **no test
> runner configured at all** (no vitest/jest, no `test` script, zero existing `.test.ts`
> files anywhere in the app) — introducing one is a framework choice this doc's own guidance
> says to check for and not invent unilaterally. The runtime code was verified instead via
> `tsc --noEmit` (clean) and a full `vite build` transform of all 2304 modules (clean; the one
> failure encountered was an unrelated, pre-existing missing `@fontsource-variable/inter`
> package in `node_modules`, present before this change, on `main` too).

Written for a less-capable model to execute mechanically: every step below names the exact
file, the exact current code, and the exact change. Follow the steps in order per task. Do not
redesign, do not touch files outside the ones named, and do not "improve" adjacent code while
you're in a file — that's scope creep this doc deliberately avoids.

Verified against `origin/main @ 88e6c1b` (2026-08-06), not against
`docs/Z-Line-Readiness-Register-v2.docx` or `docs/plans/DEPLOYMENT-READINESS-SHEET.csv` — both
have rows that are stale relative to the code (see the RL3 correction below). Re-verify any
`grep`/line-number claim in this doc against the checkout you're actually editing before trusting
it; code moves.

## Correction to the register first

The register lists **RL3** ("progressive lockout and failed-attempt logging on login") as
**Part done**. It is not — it is fully shipped:

- `server/routers/auth.py`'s `login()` already does per-IP throttling (429 + `Retry-After`),
  a per-username failed-attempt counter with a lockout (`RL_LOGIN_FAILS_PER_USERNAME`,
  `RL_LOGIN_LOCKOUT_SEC`), and a lockout response that is deliberately `401` not `429` (anti
  username-enumeration — see the comment above the check).
- Every branch calls `audit.record(...)` (`login_ok`, `login_fail`, `login_locked`,
  `rate_limited`).
- The frontend (`zentinel-ai/src/components/login-gate.tsx`) already distinguishes a `429`
  (shows a "too many attempts" banner) from a plain `401`/`400`.
- `tests/test_login_lockout.py` pins all of this.

**Do not build anything for RL3.** If you want to close the loop, update the ledger in
`CLAUDE.md` §8 and the register to say `Shipped`, evidence `tests/test_login_lockout.py`,
`server/routers/auth.py`'s `login()`. That is the only RL3 action item.

The one arguable gap — "lockout duration" is fixed (`RL_LOGIN_LOCKOUT_SEC`), not literally
*progressive* (escalating per repeat offense) — is out of scope here. It is a product decision,
not a mechanical fix, and nothing downstream depends on it. Leave it.

The four real remaining items are **RL7, RL8, RL9, RL10**. Suggested order: RL9 (pure decision,
no code, ~15 min) → RL7 and RL8 (independent of each other, backend only) → RL10 (frontend,
depends on nothing here but is lowest priority since the server-side cap it partially needed is
already shipped).

---

## RL9 — client-IP trust model decision (docs only, no code)

**Why this is now easy:** the register frames this as "a cloud balancer requires
`--forwarded-allow-ips='*'`, which makes XFF attacker-controlled." That scenario does not apply
to this project. The decided production architecture (confirmed by the repo owner, 2026-08-06)
is **Supabase Auth + a self-hosted Postgres + Hostinger VPS deploy** — one VPS, not a multi-node
cloud load balancer with a rotating IP pool. That means the existing single-reverse-proxy model
that `server/ratelimit.py` and `docs/RUNBOOK.md` already build for is the correct one, with no
wildcard needed.

### Step 1 — confirm the current mechanism (read-only, no edit)

Read `server/ratelimit.py`'s `client_ip()`:

```python
def client_ip(request: Request) -> str:
    if config.TRUST_PROXY_IP:
        xff = request.headers.get("x-forwarded-for")
        if xff:
            hops = [h.strip() for h in xff.split(",") if h.strip()]
            if hops:
                return hops[-1]
    return request.client.host if request.client else "unknown"
```

and `server/config.py` around line 1922: `TRUST_PROXY_IP = _env_bool("ZLCG_TRUST_PROXY_IP", False)`.
Confirm these are unchanged from this description before editing anything below — if they've
diverged, stop and re-read this section against the new code rather than applying the edit blind.

### Step 2 — write the decision into `docs/RUNBOOK.md`

Find the "Before the first TLS deploy" checklist table in `docs/RUNBOOK.md` (it already has a
row for `ZLCG_TRUST_PROXY_IP`). Immediately after that table, add a new subsection:

```markdown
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
```

### Step 3 — update the ledger

In `CLAUDE.md` (or wherever the register's RL9 row lives), mark RL9 `Done`, evidence:
"`docs/RUNBOOK.md` `Client-IP trust model (RL9)` — decision written; current single-VPS
architecture doesn't need the cloud-LB wildcard case."

**Done when:** the RUNBOOK section above exists, and it references the actual deployment shape
(Hostinger VPS, not a cloud LB) rather than the generic case the register guessed at.

---

## RL7 — bound writes at three layers (message body)

Three independent changes. Do all three; a single layer is not "done."

### Layer 1 — a body-size middleware returning 413 before allocation

**File:** `server/middleware.py`. Read the existing `SecurityHeadersMiddleware` class first —
it's the pattern to copy: a plain ASGI middleware (not `BaseHTTPMiddleware`, which buffers and
breaks the WebSocket route), added via `app.add_middleware(...)` in `server/main.py`.

Add this class to `server/middleware.py`, below `SecurityHeadersMiddleware`:

```python
class BodySizeLimitMiddleware:
    """Rejects an oversized request body with 413 before it is buffered into memory.

    A generic backstop, deliberately looser than any single field's own bound (RL7) --
    the modeling upload route (config.MODELING_UPLOAD_MAX_BYTES, 2 MiB) must stay under this
    ceiling or its own, tighter cap would never be the one that fires.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        content_length = headers.get(b"content-length")
        if content_length is not None:
            try:
                if int(content_length) > config.REQUEST_BODY_MAX_BYTES:
                    await _reject_413(send)
                    return
            except ValueError:
                pass  # malformed header; let downstream parsing reject it

        await self.app(scope, receive, send)


async def _reject_413(send) -> None:
    await send({
        "type": "http.response.start",
        "status": 413,
        "headers": [(b"content-type", b"application/json")],
    })
    await send({
        "type": "http.response.body",
        "body": b'{"detail":"request body too large"}',
    })
```

Note this checks the declared `Content-Length` header, which is the correct 413-before-allocation
check for this codebase: every route here uses Pydantic models that fully buffer the body via
Starlette's `request.body()` before validation, so there is no streamed/chunked upload path where
a missing `Content-Length` would need separate incremental enforcement.

**File:** `server/config.py`. Add near `RL_MESSAGE_SEND_PER_USER` (around line 1919):

```python
REQUEST_BODY_MAX_BYTES = _env_int("ZLCG_REQUEST_BODY_MAX_BYTES", 8 * 1024 * 1024)
```

8 MiB is deliberately well above `MODELING_UPLOAD_MAX_BYTES` (2 MiB) so this middleware never
fires first on the one route that legitimately needs a larger body; it exists to catch gross
abuse (many-MB bodies) cheaply, not to be the precise bound for any one field — that's layers 2
and 3.

**File:** `server/main.py`. Add the import and registration next to the existing one:

```python
from server.middleware import BodySizeLimitMiddleware, SecurityHeadersMiddleware
...
app.add_middleware(BodySizeLimitMiddleware)
app.add_middleware(RequestIDMiddleware)
app.add_middleware(SecurityHeadersMiddleware, base_dir=BASE_DIR)
```
Add it as the **outermost** middleware (registered last, so it wraps everything else and runs its
check before any other middleware or route code touches the body) — mirror the comment already
above `RequestIDMiddleware`'s registration explaining ordering.

### Layer 2 — Pydantic `max_length` / bounds on the message fields

**File:** `server/routers/messages.py`. Find:

```python
class SendRequest(BaseModel):
    recipientUsername: str
    msgType: int
    ciphertext: str
```

Change to:

```python
class SendRequest(BaseModel):
    recipientUsername: str = Field(max_length=24)
    msgType: int = Field(ge=0, le=1)
    ciphertext: str = Field(max_length=config.MESSAGE_CIPHERTEXT_MAX_LEN)
```

(`recipientUsername` max_length=24 matches the existing username bound enforced at registration
— see `valid_username` in `server/auth.py`, "3-24 characters". `msgType` is `0` or `1` by
construction — libolm's own convention, see `zentinel-ai/src/lib/olm/messenger.ts`'s
`decryptFrom`, `if (msgType !== 0)` — never anything else.)

Add the `Field` import if not already present: `from pydantic import BaseModel, Field`.

**File:** `server/config.py`. Add next to `REQUEST_BODY_MAX_BYTES`:

```python
MESSAGE_CIPHERTEXT_MAX_LEN = _env_int("ZLCG_MESSAGE_CIPHERTEXT_MAX_LEN", 64 * 1024)
```

64 KiB is generous headroom over a real Olm/Megolm ciphertext payload (typically well under a
few KB) without being large enough to matter for abuse.

### Layer 3 — a Postgres `CHECK` constraint on `messages.ciphertext`

**File:** `server/db.py`. Find the `MIGRATIONS` list (near the end of the file):

```python
MIGRATIONS = [
    _BASELINE,
    _PROFILES,
    _OTK_SIGNATURES,
    _AUTH_HARDENING,
    _IDENTITY_KEY_HISTORY,
    _MESSAGE_DELETION,
]
```

**Append a new migration** — never edit `_MESSAGE_DELETION` or any earlier one (CLAUDE.md rule
§3.6: append-only, a database that already ran a migration will not re-run it). Add above
`MIGRATIONS`:

```python
# Layer 3 of RL7's three-layer write bound (middleware 413, Pydantic max_length, this). A
# database-level CHECK is the backstop for any write path that bypasses the two layers above --
# there is currently only one (server/routers/messages.py's send_message), but the constraint
# is what makes that true by construction rather than by code review.
_MESSAGE_LENGTH_BOUND = """
ALTER TABLE messages ADD CONSTRAINT chk_ciphertext_length
    CHECK (length(ciphertext) <= 65536);
"""
```

Then:

```python
MIGRATIONS = [
    _BASELINE,
    _PROFILES,
    _OTK_SIGNATURES,
    _AUTH_HARDENING,
    _IDENTITY_KEY_HISTORY,
    _MESSAGE_DELETION,
    _MESSAGE_LENGTH_BOUND,
]
```

Use the literal `65536` here, not `config.MESSAGE_CIPHERTEXT_MAX_LEN` — a migration's SQL is
captured at the moment it runs and must not depend on a Python-side env-driven constant that
could later change and silently desync from what's actually in the database. If the env var is
ever raised above 65536, that's a **new migration** widening the constraint, not an edit to this
one.

### Tests

**File:** `tests/test_messages_pubsub.py` (or wherever `SendRequest`/`send_message` is already
tested — check for a `test_messages*.py` file first). Add:

- A test that POSTs to the send-message route with `ciphertext` longer than
  `config.MESSAGE_CIPHERTEXT_MAX_LEN` and asserts a `422` (Pydantic validation, not 500).
- A test that POSTs `msgType=2` (or any value outside `0`/`1`) and asserts `422`.
- A test that sends a body with `Content-Length` (or an actual body) larger than
  `config.REQUEST_BODY_MAX_BYTES` and asserts `413`. If the test client doesn't easily let you
  set an oversized body cheaply, generate `b"x" * (config.REQUEST_BODY_MAX_BYTES + 1)` as raw
  request content rather than a huge JSON string.

Run: `.venv/Scripts/python.exe -m pytest tests/test_messages_pubsub.py -q` (or the correct test
file name once you've located it) plus the full suite before considering this done:
`.venv/Scripts/python.exe -m pytest -q`.

**Done when:** an over-long `ciphertext` gets `422`; a bad `msgType` gets `422`; an oversized raw
body gets `413` before the route handler runs; a direct `INSERT` of a too-long `ciphertext`
(bypassing the API, e.g. in a test that talks to the DB directly) fails on the `CHECK` constraint;
full suite green.

---

## RL8 — cap WebSocket inbound frame size

**Current state:** `server/routers/messages.py`'s `ws_messages()` only ever *discards* what it
reads:

```python
try:
    while True:
        await websocket.receive_text()
except WebSocketDisconnect:
    pass
```

This socket is push-only from the server's side (delivery happens via a separate `pubsub`
subscription); nothing the client sends over it is ever used. So the fix is entirely at the
transport layer — there's no application data to bound, only the frame size uvicorn/`websockets`
will accept before `receive_text()` returns.

### Step 1 — set the cap where uvicorn is invoked

**File:** `Dockerfile`. Find the `CMD`:

```
CMD exec python -m uvicorn server.main:app \
    --host 0.0.0.0 --port "${PORT}" --workers 1 \
    --proxy-headers --forwarded-allow-ips="${ZLCG_FORWARDED_ALLOW_IPS}"
```

Add `--ws-max-size`:

```
CMD exec python -m uvicorn server.main:app \
    --host 0.0.0.0 --port "${PORT}" --workers 1 \
    --proxy-headers --forwarded-allow-ips="${ZLCG_FORWARDED_ALLOW_IPS}" \
    --ws-max-size 65536
```

64 KiB is deliberately generous even though the socket discards everything it receives — it just
needs to be small enough that repeated oversized frames can't be used to force large allocations,
not tuned to any real payload size (there is no legitimate inbound payload at all).

**Before trusting this flag:** run `python -m uvicorn --help` (or check the installed uvicorn's
version against its changelog) inside `.venv` and confirm `--ws-max-size` is present in this
exact installed version. If it is not, use `uvicorn.Config(..., ws_max_size=65536)` instead,
wherever uvicorn is invoked programmatically for this build — but check `Dockerfile` and
`docs/RUNBOOK.md`'s dev-run command first; both currently invoke uvicorn via the CLI, not via
`uvicorn.run()`/`uvicorn.Config()` in Python, so the flag is very likely the right mechanism.

### Step 2 — document the same flag in `docs/RUNBOOK.md`

Find wherever `docs/RUNBOOK.md` documents the bare-uvicorn run recipe (the one with
`--forwarded-allow-ips`) and add `--ws-max-size 65536` there too, so a manual/non-Docker deploy
gets the same protection.

### Step 3 — belt-and-suspenders app-level check (optional but cheap)

In `server/routers/messages.py`'s `ws_messages()`, since the transport-level cap is the real
fix and this is only defense in depth if a future ASGI server ever ignores it:

```python
try:
    while True:
        frame = await websocket.receive_text()
        if len(frame.encode("utf-8")) > config.WS_INBOUND_FRAME_MAX_BYTES:
            await websocket.close(code=1009)  # "message too big"
            break
except WebSocketDisconnect:
    pass
```

Add `WS_INBOUND_FRAME_MAX_BYTES = _env_int("ZLCG_WS_INBOUND_FRAME_MAX_BYTES", 65536)` to
`config.py` if you add this step. Skip this step entirely if it doesn't fit cleanly — Step 1 is
the actual fix; this is optional hardening, not a requirement for "done."

### Tests

**File:** `tests/test_messages_pubsub.py`. Add a test that opens the WebSocket route with the
test client, sends a text frame larger than the cap, and asserts the connection is closed (if you
added Step 3) or — if testing the uvicorn flag directly isn't practical under the test client —
at minimum assert the flag is present in the Dockerfile/RUNBOOK via a simple string-match test
(e.g. `assert "--ws-max-size" in Path("Dockerfile").read_text()`), so a future edit that drops the
flag fails CI instead of silently regressing.

**Done when:** the Dockerfile and RUNBOOK both carry `--ws-max-size`, and (if Step 3 was done) an
oversized inbound frame closes the connection with code `1009` rather than being silently
buffered and discarded.

---

## RL10 — fix one-time-key replenishment (frontend only)

The server-side cap (`KEYS_MAX_PER_PUBLISH`, `KEYS_MAX_UNCLAIMED_PER_USER` in
`server/config.py`/`server/routers/keys.py`) is already shipped — do not touch the server for
this item. The only real gap is client-side: `replenishOTKsIfNeeded()` only runs once, at login,
so a session that drains its prekey pool mid-session (via peers calling `claim_keys`) never tops
back up until the next re-login.

**File:** `zentinel-ai/src/lib/olm/messenger.ts`.

### Step 1 — add a timer field

Find the field declarations near the top of `class OlmMessenger`:

```ts
class OlmMessenger {
  private olmReady = false;
  private account: OlmAccount | null = null;
  private pickleKey: string | null = null;
  private username: string | null = null;
  private sessionCache: Record<string, OlmSession> = {};
  private messageLogKey: CryptoKey | null = null;
```

Add one more field:

```ts
  private replenishTimer: ReturnType<typeof setInterval> | null = null;
```

### Step 2 — add a start/stop helper

Add this method (near `replenishOTKsIfNeeded`, which stays unchanged):

```ts
  private startReplenishTimer() {
    if (this.replenishTimer) return; // already running -- ensureAccount can be called more than once
    this.replenishTimer = setInterval(() => {
      void this.replenishOTKsIfNeeded();
    }, 5 * 60 * 1000); // 5 min -- cheap poll against GET /api/keys/count (RL10)
  }
```

### Step 3 — call it from both branches of `ensureAccount`

Find:

```ts
      await this.replenishOTKsIfNeeded();
      return;
    }
    const fresh = await derivePickleKey(password, null);
```

Change to:

```ts
      await this.replenishOTKsIfNeeded();
      this.startReplenishTimer();
      return;
    }
    const fresh = await derivePickleKey(password, null);
```

And find the end of the fresh-device branch:

```ts
    await this.publishKeysToServer();
    await this.persistAccount();
  }

  reset() {
```

Change to:

```ts
    await this.publishKeysToServer();
    await this.persistAccount();
    this.startReplenishTimer();
  }

  reset() {
```

### Step 4 — stop the timer on logout

Find `reset()`:

```ts
  reset() {
    this.account = null;
    this.pickleKey = null;
    this.username = null;
    this.sessionCache = {};
    this.messageLogKey = null;
  }
```

Change to:

```ts
  reset() {
    if (this.replenishTimer) {
      clearInterval(this.replenishTimer);
      this.replenishTimer = null;
    }
    this.account = null;
    this.pickleKey = null;
    this.username = null;
    this.sessionCache = {};
    this.messageLogKey = null;
  }
```

(`reset()` is already called on logout by `zentinel-ai/src/hooks/use-messages.ts:41` — confirm
this call site still exists before assuming the timer will actually stop; if it's moved, the
`clearInterval` needs to move with it.)

### What NOT to do here

Do not add a toast/error-banner for a failed replenish check, and do not add retry-with-backoff
logic inside `replenishOTKsIfNeeded()`'s existing `catch` block. The periodic timer already
retries every 5 minutes regardless of whether the previous attempt failed, which is sufficient
for "a drained pool refills without a re-login" — the actual `Done when` bar. Surfacing a
transient background failure to the user is a separate, judgment-call product decision (does a
banner belong here at all, given CLAUDE.md §3.3's three-panel-states rule is about *data* panels,
not background sync) — leave `console.error` as-is and do not expand scope into it.

### Tests

Check `zentinel-ai` for its existing test runner/patterns first (look for a `messenger.test.ts`
or similar next to `messenger.ts`; if none exists, check how other `.ts` files in `zentinel-ai/src/lib/`
are tested before inventing a new test setup). Add a test that:

- Mocks `keysRepository.count()` to return a low `unclaimed` count.
- Calls `ensureAccount(...)`, then advances time (fake timers) past the 5-minute interval.
- Asserts `publishKeysToServer`/the underlying publish call fired more than once — proving the
  timer, not just the initial login-time check, triggered a replenish.
- Calls whatever triggers `reset()` and asserts the timer is cleared (e.g. no further calls after
  advancing time again).

**Done when:** a simulated long session with a draining pool tops back up without calling
`ensureAccount` again; logging out stops the timer (no dangling interval after `reset()`).

---

## Do not touch

RL1, RL2, RL4, RL5, RL6 are shipped — do not add code for them, do not "improve" them, do not
re-verify them beyond what's already in `tests/test_ratelimit.py` / `tests/test_ratelimit_routes.py`.
If you find yourself editing `server/ratelimit.py`'s core `take`/`peek`/`clear` functions while
doing RL7/RL8/RL9/RL10 above, stop — none of the four tasks above require it, and a change there
risks the already-shipped RL1/RL2/RL4/RL5/RL6 behavior.

## Final verification, once all four are done

```bash
.venv/Scripts/python.exe -m pytest -q
cd zentinel-ai && npm run build
```

Both must pass clean. Then update `CLAUDE.md` §8's ledger row for the adaptive-terminal/rate-
limiting section (or wherever RL7/RL8/RL9/RL10 are tracked) to `Done`, with evidence pointing at
the specific test names added above — not at "implemented," which is what made the register
wrong about RL3 in the first place.
