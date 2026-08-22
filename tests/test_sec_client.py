"""Tests for server/sec_client.py archive-URL resolution.

Offline: _edgar_cik_by_ticker (the only network call these exercise) is monkeypatched, so no
request touches EDGAR. Covers the archive-CIK resolver that fixes the XOM 404 -- a ticker whose
company_tickers.json CIK is an alias entity that owns no /Archives folder.
"""

from datetime import date, timedelta

import pytest

from server import config, sec_client


@pytest.fixture(autouse=True)
def _clear_archive_cache():
    sec_client._ARCHIVE_CIK.clear()
    yield
    sec_client._ARCHIVE_CIK.clear()


# --- available(): the credential gate docs/plans/SECRETS-REMEDIATION-PLAN.md's T2 added ------
#
# Pinned on the LOGIC via monkeypatch rather than on the ambient environment: a version of this
# that asserted `config.SEC_USER_AGENT == ""` broke for anyone who actually exported
# ZLCG_SEC_USER_AGENT, which is exactly what .env.example and RUNBOOK.md now tell people to do.

def test_available_requires_a_contact(monkeypatch):
    monkeypatch.setattr(config, "SEC_USER_AGENT", "")
    assert sec_client.available() is False
    monkeypatch.setattr(config, "SEC_USER_AGENT", "Sample Co admin@sample.com")
    assert sec_client.available() is True


def test_get_makes_no_request_without_a_contact(monkeypatch):
    """The central fix: every one of _get's 14 callers is covered by this one guard rather than
    each fetcher remembering to check first. A future refactor that drops this line would not be
    caught by any other test here -- they all monkeypatch _edgar_cik_by_ticker or test pure
    parsers, never _get itself."""
    monkeypatch.setattr(config, "SEC_USER_AGENT", "")
    called = []
    monkeypatch.setattr(sec_client._session, "get", lambda *a, **k: called.append(1))
    assert sec_client._get("https://data.sec.gov/x") is None
    assert not called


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


# --- segment scraping: report selection and the two-measure parser ---------------------------

def test_the_subject_is_scored_not_the_whole_report_name():
    """Filers name an R-file "<NOTE> - <table> (Details)". Scoring the whole string read a
    geography table as a segment table on the strength of its note prefix."""
    assert sec_client._seg_subject(
        "Business Segments and Geographic Information - Schedule of Geographical Information "
        "(Details)") == "Schedule of Geographical Information"
    assert sec_client._seg_subject("Segment information (Details)") == "Segment information"
    # A short tail is a suffix, not a table name -- fall back rather than score a fragment.
    assert sec_client._seg_subject("Segment Information - Detail") == "Segment Information - Detail"


def test_a_geography_table_is_rejected_despite_segment_in_its_prefix():
    subject = sec_client._seg_subject(
        "Business Segments and Geographic Information - Schedule of Geographical Information "
        "(Details)")
    assert sec_client._SEG_REJECT_RE.search(subject)


def test_disaggregated_revenue_no_longer_outscores_a_segment_table():
    """It used to score highest, and was the single biggest cause of the wrong table: a revenue
    disaggregation splits revenue by product or geography, which is not a segment."""
    def score(name):
        s = sec_client._seg_subject(name)
        if sec_client._SEG_REJECT_RE.search(s):
            return -1
        return next((v for pat, v in sec_client._SEG_SCORE if pat.search(s)), 0)

    assert score("SEGMENT FINANCIAL DATA - Schedule of Segment Information (Details)") > \
        score("Segment information - Disaggregation of revenue (Details)")
    assert score("OPERATING SEGMENTS - Information about Operating Segments (Details)") > \
        score("REVENUE RECOGNITION - Schedule of Disaggregated Revenue (Details)")


def _seg_html(*rows, scale="$ in Millions"):
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><tr><td>Segment Results (Details) {scale}</td></tr>{body}</table>"


def test_the_parser_collects_segment_profit_not_only_revenue():
    """It used to clear the current segment on the first revenue-ish row, so profit -- the figure
    a sum-of-the-parts values on -- could never be reached, whichever table was chosen."""
    html = _seg_html(
        ["Beauty"],
        ["Net sales", "14,964", "14,000"],
        ["Operating income (loss)", "3,454", "3,200"],
        ["Grooming"],
        ["Net sales", "6,662", "6,500"],
        ["Operating income (loss)", "1,952", "1,900"],
    )
    out = sec_client._parse_segment_table(html)
    by = {r["segment"]: r for r in out["rows"]}
    assert set(by) == {"Beauty", "Grooming"}
    assert by["Beauty"]["values"][0] == 14_964e6
    assert by["Beauty"]["profit"][0] == 3_454e6
    assert by["Grooming"]["profit"][0] == 1_952e6


def test_an_aggregate_heading_clears_the_segment_rather_than_becoming_one():
    """3M stacks "Operating Segments" then "Business Segment Information" before the real
    members. Letting a heading win filed the consolidated totals under its name; worse, without
    clearing, those totals would be misattributed to whichever real segment came before."""
    html = _seg_html(
        ["Safety and Industrial"],
        ["Net sales", "10,000"],
        ["Operating income (loss)", "2,000"],
        ["Operating Segments"],
        ["Business Segment Information"],
        ["Net sales", "24,948"],
        ["Operating income (loss)", "4,629"],
    )
    out = sec_client._parse_segment_table(html)
    assert [r["segment"] for r in out["rows"]] == ["Safety and Industrial"]
    assert out["rows"][0]["values"][0] == 10_000e6, "the consolidated total must not land here"


