"""SQLite storage for FERC data (ferc.db).

Deliberately a SEPARATE database file from zlcg.db, for three reasons:

  1. Writer-lock contention. SQLite allows one writer per file. A bulk dataset load holds
     that lock for seconds, while `sessions` writes on every authenticated request need
     it -- sharing the file would mean login latency spikes and SQLITE_BUSY on auth.
  2. Different durability classes. zlcg.db holds password hashes and E2EE key material and
     is irreplaceable. ferc.db is 100% rebuildable from FERC + PUDL, so it can be deleted
     and re-ingested without a second thought.
  3. Different PRAGMAs. Bulk loads want WAL + synchronous=NORMAL; that is not a change to
     make casually to the database holding the auth data.

It also means a future AI agent given read access to FERC data structurally cannot reach
user credentials or message ciphertext -- see the AI-queryability notes below.

server/db.py is untouched; this module mirrors its idiom (Row factory, foreign keys on,
commit/rollback/close) so the two read the same way.

--- Why this file exists at all -------------------------------------------------------
Every other data source in this app is a live read-through of a public API cached in
server/cache.py -- an in-memory dict that dies with the process. That works when the
source can always be re-fetched cheaply. FERC's value is a durable, accumulating record,
and the API it comes from cannot be filtered or paged (see ferc_client), so re-fetching
everything on every restart is not viable. This is the app's first real persistence layer.

--- AI-queryability -------------------------------------------------------------------
This schema is designed to be queryable later by an AI agent ("which utilities does Duke
own?"), which is a schema-design constraint rather than a feature to add afterwards:

  * schema_docs / schema_tables hold the data dictionary IN the database, because SQLite
    has no COLUMN COMMENT and an agent needs to read column meanings to write correct SQL.
    Most of it is populated free from FERC's own /dataset/{id}/dictionary/ endpoint.
  * Column names are spelled out (legal_name, capacity_mw) rather than following the terse
    wire-format convention used by the quote/universe payloads (t, n, chg, mc). These
    names are prompt input for a model deciding what to select.
  * Units live in the column name (capacity_mw, not capacity) -- unit ambiguity is the
    most common silent numeric error in generated SQL.
  * The v_* views collapse the common questions into single-table reads. Generated SQL
    fails at multi-way joins far more often than at filters or aggregates.
  * dataset_rows.payload (raw JSON) is for re-projection and audit, NOT the query surface.
    Anything worth asking about gets promoted into a real column.
"""

import contextlib
import logging
import sqlite3
from pathlib import Path

log = logging.getLogger("zlcg.ferc.store")

FERC_DB_PATH = Path(__file__).resolve().parent.parent / "ferc.db"


