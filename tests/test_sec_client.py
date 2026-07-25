"""Tests for server/sec_client.py archive-URL resolution.

Offline: _edgar_cik_by_ticker (the only network call these exercise) is monkeypatched, so no
request touches EDGAR. Covers the archive-CIK resolver that fixes the XOM 404 -- a ticker whose
company_tickers.json CIK is an alias entity that owns no /Archives folder.
"""

import pytest

from server import sec_client


@pytest.fixture(autouse=True)
def _clear_archive_cache():
    sec_client._ARCHIVE_CIK.clear()
    yield
    sec_client._ARCHIVE_CIK.clear()


def test_archive_cik_unchanged_when_entity_self_files(monkeypatch):
    # The entity's own CIK appears among its filings' accession prefixes, so its folder holds the
    # documents. It is returned as-is with no lookup -- the common case for every normal ticker.
    called = []
    monkeypatch.setattr(sec_client, "_edgar_cik_by_ticker", lambda t: called.append(t) or "999")
    accns = ["0001045810-26-000021", "0001045810-26-000052"]
    assert sec_client._archive_cik("NVDA", "0001045810", accns) == "0001045810"
    assert called == [], "a self-filing entity must not trigger a network lookup"


def test_archive_cik_resolves_registrant_for_alias_entity(monkeypatch):
    # XOM shape: the ticker maps to alias 2115436, which self-files nothing; every document lives
    # under registrant 34088 (or an agent, 1193125). The registrant is resolved by 10-K lookup.
    monkeypatch.setattr(sec_client, "_edgar_cik_by_ticker", lambda t: "0000034088")
    accns = ["0000034088-26-000085", "0001193125-26-291986", "0000034088-26-000078"]
    assert sec_client._archive_cik("XOM", "0002115436", accns) == "0000034088"


def test_archive_cik_falls_back_to_modal_prefix(monkeypatch):
    # If the 10-K lookup fails, use the most common accession prefix rather than the broken alias.
    monkeypatch.setattr(sec_client, "_edgar_cik_by_ticker", lambda t: None)
    accns = ["0000034088-26-1", "0000034088-26-2", "0001193125-26-3"]
    assert sec_client._archive_cik("XOM", "0002115436", accns) == "34088"


def test_archive_cik_is_cached(monkeypatch):
    calls = []
    monkeypatch.setattr(sec_client, "_edgar_cik_by_ticker",
                        lambda t: calls.append(t) or "0000034088")
    accns = ["0000034088-26-1", "0001193125-26-2"]
    sec_client._archive_cik("XOM", "0002115436", accns)
    sec_client._archive_cik("XOM", "0002115436", accns)
    assert calls == ["XOM"], "the registrant must be resolved once, then served from cache"


def test_archive_cik_unchanged_when_no_accessions():
    # Nothing to judge by -> leave the mapped CIK untouched rather than guess.
    assert sec_client._archive_cik("XOM", "0002115436", []) == "0002115436"


# --- comps drivers: provenance + tag-fallback extraction (offline, synthetic facts) ---

def _facts(**concepts):
    return {"us-gaap": {tag: {"units": {"USD": pts}} for tag, pts in concepts.items()}}


def test_filing_index_url_uses_accession_prefix_as_cik():
    # The accession's first 10 digits are the archive CIK, so the URL is right even when the
    # ticker's mapped CIK differs (the XOM alias case).
    url = sec_client._filing_index_url("0000320193-25-000079")
    assert url == "https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/"
    assert sec_client._filing_index_url(None) is None
    assert sec_client._filing_index_url("not-an-accession") is None


def test_prov_carries_filing_metadata():
    p = {"val": 1, "end": "2024-12-31", "form": "10-K", "fy": 2024, "fp": "FY",
         "accn": "0000320193-25-000079"}
    prov = sec_client._prov(p, "OperatingIncomeLoss")
    assert prov["tag"] == "OperatingIncomeLoss"
    assert prov["form"] == "10-K" and prov["fy"] == 2024 and prov["fp"] == "FY"
    assert prov["url"].endswith("/000032019325000079/")
    assert sec_client._prov(None, "X") is None


