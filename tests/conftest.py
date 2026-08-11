"""Suite-wide guards.

The one rule this file enforces: **the test suite is offline**. Every data path is exercised
against a seeded cache, so a test that reaches the network is either slow and flaky in CI or,
worse, silently passing on live data that will not be there tomorrow.

Consensus estimates were the first driver whose source is neither the SEC cache nor the quotes
cache, and `_memo_estimates` fetches on a miss. Left alone, every comps test would have hit
Yahoo once per ticker.

**zlcg.db is the one exception to "offline."** It moved to Postgres (server/db.py's module
docstring), which has no SQLite-style "just create a new file" per-test isolation trick. See
`reset_zlcg_schema` below for what replaces it -- every test file that used to
`monkeypatch.setattr(db, "DB_PATH", tmp_path / "...")` calls that instead. `ferc.db`/`eia.db`/
`puc.db`/`rag.db` are untouched by this and stay exactly as offline as they always were.
"""

import os

import psycopg
import pytest

from server import config, supabase_auth, supabase_client, yf_client
from tests.fake_gotrue import AUDIENCE, ISSUER, FakeGoTrue

# TEST_DATABASE_URL first (an explicit opt-in for a dedicated test instance), then DATABASE_URL
# (what CI's postgres service containers actually set -- tests.yml never sets TEST_DATABASE_URL
# separately), then a bare local default for running the suite by hand. Falling back to
# DATABASE_URL is safe despite it being the same variable production reads: reset_zlcg_schema's
# own name check below refuses to touch anything whose database name doesn't contain "test",
# so a dev's shell with a real DATABASE_URL still exported cannot have its schema dropped by
# this fallback -- it would just fail the name check instead.
TEST_DATABASE_URL = (
    os.environ.get("TEST_DATABASE_URL")
    or os.environ.get("DATABASE_URL")
    or "postgresql://postgres:postgres@localhost:5433/zlcg_test")


@pytest.fixture(autouse=True)
def gotrue(monkeypatch):
    """AUTH12: an in-process GoTrue for every test, and an offline JWKS for the verifier.

    Autouse rather than opt-in, because after the cutover *any* test that authenticates goes
    through the identity provider -- there are 21 files that register a user and none of them
    should have to know that. A test that wants to drive the provider (an outage, a short-lived
    token, a forged signature) takes this fixture by name; everything else just works.

    `set_jwks_fetcher` is the seam AUTH12 step 1 added to `supabase_auth`. Note it must be a
    fetcher, not a monkeypatched `_default_fetch_jwks`: that name is only reachable when a caller
    passes `fetch_jwks=` explicitly, which no request path does.
    """
    fake = FakeGoTrue()

    monkeypatch.setattr(config, "SUPABASE_URL", "https://fake-project.supabase.co")
    monkeypatch.setattr(config, "SUPABASE_JWT_ISSUER", ISSUER)
    monkeypatch.setattr(config, "SUPABASE_JWT_AUD", AUDIENCE)
    monkeypatch.setattr(config, "SUPABASE_JWT_ALGORITHMS", ["ES256"])
    monkeypatch.setattr(config, "SUPABASE_ANON_KEY", "fake-anon-key")
    monkeypatch.setattr(config, "SUPABASE_SERVICE_ROLE_KEY", "fake-service-role-key")

    previous_transport = supabase_client._transport
    previous_fetcher = supabase_auth._fetch_jwks
    supabase_client.set_transport(fake.transport)
    supabase_auth.set_jwks_fetcher(fake.jwks)
    try:
        yield fake
    finally:
        supabase_client.set_transport(previous_transport)
        supabase_auth.set_jwks_fetcher(previous_fetcher)


@pytest.fixture(autouse=True)
def no_live_estimates(monkeypatch):
    """No test reaches Yahoo for consensus. A test that wants estimates seeds the cache."""

    def refuse(ticker):
        raise AssertionError(
            f"a test asked for live consensus estimates for {ticker}. Seed "
            f"cache.set('estimates', {{...}}) instead -- the suite does not go to the network.")

    monkeypatch.setattr(yf_client, "fetch_estimates", refuse)


def reset_zlcg_schema(url: str = TEST_DATABASE_URL) -> None:
    """Drop and recreate the `public` schema against a test Postgres instance, so a test that
    calls this gets a database as empty as a fresh SQLite file used to be under the old
    per-test tmp_path trick.

    **Refuses unless the database name contains "test".** `DROP SCHEMA ... CASCADE` pointed at
    anything else -- a dev's shell with a real DATABASE_URL still exported, a misconfigured CI
    secret -- would be exactly the accidental-production-wipe scenario server/db.py's own
    module docstring calls the one truly unrecoverable failure in this whole system. The name
    check is cheap insurance against that, not a substitute for using a real, separate
    database for tests (docs/RUNBOOK.md section 1 documents how to stand one up locally).
    """
    db_name = url.rsplit("/", 1)[-1].split("?")[0]
    if "test" not in db_name.lower():
        raise RuntimeError(
            f"refusing to reset schema on {db_name!r} -- its name doesn't contain 'test'. "
            f"Point TEST_DATABASE_URL at a dedicated test database, never a real deployment's."
        )
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")


@pytest.fixture
def zlcg_db(monkeypatch):
    """Drop-in replacement for the old `monkeypatch.setattr(db, "DB_PATH", tmp_path / "...")`
    fixture pattern: resets the shared test Postgres to an empty schema and points
    DATABASE_URL at it. Callers still call `db.init_db()` themselves afterward, exactly as
    before -- this only replaces the isolation mechanism, not the migration call."""
    reset_zlcg_schema()
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    return TEST_DATABASE_URL