# Migration N moves the schema from user_version N-1 to N.
#
# APPEND ONLY -- never edit an entry that has shipped, because a database that already ran
# it will not run it again, so the edit silently applies only to fresh databases. To fix a
# bad migration, add another one after it.
#
# This exists because db.py's CREATE TABLE IF NOT EXISTS approach cannot alter a table:
# adding a column to an existing table silently does nothing. These schemas will change as
# FERC's dataset columns are discovered, so that failure mode is not acceptable here.
MIGRATIONS = [
    # --- 1: initial FERC schema ---------------------------------------------------
    """
    -- The catalog itself. FERC's docs state dataset IDs CHANGE OVER TIME, so the stable
    -- key is the name and the id is re-resolved from /data-assets/ on every run. Keeping
    -- the id we last saw lets the client log when it moves; a silently-changed id would
    -- otherwise mean silently loading a different dataset.
    CREATE TABLE datasets (
        name            TEXT PRIMARY KEY,
        data_asset      TEXT,
        dataset_id      TEXT,
        industry        TEXT,
        row_count       INTEGER,
        last_updated    TEXT,
        last_pulled_at  TEXT,
        last_error      TEXT,
        enabled         INTEGER NOT NULL DEFAULT 1
    );

    -- Raw landing, one row per source row, payload kept verbatim as JSON.
    -- Rationale: 41 heterogeneous datasets whose columns we have not seen and which will
    -- drift. Landing raw means a projection bug is re-runnable WITHOUT re-fetching from
    -- FERC, and a newly-appearing column is available without a migration.
    -- row_hash is the change-detection key: the API has no filter and no cursor, so every
    -- pull is the FULL dataset and diffing is the only way to detect what changed.
    CREATE TABLE dataset_rows (
        dataset_name    TEXT NOT NULL REFERENCES datasets(name),
        row_hash        TEXT NOT NULL,
        payload         TEXT NOT NULL,
        first_seen_at   TEXT NOT NULL,
        last_seen_at    TEXT NOT NULL,
        PRIMARY KEY (dataset_name, row_hash)
    );
    CREATE INDEX idx_rows_lastseen ON dataset_rows(dataset_name, last_seen_at);

    -- Curated projection: the FERC entity registry, seeded from the Company Identifier
    -- (CID) listing. ticker is NULL until mapped -- most FERC entities are not listed
    -- companies. This table is the FERC half of the entity crosswalk.
    CREATE TABLE ferc_entities (
        cid             TEXT PRIMARY KEY,
        legal_name      TEXT NOT NULL,
        program         TEXT,
        industry        TEXT,
        ticker          TEXT,
        map_method      TEXT,
        map_conf        REAL,
        updated_at      TEXT NOT NULL
    );
    CREATE INDEX idx_entities_ticker ON ferc_entities(ticker) WHERE ticker IS NOT NULL;
    CREATE INDEX idx_entities_name ON ferc_entities(legal_name);

    -- Corporate structure from MBR "Entities to Entities" (ultimate upstream affiliates,
    -- 18 CFR 35.36). This is a real parent->child graph, unlike SEC Exhibit 21, which is
    -- a flat list whose indentation-implied hierarchy is destroyed by HTML parsing.
    -- parent_name is kept raw because parent_cid is often unresolvable.
    CREATE TABLE entity_affiliates (
        child_cid       TEXT NOT NULL,
        parent_cid      TEXT,
        parent_name     TEXT NOT NULL,
        relationship    TEXT,
        updated_at      TEXT NOT NULL,
        PRIMARY KEY (child_cid, parent_name)
    );
    CREATE INDEX idx_affiliates_parent ON entity_affiliates(parent_cid);

    -- Market-based rate authorizations. Carries the docket number authority was first
    -- granted in -- the only bridge into docket-land available without eLibrary.
    CREATE TABLE mbr_authorizations (
        cid             TEXT NOT NULL,
        docket_no       TEXT,
        tariff_eff_date TEXT,
        category_status TEXT,
        region          TEXT,
        updated_at      TEXT NOT NULL,
        PRIMARY KEY (cid, docket_no, region)
    );
    CREATE INDEX idx_mbr_docket ON mbr_authorizations(docket_no);

    CREATE TABLE gen_assets (
        cid             TEXT NOT NULL,
        asset_id        TEXT NOT NULL,
        asset_name      TEXT,
        capacity_mw     REAL,
        region          TEXT,
        fuel            TEXT,
        updated_at      TEXT NOT NULL,
        PRIMARY KEY (cid, asset_id)
    );
    CREATE INDEX idx_gen_cid ON gen_assets(cid);

    -- Form 1, loaded from PUDL (it is not in the FERC API). Long/narrow rather than a
    -- column per metric: the Form 1 schedule set is large and we surface a curated
    -- subset, so adding a metric is an INSERT rather than a migration.
    CREATE TABLE form1_facts (
        ticker          TEXT NOT NULL,
        respondent_id   INTEGER,
        report_year     INTEGER NOT NULL,
        metric          TEXT NOT NULL,
        value           REAL,
        units           TEXT,
        source          TEXT NOT NULL,
        loaded_at       TEXT NOT NULL,
        PRIMARY KEY (ticker, report_year, metric)
    );

    -- One row per logical source, so a failure in one does not rewind another.
    CREATE TABLE ingest_state (
        source          TEXT PRIMARY KEY,
        cursor          TEXT,
        last_run_at     TEXT,
        last_ok_at      TEXT,
        last_error      TEXT
    );

    -- === AI-queryability layer ================================================
    -- Machine-readable data dictionary. SQLite has no COLUMN COMMENT, so schema meaning
    -- must live in a table for anything other than a human to read it. Populated from
    -- FERC's /dataset/{id}/dictionary/ endpoint (free, authoritative) plus hand-written
    -- entries for the curated tables. An agent reads this to build its prompt context --
    -- the difference between text-to-SQL that works and text-to-SQL that invents columns.
    CREATE TABLE schema_docs (
        table_name      TEXT NOT NULL,
        column_name     TEXT NOT NULL,
        data_type       TEXT,
        description     TEXT NOT NULL,
        example_value   TEXT,
        enum_values     TEXT,
        source          TEXT,
        updated_at      TEXT NOT NULL,
        PRIMARY KEY (table_name, column_name)
    );

    -- Table-level descriptions plus a row-count hint, so an agent can reason about the
    -- cost of a query before issuing it.
    CREATE TABLE schema_tables (
        table_name      TEXT PRIMARY KEY,
        description     TEXT NOT NULL,
        grain           TEXT,
        row_count       INTEGER,
        updated_at      TEXT NOT NULL
    );

    -- === Views: the text-to-SQL safety net ====================================
    -- Joins are where generated SQL fails, so the common questions are pre-joined here.

    CREATE VIEW v_company AS
    SELECT e.ticker, e.cid, e.legal_name, e.industry, e.program,
           (SELECT COUNT(*) FROM entity_affiliates a WHERE a.child_cid = e.cid)
               AS affiliate_count,
           (SELECT COUNT(*) FROM gen_assets g WHERE g.cid = e.cid)
               AS gen_asset_count,
           (SELECT SUM(g.capacity_mw) FROM gen_assets g WHERE g.cid = e.cid)
               AS total_capacity_mw,
           (SELECT COUNT(*) FROM mbr_authorizations m WHERE m.cid = e.cid)
               AS mbr_auth_count
      FROM ferc_entities e
     WHERE e.ticker IS NOT NULL;

    CREATE VIEW v_affiliates AS
    SELECT c.ticker, c.legal_name AS child_name, a.child_cid,
           a.parent_name, a.parent_cid, a.relationship
      FROM entity_affiliates a
      JOIN ferc_entities c ON c.cid = a.child_cid;

    CREATE VIEW v_gen_fleet AS
    SELECT e.ticker, e.legal_name, g.asset_name, g.capacity_mw, g.fuel, g.region
      FROM gen_assets g
      JOIN ferc_entities e ON e.cid = g.cid
     WHERE e.ticker IS NOT NULL;

    CREATE VIEW v_form1_annual AS
    SELECT ticker, report_year,
           MAX(CASE WHEN metric = 'rate_base'         THEN value END) AS rate_base,
           MAX(CASE WHEN metric = 'net_utility_plant' THEN value END) AS net_utility_plant,
           MAX(CASE WHEN metric = 'total_revenue'     THEN value END) AS total_revenue
      FROM form1_facts
     GROUP BY ticker, report_year;
    """,

    # --- migration 2: correct the affiliate model against the real MBR data ------------
    #
    # Added after observing the live "Entities to Entities" dataset, which does NOT mean
    # what migration 1 assumed. It is a 18 CFR 35.36 UPSTREAM AFFILIATE DISCLOSURE, and the
    # reported entity is frequently neither a parent nor a company:
    #
    #   Duke Energy Indiana, LLC -> THE VANGUARD GROUP, INC.  (LEI)
    #   Duke Energy Florida, LLC -> Bruce Flatt               (GID -- a natural person)
    #
    # Across the dataset: 11,130 GID (individuals), 9,556 LEI (institutions), 601 CID
    # (FERC-registered companies). Rendering these as "parent company" would assert that
    # Vanguard owns Duke Energy Indiana, which is false and defamatory-adjacent. The ID
    # type is therefore stored so the UI can label each row honestly, and the raw
    # identifier is kept so an LEI can be resolved against other sources later.
    #
    # Relationship dates and record status are added because 6,953 of 21,287 rows are
    # Inactive and 3,466 active rows carry an end date -- projecting them unfiltered would
    # present dissolved relationships as current.
    """
    ALTER TABLE entity_affiliates ADD COLUMN parent_id      TEXT;
    ALTER TABLE entity_affiliates ADD COLUMN parent_id_type TEXT;
    ALTER TABLE entity_affiliates ADD COLUMN rel_start_date TEXT;
    ALTER TABLE entity_affiliates ADD COLUMN rel_end_date   TEXT;

    ALTER TABLE mbr_authorizations ADD COLUMN cancel_docket_no TEXT;
    ALTER TABLE mbr_authorizations ADD COLUMN cancel_date      TEXT;

    ALTER TABLE gen_assets ADD COLUMN eia_id     TEXT;
    ALTER TABLE gen_assets ADD COLUMN asset_type TEXT;

    -- Rebuilt to expose the affiliate ID type, so no consumer can read this as a
    -- corporate-parent graph without seeing what kind of entity it actually is.
    DROP VIEW v_affiliates;
    CREATE VIEW v_affiliates AS
    SELECT c.ticker, c.legal_name AS child_name, a.child_cid,
           a.parent_name, a.parent_cid, a.parent_id, a.parent_id_type, a.relationship,
           a.rel_start_date, a.rel_end_date
      FROM entity_affiliates a
      JOIN ferc_entities c ON c.cid = a.child_cid;
    """,

    # --- migration 3: give unnamed EIA generators a renderable label -------------------
    #
    # Most generation holdings (16,801 of 20,095 observed) are EIA plants identified only
    # by EIA_ID, so asset_name is legitimately NULL and the UI would print "None" beside a
    # real capacity figure. asset_label falls back to the EIA plant id, which is a genuine
    # identifier a user can look up, rather than inventing a name.
    """
    DROP VIEW v_gen_fleet;
    CREATE VIEW v_gen_fleet AS
    SELECT e.ticker, e.legal_name,
           g.asset_name,
           COALESCE(g.asset_name,
                    CASE WHEN g.eia_id IS NOT NULL THEN 'EIA plant ' || g.eia_id END,
                    g.asset_id)                          AS asset_label,
           g.capacity_mw, g.fuel, g.region, g.eia_id, g.asset_type
      FROM gen_assets g
      JOIN ferc_entities e ON e.cid = g.cid
     WHERE e.ticker IS NOT NULL;
    """,

    # --- migration 4: document the tables an AI actually queries ------------------------
    #
    # schema_docs was populated only from FERC's own /dictionary/ endpoint, so its 71 rows
    # describe the RAW dataset names ("Entities to Entities", "MBR Authorizations") and not
    # one column of the curated tables a generated query would touch. schema_tables covered
    # six tables and none of the four views -- despite docs/ARCHITECTURE.md calling those
    # views "the text-to-SQL safety net". The grounding layer pointed at the wrong surface.
    #
    # These rows are what ferc_schema_brief() renders into the copilot's system prompt. An
    # agent that knows parent_id_type is a closed set of CID/LEI/GID writes a correct query;
    # one that guesses invents a column and reports "no data" -- a wrong answer that looks
    # like a right one.
    #
    # INSERT OR REPLACE, not INSERT: this migration is the authority for these rows, and a
    # database that somehow already has them should end up with these values.
    """
    INSERT OR REPLACE INTO schema_tables (table_name, description, grain, updated_at) VALUES
      ('v_company',      'One row per listed company with a FERC nexus: identity plus rolled-up counts and total attributed capacity. The best starting point for company-level questions.', 'one ticker + FERC entity', datetime('now')),
      ('v_affiliates',   'Affiliate disclosures with both company names resolved, so no self-join through CIDs is needed. NOT an ownership hierarchy -- see parent_id_type.', 'one disclosed relationship', datetime('now')),
      ('v_gen_fleet',    'Generation assets with the owning ticker attached and a renderable asset_label for unnamed EIA plants.', 'one generating asset holding', datetime('now')),
      ('v_form1_annual', 'FERC Form 1 metrics pivoted to one row per company-year. Uniform System of Accounts, NOT GAAP -- these figures will not tie to SEC filings.', 'one ticker + report year', datetime('now'));

    INSERT OR REPLACE INTO schema_docs
      (table_name, column_name, data_type, description, enum_values, source, updated_at) VALUES
      ('ferc_entities','cid','TEXT','FERC Company Identifier -- the canonical per-entity key.',NULL,'manual',datetime('now')),
      ('ferc_entities','legal_name','TEXT','Legal entity name as filed with FERC.',NULL,'manual',datetime('now')),
      ('ferc_entities','ticker','TEXT','Stock ticker this entity was mapped to. NULL for the majority of FERC entities, which are not listed companies.',NULL,'manual',datetime('now')),
      ('ferc_entities','program','TEXT','Regulatory program the CID is scoped to.',NULL,'manual',datetime('now')),
      ('ferc_entities','industry','TEXT','Industry FERC assigns the entity.',NULL,'manual',datetime('now')),
      ('ferc_entities','map_method','TEXT','How the ticker was assigned. Hand-curated prefix matching only.','["manual"]','manual',datetime('now')),

      ('entity_affiliates','child_cid','TEXT','CID of the filing entity making the disclosure.',NULL,'manual',datetime('now')),
      ('entity_affiliates','parent_name','TEXT','Name of the disclosed upstream affiliate, as filed.',NULL,'manual',datetime('now')),
      ('entity_affiliates','parent_cid','TEXT','CID of the affiliate, populated ONLY when parent_id_type is CID.',NULL,'manual',datetime('now')),
      ('entity_affiliates','parent_id_type','TEXT','What kind of party the affiliate is. CID = a company (true corporate ownership). LEI = an institutional holder such as an asset manager. GID = a natural person. Only CID rows indicate company ownership; filtering on this is required before describing anything as a parent company.','["CID","LEI","GID"]','manual',datetime('now')),
      ('entity_affiliates','relationship','TEXT','Relationship as described by the filer.',NULL,'manual',datetime('now')),
      ('entity_affiliates','rel_end_date','TEXT','End date of the relationship. A non-NULL value means it has ENDED -- filter it out before presenting current structure.',NULL,'manual',datetime('now')),

      ('mbr_authorizations','cid','TEXT','CID of the authorized seller.',NULL,'manual',datetime('now')),
      ('mbr_authorizations','docket_no','TEXT','FERC docket the market-based rate authority was granted in.',NULL,'manual',datetime('now')),
      ('mbr_authorizations','tariff_eff_date','TEXT','Date the tariff took effect (ISO date).',NULL,'manual',datetime('now')),
      ('mbr_authorizations','category_status','TEXT','Seller category status for the region.',NULL,'manual',datetime('now')),
      ('mbr_authorizations','region','TEXT','Market region the authorization applies to.',NULL,'manual',datetime('now')),
      ('mbr_authorizations','cancel_date','TEXT','Cancellation date. Non-NULL means the authorization is no longer in force.',NULL,'manual',datetime('now')),

      ('gen_assets','cid','TEXT','CID of the entity holding the asset.',NULL,'manual',datetime('now')),
      ('gen_assets','asset_id','TEXT','FERC asset identifier.',NULL,'manual',datetime('now')),
      ('gen_assets','asset_name','TEXT','Plant name where FERC has one. NULL for most EIA-identified plants -- use asset_label in v_gen_fleet instead.',NULL,'manual',datetime('now')),
      ('gen_assets','capacity_mw','REAL','Capacity in MEGAWATTS, as the filer''s ATTRIBUTED OWNERSHIP SHARE -- not plant nameplate capacity. Summing across owners of one plant is meaningful; treating a row as the whole plant is not.',NULL,'manual',datetime('now')),
      ('gen_assets','fuel','TEXT','Primary fuel type.',NULL,'manual',datetime('now')),
      ('gen_assets','region','TEXT','Market region the asset sits in.',NULL,'manual',datetime('now')),
      ('gen_assets','eia_id','TEXT','EIA plant identifier, where the asset is EIA-identified.',NULL,'manual',datetime('now')),
      ('gen_assets','asset_type','TEXT','Asset classification as filed.',NULL,'manual',datetime('now')),

      ('form1_facts','ticker','TEXT','Ticker the metric was consolidated to. Form 1 is filed per operating company, so values are summed across a holdco''s subsidiaries.',NULL,'manual',datetime('now')),
      ('form1_facts','report_year','INTEGER','Reporting year.',NULL,'manual',datetime('now')),
      ('form1_facts','metric','TEXT','Which metric this row carries. Long/narrow by design: adding a metric is an INSERT, not a migration.','["total_revenue","net_utility_plant","total_capacity_mw","rate_base"]','manual',datetime('now')),
      ('form1_facts','value','REAL','The metric value, in the units given by the units column.',NULL,'manual',datetime('now')),
      ('form1_facts','units','TEXT','Units for value -- USD for financial metrics, MW for capacity.',NULL,'manual',datetime('now')),
      ('form1_facts','source','TEXT','Provenance of the load, e.g. the PUDL release.',NULL,'manual',datetime('now'));
    """,
]


