"""Project raw FERC rows (dataset_rows) into the curated, queryable tables.

Separated from ferc_client on purpose: the client owns the network, this owns the meaning.
Because every raw row is retained verbatim in dataset_rows, a projection bug is fixed by
editing this file and re-running -- no re-fetching from FERC, no data loss. That property
is the whole reason for the raw landing table.

--- COLUMN NAMES VERIFIED AGAINST THE LIVE API, 2026-07-19 -----------------------------
The mappings below were guesses until a real payload was captured; nearly all of them were
wrong, and two were wrong about the MEANING of a dataset rather than just its spelling:

  * "Entities to Entities" is not a corporate hierarchy. It is a 18 CFR 35.36 upstream
    affiliate disclosure whose reported entities are mostly asset managers and natural
    persons. See project_affiliates -- getting this wrong would have had the terminal
    state that Vanguard is Duke Energy Indiana's parent company.
  * "Gen Assets" has no CID column at all, so it cannot attribute a generator to an owner.
    See project_gen_assets.

Projection is CONSERVATIVE: a row whose required fields cannot be resolved is skipped and
counted, never guessed at, and rows marked Inactive or carrying an end date are dropped
rather than presented as current. Silent partial data is worse than visibly missing data.

Because every raw row is retained in dataset_rows, correcting anything here is an edit plus
a re-run -- no re-fetch. The tests pin behaviour rather than spellings.
"""

import json
import logging
from datetime import datetime, timezone

from server import ferc_store

log = logging.getLogger("zlcg.ferc.project")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --- dataset names, as they appear in FERC's catalog ---------------------------------
# These are the names from the published Data Catalog listing. Resolution is by name
# because dataset ids move (see ferc_client).
DS_CID = "FERC Company Identifier Listing"
DS_ENTITIES_TO_ENTITIES = "Entities to Entities"
DS_MBR_AUTHORIZATIONS = "MBR Authorizations"
DS_GEN_ASSETS = "Gen Assets"
DS_ENTITIES_TO_GEN = "Entities to Gen Assets"

# Datasets v1 actually ingests. The catalog has ~41; these are the ones that carry entity
# identity and ownership structure. Everything else stays enabled=0 until there is a
# reason to pull it -- each one is a full-dataset download with no filtering available.
V1_DATASETS = [DS_CID, DS_ENTITIES_TO_ENTITIES, DS_MBR_AUTHORIZATIONS,
               DS_GEN_ASSETS, DS_ENTITIES_TO_GEN]


# --- column spellings, VERIFIED against the live API 2026-07-19 ----------------------
# Real names first; the earlier guesses are retained only as drift tolerance. Nearly every
# original guess was wrong -- the live datasets use Title_Case_With_Underscores and prefix
# the MBR tables with Reporting_/Reportable_ rather than parent/child or seller.
C_CID = ("cid", "reporting_entity_cid", "company_identifier", "company_id", "ferc_cid")
C_LEGAL_NAME = ("organization_name", "reporting_entity_name", "company_name", "legal_name",
                "entity_name", "name")
C_PROGRAM = ("program", "regulatory_program", "program_name")
# Not present in the CID dataset -- industry is a /details/ attribute of the dataset as a
# whole ("Electric, Hydropower, Natural Gas, Oil"), not a per-row column.
C_INDUSTRY = ("industry", "industry_name", "sector")

C_CHILD_CID = ("reporting_entity_cid", "cid", "entity_cid")
C_PARENT_NAME = ("reportable_entity_name", "upstream_affiliate", "parent_name")
C_PARENT_ID = ("reportable_entity_id",)          # an LEI, a FERC GID, or a CID
C_PARENT_ID_TYPE = ("reportable_entity_id_type_cd",)
C_REL_START = ("relationship_start_date",)
C_REL_END = ("relationship_end_date",)
C_RECORD_STATUS = ("record_status",)

