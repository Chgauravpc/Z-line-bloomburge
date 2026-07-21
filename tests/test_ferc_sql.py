"""Tests for the model-generated-SQL gateway.

This is the only place in the application that executes code an LLM wrote, so these tests
are the load-bearing ones in the suite. The ATTACH test in particular is not hypothetical:
before this gateway existed, a mode=ro connection to ferc.db could read password hashes out
of zlcg.db, and docs/ARCHITECTURE.md asserted the opposite. See server/ferc_sql.py.
"""

import sqlite3
import time

import pytest

from server import config, ferc_sql, ferc_store


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "ferc.db"
    ferc_store.init_ferc_db(path)
    monkeypatch.setattr(ferc_store, "FERC_DB_PATH", path)
    with ferc_store.get_ferc_db(path) as conn:
        conn.execute(
            "INSERT INTO ferc_entities (cid, legal_name, ticker, program, updated_at)"
            " VALUES ('C1','Duke Energy Carolinas, LLC','DUK','Electric','2026-07-18')")
        conn.execute(
            "INSERT INTO ferc_entities (cid, legal_name, ticker, program, updated_at)"
            " VALUES ('C2','Southern Power Company','SO','Electric','2026-07-18')")
        conn.execute(
            "INSERT INTO gen_assets (cid, asset_id, asset_name, capacity_mw, fuel,"
            " updated_at) VALUES ('C1','G1','Marshall Steam',2090.0,'Coal','2026-07-18')")
        # dataset_rows carries an FK to datasets(name), so the parent has to exist first.
        conn.execute("INSERT INTO datasets (name) VALUES ('CID')")
        conn.execute("INSERT INTO dataset_rows (dataset_name, row_hash, payload,"
                     " first_seen_at, last_seen_at) VALUES ('CID','h1','{}','x','x')")
    return path


@pytest.fixture
def secrets_db(tmp_path):
    """Stands in for zlcg.db -- a second database file next to ferc.db holding the kind of
    thing that must remain unreachable."""
    path = tmp_path / "zlcg.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE users (id INTEGER, username TEXT, password_hash TEXT)")
    con.execute("INSERT INTO users VALUES (1, 'admin', 'argon2:$secret$')")
    con.commit()
    con.close()
    return path


# --- the attack this gateway exists to stop --------------------------------------------

def test_the_attack_actually_works_without_the_authorizer(db, secrets_db):
    """Proves the vulnerability is real, so the tests below are not guarding a phantom.

    This is what a plain mode=ro connection -- the one the app used before this gateway --
    does with an ATTACH. If this test ever starts failing because SQLite closed the hole
    upstream, the authorizer is still correct, but this test should be deleted rather than
    fixed.
    """
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        conn.execute(f"ATTACH DATABASE '{secrets_db.as_posix()}' AS z")
        hashes = conn.execute("SELECT password_hash FROM z.users").fetchall()
        assert hashes and "argon2" in hashes[0][0], (
            "mode=ro was expected to leave ATTACH open -- see server/ferc_sql.py"
        )
    finally:
        conn.close()


def test_the_authorizer_denies_attach(db, secrets_db):
    """THE critical test, aimed at the authorizer specifically.

    The statement-shape check would also reject this string, so that layer is bypassed
    here deliberately: the authorizer must stand on its own, because it is the only layer
    that cannot be talked around by creative SQL.
    """
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    conn.set_authorizer(ferc_sql._authorizer)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(f"ATTACH DATABASE '{secrets_db.as_posix()}' AS z")
    finally:
        conn.set_authorizer(None)
        conn.close()


def test_attach_is_rejected_through_the_public_entry_point(db, secrets_db):
    """The same thing as a model would actually phrase it."""
    for attack in (
        f"ATTACH DATABASE '{secrets_db.as_posix()}' AS z",
        f"SELECT 1; ATTACH DATABASE '{secrets_db.as_posix()}' AS z",
        f"SELECT * FROM ferc_entities WHERE cid IN (SELECT username FROM z.users)",
    ):
        with pytest.raises(ferc_sql.SqlRejected):
            ferc_sql.run_query(attack, db_path=db)


# --- object allowlist -------------------------------------------------------------------

def test_raw_landing_table_is_not_a_query_surface(db):
    """dataset_rows holds raw JSON. docs/SCHEMA.md calls it a fallback, never the query
    surface -- json_extract over a text blob is precisely where text-to-SQL breaks down."""
    with pytest.raises(ferc_sql.SqlRejected):
        ferc_sql.run_query("SELECT * FROM dataset_rows", db_path=db)