def init_ferc_db(db_path: Path | str | None = None) -> int:
    """Create or migrate ferc.db. Returns the resulting user_version.

    Idempotent: re-running applies only migrations the database has not seen. Each
    migration commits separately, so a failure part-way leaves a coherent version number
    rather than a half-applied schema.

    Takes an optional path so tests can run against a temp file.
    """
    path = Path(db_path) if db_path else FERC_DB_PATH
    with contextlib.closing(sqlite3.connect(path)) as conn:
        # WAL lets the daily bulk load write while the router reads. synchronous=NORMAL is
        # safe under WAL and much faster for bulk inserts -- and this database is
        # rebuildable, so the residual crash-durability risk costs nothing.
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")

        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            # The database was written by a newer build. Refuse rather than guess.
            raise RuntimeError(
                f"ferc.db is at user_version {version} but this build only knows "
                f"{len(MIGRATIONS)} migrations -- refusing to run against a newer schema"
            )

        for i, ddl in enumerate(MIGRATIONS[version:], start=version + 1):
            conn.executescript(ddl)
            # user_version is a pragma, not a statement: it does not accept a bound
            # parameter, so the value must be interpolated. i is a loop index over a
            # module constant, never user input.
            conn.execute(f"PRAGMA user_version = {i}")
            conn.commit()
            log.info("ferc.db migrated to user_version %d", i)

        final = conn.execute("PRAGMA user_version").fetchone()[0]
    return final


