"""Tests for server/ferc_project.py.

These pin BEHAVIOUR, not column spellings. The candidate-name tuples in ferc_project are
scaffolding for an API whose columns have not been observed yet, so they will be rewritten
once a real payload lands -- these tests should survive that edit unchanged.

The most valuable assertions here are the negative ones: that similar-but-distinct utility
subsidiaries do NOT collapse onto one ticker, and that unresolvable rows are skipped and
counted rather than partially filled.
"""

import json

import pytest

from server import ferc_project, ferc_store


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "ferc.db"
    ferc_store.init_ferc_db(path)
    return path


def seed(db, dataset_name, rows):
    """Put raw rows into dataset_rows as the client would have."""
    with ferc_store.get_ferc_db(db) as conn:
        conn.execute("INSERT OR IGNORE INTO datasets (name) VALUES (?)", (dataset_name,))
        for i, row in enumerate(rows):
            conn.execute(
                """INSERT INTO dataset_rows
                       (dataset_name, row_hash, payload, first_seen_at, last_seen_at)
                   VALUES (?, ?, ?, '2026-07-18', '2026-07-18')""",
                (dataset_name, f"h{i}", json.dumps(row)),
            )


# --- ticker mapping -------------------------------------------------------------------

def test_ticker_mapping_basic():
    assert ferc_project.ticker_for("Duke Energy Carolinas, LLC") == "DUK"
    assert ferc_project.ticker_for("Georgia Power Company") == "SO"
    assert ferc_project.ticker_for("Pacific Gas and Electric Company") == "PCG"
    assert ferc_project.ticker_for("Commonwealth Edison Company") == "EXC"


def test_unmappable_names_return_none():
    """Most FERC entities are municipal utilities, co-ops, or private LLCs with no listed
    parent. Returning None is correct -- these rows are still retained."""
    assert ferc_project.ticker_for("City of Anytown Municipal Light") is None
    assert ferc_project.ticker_for("Some Random Wind Holdings LLC") is None
    assert ferc_project.ticker_for("") is None
    assert ferc_project.ticker_for(None) is None


def test_hydrocarbon_names_map_to_their_ticker():
    """FERC is not only an electricity regulator -- it sets interstate oil pipeline rates
    under the ICA and gas pipeline rates under the NGA. The map was originally built from
    electric holdcos only, so XOM reported "no FERC data" while six ExxonMobil entities sat
    in the CID registry unmapped."""
    assert ferc_project.ticker_for("ExxonMobil Pipeline Company LLC") == "XOM"
    assert ferc_project.ticker_for("Mobil Pipe Line Company") == "XOM"
    assert ferc_project.ticker_for("Kinder Morgan Louisiana Pipeline LLC") == "KMI"
    assert ferc_project.ticker_for("ONEOK Gas Storage, L.L.C.") == "OKE"
    assert ferc_project.ticker_for("Phillips 66 Pipeline LLC") == "PSX"
    assert ferc_project.ticker_for("Devon Energy Production Company, LP") == "DVN"


def test_lookalike_names_are_not_claimed_by_a_ticker():
    """The expensive failure mode of prefix matching.

    Every name here is a real FERC registrant that a loose prefix would have swallowed,
    attributing an unrelated company's assets to an S&P 500 issuer. Mapping "Devon Power"
    to DVN would put an NRG plant in Connecticut on Devon Energy's balance sheet, and
    "Mountrail-Williams Electric Cooperative" is member-owned -- claiming it for WMB
    asserts a corporate relationship that does not exist.
    """
    for name in ("Mobile Energy, LLC",                       # not ExxonMobil
                 "The Mobile Grid",                          # not ExxonMobil
                 "Devonshire Energy LLC",                    # not Devon Energy
                 "Devon Power LLC",                          # NRG, Connecticut
                 "GenConn Devon LLC",                        # GenConn JV
                 "Williamsburg Energy Storage, LLC",         # not Williams
                 "Mountrail-Williams Electric Cooperative"):  # member-owned co-op
        assert ferc_project.ticker_for(name) is None, f"{name} must not be claimed"


