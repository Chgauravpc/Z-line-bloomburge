"""Security response headers (A7) and the Content-Security-Policy derived from the built shell.

A plain ASGI middleware, not `BaseHTTPMiddleware`. `BaseHTTPMiddleware` buffers and re-wraps
responses, which is the wrong shape for `/ws/quotes` (a WebSocket, pushed at STREAM_PUSH_MS)
and for the `FileResponse`s `spa.py` returns. A plain ASGI class can mutate the
`http.response.start` message and pass every non-`http` scope straight through untouched.
"""

import base64
import hashlib
import re
from pathlib import Path

from starlette.datastructures import MutableHeaders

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


_STATIC_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Permissions-Policy", "geolocation=(), camera=(), microphone=(), payment=(), usb=()"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
)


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
