"""Security response headers (A7) and the Content-Security-Policy derived from the built shell.

A plain ASGI middleware, not `BaseHTTPMiddleware`. `BaseHTTPMiddleware` buffers and re-wraps
responses, which is the wrong shape for `/ws/quotes` (a WebSocket, pushed at STREAM_PUSH_MS)
and for the `FileResponse`s `spa.py` returns. A plain ASGI class can mutate the
`http.response.start` message and pass every non-`http` scope straight through untouched.
"""

import base64
import hashlib
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse

from server import config

_SCRIPT_RE = re.compile(rb"<script[^>]*>(.*?)</script>", re.DOTALL | re.IGNORECASE)


def shell_script_hashes(base_dir: Path) -> list[str]:
    """CSP 'sha256-...' tokens for every inline <script> in the built shell.

    Computed from the file on disk at startup, not a baked-in constant: the hash changes on
    every frontend build, and a constant would silently break hydration after the next
    `npm run build`. Hashes the exact bytes between the tags with no normalisation --
    CSP hashes the source text verbatim. Returns [] when there is no built shell (an API-only
    dev checkout), which is what makes a plain `script-src 'self'` the right fallback there.
    """
    shell = base_dir / config.SPA_CLIENT_DIR / config.SPA_SHELL_NAME
    if not shell.is_file():
        return []
    raw = shell.read_bytes()
    hashes = []
    for match in _SCRIPT_RE.finditer(raw):
        body = match.group(1)
        if not body.strip():
            continue
        digest = hashlib.sha256(body).digest()
        hashes.append("'sha256-" + base64.b64encode(digest).decode("ascii") + "'")
    return hashes


def build_csp(base_dir: Path) -> str:
    """The Content-Security-Policy, derived from what the built shell actually needs.

    Every term is measured, not guessed -- see docs/plans/AUTH-HARDENING-PLAN.md section 8.2
    for what each one is for. In short: Google Fonts (the shell loads them), 'wasm-unsafe-eval'
    (olm.wasm), 'unsafe-inline' on style-src only (chart libraries inject <style> at runtime;
    the shell itself has zero <style> tags), and script hashes for the one inline script the
    shell carries (TanStack Start's stream barrier).
    """
    script_sources = ["'self'", "'wasm-unsafe-eval'"] + shell_script_hashes(base_dir)
    directives = [
        "default-src 'self'",
        "base-uri 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "form-action 'self'",
        "img-src 'self' data:",
        "font-src 'self' https://fonts.gstatic.com",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "script-src " + " ".join(script_sources),
        "connect-src 'self'",
    ]
    return "; ".join(directives)


def websocket_origin_allowed(origin: str | None, host: str | None) -> bool:
    """AC11: is this WebSocket handshake allowed to come from `origin`?

    The same-origin policy does not cover WebSocket handshakes and `SameSite=Lax` does not stop
    a top-level-initiated cross-site upgrade, so `Origin` is the only unforgeable signal that a
    socket was opened by our own page. Checked BEFORE accept() at both call sites.

    A MISSING Origin is ALLOWED, and that is deliberate rather than an oversight. Every browser
    sends Origin on a WebSocket handshake -- it is not optional in the protocol for browser
    clients -- so a request without one is not a browser and therefore cannot be the confused
    deputy this check exists to stop. Refusing it would buy nothing and would break two things
    that matter: non-browser clients (a script, a monitor), and starlette's TestClient, which
    sends no Origin and which every existing WebSocket test in tests/ relies on.
    """
    if origin is None:
        return True

    allowlist = [o.strip() for o in config.WS_ALLOWED_ORIGINS.split(",") if o.strip()]
    if origin in allowlist:
        return True

    try:
        origin_netloc = urlsplit(origin).netloc
    except ValueError:
        return False
    if not origin_netloc or host is None:
        return False
    return origin_netloc.lower() == host.lower()


def access_token_ttl_sec(claims: dict) -> float:
    """How long a socket accepted on these claims may stay open (AUTH12).

    A cookie is read once, at the handshake; the socket then outlives the token, which on a
    default Supabase project expires in an hour. The three candidate answers were: never
    re-check (a suspended account keeps streaming message frames for as long as its tab is
    open); re-check periodically over the socket (needs the client to push a fresh token in a
    frame, which means the token has to be readable by browser JS -- the exact thing an HttpOnly
    cookie exists to prevent); or bound the socket by the token's own lifetime, which is this.

    Matches AUTH13's decision to the letter -- "an already-signed-in session keeps working until
    its access token actually expires" -- and needs no new frame type. The client sees close code
    4402, calls POST /api/auth/refresh, and reconnects with a fresh cookie.

    Returns 0.0 when `exp` is missing or already past, which the caller treats as "close now".
    `exp` is guaranteed present by `supabase_auth`'s `require` list, so the fallback is for a
    caller that did not come through it.
    """
    exp = claims.get("exp")
    if exp is None:
        return 0.0
    return max(0.0, float(exp) - time.time())


