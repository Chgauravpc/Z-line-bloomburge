"""O3 item 1/2: one JSON object per log line, carrying whichever request produced it.

Replaces the bare `logging.basicConfig(level=logging.INFO)` main.py had -- that call set a
level and nothing else: no timestamp, no logger name in a parseable field, no way to tell
which HTTP request a line came from. The named-logger hierarchy (`zlcg.main`, `zlcg.db`,
`zlcg.stream`, ...) already existed and was already used consistently; nothing was reading
any of it. This is the seam that makes it readable by a log aggregator instead of a human
scrolling a terminal.

`request_id_var` is set by `RequestIDMiddleware` (added first, so it wraps every other
middleware and every route) and read by `JSONFormatter`. A background loop (the quote sweep,
housekeeping, ...) runs outside any request, so `request_id` is simply absent from those
lines rather than a fabricated value -- there is no request to attribute them to.
"""

import contextvars
import json
import logging
import logging.config
import re
import uuid
from datetime import datetime, timezone

from starlette.datastructures import MutableHeaders

from server import config

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id", default=None)

# OBS8. Ciphertext, password hashes and session tokens must never enter a log line -- this is
# a rule (D2/D4 exist specifically to protect that data), not just a habit, so it gets a
# mechanical backstop here rather than resting on every call site remembering it. Matches
# common secret-bearing key names case-insensitively; a log line is not a place free-text
# request/response bodies belong regardless, so this is defence in depth, not the only guard.
_REDACT_KEYS = re.compile(
    r'("(?:password|password_hash|token|session|ciphertext|api_key|authorization|cookie|'
    r'curve25519_key|ed25519_key)"\s*:\s*)"[^"]*"',
    re.IGNORECASE,
)


def _redact(message: str) -> str:
    return _REDACT_KEYS.sub(r'\1"[redacted]"', message)


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": _redact(record.getMessage()),
            "request_id": request_id_var.get(),
        }
        if record.exc_info:
            payload["exc_info"] = _redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def configure_logging() -> None:
    logging.config.dictConfig({
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"json": {"()": JSONFormatter}},
        "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "json"}},
        "root": {"level": config.LOG_LEVEL, "handlers": ["console"]},
    })


class RequestIDMiddleware:
    """The app's first middleware (added before SecurityHeadersMiddleware in main.py, so it
    wraps it). Plain ASGI, not `BaseHTTPMiddleware`, for the same reason
    SecurityHeadersMiddleware is: it must pass a WebSocket scope through untouched rather than
    buffer it.

    Sets `request_id_var` for the lifetime of the request/connection so every log line
    emitted while handling it -- at any call depth -- can carry the same id, and echoes it
    back as `X-Request-ID` so a user's bug report and a log line can be matched by eye.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        rid = uuid.uuid4().hex
        token = request_id_var.set(rid)
        try:
            if scope["type"] == "websocket":
                await self.app(scope, receive, send)
                return

            async def send_wrapper(message):
                if message["type"] == "http.response.start":
                    headers = MutableHeaders(scope=message)
                    headers["X-Request-ID"] = rid
                await send(message)

            await self.app(scope, receive, send_wrapper)
        finally:
            request_id_var.reset(token)