C_DOCKET = ("authorization_docket_number", "docket_number", "docket_no", "docket")
C_TARIFF_DATE = ("authorization_effective_date", "tariff_effective_date", "effective_date")
C_CANCEL_DOCKET = ("cancellation_docket_number",)
C_CANCEL_DATE = ("cancellation_effective_date",)
# MBR Authorizations carries neither region nor category status -- MBR Category Status is a
# separate dataset (id 10), not ingested in v1. Both columns stay empty rather than guessed.
C_CATEGORY = ("category_status", "category", "seller_category")
C_REGION = ("state", "region", "market_region", "balancing_authority")

C_GEN_CODE = ("gen_code",)                        # 'FA00001370' -- the Gen Assets key
C_GEN_NAME = ("gen_name", "asset_name", "plant_name")
C_CAPACITY = ("nameplate_capacity_mw", "capacity_mw", "capacity")
C_E2G_ASSET_ID = ("ferc_gen_asset_id",)           # joins to Gen Assets.Gen_Code
C_E2G_EIA_ID = ("eia_id",)
C_E2G_CAPACITY = ("capacity_rating_adjusted",)
C_E2G_TYPE = ("generation_asset_type",)           # 'EIA' | 'FERC Asset'
# No fuel column exists in either generation dataset. gen_assets.fuel stays NULL in v1
# rather than being inferred; fuel would have to come from EIA-860 via the EIA_ID.


def _pick(row: dict, candidates: tuple):
    """First matching key from `candidates`, compared case- and separator-insensitively.

    FERC datasets come from several different systems, so casing and underscore/space
    conventions vary between them. Normalizing here avoids a per-dataset special case.
    """
    normalized = {str(k).lower().replace(" ", "_").replace("-", "_"): v
                  for k, v in row.items()}
    for cand in candidates:
        v = normalized.get(cand)
        if v not in (None, ""):
            return v
    return None


def _float(value):
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _raw_rows(dataset_name: str, db_path=None) -> list[dict]:
    """Every retained raw row for one dataset, newest-seen first."""
    with ferc_store.get_ferc_db(db_path) as conn:
        rows = conn.execute(
            "SELECT payload FROM dataset_rows WHERE dataset_name = ? ORDER BY last_seen_at DESC",
            (dataset_name,),
        ).fetchall()
    out = []
    for r in rows:
        try:
            payload = json.loads(r["payload"])
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict):
            out.append(payload)
    return out


