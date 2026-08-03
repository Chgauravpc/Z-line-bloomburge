"""O3 items 5 (OBS3/OBS5/OBS9): a real sink for frontend crash reports.

`lovable-error-reporting.ts` used to call
`window.__lovableEvents?.captureException?.()`, and nothing anywhere in the repo ever assigned
`window.__lovableEvents` -- every optional-chain call was therefore a silent no-op, so every
production React root-level crash (its one caller is the TanStack root error boundary,
`__root.tsx`) was reported to nothing.

This endpoint is that sink: it logs the crash through the same structured JSON logger backend
exceptions go through (server/logging_config.py) -- a real log line an operator can alert on,
not a fabricated one. Choosing a specialised, paid error-tracking vendor is a decision for
whoever owns budget/vendor approval, not something to invent here; this closes the "reported to
nothing" gap without pre-empting that decision.

Deliberately reachable without a session (get_current_user_optional, never raises): a crash can
happen on the login page itself, before any cookie exists, and a crash reporter that only works
for signed-in users would miss exactly the failures most worth knowing about.
"""

import json
import logging

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from server.auth import get_current_user_optional

log = logging.getLogger("zlcg.frontend")

router = APIRouter()

# A crash report is diagnostic text, not a place to accept an unbounded body.
_MAX_MESSAGE_LEN = 2000
_MAX_STACK_LEN = 4000
_MAX_ROUTE_LEN = 500


class FrontendErrorReport(BaseModel):
    message: str = Field(max_length=_MAX_MESSAGE_LEN)
    stack: str | None = Field(default=None, max_length=_MAX_STACK_LEN)
    route: str | None = Field(default=None, max_length=_MAX_ROUTE_LEN)
    mechanism: str | None = Field(default=None, max_length=100)
    severity: str | None = Field(default=None, max_length=20)


@router.post("/api/errors/frontend")
def report_frontend_error(body: FrontendErrorReport, user=Depends(get_current_user_optional)):
    # OBS8/no-secrets-in-logs: nothing here originates from the user's account beyond an id --
    # never the session cookie itself, never message ciphertext. JSONFormatter's redaction
    # filter is a second layer, not the only one, in case a stack trace happens to embed
    # something that looks like a secret-bearing key name.
    log.error("frontend crash: %s", json.dumps({
        "message": body.message,
        "stack": body.stack,
        "route": body.route,
        "mechanism": body.mechanism,
        "severity": body.severity,
        "userId": user["id"] if user else None,
    }, default=str))
    return Response(status_code=204)