@contextlib.contextmanager
def get_ferc_db(db_path: Path | str | None = None):
    """Read/write connection. Mirrors db.get_db(): Row factory, foreign keys on, commit on
    success, rollback on exception, always close."""
    conn = sqlite3.connect(Path(db_path) if db_path else FERC_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextlib.contextmanager
def get_ferc_db_readonly(db_path: Path | str | None = None):
    """Read-only connection, for query paths that must not be able to mutate anything --
    notably any future AI/text-to-SQL agent.

    This is enforced by SQLite itself via mode=ro, not by convention: a generated
    DROP TABLE should be impossible rather than merely unlikely. Opening this way also
    fails loudly if the file does not exist, instead of silently creating an empty one.
    """
    path = Path(db_path) if db_path else FERC_DB_PATH
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


# Rendered verbatim by the frontend and echoed by the copilot's FERC tool. Two claims that
# both need making: the data is informational, and it is self-reported by filers on filing
# events rather than continuously -- an affiliate graph can lag a completed merger by months.
#
# These live here rather than in routers/ferc.py because they are facts about the SOURCE,
# not about routing, and two consumers now need them.
DISCLAIMER = ("// source: FERC data.ferc.gov -- informational only, not investment "
              "advice; self-reported filer data, updated on filing events and may be stale")

# Form 1 uses the FERC Uniform System of Accounts, not GAAP. Its figures will NOT tie to
# the SEC 10-K numbers already shown in the terminal, and a user comparing them will read
# the mismatch as a bug unless it is labelled.
FORM1_NOTE = ("// FERC Form 1 (Uniform System of Accounts) -- not comparable to GAAP "
              "financials shown elsewhere in the terminal")

OVERVIEW_MAX_ROWS = 200  # per collection; the detail panel cannot usefully render more


def company_overview(ticker: str, max_rows: int = OVERVIEW_MAX_ROWS) -> dict:
    """FERC identity, affiliates, rate authority, generation fleet and Form 1 for one ticker.

    Extracted from routers/ferc.py so the HTTP endpoint and the copilot's get_ferc_overview
    tool run the SAME queries. Two copies would drift, and the failure would be quiet and
    bad: a user reading the panel and asking the copilot about the same company would get
    two different answers with no indication which was right.

    Returns fully-populated empty collections when the ticker has no FERC nexus, which is
    the normal outcome for most of the universe -- FERC regulates activities (interstate
    transmission, wholesale power sales, gas pipelines), not companies, so a tech or pharma
    ticker correctly returns nothing.

    Raises on database failure. Callers decide what a missing ferc.db means for them.
    """
    t = ticker.upper()
    empty = {
        "ticker": t, "entities": [], "affiliates": [], "authorizations": [],
        "genAssets": [], "form1": [], "totalCapacityMw": None,
        "disclaimer": DISCLAIMER, "form1Note": FORM1_NOTE, "asOf": None,
    }

    # Read-only connection: this path never writes, and opening it read-only means a bug
    # here cannot corrupt the archive.
    with get_ferc_db_readonly() as conn:
        entities = conn.execute(
            """SELECT cid, legal_name, program, industry
                 FROM ferc_entities WHERE ticker = ? ORDER BY legal_name LIMIT ?""",
            (t, max_rows),
        ).fetchall()
        if not entities:
            return empty

        # parent_id_type is selected deliberately and must reach every consumer: these rows
        # are 18 CFR 35.36 upstream-affiliate disclosures, and most report asset managers
        # (LEI) or individuals (GID) rather than corporate parents (CID). The frontend
        # labels by type; the copilot is told the same distinction in its system prompt.
        affiliates = conn.execute(
            """SELECT DISTINCT child_name, parent_name, parent_id_type, relationship
                 FROM v_affiliates WHERE ticker = ?
                ORDER BY parent_id_type, parent_name, child_name LIMIT ?""",
            (t, max_rows),
        ).fetchall()

        cids = [r["cid"] for r in entities]
        placeholders = ",".join("?" * len(cids))
        auths = conn.execute(
            f"""SELECT cid, docket_no, tariff_eff_date, category_status, region
                  FROM mbr_authorizations WHERE cid IN ({placeholders})
                 ORDER BY tariff_eff_date DESC LIMIT ?""",
            (*cids, max_rows),
        ).fetchall()

        # asset_label, not asset_name: most holdings are EIA plants with no name in FERC's
        # data, and the label falls back to the EIA plant id. See migration 3.
        fleet = conn.execute(
            """SELECT asset_label AS asset_name, capacity_mw, fuel, region, asset_type
                 FROM v_gen_fleet WHERE ticker = ?
                ORDER BY capacity_mw DESC LIMIT ?""",
            (t, max_rows),
        ).fetchall()

        total_mw = conn.execute(
            "SELECT SUM(total_capacity_mw) s FROM v_company WHERE ticker = ?", (t,),
        ).fetchone()["s"]

        form1 = conn.execute(
            """SELECT report_year, rate_base, net_utility_plant, total_revenue
                 FROM v_form1_annual WHERE ticker = ?
                ORDER BY report_year DESC LIMIT 10""",
            (t,),
        ).fetchall()

        # FERC's own freshness timestamp, not ours. COALESCE falls back to our pull time
        # only when FERC published none, because showing our sync time as the data's age
        # would overstate how current it is: a nightly sync of a registry FERC last touched
        # in April would read as fresh.
        as_of = conn.execute(
            """SELECT MAX(COALESCE(last_updated, last_pulled_at)) m
                 FROM datasets WHERE last_error IS NULL AND last_pulled_at IS NOT NULL"""
        ).fetchone()["m"]

    return {
        "ticker": t,
        "entities": [dict(r) for r in entities],
        "affiliates": [dict(r) for r in affiliates],
        "authorizations": [dict(r) for r in auths],
        "genAssets": [dict(r) for r in fleet],
        "totalCapacityMw": total_mw,
        "form1": [dict(r) for r in form1],
        "disclaimer": DISCLAIMER,
        "form1Note": FORM1_NOTE,
        "asOf": as_of,
    }


def ferc_schema_brief(db_path=None) -> str:
    """Render the queryable schema as compact text for the copilot's system prompt.

    Read from schema_tables/schema_docs rather than hardcoded, so a migration that adds a
    column documents it in exactly one place and the prompt follows automatically. The
    alternative -- a string constant in the router -- drifts silently, and the failure mode
    is a model inventing column names and reporting "no data" for questions the database
    could answer.

    Goes in the SYSTEM PROMPT, not a tool schema: the prompt is sent once per question,
    while tool schemas are re-sent on every round of the agent loop (see llm.run_tools).
    Putting it here also saves a whole round-trip versus a get_schema() tool the model
    would have to call before writing any SQL.

    Only objects in config.FERC_SQL_ALLOWED_OBJECTS are described. schema_tables documents
    dataset_rows too, for human readers, but the SQL gateway denies reads of it -- so
    advertising it here would walk the model straight into a refusal and cost a round.
    The prompt must describe exactly what is queryable, no more and no less.

    Returns "" on any failure -- a missing or unmigrated ferc.db must degrade the copilot's
    SQL accuracy, not break the copilot.
    """
    from server import config

    allowed = config.FERC_SQL_ALLOWED_OBJECTS
    try:
        with get_ferc_db_readonly(db_path) as conn:
            tables = conn.execute(
                "SELECT table_name, description, grain FROM schema_tables ORDER BY table_name"
            ).fetchall()
            cols = conn.execute(
                """SELECT table_name, column_name, data_type, description, enum_values
                     FROM schema_docs WHERE source = 'manual'
                    ORDER BY table_name, column_name"""
            ).fetchall()
    except Exception:
        log.warning("could not build FERC schema brief", exc_info=True)
        return ""

    if not tables and not cols:
        return ""

    tables = [t for t in tables if t["table_name"] in allowed]
    cols = [c for c in cols if c["table_name"] in allowed]

    by_table: dict[str, list] = {}
    for c in cols:
        by_table.setdefault(c["table_name"], []).append(c)

    lines = ["FERC DATABASE SCHEMA (read-only SELECT via query_ferc_sql):"]
    for t in tables:
        grain = f" -- one row = {t['grain']}" if t["grain"] else ""
        lines.append(f"\n{t['table_name']}{grain}")
        lines.append(f"  {t['description']}")
        for c in by_table.get(t["table_name"], []):
            enum = f" one of {c['enum_values']}" if c["enum_values"] else ""
            lines.append(f"  - {c['column_name']} ({c['data_type']}){enum}: {c['description']}")

    # Tables documented at column level but with no schema_tables row still need listing,
    # or the model cannot see columns it is allowed to query.
    for name, cs in by_table.items():
        if any(t["table_name"] == name for t in tables):
            continue
        lines.append(f"\n{name}")
        for c in cs:
            enum = f" one of {c['enum_values']}" if c["enum_values"] else ""
            lines.append(f"  - {c['column_name']} ({c['data_type']}){enum}: {c['description']}")

    return "\n".join(lines)