# --- ticker mapping -------------------------------------------------------------------
# Hand-curated, deliberately NOT a fuzzy matcher.
#
# The failure mode a matcher invites here is specific and expensive: "Duke Energy
# Carolinas, LLC", "Duke Energy Progress, LLC", and "Duke Energy Florida, LLC" are ~93%
# string-similar and are DIFFERENT regulated entities with different rate bases in
# different states. Collapsing them produces a plausible-looking number that is wrong,
# with no error surface. Mapping by explicit prefix keeps that impossible.
#
# Entities that match nothing here keep ticker = NULL and are retained -- they are the
# input to proper entity resolution later, not noise to be discarded.
TICKER_PREFIXES = {
    "DUK": ("duke energy",),
    "SO": ("southern company", "alabama power", "georgia power", "mississippi power",
           "southern power"),
    "D": ("dominion energy", "virginia electric"),
    # AEP's operating companies are mostly named for their state or territory rather than
    # for AEP, so a prefix list keyed on the holdco name misses them entirely. These five
    # accounted for ~26 GW of unmapped capacity.
    "AEP": ("american electric power", "appalachian power", "ohio power",
            "indiana michigan power", "southwestern electric power", "aep ",
            "public service company of oklahoma", "kentucky power", "wheeling power",
            "kingsport power", "aep texas"),
    "EXC": ("exelon", "commonwealth edison", "peco energy", "baltimore gas",
            "potomac electric", "delmarva power", "atlantic city electric"),
    "XEL": ("xcel energy", "northern states power", "public service company of colorado",
            "southwestern public service"),
    "WEC": ("wec energy", "wisconsin electric", "wisconsin public service",
            "wisconsin gas", "peoples gas light"),
    "ED": ("consolidated edison", "orange and rockland"),
    "PCG": ("pacific gas and electric", "pg&e"),
    "EIX": ("southern california edison", "edison international"),
    "SRE": ("sempra", "san diego gas", "southern california gas"),
    "ETR": ("entergy",),
    "FE": ("firstenergy", "ohio edison", "cleveland electric", "toledo edison",
           "jersey central power", "met-ed", "metropolitan edison", "pennsylvania electric",
           "pennsylvania power company", "west penn power", "mon power",
           "monongahela power", "potomac edison"),
    "PPL": ("ppl ", "pennsylvania power and light", "louisville gas", "kentucky utilities"),
    "CMS": ("cms energy", "consumers energy"),
    "DTE": ("dte electric", "dte gas", "dte energy"),
    # "Union Electric Company" is the legal name Ameren Missouri still files under -- ~12 GW
    # that the "ameren" prefix never reached.
    "AEE": ("ameren", "union electric"),
    "CNP": ("centerpoint energy", "southern indiana gas and electric"),
    "NI": ("nisource", "northern indiana public service", "nipsco", "columbia gas"),
    "LNT": ("alliant energy", "interstate power", "wisconsin power and light"),
    "EVRG": ("evergy", "kansas city power", "westar"),
    "PNW": ("pinnacle west", "arizona public service"),
    "ES": ("eversource", "connecticut light", "public service company of new hampshire",
           "nstar"),
    "ATO": ("atmos energy",),
    "NEE": ("nextera", "florida power & light", "florida power and light"),
    # Vistra acquired Energy Harbor (the former FirstEnergy Solutions nuclear/retail fleet)
    # in March 2024; FERC still carries the Energy Harbor legal names.
    "VST": ("vistra", "luminant", "txu ", "energy harbor"),
    "NRG": ("nrg ",),
    # Berkshire Hathaway Energy is ~92% owned by Berkshire Hathaway, and its utilities file
    # under their own regional names -- none of which contain "Berkshire". This is the
    # single largest mapping gap by capacity (~28 GW across four utilities). Mapping them
    # to BRK-B is accurate ownership, but note the scale mismatch it creates: generation
    # capacity is material to BHE and immaterial to Berkshire's consolidated results, so
    # this fleet should not be read as "Berkshire's business".
    "BRK-B": ("midamerican energy", "pacificorp", "nevada power", "sierra pacific power",
              "berkshire hathaway energy"),
    "AES": ("aes ", "indianapolis power", "dayton power"),
    "CEG": ("constellation energy", "constellation power"),
    "PEG": ("public service enterprise", "pseg", "public service electric and gas"),

    # --- non-S&P-500 utilities (universe ranks 516+, see config.UNIVERSE) --------------
    # Added 2026-07-19 alongside their universe entries. Each files with FERC under an
    # operating-company name that differs from the listed holdco, which is why a holdco
    # prefix alone never reached them.
    "OGE": ("oklahoma gas and electric", "oge energy"),
    "POR": ("portland general electric",),
    "IDA": ("idaho power", "idacorp"),
    "MGEE": ("madison gas and electric", "mge energy"),
    "AVA": ("avista",),
    "BKH": ("black hills",),
    "NWE": ("northwestern energy", "northwestern corporation"),
    "OTTR": ("otter tail",),
    "TLN": ("talen energy", "susquehanna nuclear", "montour", "brandon shores"),

    # --- oil, gas and midstream (added 2026-07-19) --------------------------------------
    # This map was built for electric utility holdcos, so the whole hydrocarbon side of the
    # index was unmapped: XOM showed "no FERC data" while six ExxonMobil entities sat in
    # the CID registry with ticker NULL. FERC's jurisdiction is wider than power -- it sets
    # interstate oil pipeline rates under the ICA and gas pipeline rates under the NGA --
    # so these companies have a genuine FERC nexus.
    #
    # COVERAGE IS UNEVEN, and the split is informative rather than a defect. Measured on
    # the loaded data after mapping:
    #   XOM  6 entities, 11 units, 1,110 MW      OXY  2 entities, 11 units, 1,792 MW
    #   CVX  3 entities,  9 units,   639 MW      DVN  1 entity,    2 units,   176 MW
    #   COP/PSX/MPC: registry + MBR only, no generation
    #   VLO/WMB/OKE/KMI/TRGP: registry identity only
    # The pure-midstream names appear only in the CID registry because the MBR datasets
    # describe power SELLERS -- an interstate gas pipeline is FERC-regulated under the NGA
    # but sells no electricity, so it has no market-based rate authority to disclose. The
    # refiners are the opposite: Baton Rouge, Beaumont and LaBarge are refinery and
    # gas-processing sites with large on-site cogeneration, which is real generating
    # capacity that genuinely belongs to Exxon.
    #
    # So a KMI panel showing only an entity block is correct and complete, not broken.
    #
    # Prefixes here are deliberately narrow. Substring matching on a company nickname is
    # how you end up asserting a false corporate relationship, and three near-misses in
    # this very slice prove it:
    #   * 'mobil'   would swallow "Mobile Energy, LLC" and "The Mobile Grid" -- unrelated.
    #   * 'devon'   would swallow "Devonshire Energy LLC" and "Devon Power LLC" -- the
    #               latter is an NRG plant in Connecticut, not Devon Energy.
    #   * 'williams' would swallow "Williamsburg Energy Storage" and, worse,
    #               "Mountrail-Williams Electric Cooperative" -- a member-owned co-op.
    # The trailing space in "williams " is load-bearing for exactly that reason.
    "XOM": ("exxonmobil", "exxon ", "mobil pipe line", "mobil eugene island"),
    "CVX": ("chevron",),
    "COP": ("conocophillips",),
    "PSX": ("phillips 66",),
    # "marathon" alone is ambiguous: Marathon Oil (MRO, absorbed by COP in 2024) and
    # Marathon Petroleum are different companies that shared the name for a decade.
    "MPC": ("marathon petroleum", "marathon pipe line", "marathon offshore pipeline"),
    "VLO": ("valero",),
    "WMB": ("williams ",),
    "OKE": ("oneok",),
    "KMI": ("kinder morgan",),
    "TRGP": ("targa",),
    "OXY": ("occidental",),
    "DVN": ("devon energy",),
}