_STATIC_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Permissions-Policy", "geolocation=(), camera=(), microphone=(), payment=(), usb=()"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
)


_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class CrossOriginWriteGuard:
    """AUTH12: refuse a state-changing request whose `Origin` is not ours.

    The HTTP half of what AC11 already does for WebSocket upgrades, and it exists because AUTH12
    made the credential ambient again: an `HttpOnly` cookie is attached by the browser to any
    request that reaches this origin, including one a third-party page caused.

    **`SameSite=Lax` already covers this today, so why add anything?** Because it is a cookie
    attribute, and the day the SPA and the API are served from different origins — which is the
    normal end state for this deployment — the fix will be `SameSite=None`, and that silently
    removes the only protection. This makes the property belong to the server, where removing it
    has to be deliberate. Two mechanisms guarding one thing is usually the drift hazard rule §3.7
    warns about; here they fail in opposite directions (Lax is bypassed by a config change, this
    is bypassed by nothing) and the second costs one comparison.

    **A missing `Origin` is allowed**, for exactly the reasons `websocket_origin_allowed`
    documents: every browser sends one on a cross-origin write, so a request without one is not a
    browser and cannot be the confused deputy this stops. Refusing it would break non-browser
    clients, `curl`, and every existing test — starlette's `TestClient` sends no Origin.

    Safe methods are untouched: a cross-origin GET reads nothing an attacker can see (the
    same-origin policy stops them reading the response), and gating them would break the SPA's own
    prerendered fetches.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") not in _UNSAFE_METHODS:
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1")
                   for k, v in scope.get("headers", [])}
        if not websocket_origin_allowed(headers.get("origin"), headers.get("host")):
            response = JSONResponse(
                status_code=403,
                content={"detail": "cross-origin request refused"},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)


class SecurityHeadersMiddleware:
    """Adds the headers in section 8.2 of the plan to every HTTP response.

    `setdefault`, never assignment: spa.py sets its own Cache-Control on hashed assets
    (immutable, one year) and on the shell (no-cache), and clobbering either would break
    asset caching or serve a stale shell pointing at bundles the next build deleted.
    """

    def __init__(self, app, base_dir: Path):
        self.app = app
        self.csp = build_csp(base_dir)  # computed once at startup

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)  # websockets have no response headers
            return

        path = scope.get("path", "")

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for key, value in _STATIC_HEADERS:
                    headers.setdefault(key, value)

                if path.startswith("/api/"):
                    headers.setdefault("cache-control", "no-store")

                if config.HSTS_ENABLED:
                    headers.setdefault(
                        "Strict-Transport-Security",
                        f"max-age={config.HSTS_MAX_AGE_SEC}; includeSubDomains")

                if config.CSP_MODE == "enforce":
                    headers.setdefault("Content-Security-Policy", self.csp)
                elif config.CSP_MODE == "report":
                    headers.setdefault("Content-Security-Policy-Report-Only", self.csp)

            await send(message)

        await self.app(scope, receive, send_wrapper)


class BodySizeLimitMiddleware:
    """D7 (2.8): rejects an oversized request body before it ever reaches a route or
    Pydantic. Plain ASGI, not BaseHTTPMiddleware, for the same reason SecurityHeadersMiddleware
    is: WebSockets (/ws/quotes, /ws/messages) have no HTTP body and must pass through
    untouched.

    Two separate checks, because they run at two different points in the request's life:
    - Content-Length, checked up front. Covers every normal client (anything sending a JSON
      body sets this), and lets us reject with no downstream app invoked at all.
    - A running total inside `receive`, as a backstop for the rarer case of chunked transfer
      encoding with no Content-Length -- raising here is caught by FastAPI's own exception
      handling exactly like an HTTPException raised inside a route, since receive() is called
      from within request body parsing, itself inside that handling.
    """

    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)  # websockets have no body to bound
            return

        headers = dict(scope.get("headers") or [])
        content_length = headers.get(b"content-length")
        if content_length is not None and int(content_length) > self.max_bytes:
            body = b'{"detail":"request body too large"}'
            await send({
                "type": "http.response.start",
                "status": 413,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode())],
            })
            await send({"type": "http.response.body", "body": body})
            return

        total = 0

        async def receive_wrapper():
            nonlocal total
            message = await receive()
            if message["type"] == "http.request":
                total += len(message.get("body", b""))
                if total > self.max_bytes:
                    from fastapi import HTTPException
                    raise HTTPException(413, "request body too large")
            return message

        await self.app(scope, receive_wrapper, send)
