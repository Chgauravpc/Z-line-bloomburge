"""FERC Form 1 ingest, sourced from PUDL rather than parsed from FERC.

Form 1 is NOT in the data.ferc.gov API catalog, so it has to come from somewhere else.
PUDL (Catalyst Cooperative, catalyst.coop) publishes a maintained ETL spanning both Form 1
reporting eras -- the Visual FoxPro DBF years (1994-2020) and the XBRL years (2021-present)
-- normalized into one schema, rebuilt nightly, and distributed free via the AWS Open Data
Registry. Writing that ETL by hand would take weeks and be less correct: it means handling
two taxonomies, a mid-stream taxonomy migration, dimensional XBRL contexts, and FERC's
respondent-id churn.

--- THIS IS A CLI, NOT A BACKGROUND LOOP ----------------------------------------------
Deliberately not wired into the refresh loops. pudl.sqlite is multiple GB; downloading it
on a timer would dominate the app's disk and bandwidth for data that changes ONCE A YEAR
(Form 1 is an annual filing). So this runs on demand:

    python -m server.ferc_form1 --pudl-db path/to/pudl.sqlite
    python -m server.ferc_form1 --pudl-db path/to/pudl.sqlite --dry-run

Get pudl.sqlite from https://data.catalyst.coop/ (nightly builds, no credentials needed).

--- TABLE AND COLUMN NAMES ARE NOT YET VERIFIED ---------------------------------------
PUDL's table naming has changed across releases (the modern convention is prefixed like
`out_ferc1__yearly_...`, older releases used bare names like `plants_steam_ferc1`). The
candidates below cover both conventions and are resolved against the actual sqlite schema
at runtime -- so a naming change surfaces as a clear "no matching table" error naming what
was tried, rather than a crash or, worse, silently empty output.

Verify with:  python -m server.ferc_form1 --pudl-db <path> --list-tables
"""

import argparse
import logging
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from server import ferc_store

log = logging.getLogger("zlcg.ferc.form1")

# Recorded in form1_facts.source so a figure can always be traced to the release that
# produced it, and so a PUDL schema change is visible as a source-string change.
PUDL_VERSION = "pudl:nightly"

# Candidate PUDL tables carrying respondent identity, newest naming convention first.
RESPONDENT_TABLES = (
    "core_ferc1__yearly_respondent_id",
    "out_ferc1__yearly_respondent_id",
    "respondent_id_ferc1",
    "utilities_ferc1",
)

# metric -> (candidate tables, candidate value columns). Each metric is resolved
# independently, so one unavailable metric does not block the others.
METRICS = {
    "total_revenue": (
        ("out_ferc1__yearly_income_statements_sched114",
         "core_ferc1__yearly_income_statements_sched114",
         "income_statement_ferc1"),
        ("total_operating_revenues", "operating_revenues", "revenues"),
    ),
    "net_utility_plant": (
        ("out_ferc1__yearly_utility_plant_summary_sched200",
         "core_ferc1__yearly_utility_plant_summary_sched200",
         "utility_plant_summary_ferc1"),
        ("utility_plant_net", "net_utility_plant", "total_utility_plant"),
    ),
    "total_capacity_mw": (
        ("out_ferc1__yearly_steam_plants_sched402",
         "core_ferc1__yearly_steam_plants_sched402",
         "plants_steam_ferc1"),
        ("capacity_mw", "total_capacity_mw", "installed_capacity_mw"),
    ),
}

RESPONDENT_ID_COLS = ("utility_id_ferc1", "respondent_id", "utility_id")
RESPONDENT_NAME_COLS = ("utility_name_ferc1", "respondent_name", "utility_name", "name")
YEAR_COLS = ("report_year", "year", "report_date")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _tables(conn) -> set:
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}


def _columns(conn, table) -> set:
    return {r[1] for r in conn.execute(f"PRAGMA table_info('{table}')")}


def _first_present(available, candidates):
    for c in candidates:
        if c in available:
            return c
    return None


def load_respondents(pudl_conn) -> dict:
    """{respondent_id: name} from whichever PUDL respondent table exists."""
    table = _first_present(_tables(pudl_conn), RESPONDENT_TABLES)
    if not table:
        log.error("no PUDL respondent table found; tried %s", ", ".join(RESPONDENT_TABLES))
        return {}

    cols = _columns(pudl_conn, table)
    id_col = _first_present(cols, RESPONDENT_ID_COLS)
    name_col = _first_present(cols, RESPONDENT_NAME_COLS)
    if not id_col or not name_col:
        log.error("PUDL table %s lacks id/name columns; has: %s", table, sorted(cols))
        return {}

    rows = pudl_conn.execute(
        f"SELECT DISTINCT {id_col}, {name_col} FROM {table} WHERE {name_col} IS NOT NULL"
    ).fetchall()
    log.info("PUDL respondents: %d from %s", len(rows), table)
    return {r[0]: r[1] for r in rows}


def map_respondents(respondents: dict) -> dict:
    """{respondent_id: ticker} using the same hand-curated prefix map as the FERC
    projections, so a name maps identically on both sides."""
    from server.ferc_project import ticker_for
    mapped = {rid: ticker_for(str(name)) for rid, name in respondents.items()}
    return {rid: t for rid, t in mapped.items() if t}