def test_pick_flow_takes_latest_annual_with_provenance():
    facts = _facts(OperatingIncomeLoss=[
        {"start": "2023-01-01", "end": "2023-12-31", "val": 900, "form": "10-K",
         "fy": 2023, "fp": "FY", "accn": "0000320193-24-000001"},
        {"start": "2024-01-01", "end": "2024-12-31", "val": 1000, "form": "10-K",
         "fy": 2024, "fp": "FY", "accn": "0000320193-25-000079"},
    ])
    val, prov = sec_client._pick(facts, ("OperatingIncomeLoss",), instant=False)
    assert val == 1000 and prov["fy"] == 2024


def test_pick_instant_takes_latest_balance_sheet_value():
    facts = _facts(CashAndCashEquivalentsAtCarryingValue=[
        {"end": "2023-12-31", "val": 400, "form": "10-K", "accn": "0000320193-24-000001"},
        {"end": "2024-12-31", "val": 500, "form": "10-K", "accn": "0000320193-25-000079"},
    ])
    val, prov = sec_client._pick(facts, sec_client._CASH_TAGS, instant=True)
    assert val == 500 and prov["tag"] == "CashAndCashEquivalentsAtCarryingValue"


def test_pick_falls_back_to_next_tag_when_first_is_empty():
    facts = _facts(DepreciationAndAmortization=[
        {"start": "2024-01-01", "end": "2024-12-31", "val": 120, "form": "10-K",
         "fy": 2024, "fp": "FY", "accn": "0000320193-25-000079"},
    ])
    # The first two D&A tags have no data here; the third resolves.
    val, prov = sec_client._pick(facts, sec_client._DA_TAGS, instant=False)
    assert val == 120 and prov["tag"] == "DepreciationAndAmortization"


def test_pick_returns_none_when_no_tag_has_data():
    val, prov = sec_client._pick(_facts(), sec_client._OPINC_TAGS, instant=False)
    assert val is None and prov is None


# --- provenance completeness and the annual/quarterly basis -------------------------------
#
# A ratio layer divides one driver by another, so an untraceable denominator or a mismatched
# period is not cosmetic. These pin both.

def _pt(val, start=None, end="2025-12-31", fy=2025, fp="FY", accn="0000320193-25-000079"):
    p = {"val": val, "end": end, "fy": fy, "fp": fp, "accn": accn, "form": "10-K",
         "filed": end}
    if start:
        p["start"] = start
    return p


def test_a_flow_driver_says_it_is_annual():
    facts = _facts(OperatingIncomeLoss=[_pt(1000, start="2025-01-01")])
    _val, prov = sec_client._pick(facts, ("OperatingIncomeLoss",), instant=False)
    assert prov["basis"] == "annual"


def test_a_flow_driver_that_falls_back_to_a_quarter_says_so():
    """The fallback is rare among large filers but silent, and pairing a quarterly operating
    income with an annual revenue understates a margin roughly fourfold."""
    facts = _facts(OperatingIncomeLoss=[
        _pt(250, start="2025-07-01", end="2025-09-30", fp="Q3")])
    val, prov = sec_client._pick(facts, ("OperatingIncomeLoss",), instant=False)
    assert val == 250
    assert prov["basis"] == "quarterly", "a single quarter must not pass as a year"


def test_a_balance_sheet_driver_is_marked_instant():
    facts = _facts(CashAndCashEquivalentsAtCarryingValue=[_pt(500)])
    _val, prov = sec_client._pick(facts, sec_client._CASH_TAGS, instant=True)
    assert prov["basis"] == "instant"


def test_pick_can_read_a_non_usd_unit():
    """Share counts are in `shares`, not USD -- provenance for them needs the unit passed."""
    facts = {"us-gaap": {"CommonStockSharesOutstanding": {"units": {"shares": [_pt(1_000)]}}}}
    val, prov = sec_client._pick(facts, sec_client._SHARE_TAGS, instant=True, unit="shares")
    assert val == 1_000 and prov["tag"] == "CommonStockSharesOutstanding"


def test_derived_provenance_names_its_inputs_instead_of_a_filing_line():
    prov = sec_client._derived_prov(("operatingIncome", "da"), "operating income + D&A")
    assert prov["derived"] == "operating income + D&A"
    assert prov["from"] == ["operatingIncome", "da"]
    assert "tag" not in prov, "a computed figure must not claim a filing line"