def test_eliminations_and_totals_are_dropped_but_corporate_is_kept():
    """A negative corporate overhead segment is real and dropping it overstates the company by
    exactly the cost it discloses -- the same reasoning the SOTP model applies."""
    html = _seg_html(
        ["North America"], ["Net sales", "19,579"], ["Operating income (loss)", "5,070"],
        ["Corporate and All Other"], ["Net sales", "30"], ["Operating income (loss)", "(545)"],
        ["Consolidation, Eliminations"], ["Net sales", "0"], ["Operating income (loss)", "0"],
        ["Total"], ["Net sales", "19,609"], ["Operating income (loss)", "4,525"],
    )
    names = [r["segment"] for r in sec_client._parse_segment_table(html)["rows"]]
    assert names == ["North America", "Corporate and All Other"]


def test_a_segment_with_no_revenue_row_is_not_emitted():
    """Half a segment is not a segment: a sum-of-the-parts needs something to apply a multiple
    to, and a profit-only row would silently value on a metric the caller did not choose."""
    html = _seg_html(["Ghost Division"], ["Operating income (loss)", "1,000"])
    assert sec_client._parse_segment_table(html)["rows"] == []


# --- the enterprise value bridge --------------------------------------------------------------
#
# Three defects, each of which put a number on the page a client could disprove from their own
# balance sheet. All three came from the same root cause: `_pick` ranked freshness above tag
# order, which is right when the alternates are SYNONYMS and wrong when they are different
# concepts, because then which tag is fresher is an accident of filing mechanics.

def test_a_concept_list_keeps_strict_tag_priority():
    """Cash equivalents must win over the tag that folds in RESTRICTED cash, even when the
    restricted variant was filed more recently. Restricted cash cannot be used to retire debt,
    so netting it against debt understates net debt and enterprise value."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        CashAndCashEquivalentsAtCarryingValue=[_pt(1_000, end="2025-12-31")],
        CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents=[
            _pt(1_400, end="2026-03-31")],
    )
    val, prov = sec_client._pick(facts, sec_client._CASH_TAGS, instant=True, synonyms=False)
    assert val == 1_000
    assert prov["tag"] == "CashAndCashEquivalentsAtCarryingValue"


def test_a_synonym_list_still_prefers_the_freshest_tag():
    """The other half. Turning ranking off everywhere would reintroduce the Microsoft
    cost-of-revenue bug, where a migrated tag served an eight-year-old figure."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        CostOfRevenue=[_annual_pt(34_261, 2017)],
        CostOfGoodsAndServicesSold=[_annual_pt(87_831, 2025)],
    )
    val, _ = sec_client._pick(facts, sec_client._COGS_TAGS, instant=False)
    assert val == 87_831


def test_long_term_debt_does_not_double_count_the_current_portion():
    """`LongTermDebt` is the TOTAL carrying amount INCLUDING current maturities, while
    `LongTermDebtNoncurrent` excludes them. Adding the current portion on top of the former
    counts it twice -- overstating debt, net debt, EV and every EV multiple."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        LongTermDebt=[_pt(5_000, end="2025-12-31")],
        LongTermDebtCurrent=[_pt(700, end="2025-12-31")],
        Assets=[_pt(20_000, end="2025-12-31")],
    )
    total, src = sec_client._assemble_debt(facts)
    assert total == 5_000
    assert src["tag"] == "LongTermDebt" and "NOT added on top" in src["note"]


def test_the_noncurrent_tag_still_adds_the_current_portion():
    """When the filer gives the noncurrent piece, the current maturities genuinely are extra."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        LongTermDebtNoncurrent=[_pt(5_000, end="2025-12-31")],
        LongTermDebtCurrent=[_pt(700, end="2025-12-31")],
    )
    total, src = sec_client._assemble_debt(facts)
    assert total == 5_700
    assert src["tag"] == "LongTermDebtNoncurrent"
    assert src["plus"]["tag"] == "LongTermDebtCurrent"


def test_a_lease_captioned_balance_sheet_produces_a_debt_figure_at_all():
    """The rails caption their balance sheet 'Long-term debt and capital lease obligations' and
    tag nothing else currently. Measured live before this: NSC and CSX returned NO total debt,
    so no enterprise value and n/m on every EV multiple, for two of the four names in a rail
    peer set. UNP had one, seven months stale."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        LongTermDebtAndCapitalLeaseObligations=[_pt(15_967, end="2026-06-30")],
        LongTermDebtAndCapitalLeaseObligationsCurrent=[_pt(649, end="2026-06-30")],
        Assets=[_pt(45_000, end="2026-06-30")],
    )
    total, src = sec_client._assemble_debt(facts)
    assert total == 16_616
    assert src["tag"] == "LongTermDebtAndCapitalLeaseObligations"
    assert src["plus"]["tag"] == "LongTermDebtAndCapitalLeaseObligationsCurrent"


def test_the_current_portion_must_be_as_at_the_same_balance_sheet_date():
    """AT&T tags its June noncurrent balance beside a DECEMBER current-maturities line. Summing
    the two would be a total as at no date at all -- so the current portion is picked at the
    long-term balance's own date, which for AT&T means DebtCurrent rather than the stale
    lease-captioned tag."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        LongTermDebtAndCapitalLeaseObligations=[_pt(134_631, end="2026-06-30")],
        LongTermDebtAndCapitalLeaseObligationsCurrent=[_pt(9_011, end="2025-12-31")],
        DebtCurrent=[_pt(9_323, end="2026-06-30")],
        Assets=[_pt(400_000, end="2026-06-30")],
    )
    total, src = sec_client._assemble_debt(facts)
    assert total == 143_954
    assert src["plus"]["tag"] == "DebtCurrent" and src["plus"]["end"] == "2026-06-30"