def test_sibling_subsidiaries_map_to_same_parent_but_stay_distinct_rows(db):
    """Duke Energy Carolinas / Progress / Florida are ~93% string-similar and are DIFFERENT
    regulated entities with different rate bases in different states.

    They correctly share a parent ticker (DUK), but must remain three separate rows keyed
    by CID. A fuzzy matcher collapsing them into one entity would produce a plausible,
    unfalsifiable, wrong number -- which is precisely why the mapping is prefix-based.
    """
    seed(db, ferc_project.DS_CID, [
        {"cid": "C1", "company_name": "Duke Energy Carolinas, LLC"},
        {"cid": "C2", "company_name": "Duke Energy Progress, LLC"},
        {"cid": "C3", "company_name": "Duke Energy Florida, LLC"},
    ])
    result = ferc_project.project_entities(db)
    assert result["written"] == 3 and result["mapped"] == 3

    with ferc_store.get_ferc_db(db) as conn:
        rows = conn.execute(
            "SELECT cid, legal_name, ticker FROM ferc_entities ORDER BY cid").fetchall()
    assert len(rows) == 3, "three distinct regulated entities, not one"
    assert {r["ticker"] for r in rows} == {"DUK"}
    assert len({r["legal_name"] for r in rows}) == 3


# --- entity projection ----------------------------------------------------------------

def test_project_entities_writes_and_maps(db):
    seed(db, ferc_project.DS_CID, [
        {"cid": "C1", "company_name": "Southern Power Company", "program": "Electric"},
        {"cid": "C2", "company_name": "Nowhere Municipal Utility"},
    ])
    result = ferc_project.project_entities(db)
    assert result == {"written": 2, "mapped": 1, "skipped": 0}

    with ferc_store.get_ferc_db(db) as conn:
        mapped = conn.execute(
            "SELECT * FROM ferc_entities WHERE ticker IS NOT NULL").fetchone()
        unmapped = conn.execute(
            "SELECT * FROM ferc_entities WHERE ticker IS NULL").fetchone()

    assert mapped["ticker"] == "SO" and mapped["map_method"] == "manual"
    assert unmapped["legal_name"] == "Nowhere Municipal Utility"
    assert unmapped["map_method"] is None


def test_unmapped_entities_are_retained_not_discarded(db):
    """Unmapped entities are the input to proper entity resolution later. Dropping them
    would throw away the FERC-side half of a crosswalk that is expensive to rebuild."""
    seed(db, ferc_project.DS_CID,
         [{"cid": f"C{i}", "company_name": f"Co-op Number {i}"} for i in range(5)])
    ferc_project.project_entities(db)
    with ferc_store.get_ferc_db(db) as conn:
        assert conn.execute("SELECT COUNT(*) c FROM ferc_entities").fetchone()["c"] == 5
        assert conn.execute("SELECT COUNT(*) c FROM v_company").fetchone()["c"] == 0


def test_unresolvable_rows_are_skipped_and_counted(db):
    """A row missing a required field is skipped and reported, never partially written.
    The count is the signal that the column candidates need correcting against
    schema_docs -- silent partial data would hide that."""
    seed(db, ferc_project.DS_CID, [
        {"cid": "C1", "company_name": "Duke Energy Ohio, Inc."},
        {"totally": "unexpected", "shape": "here"},
        {"cid": "C3"},  # no name
    ])
    result = ferc_project.project_entities(db)
    assert result["written"] == 1 and result["skipped"] == 2


def test_projection_is_idempotent(db):
    """Re-projecting the same raw rows must not duplicate -- projections re-run whenever a
    mapping bug is fixed, so this happens routinely."""
    seed(db, ferc_project.DS_CID, [{"cid": "C1", "company_name": "Ameren Illinois Company"}])
    ferc_project.project_entities(db)
    ferc_project.project_entities(db)
    with ferc_store.get_ferc_db(db) as conn:
        assert conn.execute("SELECT COUNT(*) c FROM ferc_entities").fetchone()["c"] == 1


