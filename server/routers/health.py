"""O3 items 3/OBS-PLAT5-7: liveness and readiness, answering different questions.

Deliberately unauthenticated -- a load balancer's health check can't hold a session cookie --
and deliberately excluded from `AUTHENTICATED` in server/main.py for that reason, the same way
auth_router/stream/messages are. `include_in_schema=False` keeps both out of
tests/test_auth_authorization.py's exhaustive route table (the same device already used for
/docs, /redoc, /openapi.json), since neither is meant to require a session in the first place.

Both are registered under `/api/`, not bare `/healthz`/`/readyz` -- server/spa.py's catch-all
answers every *unreserved* path with the SPA shell at HTTP 200, and `RESERVED` matches on the
first path segment only. A probe misconfigured against the bare path would see a 200 with the
API completely broken; putting these under the existing `/api` reservation means that
misconfiguration is caught immediately (a 404, not a false-healthy 200) rather than silently.
"""

import time
from pathlib import Path

from fastapi import APIRouter, Response

from server import config
from server.db import MIGRATIONS, get_db
from server.spa import available as spa_available

router = APIRouter()

_START_MONOTONIC = time.monotonic()
_BASE_DIR = Path(__file__).resolve().parent.parent.parent


@router.get("/api/healthz", include_in_schema=False)
def healthz():
    """Liveness: the process is up and the event loop is responsive. Touches no database and
    no upstream, deliberately -- a liveness probe that fails when Yahoo (or anything else
    upstream) is down converts a data outage into a restart loop, which is a strictly worse
    failure than the outage it would be reacting to."""
    return {
        "status": "ok",
        "uptimeSec": round(time.monotonic() - _START_MONOTONIC, 1),
        "gitSha": config.GIT_SHA,
        "env": config.ZLCG_ENV,
    }


@router.get("/api/readyz", include_in_schema=False)
def readyz(response: Response):
    """Readiness: can this instance actually serve a request right now. Explicitly NOT data
    freshness -- a cold 1,513-ticker sweep measures ~216s (see config.QUOTES_TIMEOUT_SEC's own
    comment) and RUNBOOK.md already documents a cold terminal looking empty for several
    minutes; gating readiness on quote coverage would mean the container never becomes ready
    before an orchestrator's startup probe kills it for taking too long.

    The SPA shell's presence is reported but does NOT gate the 200/503 decision: an API-only
    dev checkout with no `npm run build` yet is a supported, working state (server/main.py's
    own fallback `/` route says so), not a readiness failure.
    """
    db_ok = True
    try:
        with get_db() as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception:
        db_ok = False

    schema_version = None
    schema_ok = False
    if db_ok:
        try:
            with get_db() as conn:
                schema_version = conn.execute(
                    "SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations"
                ).fetchone()["version"]
            schema_ok = schema_version == len(MIGRATIONS)
        except Exception:
            schema_ok = False

    ready = db_ok and schema_ok
    response.status_code = 200 if ready else 503
    return {
        # No connection string or host here, unlike the old SQLite `path` field -- DATABASE_URL
        # carries a real password (docs/RUNBOOK.md section 1), and a readiness probe is
        # reachable without a session (this router is deliberately unauthenticated, see the
        # module docstring), so it must never echo back anything from that value.
        "status": "ready" if ready else "not ready",
        "db": {"reachable": db_ok, "schemaVersion": schema_version, "schemaCurrent": schema_ok},
        "spaBuilt": spa_available(_BASE_DIR),
    }
