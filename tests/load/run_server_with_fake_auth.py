"""Runs the real app for the D6 load-test measurement, with a real in-process fake GoTrue
wired in exactly the way tests/conftest.py's `gotrue` fixture does for pytest.

No real Supabase project is provisioned for local/dev use (see CLAUDE.md's ledger, "AUTH12 --
not done, and deliberately: the browser-against-a-real-Supabase-project pass"), so a bare
`uvicorn server.main:app` cannot complete `/api/auth/register`/`login` at all -- every request
answers 503/401 and tests/load/locustfile.py's three user classes, which all authenticate in
`on_start`, cannot run. This script is the same fake identity provider the test suite already
trusts (`tests/fake_gotrue.py`, real ES256 tokens, really verified), just wired into a
long-running server process instead of a single pytest call.

Not part of `pytest -q`, not imported by server/ -- manually invoked only for this measurement,
same as locustfile.py itself.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import uvicorn

from server import config, supabase_auth, supabase_client
from tests.fake_gotrue import AUDIENCE, ISSUER, FakeGoTrue

fake = FakeGoTrue()
config.SUPABASE_URL = "https://fake-project.supabase.co"
config.SUPABASE_JWT_ISSUER = ISSUER
config.SUPABASE_JWT_AUD = AUDIENCE
config.SUPABASE_JWT_ALGORITHMS = ["ES256"]
config.SUPABASE_ANON_KEY = "fake-anon-key"
config.SUPABASE_SERVICE_ROLE_KEY = "fake-service-role-key"
supabase_client.set_transport(fake.transport)
supabase_auth.set_jwks_fetcher(fake.jwks)

if __name__ == "__main__":
    from server.main import app

    uvicorn.run(app, host="127.0.0.1", port=8000)