def test_column_name_variants_are_tolerated(db):
    """FERC datasets come from several systems with different casing/separator styles.
    This is scaffolding for unverified column names -- see the module docstring."""
    seed(db, ferc_project.DS_CID, [
        {"CID": "C1", "Company Name": "Entergy Louisiana, LLC"},
        {"company_identifier": "C2", "legal_name": "Entergy Texas, Inc."},
    ])
    result = ferc_project.project_entities(db)
    assert result["written"] == 2 and result["mapped"] == 2


# --- affiliates -----------------------------------------------------------------------

def test_affiliate_parent_cid_is_set_only_for_cid_typed_ids(db):
    """parent_cid must be populated ONLY when the disclosed id is actually a FERC CID.

    Rewritten 2026-07-19 after seeing the live dataset. "Entities to Entities" identifies
    the upstream entity by one of three id types, and only CID is a FERC company:

        LEI -> an institution (Vanguard, GIC)   -- a holder, not a parent
        GID -> a natural person (a director)    -- not a company at all
        CID -> a FERC-registered company        -- the only true corporate affiliate

    Writing an LEI or GID into parent_cid would produce a column that silently fails to
    join against ferc_entities, and would invite every consumer to read an asset manager
    as a parent company. The name is retained in all three cases -- that is still a real
    disclosed fact -- but only a CID is treated as resolvable.
    """
    seed(db, ferc_project.DS_ENTITIES_TO_ENTITIES, [
        {"Reporting_Entity_CID": "C1", "Reportable_Entity_Name": "THE VANGUARD GROUP, INC.",
         "Reportable_Entity_ID": "549300PJ1BLXS2QLM743",
         "Reportable_Entity_ID_Type_CD": "LEI", "Record_Status": "Active"},
        {"Reporting_Entity_CID": "C2", "Reportable_Entity_Name": "Bruce Flatt",
         "Reportable_Entity_ID": "GID0001113",
         "Reportable_Entity_ID_Type_CD": "GID", "Record_Status": "Active"},
        {"Reporting_Entity_CID": "C3", "Reportable_Entity_Name": "Southern Company",
         "Reportable_Entity_ID": "C000999",
         "Reportable_Entity_ID_Type_CD": "CID", "Record_Status": "Active"},
    ])
    assert ferc_project.project_affiliates(db)["written"] == 3

    with ferc_store.get_ferc_db(db) as conn:
        rows = {r["child_cid"]: r for r in
                conn.execute("SELECT * FROM entity_affiliates").fetchall()}

    assert rows["C1"]["parent_name"] == "THE VANGUARD GROUP, INC."
    assert rows["C1"]["parent_id_type"] == "LEI"
    assert rows["C1"]["parent_cid"] is None, "an LEI is not a FERC company"
    assert rows["C1"]["parent_id"] == "549300PJ1BLXS2QLM743", "raw id retained for later resolution"

    assert rows["C2"]["parent_cid"] is None, "a natural person is not a FERC company"
    assert rows["C2"]["parent_id_type"] == "GID"

    assert rows["C3"]["parent_cid"] == "C000999", "a CID is the one resolvable case"