def ticker_for(legal_name: str) -> str | None:
    """Map a FERC legal name to a ticker by explicit prefix. None when unmapped."""
    if not legal_name:
        return None
    name = legal_name.lower().strip()
    for ticker, prefixes in TICKER_PREFIXES.items():
        for p in prefixes:
            if name.startswith(p) or f" {p}" in name:
                return ticker
    return None


# --- projections ----------------------------------------------------------------------

def project_entities(db_path=None) -> dict:
    """CID listing -> ferc_entities. Returns {"written": n, "mapped": n, "skipped": n}."""
    now = _now()
    written = mapped = skipped = 0
    with ferc_store.get_ferc_db(db_path) as conn:
        for row in _raw_rows(DS_CID, db_path):
            cid = _pick(row, C_CID)
            name = _pick(row, C_LEGAL_NAME)
            if not cid or not name:
                skipped += 1
                continue
            ticker = ticker_for(str(name))
            conn.execute(
                """INSERT INTO ferc_entities
                       (cid, legal_name, program, industry, ticker, map_method, map_conf,
                        updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(cid) DO UPDATE SET
                       legal_name = excluded.legal_name,
                       program    = excluded.program,
                       industry   = excluded.industry,
                       ticker     = excluded.ticker,
                       map_method = excluded.map_method,
                       map_conf   = excluded.map_conf,
                       updated_at = excluded.updated_at""",
                (str(cid), str(name), _pick(row, C_PROGRAM), _pick(row, C_INDUSTRY),
                 ticker, "manual" if ticker else None, 1.0 if ticker else None, now),
            )
            written += 1
            mapped += 1 if ticker else 0
    if skipped:
        log.warning("ferc_entities: skipped %d rows with unresolvable cid/name -- check "
                    "the column candidates in ferc_project against schema_docs", skipped)
    log.info("ferc_entities: %d rows, %d mapped to tickers", written, mapped)
    return {"written": written, "mapped": mapped, "skipped": skipped}


