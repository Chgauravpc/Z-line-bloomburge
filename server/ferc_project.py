import json
import logging
from datetime import datetime, timezone

from server import ferc_store

log = logging.getLogger("zlcg.ferc.project")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


DS_CID = "FERC Company Identifier Listing"
DS_ENTITIES_TO_ENTITIES = "Entities to Entities"
DS_MBR_AUTHORIZATIONS = "MBR Authorizations"
DS_GEN_ASSETS = "Gen Assets"
DS_ENTITIES_TO_GEN = "Entities to Gen Assets"

V1_DATASETS = [DS_CID, DS_ENTITIES_TO_ENTITIES, DS_MBR_AUTHORIZATIONS,
               DS_GEN_ASSETS, DS_ENTITIES_TO_GEN]


C_CID = ("cid", "reporting_entity_cid", "company_identifier", "company_id", "ferc_cid")
C_LEGAL_NAME = ("organization_name", "reporting_entity_name", "company_name", "legal_name",
                "entity_name", "name")
C_PROGRAM = ("program", "regulatory_program", "program_name")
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
C_CATEGORY = ("category_status", "category", "seller_category")
C_REGION = ("state", "region", "market_region", "balancing_authority")

C_GEN_CODE = ("gen_code",)
C_GEN_NAME = ("gen_name", "asset_name", "plant_name")
C_CAPACITY = ("nameplate_capacity_mw", "capacity_mw", "capacity")
C_E2G_ASSET_ID = ("ferc_gen_asset_id",)
C_E2G_EIA_ID = ("eia_id",)
C_E2G_CAPACITY = ("capacity_rating_adjusted",)
C_E2G_TYPE = ("generation_asset_type",)


def _pick(row: dict, candidates: tuple):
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


TICKER_PREFIXES = {
    "DUK": ("duke energy",),
    "SO": ("southern company", "alabama power", "georgia power", "mississippi power",
           "southern power"),
    "D": ("dominion energy", "virginia electric"),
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
    "VST": ("vistra", "luminant", "txu ", "energy harbor"),
    "NRG": ("nrg ",),
    "BRK-B": ("midamerican energy", "pacificorp", "nevada power", "sierra pacific power",
              "berkshire hathaway energy"),
    "AES": ("aes ", "indianapolis power", "dayton power"),
    "CEG": ("constellation energy", "constellation power"),
    "PEG": ("public service enterprise", "pseg", "public service electric and gas"),

    "OGE": ("oklahoma gas and electric", "oge energy"),
    "POR": ("portland general electric",),
    "IDA": ("idaho power", "idacorp"),
    "MGEE": ("madison gas and electric", "mge energy"),
    "AVA": ("avista",),
    "BKH": ("black hills",),
    "NWE": ("northwestern energy", "northwestern corporation"),
    "OTTR": ("otter tail",),
    "TLN": ("talen energy", "susquehanna nuclear", "montour", "brandon shores"),

    "XOM": ("exxonmobil", "exxon ", "mobil pipe line", "mobil eugene island"),
    "CVX": ("chevron",),
    "COP": ("conocophillips",),
    "PSX": ("phillips 66",),
    "MPC": ("marathon petroleum", "marathon pipe line", "marathon offshore pipeline"),
    "VLO": ("valero",),
    "WMB": ("williams ",),
    "OKE": ("oneok",),
    "KMI": ("kinder morgan",),
    "TRGP": ("targa",),
    "OXY": ("occidental",),
    "DVN": ("devon energy",),

    # --- Added 2026-09-29, after the universe expanded to all NYSE + Nasdaq common stock.
    # Every prefix below was verified against the real, already-ingested FERC Company
    # Identifier Listing (ferc.db's "FERC Company Identifier Listing" dataset, 6,400 rows) --
    # not guessed from the ticker's company name. Candidates with zero real matches (e.g.
    # Delek, Excelerate Energy, Summit Midstream, Fervo Energy, OPAL Fuels) were left
    # unmapped rather than given a fabricated prefix, per rule §3.2.
    "AQN": ("algonquin",),
    "ENB": ("enbridge",),
    "TAC": ("transalta",),
    "SOBO": ("south bow",),
    "SUN": ("sunoco",),
    "MPLX": ("mplx",),
    "HNRG": ("hallador",),
    "XIFR": ("xplr infrastructure",),
    # A single generic "brookfield renewable"/"plains" prefix would let `ticker_for` silently
    # misattribute a shared-family entity to whichever of two tickers happens to iterate
    # first (BEP vs. BEPC are two share classes of the same partnership; PAA is the operating
    # partnership PAGP is only a GP holding company for) -- mapped to the one operating
    # entity in each pair, the other left unmapped rather than guessed.
    "BEP": ("brookfield renewable",),
    "PAA": ("plains ",),
    # A bare "fortis"/"tc energy"/"cheniere" prefix either matched an unrelated company
    # (Fortistar, no relation to Fortis Inc) or was ambiguous between two real tickers in the
    # same corporate family (Cheniere Energy Partners LP vs. Cheniere Energy Inc both plausibly
    # own the matched pipeline subsidiaries; left both unmapped rather than pick one by guess).
    # These use the specific, individually-confirmed subsidiary legal names instead.
    "FTS": ("uns electric", "tucson electric power", "central hudson gas"),
    "TRP": ("tc energy", "columbia gas transmission", "anr pipeline"),
    "EMA": ("tampa electric", "peoples gas system", "emera energy"),
    # Medium confidence: "Montauk Energy Storage Center, LLC" is the only FERC match, and the
    # ticker's own pre-IPO private name was "Montauk Energy" -- plausibly the same corporate
    # lineage, not independently confirmed beyond the name match itself.
    "MNTK": ("montauk",),
}


def ticker_for(legal_name: str) -> str | None:
    if not legal_name:
        return None
    name = legal_name.lower().strip()
    for ticker, prefixes in TICKER_PREFIXES.items():
        for p in prefixes:
            if name.startswith(p) or f" {p}" in name:
                return ticker
    return None


def project_entities(db_path=None) -> dict:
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

    Not a corporate ownership hierarchy. parent_id_type is one of LEI (institutional
    holder), GID (natural person), or CID (FERC-registered company) -- only CID rows are
    corporate affiliates. Only current relationships are projected.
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
    """MBR Authorizations -> mbr_authorizations."""
    now = _now()
    written = skipped = 0
    with ferc_store.get_ferc_db(db_path) as conn:
        for row in _raw_rows(DS_MBR_AUTHORIZATIONS, db_path):
            cid = _pick(row, C_CID)
            if not cid:
                skipped += 1
                continue
            # docket/region are part of the primary key and must not be NULL.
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

    Gen Assets has no CID column, so Entities to Gen Assets drives the projection and
    Gen Assets is used only as a name lookup, joined Gen_Code <- FERC_Gen_Asset_ID.
    Capacity comes from Capacity_Rating_Adjusted (the seller's attributed share), not the
    generator's nameplate rating.
    """
    now = _now()
    written = skipped = inactive = 0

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