def test_affiliates_drops_inactive_and_ended_relationships(db):
    """Half the live dataset is historical. A dissolved affiliation shown as current is a
    wrong answer that looks like a right one, so both markers are honoured."""
    seed(db, ferc_project.DS_ENTITIES_TO_ENTITIES, [
        {"Reporting_Entity_CID": "C1", "Reportable_Entity_Name": "Current Parent Co",
         "Reportable_Entity_ID_Type_CD": "CID", "Record_Status": "Active"},
        {"Reporting_Entity_CID": "C1", "Reportable_Entity_Name": "Superseded Holder",
         "Reportable_Entity_ID_Type_CD": "LEI", "Record_Status": "Inactive"},
        {"Reporting_Entity_CID": "C1", "Reportable_Entity_Name": "Divested Parent",
         "Reportable_Entity_ID_Type_CD": "CID", "Record_Status": "Active",
         "Relationship_End_Date": "3/31/2024"},
    ])
    result = ferc_project.project_affiliates(db)
    assert result["written"] == 1
    assert result["inactive"] == 2

    with ferc_store.get_ferc_db(db) as conn:
        names = [r["parent_name"] for r in
                 conn.execute("SELECT parent_name FROM entity_affiliates").fetchall()]
    assert names == ["Current Parent Co"]


def test_affiliates_view_joins_to_ticker(db):
    seed(db, ferc_project.DS_CID, [{"cid": "C1", "company_name": "Duke Energy Indiana, LLC"}])
    seed(db, ferc_project.DS_ENTITIES_TO_ENTITIES,
         [{"cid": "C1", "upstream_affiliate": "Duke Energy Corporation"}])
    ferc_project.project_entities(db)
    ferc_project.project_affiliates(db)

    with ferc_store.get_ferc_db(db) as conn:
        row = conn.execute("SELECT * FROM v_affiliates WHERE ticker='DUK'").fetchone()
    assert row["parent_name"] == "Duke Energy Corporation"


# --- authorizations -------------------------------------------------------------------

def test_authorizations_null_docket_does_not_duplicate(db):
    """docket_no and region are part of the primary key, and SQLite treats NULLs as
    distinct -- so NULLs there would let the same authorization accumulate on every run.
    Coercing to '' keeps the upsert working."""
    seed(db, ferc_project.DS_MBR_AUTHORIZATIONS, [{"cid": "C1", "category_status": "Cat 1"}])
    ferc_project.project_authorizations(db)
    ferc_project.project_authorizations(db)
    with ferc_store.get_ferc_db(db) as conn:
        assert conn.execute(
            "SELECT COUNT(*) c FROM mbr_authorizations").fetchone()["c"] == 1


def test_authorizations_capture_docket_number(db):
    """The docket number is the only bridge into docket-land without eLibrary."""
    seed(db, ferc_project.DS_MBR_AUTHORIZATIONS,
         [{"cid": "C1", "docket_number": "ER24-1234-000", "region": "PJM"}])
    ferc_project.project_authorizations(db)
    with ferc_store.get_ferc_db(db) as conn:
        row = conn.execute("SELECT * FROM mbr_authorizations").fetchone()
    assert row["docket_no"] == "ER24-1234-000"


# --- gen assets -----------------------------------------------------------------------

def test_gen_assets_are_driven_by_the_ownership_dataset(db):
    """Ownership comes from Entities-to-Gen-Assets; Gen Assets only supplies names.

    Rewritten 2026-07-19. The original test assumed both datasets carry a CID and merged
    them on (cid, asset_id). The live "Gen Assets" dataset has NO CID column -- its columns
    are (ID, Gen_Code, Gen_Name, State, Country, Nameplate_Capacity_MW, ...) -- so it
    cannot attribute a generator to anyone. Only Entities-to-Gen-Assets links an owner to
    an asset, and it joins Gen_Code <- FERC_Gen_Asset_ID.
    """
    seed(db, ferc_project.DS_GEN_ASSETS, [
        {"ID": "1370", "Gen_Code": "FA00001370", "Gen_Name": "Marshall Steam",
         "State": "NC", "Nameplate_Capacity_MW": 2090.0},
    ])
    seed(db, ferc_project.DS_ENTITIES_TO_GEN, [
        {"Reporting_Entity_CID": "C1", "FERC_Gen_Asset_ID": "FA00001370",
         "Generation_Asset_Type": "FERC Asset", "Capacity_Rating_Adjusted": "1,045",
         "Record_Status": "Active"},
    ])

    ferc_project.project_gen_assets(db)
    with ferc_store.get_ferc_db(db) as conn:
        rows = conn.execute("SELECT * FROM gen_assets").fetchall()

    assert len(rows) == 1, "the ownership dataset drives; Gen Assets alone yields nothing"
    assert rows[0]["cid"] == "C1"
    assert rows[0]["asset_name"] == "Marshall Steam", "name joined via Gen_Code"
    assert rows[0]["region"] == "NC"
    assert rows[0]["capacity_mw"] == 1045.0, (
        "the seller's ATTRIBUTED share, not the 2090 MW nameplate -- summing nameplate "
        "across co-owners would double-count the same generator")