def extract_metric(pudl_conn, metric: str, id_to_ticker: dict) -> list[tuple]:
    """Pull one metric. Returns [(ticker, respondent_id, year, metric, value, units)]."""
    tables, value_cols = METRICS[metric]
    table = _first_present(_tables(pudl_conn), tables)
    if not table:
        log.warning("metric %s: no source table found; tried %s", metric, ", ".join(tables))
        return []

    cols = _columns(pudl_conn, table)
    value_col = _first_present(cols, value_cols)
    id_col = _first_present(cols, RESPONDENT_ID_COLS)
    year_col = _first_present(cols, YEAR_COLS)
    if not (value_col and id_col and year_col):
        log.warning("metric %s: table %s missing required columns (value/id/year); has: %s",
                    metric, table, sorted(cols))
        return []

    units = "MW" if metric.endswith("_mw") else "USD"
    out = []
    query = (f"SELECT {id_col}, {year_col}, SUM({value_col}) FROM {table} "
             f"WHERE {value_col} IS NOT NULL GROUP BY {id_col}, {year_col}")
    for rid, year, value in pudl_conn.execute(query):
        ticker = id_to_ticker.get(rid)
        if not ticker:
            continue
        try:
            # report_date may be a full date rather than a year.
            year_int = int(str(year)[:4])
        except (TypeError, ValueError):
            continue
        out.append((ticker, rid, year_int, metric, float(value), units))

    log.info("metric %s: %d rows from %s.%s", metric, len(out), table, value_col)
    return out


def load(pudl_db_path, db_path=None, dry_run=False) -> dict:
    """Ingest Form 1 metrics from a local pudl.sqlite into form1_facts."""
    pudl_path = Path(pudl_db_path)
    if not pudl_path.exists():
        raise FileNotFoundError(f"pudl.sqlite not found at {pudl_path}")

    # Read-only: PUDL's database is an input, and a multi-GB artifact we must never modify.
    pudl_conn = sqlite3.connect(f"file:{pudl_path.as_posix()}?mode=ro", uri=True)
    try:
        respondents = load_respondents(pudl_conn)
        id_to_ticker = map_respondents(respondents)
        log.info("mapped %d/%d PUDL respondents to tickers",
                 len(id_to_ticker), len(respondents))

        facts = []
        for metric in METRICS:
            facts.extend(extract_metric(pudl_conn, metric, id_to_ticker))
    finally:
        pudl_conn.close()

    summary = {
        "respondents": len(respondents),
        "mapped": len(id_to_ticker),
        "facts": len(facts),
        "tickers": sorted({f[0] for f in facts}),
    }

    if dry_run:
        log.info("DRY RUN: would write %d facts for %d tickers",
                 len(facts), len(summary["tickers"]))
        return summary

    now = _now()
    with ferc_store.get_ferc_db(db_path) as conn:
        for ticker, rid, year, metric, value, units in facts:
            conn.execute(
                """INSERT INTO form1_facts
                       (ticker, respondent_id, report_year, metric, value, units, source,
                        loaded_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(ticker, report_year, metric) DO UPDATE SET
                       value         = excluded.value,
                       units         = excluded.units,
                       respondent_id = excluded.respondent_id,
                       source        = excluded.source,
                       loaded_at     = excluded.loaded_at""",
                (ticker, rid, year, metric, value, units, PUDL_VERSION, now),
            )
        conn.execute(
            """INSERT INTO ingest_state (source, last_run_at, last_ok_at)
               VALUES ('pudl_form1', ?, ?)
               ON CONFLICT(source) DO UPDATE SET
                   last_run_at = excluded.last_run_at,
                   last_ok_at  = excluded.last_ok_at,
                   last_error  = NULL""",
            (now, now),
        )
    log.info("form1_facts: wrote %d facts across %d tickers",
             len(facts), len(summary["tickers"]))
    return summary


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pudl-db", required=True,
                    help="path to pudl.sqlite (download from https://data.catalyst.coop/)")
    ap.add_argument("--dry-run", action="store_true",
                    help="report what would be written without writing it")
    ap.add_argument("--list-tables", action="store_true",
                    help="print PUDL's FERC1 tables and exit -- use this to correct the "
                         "table/column candidates when PUDL's naming changes")
    args = ap.parse_args(argv)

    # A missing pudl.sqlite is the overwhelmingly common way to invoke this wrong -- the
    # file is a multi-GB manual download. Report it as a CLI error rather than letting the
    # FileNotFoundError traceback out, which reads like a crash in our code.
    if not Path(args.pudl_db).exists():
        print(f"error: pudl.sqlite not found at {args.pudl_db}\n"
              f"       download a nightly build from https://data.catalyst.coop/",
              file=sys.stderr)
        return 2

    if args.list_tables:
        conn = sqlite3.connect(f"file:{Path(args.pudl_db).as_posix()}?mode=ro", uri=True)
        for name in sorted(_tables(conn)):
            if "ferc1" in name.lower():
                print(name)
        conn.close()
        return 0

    ferc_store.init_ferc_db()
    summary = load(args.pudl_db, dry_run=args.dry_run)
    print(f"respondents={summary['respondents']} mapped={summary['mapped']} "
          f"facts={summary['facts']}")
    print("tickers:", ", ".join(summary["tickers"]) or "(none)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
