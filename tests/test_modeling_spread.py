"""build_spread: a company's own filed IS/BS/CF, sourced from SEC facts and tied out.

The tie-out is the point of this tool -- it has to catch a bad extraction (wrong period, wrong
tag) rather than build a clean-looking workbook over data that does not actually reconcile. So
every test here is built from ONE internally-consistent fixture (assets = liabilities + equity,
beginning cash + the three cash-flow sections = ending cash) and then breaks exactly one of those
two ties at a time, rather than asserting against arbitrary numbers.
"""

import io
import json

import openpyxl
import pytest

from server.cache import cache
from server.modeling import store
from server.routers import model_copilot as mc
from tests.test_modeling_formulas import sheet as evaluator

# Internally consistent on purpose:
#   assets 2000 == liabilities 1200 + equity 800
#   cashPrior 70 + cfo 150 + cfi -90 + cff -30 == cash 100
#   operating expenses derived as grossProfit(400) - operatingIncome(180) == 220, of which
#   da(40) leaves 180 "other" -- and pretaxIncome(160) == operatingIncome(180) - interest(20)
FACTS = {
    "revAnnual": 1.0e9, "cogs": 6.0e8, "grossProfit": 4.0e8, "operatingIncome": 1.8e8,
    "da": 4.0e7, "interestExpense": 2.0e7, "pretaxIncome": 1.6e8, "taxExpense": 4.0e7,
    "netIncomeAnnual": 1.2e8,
    "assets": 2.0e9, "currentAssets": 5.0e8, "cash": 1.0e8, "receivables": 2.0e8,
    "inventory": 1.5e8, "ppe": 8.0e8,
    "liabilities": 1.2e9, "currentLiabilities": 4.0e8, "payables": 1.2e8,
    "equity": 8.0e8,
    "cashPrior": 7.0e7, "cfo": 1.5e8, "cfi": -9.0e7, "cff": -3.0e7,
    "asOf": "2025-12-31",
    "sources": {"revAnnual": {"tag": "Revenues", "form": "10-K"}},
}


@pytest.fixture
def seeded():
    cache.set("sec:facts", {"SPRD": dict(FACTS)})
    store.workbooks.clear()
    yield
    cache.set("sec:facts", {})
    store.workbooks.clear()


def _seed(ticker, **overrides):
    facts = dict(FACTS)
    facts.update(overrides)
    cache.set("sec:facts", {ticker: facts})


def test_the_tool_assembles_a_three_statement_spread_from_a_ticker_alone(seeded):
    session = mc.Session(None)
    out = json.loads(mc._build_spread(session, "sprd"))
    assert out["status"].startswith("three_statement spread built")
    assert out["asOf"] == "2025-12-31"
    assert session.download["filename"].endswith(".xlsx")
    data = store.workbooks.get(session.download["token"], owner=session.owner_id)["data"]
    assert data[:2] == b"PK"


def test_the_balance_sheet_tie_out_reads_clean_when_the_filing_actually_balances(seeded):
    session = mc.Session(None)
    out = json.loads(mc._build_spread(session, "SPRD"))
    assert out["tieOut"]["balanceSheet"]["status"] == "ties"
    assert out["tieOut"]["balanceSheet"]["assetsLessLiabilitiesAndEquityUSD"] == 0


def test_the_balance_sheet_tie_out_flags_a_real_mismatch(monkeypatch):
    _seed("SPRD", equity=7.0e8)  # assets 2000 != liabilities 1200 + equity 700
    store.workbooks.clear()
    session = mc.Session(None)
    out = json.loads(mc._build_spread(session, "SPRD"))
    tie = out["tieOut"]["balanceSheet"]
    assert tie["status"].startswith("does not tie")
    assert tie["assetsLessLiabilitiesAndEquityUSD"] == pytest.approx(1.0e8)


def test_the_cash_flow_tie_out_reads_clean_when_the_filing_actually_reconciles(seeded):
    session = mc.Session(None)
    out = json.loads(mc._build_spread(session, "SPRD"))
    assert out["tieOut"]["cashFlow"]["status"] == "ties"