def test_an_unmatched_current_portion_is_left_out_and_said_so():
    """Understating debt is bad; a total struck across two balance sheets is worse, because it
    is not a figure the filing supports at all. The note carries the omission."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        LongTermDebtNoncurrent=[_pt(5_000, end="2026-06-30")],
        LongTermDebtCurrent=[_pt(700, end="2025-12-31")],
        Assets=[_pt(20_000, end="2026-06-30")],
    )
    total, src = sec_client._assemble_debt(facts)
    assert total == 5_000
    assert "plus" not in src
    assert "noncurrent balance only" in src["note"] and "2025-12-31" in src["note"]


def test_the_fresher_of_the_combined_tag_and_the_two_halves_wins():
    """NSC tags a single-line total only at its fiscal year end while both halves are current to
    the last 10-Q. Taking the combined tag first put a seven-month-stale total beside a live
    share price."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        DebtAndCapitalLeaseObligations=[_pt(17_087, end="2025-12-31")],
        LongTermDebtAndCapitalLeaseObligations=[_pt(15_967, end="2026-06-30")],
        LongTermDebtAndCapitalLeaseObligationsCurrent=[_pt(649, end="2026-06-30")],
        Assets=[_pt(45_000, end="2026-06-30")],
    )
    total, src = sec_client._assemble_debt(facts)
    assert total == 16_616 and src["end"] == "2026-06-30"


def test_a_single_line_total_is_preferred_when_it_is_the_current_one():
    """CSX reports DebtAndCapitalLeaseObligations at the same date as the two halves, and it
    equals their sum to the million -- one traceable line beats two."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        DebtAndCapitalLeaseObligations=[_pt(18_864, end="2026-06-30")],
        LongTermDebtAndCapitalLeaseObligations=[_pt(17_162, end="2026-06-30")],
        LongTermDebtAndCapitalLeaseObligationsCurrent=[_pt(1_702, end="2026-06-30")],
        Assets=[_pt(45_000, end="2026-06-30")],
    )
    total, src = sec_client._assemble_debt(facts)
    assert total == 18_864 and src["tag"] == "DebtAndCapitalLeaseObligations"


def test_no_recent_debt_tag_means_no_debt_figure_rather_than_an_old_one():
    """A bank whose only debt tag stopped in 2014 gets n/m, not a decade-old balance netted
    against a live market cap."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        LongTermDebt=[_pt(269_929, end="2014-06-30", fy=2014)],
        Assets=[_pt(4_000_000, end="2026-06-30")],
    )
    assert sec_client._assemble_debt(facts) == (None, None)


def test_short_term_investments_are_netted_alongside_cash():
    """Every large-cap tech, pharma and insurer parks most of its liquidity in marketable
    securities. Leaving them out overstated enterprise value by the whole balance -- on a real
    probe that was 46bn for Microsoft and 187bn for Alphabet."""
    facts = _facts(
        Revenues=_rev_anchor(2025),
        CashAndCashEquivalentsAtCarryingValue=[_pt(1_000, end="2025-12-31")],
        MarketableSecuritiesCurrent=[_pt(4_000, end="2025-12-31")],
    )
    cash, _ = sec_client._pick(facts, sec_client._CASH_TAGS, instant=True, synonyms=False)
    sti, _ = sec_client._pick(facts, sec_client._STI_TAGS, instant=True)
    assert cash + sti == 5_000


# --- trailing twelve months -------------------------------------------------------------------
#
# The single biggest credibility problem the engine had. Every income driver was the last
# completed FISCAL YEAR, so on 26 July a December filer was quoted on figures seven months stale
# and a June filer on thirteen -- both against a live share price and a current-quarter balance
# sheet. And `epsTTM` claimed to be trailing while returning the latest annual figure, which for
# a 10-K filer is always.

def _q(val, year, q, fy=None):
    """One fiscal quarter, on calendar quarter boundaries."""
    bounds = {1: ("01-01", "03-31"), 2: ("04-01", "06-30"),
              3: ("07-01", "09-30"), 4: ("10-01", "12-31")}
    start, end = bounds[q]
    return _pt(val, start=f"{year}-{start}", end=f"{year}-{end}", fy=fy or year, fp=f"Q{q}")


def test_ltm_sums_the_last_four_reported_quarters():
    points = [_q(100, 2025, 1), _q(110, 2025, 2), _q(120, 2025, 3), _q(130, 2025, 4),
              _q(140, 2026, 1), _q(150, 2026, 2)]
    assert sec_client._ltm(points) == (120 + 130 + 140 + 150, "2026-06-30")


def test_ltm_derives_the_missing_q4_from_the_fiscal_year():
    """Filers do not tag a standalone Q4 -- they tag the full year. Without deriving it, a
    December filer has a hole every fourth quarter and LTM can never be built for it."""
    points = [_q(100, 2025, 1), _q(110, 2025, 2), _q(120, 2025, 3),
              _annual_pt(460, 2025),                       # Q4 = 460 - 330 = 130
              _q(140, 2026, 1), _q(150, 2026, 2)]
    total, end = sec_client._ltm(points)
    assert total == 130 + 140 + 150 + 120
    assert end == "2026-06-30"


