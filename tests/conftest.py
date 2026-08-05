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

from server import yf_client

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