def test_the_cash_flow_tie_out_flags_a_real_mismatch():
    _seed("SPRD", cff=-1.0e8)  # implied ending cash no longer matches reported ending cash
    store.workbooks.clear()
    session = mc.Session(None)
    out = json.loads(mc._build_spread(session, "SPRD"))
    assert out["tieOut"]["cashFlow"]["status"].startswith("does not tie")


def test_a_tie_out_check_that_cannot_run_says_so_rather_than_passing_by_default():
    """A pure cash_flow build needs none of assets/liabilities/equity, so a filer that genuinely
    lacks them (or simply was not asked for a balance sheet) must not get a fabricated "ties"."""
    facts = {k: v for k, v in FACTS.items() if k not in ("assets", "liabilities", "equity")}
    cache.set("sec:facts", {"SPRD": facts})
    store.workbooks.clear()
    session = mc.Session(None)
    out = json.loads(mc._build_spread(session, "SPRD", statement_type="cash_flow"))
    assert out["status"].startswith("cash_flow spread built")
    assert out["tieOut"]["balanceSheet"]["status"] == "not checked -- assets, liabilities or equity missing"


def test_the_tool_refuses_a_ticker_with_no_filings(monkeypatch):
    monkeypatch.setattr("server.sec_client.memoized", lambda *a, **k: {})
    cache.set("sec:facts", {})
    session = mc.Session(None)
    out = mc._build_spread(session, "ZZZZ")
    assert "no SEC financial data" in out
    assert "do not supply your own" in out
    assert session.download is None


def test_an_unknown_statement_type_is_refused(seeded):
    session = mc.Session(None)
    out = mc._build_spread(session, "SPRD", statement_type="income statement please")
    assert "unknown statement_type" in out
    assert session.download is None


def test_a_narrower_statement_type_builds_only_that_statement(seeded):
    session = mc.Session(None)
    out = json.loads(mc._build_spread(session, "SPRD", statement_type="income_statement"))
    assert out["status"].startswith("income_statement spread built")
    assert set(out["sectionsBuilt"]) <= {
        "revenue", "cost_of_revenue", "operating_expenses", "other_income_expense"}
    assert "assets" not in out["sectionsBuilt"]


def test_the_engine_reconciles_ebitda_from_the_spread_da_addback(seeded):
    """The whole reason D&A gets its own row (rather than folding into one opex total) is so
    EBITDA reconciles to the real reported operatingIncome + da, exactly like fetch_company_facts
    computes it server-side. Evaluate the formula rather than trusting the label is there."""
    session = mc.Session(None)
    mc._build_spread(session, "SPRD")
    data = store.workbooks.get(session.download["token"], owner=session.owner_id)["data"]
    ev = evaluator(data, "Income Statement")
    # Figures are converted to USD millions inside build_spread.
    assert ev.at("EBITDA") == pytest.approx(180 + 40)
    assert ev.at("Operating income (EBIT)") == pytest.approx(180)


def test_a_company_the_filing_does_not_break_out_da_for_gets_no_ebitda_row(seeded):
    _seed("SPRD", da=None)
    store.workbooks.clear()
    session = mc.Session(None)
    mc._build_spread(session, "SPRD")
    data = store.workbooks.get(session.download["token"], owner=session.owner_id)["data"]
    ws = openpyxl.load_workbook(io.BytesIO(data))["Income Statement"]
    labels = [c.value for c in ws["A"] if isinstance(c.value, str)]
    assert "EBITDA" not in labels


def test_no_row_is_a_placeholder_of_zeros():
    """Every value placed in the spec traces to a real figure in FACTS -- nothing here is a
    zero padding a section the filing did not support."""
    session = mc.Session(None)
    cache.set("sec:facts", {"SPRD": dict(FACTS)})
    store.workbooks.clear()
    sections = {
        **mc._income_statement_sections(FACTS),
        **mc._balance_sheet_sections(FACTS),
        **mc._cash_flow_sections(FACTS),
    }
    for rows in sections.values():
        for row in rows:
            assert row["values"][0] != 0, f"unexpected zero row: {row['label']}"
    mc._build_spread(session, "SPRD")