def project_affiliates(db_path=None) -> dict:
    """Entities-to-Entities -> entity_affiliates (18 CFR 35.36 upstream affiliates).

    READ THIS BEFORE USING THE OUTPUT. This is not a corporate ownership hierarchy, even
    though the dataset name suggests one. It is a disclosure of upstream affiliates, and
    the reported entity is identified by one of three ID types:

        LEI  -- an institution, usually an asset manager (Vanguard, BlackRock, GIC).
                Its presence means a >=10% holding, NOT that it owns or controls the filer.
        GID  -- a FERC-assigned id for a NATURAL PERSON (a director or officer).
        CID  -- an actual FERC-registered company; only these are corporate affiliates,
                and they are the minority (601 of 21,287 rows observed).

    parent_id_type is stored precisely so that a consumer cannot present an asset manager
    or a private individual as a "parent company". The UI must label by type.

    Only current relationships are projected: rows are dropped when Record_Status is not
    Active or an end date has passed, because a dissolved affiliation rendered as a live
    one is a wrong answer that looks like a right one.

    parent_name is stored raw even when the id cannot be resolved to a CID -- an
    unresolved affiliate is still a real fact.
    """
    now = _now()
    written = skipped = inactive = 0
    with ferc_store.get_ferc_db(db_path) as conn:
        for row in _raw_rows(DS_ENTITIES_TO_ENTITIES, db_path):
            child = _pick(row, C_CHILD_CID)
            parent_name = _pick(row, C_PARENT_NAME)
            if not child or not parent_name:
                skipped += 1
                continue

            status = _pick(row, C_RECORD_STATUS)
            end_date = _pick(row, C_REL_END)
            if (status and str(status).lower() != "active") or end_date:
                inactive += 1
                continue

            id_type = _pick(row, C_PARENT_ID_TYPE)
            parent_id = _pick(row, C_PARENT_ID)
            # Only a CID-typed identifier is a FERC company we can join on. An LEI or a
            # GID in parent_cid would produce silent join misses against ferc_entities.
            parent_cid = str(parent_id) if (parent_id and str(id_type).upper() == "CID") else None

            conn.execute(
                """INSERT INTO entity_affiliates
                       (child_cid, parent_cid, parent_name, relationship, parent_id,
                        parent_id_type, rel_start_date, rel_end_date, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(child_cid, parent_name) DO UPDATE SET
                       parent_cid     = excluded.parent_cid,
                       relationship   = excluded.relationship,
                       parent_id      = excluded.parent_id,
                       parent_id_type = excluded.parent_id_type,
                       rel_start_date = excluded.rel_start_date,
                       updated_at     = excluded.updated_at""",
                (str(child), parent_cid, str(parent_name), id_type,
                 str(parent_id) if parent_id else None, id_type,
                 _pick(row, C_REL_START), None, now),
            )
            written += 1
    if skipped:
        log.warning("entity_affiliates: skipped %d unresolvable rows", skipped)
    log.info("entity_affiliates: %d current relationships (%d inactive/ended dropped)",
             written, inactive)
    return {"written": written, "skipped": skipped, "inactive": inactive}


