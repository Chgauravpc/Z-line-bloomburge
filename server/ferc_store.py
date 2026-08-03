import contextlib
import logging
import sqlite3
from pathlib import Path

from server import config

log = logging.getLogger("zlcg.ferc.store")

FERC_DB_PATH = config.data_dir(Path(__file__).resolve().parent.parent) / "ferc.db"


# Migration N moves the schema from user_version N-1 to N. Append only.
MIGRATIONS = [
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
    """Create or migrate ferc.db. Returns the resulting user_version."""
    path = Path(db_path) if db_path else FERC_DB_PATH
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")

        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError(
                f"ferc.db is at user_version {version} but this build only knows "
                f"{len(MIGRATIONS)} migrations -- refusing to run against a newer schema"
            )

        for i, ddl in enumerate(MIGRATIONS[version:], start=version + 1):
            conn.executescript(ddl)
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
    """Read-only connection. Fails if the file does not exist rather than creating one."""
    path = Path(db_path) if db_path else FERC_DB_PATH
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


DISCLAIMER = ("// source: FERC data.ferc.gov -- informational only, not investment "
              "advice; self-reported filer data, updated on filing events and may be stale")

FORM1_NOTE = ("// FERC Form 1 (Uniform System of Accounts) -- not comparable to GAAP "
              "financials shown elsewhere in the terminal")

OVERVIEW_MAX_ROWS = 200


def company_overview(ticker: str, max_rows: int = OVERVIEW_MAX_ROWS) -> dict:
    """FERC identity, affiliates, rate authority, generation fleet and Form 1 for one ticker."""
    t = ticker.upper()
    empty: dict = {
        "ticker": t, "entities": [], "affiliates": [], "authorizations": [],
        "genAssets": [], "form1": [], "totalCapacityMw": None,
        "disclaimer": DISCLAIMER, "form1Note": FORM1_NOTE, "asOf": None,
    }

    with get_ferc_db_readonly() as conn:
        entities = conn.execute(
            """SELECT cid, legal_name, program, industry
                 FROM ferc_entities WHERE ticker = ? ORDER BY legal_name LIMIT ?""",
            (t, max_rows),
        ).fetchall()
        if not entities:
            return empty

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
    """Render the queryable schema as compact text for the copilot's system prompt."""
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

    for name, cs in by_table.items():
        if any(t["table_name"] == name for t in tables):
            continue
        lines.append(f"\n{name}")
        for c in cs:
            enum = f" one of {c['enum_values']}" if c["enum_values"] else ""
            lines.append(f"  - {c['column_name']} ({c['data_type']}){enum}: {c['description']}")

    return "\n".join(lines)
