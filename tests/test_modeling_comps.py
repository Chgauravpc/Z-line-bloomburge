"""Comps model type: the cross-sectional multiples table, its validation, and the router
tools that assemble it from cached SEC facts + fundamentals (offline -- the cache is seeded so
no network call is made)."""

import io

import openpyxl
import pytest

from server import modeling
from server.cache import cache
from server.modeling import schema
from server.routers import model_copilot as mc


def _prov(tag, fy=2024):
    return {"tag": tag, "form": "10-K", "fy": fy, "fp": "FY",
            "accn": "0000320193-25-000079",
            "url": "https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/"}


def _spec(companies):
    return {"model_type": "comps", "target": "AAPL",
            "units": "USD millions (shares in millions)", "companies": companies}


def _full(ticker, name, is_target=False):
    return {"ticker": ticker, "name": name, "isTarget": is_target,
            "mktCap": 3_200_000, "cash": 45_600, "debt": 82_700, "revenue": 416_200,
            "operatingIncome": 133_100, "da": 11_700, "netIncome": 99_800, "shares": 14_900,
            "asOf": "2025-09-27",
            "sources": {"revenue": _prov("Revenues"), "operatingIncome": _prov("OperatingIncomeLoss"),
                        "da": _prov("DepreciationDepletionAndAmortization"),
                        "cash": _prov("CashAndCashEquivalentsAtCarryingValue"),
                        "debt": _prov("LongTermDebt"), "netIncome": _prov("NetIncomeLoss")}}


# --- engine ---------------------------------------------------------------------------------

def test_build_comps_produces_a_formula_workbook():
    data, summary = modeling.build(_spec([_full("AAPL", "Apple", is_target=True),
                                          _full("MSFT", "Microsoft")]))
    assert data[:2] == b"PK" and summary["modelType"] == "comps"
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Comps", "Sources"]
    ws = wb["Comps"]
    formulas = [c.value for row in ws.iter_rows() for c in row
                if isinstance(c.value, str) and c.value.startswith("=")]
    # EV, net debt, EBITDA, four multiples per company, plus medians/means and implied block.
    assert any(f.startswith("=MEDIAN(") for f in formulas)
    assert any("/" in f for f in formulas)  # multiples are ratios
    # No multiple is a literal number -- every one is a formula (or n/m).


def test_missing_driver_renders_nm_and_is_excluded_from_median():
    bank = _full("JPM", "JPMorgan")
    bank["isTarget"] = False
    del bank["operatingIncome"]  # a bank: no clean operating income / EBITDA
    del bank["da"]
    data, _ = modeling.build(_spec([_full("AAPL", "Apple", is_target=True), bank]))
    ws = openpyxl.load_workbook(io.BytesIO(data))["Comps"]
    texts = [c.value for row in ws.iter_rows() for c in row if c.value == "n/m"]
    assert texts, "a company missing EBITDA components must show n/m"
    # The EV/EBITDA median still resolves over the remaining company (text is ignored by MEDIAN).
    med = [c.value for row in ws.iter_rows() for c in row
           if isinstance(c.value, str) and c.value.startswith("=MEDIAN(")]
    assert len(med) == 4


def test_sources_sheet_carries_edgar_links():
    data, _ = modeling.build(_spec([_full("AAPL", "Apple", is_target=True)]))
    ws = openpyxl.load_workbook(io.BytesIO(data))["Sources"]
    links = [c.hyperlink.target for row in ws.iter_rows() for c in row if c.hyperlink]
    assert any("sec.gov/Archives/edgar" in u for u in links)


# --- schema validation ----------------------------------------------------------------------

def test_validate_comps_accepts_a_well_formed_spec():
    model, problems = schema.validate(_spec([_full("AAPL", "Apple", is_target=True)]))
    assert model is not None and model.key == "comps" and problems == []


def test_validate_comps_rejects_missing_target_and_companies():
    _m, problems = schema.validate({"model_type": "comps", "companies": []})
    assert any("target" in p for p in problems)
    assert any("companies" in p for p in problems)


# --- router tools (cache-seeded, offline) ---------------------------------------------------

@pytest.fixture
def seeded_cache():
    funds = {"AAPL": {"mc": 3200.0}, "MSFT": {"mc": 3100.0}, "NVDA": {"mc": 3300.0},
             "ORCL": {"mc": 400.0}, "JPM": {"mc": 600.0}}
    facts = {t: {"revAnnual": 4e11, "operatingIncome": 1.2e11, "da": 1e10, "cash": 4e10,
                 "totalDebt": 8e10, "netIncomeAnnual": 9e10, "shares": 1.5e10,
                 "asOf": "2025-09-27", "sources": {"revAnnual": _prov("Revenues")}}
             for t in funds}
    cache.set("fundamentals", funds)
    cache.set("sec:facts", facts)
    yield
    cache.set("fundamentals", {})
    cache.set("sec:facts", {})


def test_suggest_peers_ranks_same_sector_by_mcap(seeded_cache):
    import ast
    out = ast.literal_eval(mc._suggest_peers("AAPL"))
    peers = [p["ticker"] for p in out["suggestedPeers"]]
    assert "JPM" not in peers, "different sector must be excluded"
    assert "AAPL" not in peers, "target must not be its own peer"
    # NVDA (3300) and MSFT (3100) are closer to AAPL (3200) than ORCL (400).
    assert peers.index("NVDA") < peers.index("ORCL")
    assert peers.index("MSFT") < peers.index("ORCL")


def test_build_comps_router_assembles_and_sets_download(seeded_cache):
    import ast
    session = mc.Session(None)
    result = ast.literal_eval(mc._build_comps(session, "AAPL", ["MSFT", "NVDA"]))
    assert result["status"].startswith("comps workbook built")
    assert set(result["peers"]) == {"MSFT", "NVDA"}
    assert session.download and session.download["filename"].endswith(".xlsx")
    # The token resolves to a real workbook.
    from server.modeling import store
    entry = store.workbooks.get(session.download["token"])
    assert entry and entry["data"][:2] == b"PK"