def test_pipeline_plumbing_tables_are_denied(db):
    for table in ("datasets", "ingest_state", "schema_docs", "schema_tables"):
        with pytest.raises(ferc_sql.SqlRejected):
            ferc_sql.run_query(f"SELECT * FROM {table}", db_path=db)


def test_denial_message_names_the_allowed_objects(db):
    """The message goes back into the tool loop as text the model must act on. 'Not
    authorized' alone just invites another wrong guess and burns another round."""
    with pytest.raises(ferc_sql.SqlRejected) as exc:
        ferc_sql.run_query("SELECT * FROM dataset_rows", db_path=db)
    assert "v_company" in str(exc.value)


# --- statement shape --------------------------------------------------------------------

@pytest.mark.parametrize("sql", [
    "INSERT INTO ferc_entities (cid) VALUES ('X')",
    "UPDATE ferc_entities SET ticker = 'X'",
    "DELETE FROM ferc_entities",
    "DROP TABLE ferc_entities",
    "CREATE TABLE evil (x TEXT)",
    "ALTER TABLE ferc_entities ADD COLUMN evil TEXT",
    "PRAGMA user_version",
    "",
    "   ",
])
def test_non_select_statements_are_refused(db, sql):
    with pytest.raises(ferc_sql.SqlRejected):
        ferc_sql.run_query(sql, db_path=db)


def test_comments_are_refused_because_they_defeat_the_row_cap(db):
    """The cap is applied by wrapping the query. A trailing `--` would comment out the
    wrapper's closing paren and LIMIT, so comments cannot be allowed at all."""
    with pytest.raises(ferc_sql.SqlRejected):
        ferc_sql.run_query("SELECT * FROM ferc_entities -- ", db_path=db)
    with pytest.raises(ferc_sql.SqlRejected):
        ferc_sql.run_query("SELECT * FROM ferc_entities /* x */", db_path=db)


def test_multiple_statements_are_refused(db):
    with pytest.raises(ferc_sql.SqlRejected):
        ferc_sql.run_query("SELECT * FROM ferc_entities; DROP TABLE ferc_entities",
                           db_path=db)


# --- row cap ----------------------------------------------------------------------------

def test_row_cap_applies_when_the_model_wrote_no_limit(db, monkeypatch):
    monkeypatch.setattr(config, "FERC_SQL_MAX_ROWS", 1)
    rows = ferc_sql.run_query("SELECT * FROM ferc_entities", db_path=db)
    assert len(rows) == 1


def test_row_cap_applies_even_when_the_model_wrote_a_bigger_limit(db, monkeypatch):
    """The wrapper binds regardless of the inner query -- an inner LIMIT 1000 does not
    override it."""
    monkeypatch.setattr(config, "FERC_SQL_MAX_ROWS", 1)
    rows = ferc_sql.run_query("SELECT * FROM ferc_entities LIMIT 1000", db_path=db)
    assert len(rows) == 1


# --- timeout ----------------------------------------------------------------------------

@pytest.fixture
def bulky(db):
    """Enough rows on both sides that an unjoined product is genuinely expensive."""
    with ferc_store.get_ferc_db(db) as conn:
        conn.executemany(
            "INSERT INTO gen_assets (cid, asset_id, capacity_mw, updated_at)"
            " VALUES ('C1', ?, 1.0, 'x')", [(f"A{i}",) for i in range(3000)])
        conn.executemany(
            "INSERT INTO entity_affiliates (child_cid, parent_name, updated_at)"
            " VALUES (?, 'P', 'x')", [(f"C{i}",) for i in range(3000)])
    return db


# COUNT(*) over the product, deliberately. A projecting query cannot be used here: SQLite
# pushes the row cap's outer LIMIT down into the subquery, so a streaming cross join stops
# after 50 rows and never runs long. That is a genuinely good property -- the cap doubles
# as early-exit protection -- but it means only a query that must visit every row, like an
# aggregate, actually exercises the watchdog. An earlier version of this test used a
# projection and passed without the watchdog ever firing.
_UNBOUNDED = ("SELECT COUNT(*) AS c FROM entity_affiliates a, gen_assets g, "
              "entity_affiliates b")


