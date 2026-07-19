"""FERC regulatory data for one company, for the detail panel.

Reads ferc.db directly rather than going through server/cache.py, and that inversion is
deliberate. Every other surface in this app caches because its source is a remote API that
must not be hit per request. FERC's source is a local SQLite file: an indexed read is tens
of microseconds, while an in-memory dict keyed by ticker would grow without bound (cache.py
has no TTL and no eviction) to save nothing.

The important consequence, stated once here: for FERC, A COLD CACHE IS NOT A COLD SYSTEM.
Restarting the server loses nothing, because the data is on disk. That is the entire point
of adding a persistence layer for this source.

All FERC output is public-domain US Government Work, so this endpoint is public, like
/api/sec and /api/feed.
"""

import logging

from fastapi import APIRouter

from server import config, ferc_store

log = logging.getLogger("zlcg.ferc.router")

router = APIRouter()

# Rendered verbatim by the frontend. Two claims that both need making: the data is
# informational, and it is self-reported by filers on filing events rather than
# continuously -- an affiliate graph can lag a completed merger by months.
DISCLAIMER = ("// source: FERC data.ferc.gov -- informational only, not investment "
              "advice; self-reported filer data, updated on filing events and may be stale")

# Form 1 uses the FERC Uniform System of Accounts, not GAAP. Its figures will NOT tie to
# the SEC 10-K numbers already shown in the terminal, and a user comparing them will read
# the mismatch as a bug unless it is labelled.
FORM1_NOTE = ("// FERC Form 1 (Uniform System of Accounts) -- not comparable to GAAP "
              "financials shown elsewhere in the terminal")

MAX_ROWS = 200  # per collection; the detail panel cannot usefully render more


@router.get("/api/ferc/{ticker}")
def get_ferc(ticker: str):
    """FERC entity identity, corporate affiliates, market-based rate authority, generation
    fleet, and Form 1 annual metrics for one ticker.

    Empty collections are a normal outcome, not an error: most of the 515-name universe has
    no FERC nexus at all (FERC regulates activities -- interstate transmission, wholesale
    power sales, gas pipelines -- not companies), so a tech or pharma ticker correctly
    returns nothing. The frontend hides empty blocks.
    """
    t = ticker.upper()
    empty = {
        "ticker": t, "entities": [], "affiliates": [], "authorizations": [],
        "genAssets": [], "form1": [], "totalCapacityMw": None,
        "disclaimer": DISCLAIMER, "form1Note": FORM1_NOTE, "asOf": None,
    }
    if not config.FERC_ENABLED:
        return empty

    try:
        # Read-only connection: this path never writes, and opening it read-only means a
        # bug here cannot corrupt the archive.
        with ferc_store.get_ferc_db_readonly() as conn:
            entities = conn.execute(
                """SELECT cid, legal_name, program, industry
                     FROM ferc_entities WHERE ticker = ? ORDER BY legal_name LIMIT ?""",
                (t, MAX_ROWS),
            ).fetchall()
            if not entities:
                return empty

            # parent_id_type is selected deliberately and must reach the UI: these rows are
            # 18 CFR 35.36 upstream-affiliate disclosures, and most report asset managers
            # (LEI) or individuals (GID) rather than corporate parents (CID). The frontend
            # labels by type -- see project_affiliates.
            affiliates = conn.execute(
                """SELECT DISTINCT child_name, parent_name, parent_id_type, relationship
                     FROM v_affiliates WHERE ticker = ?
                    ORDER BY parent_id_type, parent_name, child_name LIMIT ?""",
                (t, MAX_ROWS),
            ).fetchall()

            cids = [r["cid"] for r in entities]
            placeholders = ",".join("?" * len(cids))
            auths = conn.execute(
                f"""SELECT cid, docket_no, tariff_eff_date, category_status, region
                      FROM mbr_authorizations WHERE cid IN ({placeholders})
                     ORDER BY tariff_eff_date DESC LIMIT ?""",
                (*cids, MAX_ROWS),
            ).fetchall()

            # asset_label, not asset_name: most holdings are EIA plants with no name in
            # FERC's data, and the label falls back to the EIA plant id. See migration 3.
            fleet = conn.execute(
                """SELECT asset_label AS asset_name, capacity_mw, fuel, region, asset_type
                     FROM v_gen_fleet WHERE ticker = ?
                    ORDER BY capacity_mw DESC LIMIT ?""",
                (t, MAX_ROWS),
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

            # FERC's own freshness timestamp, not ours -- see the staleness note above.
            # COALESCE falls back to our pull time only when FERC published none, because
            # showing our sync time as the data's age would overstate how current it is:
            # a nightly sync of a registry FERC last touched in April would read as fresh.
            as_of = conn.execute(
                """SELECT MAX(COALESCE(last_updated, last_pulled_at)) m
                     FROM datasets WHERE last_error IS NULL AND last_pulled_at IS NOT NULL"""
            ).fetchone()["m"]
    except Exception:
        # A missing or unmigrated ferc.db must not 500 the detail panel; the SEC and quote
        # sections of the same panel are unaffected.
        log.exception("FERC lookup failed for %s", t)
        return empty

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