def test_ltm_is_none_rather_than_a_guess_when_the_quarters_do_not_line_up():
    """A caller that cannot have LTM should fall back to the fiscal year and SAY so, not be
    handed a number assembled across a gap."""
    assert sec_client._ltm([_q(100, 2025, 1), _q(110, 2025, 2)]) is None
    gapped = [_q(100, 2023, 1), _q(110, 2023, 2), _q(120, 2025, 3), _q(130, 2025, 4)]
    assert sec_client._ltm(gapped) is None


def test_a_flow_driver_reports_the_basis_it_was_built_on():
    """'Revenue' on a stale fiscal year and 'revenue' on a trailing twelve months are different
    claims, and a reader cannot tell them apart from the number."""
    facts = _facts(Revenues=[_q(100, 2025, 1), _q(110, 2025, 2), _q(120, 2025, 3),
                             _annual_pt(460, 2025), _q(140, 2026, 1), _q(150, 2026, 2)])
    val, prov = sec_client._pick_ltm(facts, sec_client._REV_TAGS)
    assert val == 540
    assert prov["basis"] == "ltm"
    assert prov["end"] == "2026-06-30"


def test_a_flow_driver_falls_back_to_the_year_and_says_so():
    facts = _facts(Revenues=[_annual_pt(460, 2025)])
    val, prov = sec_client._pick_ltm(facts, sec_client._REV_TAGS)
    assert val == 460
    assert prov["basis"] == "annual"


# --- LTM from year-to-date ----------------------------------------------------------------

def _ytd(val, start, end, form="10-Q", fy=2026):
    return {"val": val, "start": start, "end": end, "fy": fy, "fp": "Q2",
            "accn": "0000702165-26-000010", "form": form, "filed": end}


def test_ltm_is_built_from_year_to_date_when_the_filer_tags_no_discrete_quarters():
    """A large minority of filers report cash-flow lines ONLY cumulatively. Norfolk Southern is
    one: D&A comes as 3, 6 and 9-month year-to-date figures and never as a standalone quarter, so
    quarter-stitching found two points where it needs four and gave up. NSC therefore had no D&A,
    no EBITDA and n/m EV/EBITDA in a rail peer set -- the one multiple that set is read on."""
    points = [
        _ytd(692, "2025-01-01", "2025-06-30"),
        _ytd(1_393, "2025-01-01", "2025-12-31", form="10-K", fy=2025),
        _ytd(352, "2026-01-01", "2026-03-31"),
        _ytd(710, "2026-01-01", "2026-06-30"),
    ]
    assert sec_client._ltm(points) == (1_411, "2026-06-30")


def test_the_two_ltm_constructions_agree_where_both_are_available():
    """CSX tags discrete quarters as well as cumulative ones, and both roads reach 1,654. That
    is what makes the year-to-date path a second route to the same figure rather than a looser
    approximation of it."""
    points = [
        _ytd(1_276, "2025-01-01", "2025-09-30"), _ytd(424, "2025-07-01", "2025-09-30"),
        _ytd(1_680, "2025-01-01", "2025-12-31", form="10-K", fy=2025),
        _ytd(415, "2026-01-01", "2026-03-31"),
        _ytd(826, "2026-01-01", "2026-06-30"), _ytd(411, "2026-04-01", "2026-06-30"),
        _ytd(852, "2025-01-01", "2025-06-30"), _ytd(427, "2025-04-01", "2025-06-30"),
        _ytd(425, "2025-01-01", "2025-03-31"),
    ]
    assert sec_client._ltm(points) == (1_654, "2026-06-30")
    assert sec_client._ltm_from_ytd(points) == (1_654, "2026-06-30")


def test_the_year_to_date_path_refuses_a_stretch_it_cannot_match():
    """No prior-year comparative of the same length means no LTM -- rather than a fiscal year
    plus a half year, which would be eighteen months of earnings labelled twelve."""
    points = [
        _ytd(1_393, "2025-01-01", "2025-12-31", form="10-K", fy=2025),
        _ytd(710, "2026-01-01", "2026-06-30"),
    ]
    assert sec_client._ltm_from_ytd(points) is None


def test_a_full_year_is_not_treated_as_a_year_to_date():
    """Otherwise the newest fiscal year would be added to itself and netted against the one
    before, which is a number no filing supports."""
    points = [
        _ytd(1_353, "2024-01-01", "2024-12-31", form="10-K", fy=2024),
        _ytd(1_393, "2025-01-01", "2025-12-31", form="10-K", fy=2025),
    ]
    assert sec_client._ltm_from_ytd(points) is None


# --- the basis a flow figure is served on: MEASURED, not asserted --------------------------
#
# `rev`, `netIncome` and `eps` come from `_latest_flow`, whose second arm accepts a point of ANY
# duration -- and all three carried a hardcoded `basis: "quarterly"`. An annual-only filer was
# therefore served its FISCAL YEAR under a quarterly label, in the same dict where `revAnnual`,
# read off the same points through `_flow_prov`, correctly said annual.
#
# This is the same defect `_pick` was fixed for (the Caterpillar note above: a wrong basis giving
# a 4% gross margin against a real ~34%); the fix never reached `_latest_flow`. It stayed latent
# only because nothing rendered the field -- the readiness register's A1/I5 render it, which turns
# a wrong label in a payload into a wrong period on the screen.