# --- _pick: freshest wins, and abandoned concepts are dropped -------------------------------
#
# Both defects below were found by probing real filers while wiring the income statement into the
# modelling agent, not by review, and neither showed as an error -- each produced a plausible
# number of the right order of magnitude sitting beside current figures.

def _annual_pt(val, year, tag_end="12-31"):
    return _pt(val, start=f"{year}-01-01", end=f"{year}-{tag_end}", fy=year)


def _rev_anchor(latest_year):
    """Revenue is the yardstick _latest_end measures staleness against."""
    return [_annual_pt(1_000, y) for y in range(latest_year - 3, latest_year + 1)]


def test_pick_takes_the_freshest_tag_not_the_first_one_listed():
    """Microsoft reported CostOfRevenue through FY2017 and CostOfGoodsAndServicesSold since. A
    first-match loop returned the FY2017 figure beside FY2025 revenue -- gross margin 28% too
    high, and nothing in the payload said the two were eight years apart."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        CostOfRevenue=[_annual_pt(34_261, 2017)],
        CostOfGoodsAndServicesSold=[_annual_pt(87_831, 2025)],
    )
    val, prov = sec_client._pick(facts, sec_client._COGS_TAGS, instant=False)
    assert val == 87_831
    assert prov["tag"] == "CostOfGoodsAndServicesSold"


def test_tag_order_still_decides_between_tags_of_the_same_vintage():
    """Freshness outranks tag order; it does not replace it. Where a filer reports both concepts
    for the SAME period, the tuple's preference is what the tuple was written to express."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        CostOfRevenue=[_annual_pt(500, 2025)],
        CostOfGoodsAndServicesSold=[_annual_pt(900, 2025)],
    )
    val, prov = sec_client._pick(facts, sec_client._COGS_TAGS, instant=False)
    assert val == 500, "CostOfRevenue is listed first and is equally current"
    assert prov["tag"] == "CostOfRevenue"


def test_an_annual_figure_outranks_a_more_recent_quarter():
    """A quarter is not a better answer for being newer -- pairing it with annual revenue is the
    fourfold-margin error the basis flag exists to warn about. Prefer the year, and say so."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        CostOfRevenue=[_annual_pt(4_000, 2024)],
        CostOfGoodsAndServicesSold=[_pt(1_100, start="2025-07-01", end="2025-09-30", fp="Q3")],
    )
    val, prov = sec_client._pick(facts, sec_client._COGS_TAGS, instant=False)
    assert val == 4_000
    assert prov["basis"] == "annual"


def test_an_abandoned_concept_is_dropped_rather_than_served():
    """Caterpillar tagged GrossProfit only QUARTERLY and stopped in 2020, so the quarterly
    fallback offered a Q4-2020 figure beside FY2025 revenue: a 4% gross margin against a real
    ~34%. Exxon's InventoryNet stopped in 2012. Absent is the honest answer -- a missing driver
    becomes a question, and a stale number is a guess wearing a citation."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        GrossProfit=[_pt(2_786, start="2020-10-01", end="2020-12-31", fy=2020, fp="Q4")],
    )
    val, prov = sec_client._pick(facts, ("GrossProfit",), instant=False)
    assert val is None and prov is None


def test_a_merely_lagging_figure_is_still_served():
    """The target is abandoned data, not lagging data. A full year plus filing lag must survive,
    or every filer loses its annual drivers for the months before the next 10-K."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        GrossProfit=[_annual_pt(5_200, 2024)],
    )
    val, _ = sec_client._pick(facts, ("GrossProfit",), instant=False)
    assert val == 5_200


def test_staleness_has_a_yardstick_even_when_revenue_tags_do_not_match():
    """A guard that quietly stops guarding is worse than no guard: the payload looks identically
    trustworthy either way. Assets is the backstop anchor."""
    facts = _facts(
        Assets=[_pt(90_000, end="2025-12-31")],
        InventoryNet=[_pt(15_160, end="2012-06-30", fy=2012)],
    )
    assert sec_client._latest_end(facts) == "2025-12-31"
    val, _ = sec_client._pick(facts, ("InventoryNet",), instant=True)
    assert val is None, "the 2012 inventory must not be offered as current"
