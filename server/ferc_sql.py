"""A guarded gateway for running model-generated SELECT statements against ferc.db.

This is the ONLY place in the application that executes code an LLM wrote, so the design is
deliberately paranoid and layered. Four independent controls, strongest first.

THE ATTACK THAT MOTIVATES ALL OF THIS
-------------------------------------
docs/ARCHITECTURE.md claimed the ferc.db/zlcg.db file split made a query agent "structurally
unable to reach password hashes". That was FALSE, and it was measured, not theorised:

    con = sqlite3.connect("file:ferc.db?mode=ro", uri=True)
    con.execute("ATTACH DATABASE 'zlcg.db' AS z")
    con.execute("SELECT count(*) FROM z.users").fetchone()   # -> 8 rows. Password hashes.

`mode=ro` constrains only the MAIN database the connection opened. ATTACH opens a second,
independent handle that inherits none of that restriction, and reading is not the write that
mode=ro and PRAGMA query_only guard against. Denying SQLITE_ATTACH in the authorizer is what
actually makes the file-split claim true. It is the single most important line in this file,
and tests/test_ferc_sql.py proves it rather than assuming it.

WHY AN AUTHORIZER RATHER THAN CHECKING THE SQL STRING
-----------------------------------------------------
String inspection of SQL is a losing game -- it has to anticipate every syntax that reaches
a forbidden object, against a parser that is far better at finding them. sqlite3's authorizer
is called by the VM itself for every action it is about to take, with the object already
resolved. It cannot be talked around by formatting, aliasing, or nesting. The string checks
below exist only as a cheap pre-filter, never as the security boundary.
"""

import logging
import re
import sqlite3
import time

from server import config, ferc_store

log = logging.getLogger("zlcg.ferc.sql")


class SqlRejected(Exception):
    """The statement was refused before execution. The message goes back to the model."""


# Actions allowed to reach the allowlist check. Everything else is denied outright.
# SQLITE_FUNCTION is permitted because aggregates (SUM, COUNT) and scalar helpers are the
# point of letting SQL through at all; SQLite's function set has no filesystem or network
# reach, and load_extension is separately denied below.
_ALLOWED_ACTIONS = frozenset({
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
})

_STARTS_OK = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)


def _authorizer(action, arg1, arg2, db_name, trigger):
    """Default-deny. Called by the SQLite VM before every action it takes."""
    # Denied first and unconditionally: this is the control that keeps zlcg.db out of
    # reach. See the module docstring -- mode=ro does NOT cover this.
    if action == sqlite3.SQLITE_ATTACH:
        log.warning("ferc sql: denied ATTACH of %r", arg1)
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_DETACH:
        return sqlite3.SQLITE_DENY

    if action not in _ALLOWED_ACTIONS:
        return sqlite3.SQLITE_DENY

    if action == sqlite3.SQLITE_READ:
        # arg1 is the table or view name. Restricted to the curated surface: dataset_rows
        # is raw JSON that docs/SCHEMA.md explicitly calls a fallback and not a query
        # surface, and json_extract over a text blob is where text-to-SQL reliably breaks.
        if arg1 not in config.FERC_SQL_ALLOWED_OBJECTS:
            log.warning("ferc sql: denied read of %r", arg1)
            return sqlite3.SQLITE_DENY

    if action == sqlite3.SQLITE_FUNCTION and arg2 == "load_extension":
        return sqlite3.SQLITE_DENY

    return sqlite3.SQLITE_OK


def _check_shape(sql: str) -> None:
    """Cheap pre-filter, applied before a connection is even opened.

    Not the security boundary -- the authorizer is. These catch the obvious cases early and
    give the model a clearer message than an authorizer denial would.
    """
    if not sql or not sql.strip():
        raise SqlRejected("empty query")

    if not _STARTS_OK.match(sql):
        raise SqlRejected("only SELECT (or WITH ... SELECT) queries are allowed")

    # Comments are refused for a specific reason, not tidiness: a trailing `--` would
    # comment out the row-cap wrapper appended in run_query, defeating it entirely. There
    # is no legitimate use for a comment in a generated one-shot query.
    if "--" in sql or "/*" in sql:
        raise SqlRejected("comments are not allowed in queries")

    # sqlite3 raises on multiple statements anyway ("You can only execute one statement at
    # a time"), but saying so plainly beats surfacing that as an opaque tool error.
    if ";" in sql.rstrip().rstrip(";"):
        raise SqlRejected("only one statement per query")


def run_query(sql: str, db_path=None) -> list[dict]:
    """Execute one model-generated SELECT and return capped rows.

    Raises SqlRejected for anything refused. Callers turn that into text the model reads.
    """
    _check_shape(sql)
    stripped = sql.strip().rstrip(";")

    # Logged before execution, at INFO, always. This is the only place in the system where
    # an LLM's output is executed, so the audit trail is not optional -- even though the
    # blast radius is a rebuildable, non-sensitive database.
    log.info("ferc sql: %s", stripped[:500])

    # Applied regardless of whether the model wrote its own LIMIT. Wrapping rather than
    # appending means an inner LIMIT stays valid and this still binds. Combined with the
    # no-comment rule above, it cannot be commented out.
    capped = f"SELECT * FROM ({stripped}) AS _zlcg_capped LIMIT {config.FERC_SQL_MAX_ROWS}"

    with ferc_store.get_ferc_db_readonly(db_path) as conn:
        deadline = time.monotonic() + config.FERC_SQL_TIMEOUT_SEC

        def _watchdog():
            # Returning non-zero aborts the statement (surfacing as OperationalError).
            # Called every N VM instructions, so it bounds CPU-bound work that no
            # statement timeout would catch -- an unjoined cross product of
            # entity_affiliates and gen_assets is ~120M rows.
            return 1 if time.monotonic() > deadline else 0

        conn.set_progress_handler(_watchdog, 1000)
        conn.set_authorizer(_authorizer)
        try:
            rows = conn.execute(capped).fetchall()
        # DatabaseError, not just OperationalError: an authorizer denial surfaces as
        # sqlite3.DatabaseError("access to X.Y is prohibited"), which is a SIBLING of
        # OperationalError, not a subclass. Catching only OperationalError let the denial
        # escape as an unhandled exception -- the security control worked, but the model
        # got a traceback instead of a message telling it what to query instead.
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
            # Cleared even on the error paths: the connection is closed by the context
            # manager either way, but leaving handlers installed on a live object is the
            # kind of thing that stops being harmless the moment someone reuses it.
            conn.set_authorizer(None)
            conn.set_progress_handler(None, 0)

    return [dict(r) for r in rows]