def test_flow_basis_measures_the_period_from_the_points_own_dates():
    assert sec_client._flow_basis(_pt(1, start="2025-01-01", end="2025-12-31")) == "annual"
    assert sec_client._flow_basis(_pt(1, start="2025-10-01", end="2025-12-31")) == "quarterly"


def test_flow_basis_says_nothing_rather_than_guessing_at_an_interim():
    """A six-month interim, a 39-week year-to-date figure and a point with no start date are all
    "we cannot tell from this". None is the honest answer and the one the consumers already
    handle: `_prov` omits the key entirely, `templates._prov_note` labels only annual and
    quarterly, and `_BASIS_LABELS` falls back to a neutral "period to". Naming the commonest
    guess instead is what put a quarterly label on a fiscal year."""
    assert sec_client._flow_basis(_pt(1, start="2025-01-01", end="2025-06-30")) is None
    assert sec_client._flow_basis(_pt(1, start="2025-01-01", end="2025-09-30")) is None
    assert sec_client._flow_basis(_pt(1, end="2025-12-31")) is None
    assert sec_client._flow_basis(None) is None


def _fy_series(vals, *, form="20-F"):
    """Annual points, newest last, anchored on TODAY rather than on a fixed year.

    `_pick` and `fetch_company_facts` drop anything more than _ABSOLUTE_STALE_MONTHS behind the
    calendar, so a fixture pinned to a literal year passes today and fails in 2029 for a reason
    that has nothing to do with what it tests."""
    latest = date.today() - timedelta(days=150)
    out = []
    for i, val in enumerate(reversed(vals)):
        end = latest - timedelta(days=365 * i)
        start = end - timedelta(days=364)
        out.append({"val": val, "start": start.isoformat(), "end": end.isoformat(),
                    "fy": end.year, "fp": "FY", "form": form, "filed": end.isoformat(),
                    "accn": "0000320193-26-000079"})
    out.reverse()
    return out


def _quarter_series(vals):
    """Discrete quarters, newest last, likewise anchored on today."""
    latest = date.today() - timedelta(days=60)
    out = []
    for i, val in enumerate(reversed(vals)):
        end = latest - timedelta(days=91 * i)
        start = end - timedelta(days=90)
        out.append({"val": val, "start": start.isoformat(), "end": end.isoformat(),
                    "fy": end.year, "fp": "Q3", "form": "10-Q", "filed": end.isoformat(),
                    "accn": "0000320193-26-000080"})
    out.reverse()
    return out


def _drive_facts(monkeypatch, concepts):
    """Drive the real fetch_company_facts with one companyfacts document and no network.

    The whole payload assembly is the thing under test here: the provenance block and the value
    block are built from the same points a few hundred lines apart, and the bug was that they
    disagreed. A unit test on `_flow_basis` alone would not have caught that."""
    payload = {"facts": {"us-gaap": concepts}}
    monkeypatch.setattr(sec_client, "_cik", lambda t: "0000320193")
    monkeypatch.setattr(sec_client, "_get",
                        lambda url, json=True: payload if "companyfacts" in url else None)
    return sec_client.fetch_company_facts("TEST")


def test_an_annual_only_filers_headline_figures_are_not_labelled_quarterly(monkeypatch):
    """A 20-F filer tags one 365-day EPS point and no quarters at all, so `_latest_flow` returns
    the fiscal year. Served with `basis: "quarterly"`, that is a false statement about the period
    -- and the payload contradicted itself, because `revAnnual` off the same points said annual."""
    facts = _drive_facts(monkeypatch, {
        "Revenues": {"units": {"USD": _fy_series([900e9, 1_000e9, 1_100e9])}},
        "EarningsPerShareDiluted": {"units": {"USD/shares": _fy_series([7.10, 7.90, 8.71])}},
    })
    assert facts["eps"] == 8.71
    assert facts["sources"]["eps"]["basis"] == "annual"
    assert facts["sources"]["rev"]["basis"] == "annual"
    # Two entries built from the SAME points, a few hundred lines apart, must not disagree.
    assert facts["sources"]["rev"]["basis"] == facts["sources"]["revAnnual"]["basis"]


def test_a_quarterly_filers_headline_figures_still_say_quarterly(monkeypatch):
    """The positive control. Without it, a `_flow_basis` that returned None for everything would
    satisfy the test above -- and the panel would simply stop labelling anything."""
    facts = _drive_facts(monkeypatch, {
        "Revenues": {"units": {"USD": _fy_series([1_000e9], form="10-K")
                               + _quarter_series([260e9, 270e9, 280e9])}},
        "EarningsPerShareDiluted": {"units": {"USD/shares": _quarter_series([2.10, 1.95, 2.02])}},
    })
    assert facts["eps"] == 2.02
    assert facts["sources"]["eps"]["basis"] == "quarterly"
    assert facts["sources"]["rev"]["basis"] == "quarterly"


def test_an_unknown_basis_does_not_inherit_the_full_year_preference():
    """`_pick` ranks an annual point above a quarter regardless of freshness, and that preference
    was written as `basis != "quarterly"` -- true for anything that is not a quarter. The moment
    an interim could report an unknown basis, a stale six-month figure would have inherited the
    full-year preference and outranked a current quarter from another tag. `== "annual"` says what
    was always meant, and is identical on the two paths that existed before."""
    facts = {"us-gaap": {
        # First in the tuple, so tag order favours it too -- only freshness can break the tie.
        "Revenues": {"units": {"USD": [_pt(500, start="2026-01-01", end="2026-06-30",
                                           fy=2026, fp="Q2")]}},
        "SalesRevenueNet": {"units": {"USD": [_pt(300, start="2026-07-01", end="2026-09-30",
                                                 fy=2026, fp="Q3")]}},
    }}
    val, prov = sec_client._pick(facts, ("Revenues", "SalesRevenueNet"), instant=False)
    assert (val, prov["basis"]) == (300, "quarterly"), "the fresher quarter must win"


