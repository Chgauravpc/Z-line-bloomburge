"""A guarded gateway for running model-generated SELECT statements against ferc.db.

The authorizer denies SQLITE_ATTACH so a query cannot ATTACH another database (e.g.
zlcg.db) and read across it -- mode=ro alone only constrains the main database the
connection opened. tests/test_ferc_sql.py verifies this.
"""

import logging
import re
import sqlite3
import time

from server import config, ferc_store

log = logging.getLogger("zlcg.ferc.sql")


class SqlRejected(Exception):
    """The statement was refused before execution. The message goes back to the model."""


_ALLOWED_ACTIONS = frozenset({
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
})

_STARTS_OK = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)


def _authorizer(action, arg1, arg2, db_name, trigger):
    """Default-deny. Called by the SQLite VM before every action it takes."""
    if action == sqlite3.SQLITE_ATTACH:
        log.warning("ferc sql: denied ATTACH of %r", arg1)
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_DETACH:
        return sqlite3.SQLITE_DENY

    if action not in _ALLOWED_ACTIONS:
        return sqlite3.SQLITE_DENY

    if action == sqlite3.SQLITE_READ:
        if arg1 not in config.FERC_SQL_ALLOWED_OBJECTS:
            log.warning("ferc sql: denied read of %r", arg1)
            return sqlite3.SQLITE_DENY

    if action == sqlite3.SQLITE_FUNCTION and arg2 == "load_extension":
        return sqlite3.SQLITE_DENY

    return sqlite3.SQLITE_OK


def _check_shape(sql: str) -> None:
    """Cheap pre-filter, applied before a connection is even opened. Not the security
    boundary -- the authorizer is."""
    if not sql or not sql.strip():
        raise SqlRejected("empty query")

    if not _STARTS_OK.match(sql):
        raise SqlRejected("only SELECT (or WITH ... SELECT) queries are allowed")

    if "--" in sql or "/*" in sql:
        raise SqlRejected("comments are not allowed in queries")

    if ";" in sql.rstrip().rstrip(";"):
        raise SqlRejected("only one statement per query")


def run_query(sql: str, db_path=None) -> list[dict]:
    """Execute one model-generated SELECT and return capped rows.

    Raises SqlRejected for anything refused. Callers turn that into text the model reads.
    """
    _check_shape(sql)
    stripped = sql.strip().rstrip(";")

    log.info("ferc sql: %s", stripped[:500])

    capped = f"SELECT * FROM ({stripped}) AS _zlcg_capped LIMIT {config.FERC_SQL_MAX_ROWS}"

    with ferc_store.get_ferc_db_readonly(db_path) as conn:
        deadline = time.monotonic() + config.FERC_SQL_TIMEOUT_SEC

        def _watchdog():
            return 1 if time.monotonic() > deadline else 0

        conn.set_progress_handler(_watchdog, 1000)
        conn.set_authorizer(_authorizer)
        try:
            rows = conn.execute(capped).fetchall()
        except sqlite3.DatabaseError as exc:
            msg = str(exc)
            low = msg.lower()
            if "interrupted" in low:
                raise SqlRejected(
                    f"query exceeded the {config.FERC_SQL_TIMEOUT_SEC}s time limit -- "
                    "add a WHERE clause or join condition to narrow it"
                ) from exc
            if "prohibited" in low or "not authorized" in low:
                raise SqlRejected(
                    "query touched an object that is not queryable. Allowed objects: "
                    + ", ".join(sorted(config.FERC_SQL_ALLOWED_OBJECTS))
                ) from exc
            raise SqlRejected(f"SQL error: {msg}") from exc
        finally:
            conn.set_authorizer(None)
            conn.set_progress_handler(None, 0)

    return [dict(r) for r in rows]