def test_gen_assets_keeps_eia_plants_without_names(db):
    """EIA-sourced holdings are the majority (16,801 of 20,095 live rows) and have no name
    in FERC's data. They must still be retained and countable -- capacity is the number
    that matters -- with the EIA id preserved so the view can label them."""
    seed(db, ferc_project.DS_ENTITIES_TO_GEN, [
        {"Reporting_Entity_CID": "C1", "EIA_ID": "12908", "Generation_Asset_Type": "EIA",
         "Capacity_Rating_Adjusted": 293.1, "Record_Status": "Active"},
    ])
    ferc_project.project_gen_assets(db)

    with ferc_store.get_ferc_db(db) as conn:
        row = conn.execute("SELECT * FROM gen_assets").fetchone()
    assert row["asset_name"] is None, "no name exists; it must not be invented"
    assert row["eia_id"] == "12908"
    assert row["capacity_mw"] == 293.1


def test_capacity_totals_roll_up_in_view(db):
    seed(db, ferc_project.DS_CID,
         [{"CID": "C1", "Organization_Name": "Vistra Operations"}])
    seed(db, ferc_project.DS_ENTITIES_TO_GEN, [
        {"Reporting_Entity_CID": "C1", "FERC_Gen_Asset_ID": "FA1",
         "Capacity_Rating_Adjusted": 500, "Record_Status": "Active"},
        {"Reporting_Entity_CID": "C1", "FERC_Gen_Asset_ID": "FA2",
         "Capacity_Rating_Adjusted": 750, "Record_Status": "Active"},
    ])
    ferc_project.project_entities(db)
    ferc_project.project_gen_assets(db)

    with ferc_store.get_ferc_db(db) as conn:
        row = conn.execute("SELECT * FROM v_company WHERE ticker='VST'").fetchone()
    assert row["gen_asset_count"] == 2
    assert row["total_capacity_mw"] == 1250.0


# --- orchestration --------------------------------------------------------------------

def test_project_all_isolates_failures(db, monkeypatch):
    """One failing projection must not block the others -- they are independent."""
    def boom(db_path=None):
        raise RuntimeError("simulated")

    monkeypatch.setattr(ferc_project, "project_affiliates", boom)
    seed(db, ferc_project.DS_CID, [{"cid": "C1", "company_name": "Xcel Energy Services"}])

    result = ferc_project.project_all(db)
    assert result["affiliates"] == {"error": True}
    assert result["entities"]["written"] == 1


def test_schema_tables_are_documented(db):
    """schema_tables feeds a future text-to-SQL agent's context. Every curated table needs
    a description and a row count, or the agent reasons about cost blind."""
    ferc_project.refresh_schema_table_counts(db)
    with ferc_store.get_ferc_db(db) as conn:
        rows = {r["table_name"]: r for r in
                conn.execute("SELECT * FROM schema_tables").fetchall()}
    for expected in ("ferc_entities", "entity_affiliates", "mbr_authorizations",
                     "gen_assets", "form1_facts", "dataset_rows"):
        assert expected in rows
        assert rows[expected]["description"]
        assert rows[expected]["grain"]
    # The Form 1 description must carry the non-GAAP warning: its numbers will not tie to
    # the SEC financials already in the terminal, and users read that as a bug.
    assert "NOT GAAP" in rows["form1_facts"]["description"]