# --- epsTTM: the trailing figure and the annual fallback are different claims --------------
#
# `_eps_ttm` falls back to the latest annual EPS when the quarters cannot support an LTM, and used
# to return a bare float -- so both paths were served as `epsTTM` under one prose provenance that
# merely mentioned a fallback existed. 8.42 trailing to 2026-09-30 and 7.90 (a fiscal year, nine
# months stale beside a Q3 `eps` of 2.02) came out byte-identical. `_ltm` computes the period end
# and it was thrown away.

_TTM_EPS_POINTS = [
    {"val": 7.90, "start": "2025-01-01", "end": "2025-12-31", "fy": 2025, "fp": "FY",
     "form": "10-K", "filed": "2026-02-01", "accn": "0000320193-26-000001"},
    {"val": 1.80, "start": "2025-01-01", "end": "2025-03-31", "fy": 2025, "fp": "Q1",
     "form": "10-Q", "filed": "2025-04-30", "accn": "0000320193-25-000002"},
    {"val": 3.60, "start": "2025-01-01", "end": "2025-06-30", "fy": 2025, "fp": "Q2",
     "form": "10-Q", "filed": "2025-07-30", "accn": "0000320193-25-000003"},
    {"val": 5.55, "start": "2025-01-01", "end": "2025-09-30", "fy": 2025, "fp": "Q3",
     "form": "10-Q", "filed": "2025-10-30", "accn": "0000320193-25-000004"},
    {"val": 2.10, "start": "2026-01-01", "end": "2026-03-31", "fy": 2026, "fp": "Q1",
     "form": "10-Q", "filed": "2026-04-30", "accn": "0000320193-26-000005"},
    {"val": 4.05, "start": "2026-01-01", "end": "2026-06-30", "fy": 2026, "fp": "Q2",
     "form": "10-Q", "filed": "2026-07-30", "accn": "0000320193-26-000006"},
    {"val": 6.07, "start": "2026-01-01", "end": "2026-09-30", "fy": 2026, "fp": "Q3",
     "form": "10-Q", "filed": "2026-10-30", "accn": "0000320193-26-000007"},
]


def test_a_trailing_eps_states_the_period_it_runs_to():
    val, prov = sec_client._eps_ttm(_TTM_EPS_POINTS, "EarningsPerShareDiluted")
    assert round(val, 2) == 8.42, "FY2025 plus this year to date less last year to date"
    assert prov["basis"] == "ltm"
    assert prov["end"] == "2026-09-30", "the end _ltm already computed, no longer discarded"


def test_an_eps_that_fell_back_to_a_fiscal_year_says_annual_and_cites_the_filing():
    """The fallback is not a derivation -- it is a line in a 10-K -- so it cites the accession it
    came from, and `annual` is what stops a consumer rendering a fiscal year under a TTM label."""
    annual_only = [p for p in _TTM_EPS_POINTS if p["form"] == "10-K"]
    val, prov = sec_client._eps_ttm(annual_only, "EarningsPerShareDiluted")
    assert val == 7.90
    assert prov["basis"] == "annual"
    assert prov["tag"] == "EarningsPerShareDiluted"
    assert prov["accn"] == "0000320193-26-000001"


def test_the_trailing_and_the_fallen_back_eps_are_told_apart():
    """The point of the whole change. Both are returned as `epsTTM`; before this, nothing in the
    payload distinguished them, so any label a panel put on the row was a guess."""
    _v1, trailing = sec_client._eps_ttm(_TTM_EPS_POINTS, "EarningsPerShareDiluted")
    _v2, fallen_back = sec_client._eps_ttm(
        [p for p in _TTM_EPS_POINTS if p["form"] == "10-K"], "EarningsPerShareDiluted")
    assert trailing["basis"] != fallen_back["basis"]
    # A figure summed here must not claim a filing line; one read from a filing must.
    assert "tag" not in trailing and trailing["from"] == ["eps"]
    assert "derived" not in fallen_back


def test_eps_ttm_returns_no_provenance_when_it_has_no_figure():
    assert sec_client._eps_ttm([]) == (None, None)
    assert sec_client._eps_ttm([{"val": None, "end": "2026-01-01"}]) == (None, None)


# --- Form 4 transaction codes: what a $0.00 price actually means ---------------------------
#
# `_parse_form4` had no tests at all, and the panel rendered `ad === "A" ? "Buy" : "Sell"` under a
# column headed Type. `ad` is the acquired/disposed flag, so a share GRANT read as an insider
# buying stock for free, shares withheld to cover tax on a vesting read as an insider selling --
# the most over-read signal on a Form 4 -- and a row whose code element is missing entirely fell
# into the else branch and was asserted to be a sale.
#
# The disambiguating field was already parsed and already in the payload. These pin the map that
# makes it usable, and the distinction the panel needs in order to suppress a zero HONESTLY:
# a zero where no consideration passes is the filing's complete answer, a zero on a purchase is
# an anomaly and must stay visible.