def project_authorizations(db_path=None) -> dict:
    """MBR Authorizations -> mbr_authorizations.

    Carries the docket number authority was granted in -- the only link into docket-land
    available without eLibrary, so it is worth keeping even when other fields are absent.
    """
    now = _now()
    written = skipped = 0
    with ferc_store.get_ferc_db(db_path) as conn:
        for row in _raw_rows(DS_MBR_AUTHORIZATIONS, db_path):
            cid = _pick(row, C_CID)
            if not cid:
                skipped += 1
                continue
            # docket/region participate in the primary key, so they cannot be NULL --
            # SQLite treats NULLs as distinct, which would let duplicates accumulate.
            # region is always "" here: MBR Authorizations carries no region column (see
            # C_REGION), so the key is effectively (cid, docket).
            docket = _pick(row, C_DOCKET) or ""
            region = _pick(row, C_REGION) or ""
            conn.execute(
                """INSERT INTO mbr_authorizations
                       (cid, docket_no, tariff_eff_date, category_status, region,
                        cancel_docket_no, cancel_date, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(cid, docket_no, region) DO UPDATE SET
                       tariff_eff_date  = excluded.tariff_eff_date,
                       category_status  = excluded.category_status,
                       cancel_docket_no = excluded.cancel_docket_no,
                       cancel_date      = excluded.cancel_date,
                       updated_at       = excluded.updated_at""",
                (str(cid), str(docket), _pick(row, C_TARIFF_DATE),
                 _pick(row, C_CATEGORY), str(region),
                 _pick(row, C_CANCEL_DOCKET), _pick(row, C_CANCEL_DATE), now),
            )
            written += 1
    if skipped:
        log.warning("mbr_authorizations: skipped %d rows with no resolvable cid", skipped)
    log.info("mbr_authorizations: %d rows", written)
    return {"written": written, "skipped": skipped}


def project_gen_assets(db_path=None) -> dict:
    """Entities-to-Gen-Assets (+ Gen Assets for names) -> gen_assets.

    The original approach -- read both datasets and let (cid, asset_id) collapse the
    overlap -- cannot work, because the live "Gen Assets" dataset HAS NO CID COLUMN. Its
    columns are (ID, Gen_Code, Gen_Name, State, Country, Nameplate_Capacity_MW, ...) and
    nothing in it says who owns the generator. Ownership lives only in Entities to Gen
    Assets, so that dataset drives the projection and Gen Assets is reduced to a name
    lookup, joined Gen_Code <- FERC_Gen_Asset_ID (verified: 3,293 of 3,293 match; joining
    on the numeric ID column instead matches ZERO).

    Two asset types share the table:
      'FERC Asset' -- a FERC-registered generator; name resolvable from Gen Assets.
      'EIA'        -- an EIA plant, the majority (16,801 of 20,095). Only an EIA_ID is
                      given, so asset_name stays NULL until EIA-860 is ingested.

    Capacity comes from Capacity_Rating_Adjusted (the seller's attributed share), NOT the
    generator's nameplate rating -- summing nameplate across co-owners would double-count.
    """
    now = _now()
    written = skipped = inactive = 0

    # Gen_Code -> (name, state) for the FERC-registered assets.
    names = {}
    for row in _raw_rows(DS_GEN_ASSETS, db_path):
        code = _pick(row, C_GEN_CODE)
        if code:
            names[str(code)] = (_pick(row, C_GEN_NAME), _pick(row, C_REGION))

    with ferc_store.get_ferc_db(db_path) as conn:
        for row in _raw_rows(DS_ENTITIES_TO_GEN, db_path):
            cid = _pick(row, C_CID)
            ferc_id = _pick(row, C_E2G_ASSET_ID)
            eia_id = _pick(row, C_E2G_EIA_ID)
            asset_id = ferc_id or eia_id
            if not cid or not asset_id:
                skipped += 1
                continue

            status = _pick(row, C_RECORD_STATUS)
            if (status and str(status).lower() != "active") or _pick(row, C_REL_END):
                inactive += 1
                continue

            name, region = names.get(str(ferc_id), (None, None)) if ferc_id else (None, None)
            conn.execute(
                """INSERT INTO gen_assets
                       (cid, asset_id, asset_name, capacity_mw, region, fuel, eia_id,
                        asset_type, updated_at)
                   VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?)
                   ON CONFLICT(cid, asset_id) DO UPDATE SET
                       asset_name  = COALESCE(excluded.asset_name, gen_assets.asset_name),
                       capacity_mw = COALESCE(excluded.capacity_mw, gen_assets.capacity_mw),
                       region      = COALESCE(excluded.region, gen_assets.region),
                       eia_id      = COALESCE(excluded.eia_id, gen_assets.eia_id),
                       asset_type  = excluded.asset_type,
                       updated_at  = excluded.updated_at""",
                (str(cid), str(asset_id), name,
                 _float(_pick(row, C_E2G_CAPACITY)), region,
                 str(eia_id) if eia_id else None, _pick(row, C_E2G_TYPE), now),
            )
            written += 1
    if skipped:
        log.warning("gen_assets: skipped %d unresolvable rows", skipped)
    log.info("gen_assets: %d current holdings (%d inactive/ended dropped)", written, inactive)
    return {"written": written, "skipped": skipped, "inactive": inactive}