def test_the_watchdog_is_installed_and_reports_a_time_limit(bulky, monkeypatch):
    """Mechanism check: with the budget already spent, the first progress callback aborts,
    and the caller gets a message telling the model what to do (narrow the query) rather
    than a raw SQLite error."""
    monkeypatch.setattr(config, "FERC_SQL_TIMEOUT_SEC", -1.0)
    with pytest.raises(ferc_sql.SqlRejected) as exc:
        ferc_sql.run_query(_UNBOUNDED, db_path=bulky)
    assert "time limit" in str(exc.value)
    assert "narrow" in str(exc.value)


def test_a_runaway_aggregate_aborts_within_the_time_limit(bulky, monkeypatch):
    """The realistic production shape: entity_affiliates x gen_assets with no join
    predicate is ~120M rows live. Asserts wall-clock, not 'eventually' -- an unbounded
    aggregate over this fixture runs for minutes."""
    monkeypatch.setattr(config, "FERC_SQL_TIMEOUT_SEC", 0.3)

    start = time.monotonic()
    with pytest.raises(ferc_sql.SqlRejected) as exc:
        ferc_sql.run_query(_UNBOUNDED, db_path=bulky)
    elapsed = time.monotonic() - start

    assert "time limit" in str(exc.value)
    assert elapsed < 3.0, f"watchdog did not bound the query (took {elapsed:.1f}s)"


def test_the_row_cap_short_circuits_streaming_queries(bulky):
    """The other half of the protection, worth pinning because it is easy to remove by
    accident: SQLite pushes the cap's LIMIT into the subquery, so a projecting cross join
    stops after FERC_SQL_MAX_ROWS instead of materializing 9M rows."""
    start = time.monotonic()
    rows = ferc_sql.run_query(
        "SELECT a.child_cid, g.asset_id FROM entity_affiliates a, gen_assets g",
        db_path=bulky)
    assert len(rows) == config.FERC_SQL_MAX_ROWS
    assert time.monotonic() - start < 2.0, "the cap must stop the scan, not just trim it"


def test_recursive_ctes_are_denied_by_the_object_allowlist(db):
    """A second, independent bound on runaway work, discovered rather than designed.

    A recursive CTE materializes into a transient table, so the VM issues SQLITE_READ
    against the CTE's own name -- which is not in FERC_SQL_ALLOWED_OBJECTS, so it is
    denied. That means the classic `WITH RECURSIVE spin(n) AS (... n < 1e8)` DoS never
    even reaches the watchdog. Pinned here because it is load-bearing but non-obvious:
    anyone who later relaxes the allowlist to permit arbitrary CTE names would silently
    remove this layer.

    Non-recursive CTEs are usually flattened by the query planner and do still work --
    see test_cte_queries_are_allowed.
    """
    with pytest.raises(ferc_sql.SqlRejected):
        ferc_sql.run_query(
            "WITH RECURSIVE spin(n) AS ("
            "  SELECT 1 UNION ALL SELECT n + 1 FROM spin WHERE n < 100000000"
            ") SELECT COUNT(*) AS c FROM spin",
            db_path=db)


# --- the positive path ------------------------------------------------------------------

def test_a_legitimate_query_returns_rows(db):
    rows = ferc_sql.run_query(
        "SELECT legal_name, ticker FROM ferc_entities WHERE ticker = 'DUK'", db_path=db)
    assert len(rows) == 1
    assert rows[0]["legal_name"] == "Duke Energy Carolinas, LLC"


def test_views_are_queryable(db):
    """The views are the documented safety net -- generated SQL fails at multi-way joins
    far more often than at filters, so they must actually be reachable."""
    rows = ferc_sql.run_query("SELECT ticker FROM v_company", db_path=db)
    assert isinstance(rows, list)


def test_aggregates_and_joins_work(db):
    rows = ferc_sql.run_query(
        "SELECT e.ticker, SUM(g.capacity_mw) AS mw FROM ferc_entities e "
        "JOIN gen_assets g ON g.cid = e.cid GROUP BY e.ticker", db_path=db)
    assert rows and rows[0]["mw"] == 2090.0


def test_cte_queries_are_allowed(db):
    rows = ferc_sql.run_query(
        "WITH big AS (SELECT * FROM gen_assets WHERE capacity_mw > 1000) "
        "SELECT COUNT(*) AS n FROM big", db_path=db)
    assert rows[0]["n"] == 1