def _ownership_doc(*txs):
    """A minimal Form 4 primary document. Each tx is (code, ad, shares, price, date)."""
    rows = "".join(
        "<nonDerivativeTransaction>"
        f"<transactionDate><value>{d}</value></transactionDate>"
        f"<transactionCoding><transactionCode>{c}</transactionCode></transactionCoding>"
        "<transactionAmounts>"
        f"<transactionShares><value>{sh}</value></transactionShares>"
        f"<transactionPricePerShare><value>{pr}</value></transactionPricePerShare>"
        f"<transactionAcquiredDisposedCode><value>{ad}</value></transactionAcquiredDisposedCode>"
        "</transactionAmounts>"
        "</nonDerivativeTransaction>"
        for c, ad, sh, pr, d in txs)
    return ("<ownershipDocument><reportingOwner><reportingOwnerId>"
            "<rptOwnerName>DOE JANE</rptOwnerName>"
            "</reportingOwnerId></reportingOwner>"
            f"<nonDerivativeTable>{rows}</nonDerivativeTable></ownershipDocument>")


def test_a_zero_price_on_a_grant_is_attributable_rather_than_anomalous():
    rows = sec_client._parse_form4(
        _ownership_doc(("A", "A", "1000", "0.00", "2026-05-01")), "2026-05-02")
    assert len(rows) == 1
    row = rows[0]
    assert row["code"] == "A"
    assert row["label"] == "Grant, award or other acquisition"
    assert row["impliesPrice"] is False, "no consideration passes, so 0.00 is the whole answer"
    assert row["price"] == 0.0, "the zero is a fact in the filing and is still carried"
    assert row["ad"] == "A", "acquired -- which is why `ad` alone called this a Buy"


def test_a_purchase_says_a_price_was_paid():
    """The other half of the pair, and the reason this is a per-code boolean rather than a blanket
    rule: blanking every zero would hide the one case worth looking at."""
    rows = sec_client._parse_form4(_ownership_doc(("P", "A", "500", "191.20", "2026-05-01")), "")
    assert rows[0]["label"] == "Open-market or private purchase"
    assert rows[0]["impliesPrice"] is True


def test_shares_withheld_for_tax_are_not_a_sale():
    """`ad` is "D" here, so the panel called it a Sell. Shares withheld to cover tax on a vesting
    are not a decision to sell, and reading them as one is the classic Form 4 misread."""
    rows = sec_client._parse_form4(_ownership_doc(("F", "D", "312", "0.00", "2026-05-01")), "")
    assert rows[0]["ad"] == "D"
    assert rows[0]["label"] == "Shares withheld for tax or exercise price"
    assert rows[0]["impliesPrice"] is False


def test_a_gift_and_a_purchase_are_told_apart_though_both_are_acquisitions():
    """The whole point: `ad` is identical on these two rows. Only the code separates a gift
    received from stock bought, and the panel had nothing but `ad`."""
    rows = sec_client._parse_form4(
        _ownership_doc(("G", "A", "100", "0.00", "2026-05-01"),
                       ("P", "A", "100", "50.00", "2026-05-01")), "")
    assert [r["ad"] for r in rows] == ["A", "A"]
    assert [r["label"] for r in rows] == ["Bona fide gift", "Open-market or private purchase"]
    assert [r["impliesPrice"] for r in rows] == [False, True]


def test_an_unrecognised_code_gets_no_invented_reading():
    """`label: None`, the way `_8K_ITEMS.get` answers for an unmapped 8-K item, and `impliesPrice`
    None rather than a guess -- so nothing downstream can claim a direction or blank a price."""
    rows = sec_client._parse_form4(_ownership_doc(("Q", "D", "10", "1.00", "2026-05-01")), "")
    assert rows[0]["code"] == "Q"
    assert rows[0]["label"] is None
    assert rows[0]["impliesPrice"] is None


def test_a_missing_transaction_code_is_not_read_as_anything():
    """The parser defaults `code` and `ad` to empty strings when the elements are absent, and the
    old `ad === "A" ? "Buy" : "Sell"` sent that empty string to the else branch: an unknown
    transaction asserted as a sale, on a filing that said nothing of the kind."""
    xml = ("<ownershipDocument><nonDerivativeTable><nonDerivativeTransaction>"
           "<transactionAmounts><transactionShares><value>5</value></transactionShares>"
           "</transactionAmounts>"
           "</nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>")
    rows = sec_client._parse_form4(xml, "2026-05-02")
    assert rows[0]["code"] == "" and rows[0]["ad"] == ""
    assert rows[0]["label"] is None and rows[0]["impliesPrice"] is None
    assert rows[0]["price"] is None, "absent and zero are different things and must stay different"
    assert rows[0]["date"] == "2026-05-02", "falls back to the filing date"


def test_every_mapped_transaction_code_is_shaped_like_a_code():
    """Lookups are `.get(code)` against codes read out of XML, so a typo'd key would simply never
    match and its rows would silently render as unmapped."""
    for code, entry in sec_client._FORM4_CODES.items():
        assert len(code) == 1 and code.isupper(), code
        label, implies = entry
        assert label and label[0].isupper(), code
        assert implies in (True, False, None), code


# --- the provenance summary: counted, and honest about its denominator ---------------------
#
# The register's A3 wants "92% primary-sourced, 8% estimated" out of what the payload already
# carries. Two things make that harder than it sounds, and both are pinned here.
#
# `sources` drops falsy entries, so a percentage over `len(sources)` scores a filer that reports
# FEWER drivers higher than one that reports them all -- coverage read as traceability. And
# "estimated" is the wrong word: a derived figure here is arithmetic over reported ones that names
# its inputs, so the split is reported/derived and the count of what the filer does not report is
# reported separately rather than folded into either side.