def refresh_schema_table_counts(db_path=None) -> None:
    """Keep schema_tables.row_count current so a future text-to-SQL agent can reason about
    query cost before issuing one."""
    tables = {
        "ferc_entities": ("One FERC-registered entity, keyed by Company Identifier (CID).",
                          "one entity"),
        "entity_affiliates": (
            "Upstream affiliate disclosures per 18 CFR 35.36. NOT a corporate ownership "
            "hierarchy: parent_id_type is LEI for institutional holders (asset managers "
            "such as Vanguard), GID for natural persons (directors and officers), and CID "
            "for FERC-registered companies. Only CID rows are corporate affiliates, and "
            "they are the minority. Never describe an LEI or GID row as a parent company. "
            "Only current relationships are stored.",
            "one disclosed upstream affiliate"),
        "mbr_authorizations": ("Market-based rate authorizations, including the docket "
                               "number authority was granted in.", "one authorization"),
        "gen_assets": ("Generation assets attributed to a FERC entity.", "one generator"),
        "form1_facts": ("FERC Form 1 annual financial/operating metrics, loaded from PUDL. "
                        "Uses the FERC Uniform System of Accounts, NOT GAAP -- these "
                        "figures do not tie to SEC 10-K financials.", "one metric per "
                        "company-year"),
        "dataset_rows": ("Raw as-fetched FERC API rows, retained verbatim for "
                         "re-projection and audit. Query the curated tables instead.",
                         "one source row"),
    }
    now = _now()
    with ferc_store.get_ferc_db(db_path) as conn:
        for table, (description, grain) in tables.items():
            count = conn.execute(f"SELECT COUNT(*) c FROM {table}").fetchone()["c"]
            conn.execute(
                """INSERT INTO schema_tables (table_name, description, grain, row_count,
                                              updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(table_name) DO UPDATE SET
                       description = excluded.description,
                       grain       = excluded.grain,
                       row_count   = excluded.row_count,
                       updated_at  = excluded.updated_at""",
                (table, description, grain, count, now),
            )


def project_all(db_path=None) -> dict:
    """Run every projection. Each is independent, so one failing does not block the rest."""
    result = {}
    for name, fn in (("entities", project_entities),
                     ("affiliates", project_affiliates),
                     ("authorizations", project_authorizations),
                     ("gen_assets", project_gen_assets)):
        try:
            result[name] = fn(db_path)
        except Exception:
            log.exception("FERC projection %s failed", name)
            result[name] = {"error": True}
    try:
        refresh_schema_table_counts(db_path)
    except Exception:
        log.exception("schema_tables refresh failed")
    return result