def test_the_summary_counts_over_declared_fields_not_over_the_sources_dict():
    """The denominator that matters. A filer reporting two figures with provenance and twenty
    fields of nothing must not score the same as one reporting all twenty-two."""
    out = {"rev": 10.0, "netIncome": 2.0, "assets": None, "inventory": None,
           "asOf": "2026-09-30", "trend": [], "sources": {}, "restated": {}}
    sources = {"rev": {"tag": "Revenues", "basis": "quarterly", "end": "2026-09-30"},
               "netIncome": {"tag": "NetIncomeLoss", "basis": "quarterly"}}
    got = sec_client._provenance_summary(out, sources)
    assert got["figuresServed"] == 2
    assert got["reported"] == 2
    assert got["reportedPct"] == 100.0
    assert got["notReported"] == ["assets", "inventory"], "named, not silently dropped"


def test_a_derived_figure_is_counted_as_derived_and_never_as_estimated():
    out = {"rev": 10.0, "ebitda": 4.0, "asOf": None, "trend": [], "sources": {}, "restated": {}}
    sources = {"rev": {"tag": "Revenues"},
               "ebitda": {"derived": "operating income + D&A", "from": ["operatingIncome", "da"]}}
    got = sec_client._provenance_summary(out, sources)
    assert (got["reported"], got["derived"], got["figuresServed"]) == (1, 1, 2)
    assert got["reportedPct"] == 50.0
    assert "estimated" not in got, "nothing here is estimated, and the key must not exist"


def test_a_figure_served_with_no_provenance_is_reported_as_untraced():
    """"Present in the payload, absent from the audit trail" is the state this exists to surface,
    and it must not be quietly folded into either side of the reported/derived split."""
    out = {"rev": 10.0, "mystery": 3.0, "asOf": None, "trend": [], "sources": {}, "restated": {}}
    got = sec_client._provenance_summary(out, {"rev": {"tag": "Revenues"}})
    assert got["untraced"] == 1
    assert got["figuresServed"] == 2
    assert got["reportedPct"] == 50.0, "an untraced figure must dilute the score, not vanish"


def test_the_summary_says_which_fields_restatement_was_even_checked_for():
    """Restatement history is built for revenue and EPS only. An empty `restatedFigures` is
    therefore not a payload-wide all-clear, and the summary has to say so or it implies one."""
    out = {"rev": 10.0, "asOf": None, "trend": [], "sources": {},
           "restated": {"rev": [{"end": "2025-12-31"}], "eps": []}}
    got = sec_client._provenance_summary(out, {"rev": {"tag": "Revenues"}})
    assert got["restatementCheckedFor"] == ["eps", "rev"]
    assert got["restatedFigures"] == ["rev"]


def test_the_basis_count_is_separate_from_the_sourcing_count():
    """A figure can be read straight from a filing and still not identify the period it covers,
    so these are two different numbers and conflating them would overstate one of them."""
    out = {"rev": 10.0, "netIncome": 2.0, "asOf": None, "trend": [], "sources": {}, "restated": {}}
    sources = {"rev": {"tag": "Revenues", "basis": "quarterly"},
               "netIncome": {"tag": "NetIncomeLoss"}}
    got = sec_client._provenance_summary(out, sources)
    assert got["reported"] == 2
    assert got["basisStated"] == 1


def test_a_real_payload_traces_every_figure_it_serves(monkeypatch):
    """End to end, and the assertion that found three defects: `cashAndEquivalents`,
    `totalDebtPrior` and `cashPrior` were each served with no provenance entry -- two of them had
    a source computed at the call site and thrown away. Anything this fixture serves must trace."""
    facts = _drive_facts(monkeypatch, {
        "Revenues": {"units": {"USD": _fy_series([900e9, 1_000e9], form="10-K")
                               + _quarter_series([260e9, 270e9, 280e9])}},
        "NetIncomeLoss": {"units": {"USD": _quarter_series([60e9, 62e9, 64e9])}},
        "EarningsPerShareDiluted": {"units": {"USD/shares": _quarter_series([2.10, 1.95, 2.02])}},
        "Assets": {"units": {"USD": _quarter_series([300e9, 310e9, 320e9])}},
        "Liabilities": {"units": {"USD": _quarter_series([200e9, 205e9, 210e9])}},
        "StockholdersEquity": {"units": {"USD": _quarter_series([100e9, 105e9, 110e9])}},
        "CashAndCashEquivalentsAtCarryingValue": {
            "units": {"USD": _quarter_series([20e9, 22e9, 24e9])}},
    })
    prov = facts["provenance"]
    assert prov["untraced"] == 0, (
        "these figures are served with no provenance entry: "
        + ", ".join(sorted(k for k, v in facts.items()
                           if k not in sec_client._NON_FIGURE_KEYS
                           and isinstance(v, (int, float))
                           and k not in facts["sources"])))
    assert prov["reported"] >= 6
    assert prov["figuresServed"] == prov["reported"] + prov["derived"] + prov["untraced"]
    assert prov["reportedPct"] is not None


def test_an_empty_payload_carries_no_summary_to_argue_about(monkeypatch):
    """`fetch_company_facts` returns {} when it found nothing worth serving. A summary reading
    "0 of 0 figures, None%" on top of that would be a claim about nothing."""
    facts = _drive_facts(monkeypatch, {"Assets": {"units": {"USD": _quarter_series([1.0])}}})
    assert facts == {}
