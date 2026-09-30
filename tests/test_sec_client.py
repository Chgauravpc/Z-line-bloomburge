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


# --- _latest_flow: the basis is DETECTED, not asserted -------------------------------------
#
# This function had zero test coverage. Its two callers disagreed about what it returns: `_pick`
# inferred the basis from whether an annual point existed, while fetch_company_facts hardcoded
# `basis="quarterly"` for rev, netIncome and eps. So for any filer who tags no quarters -- a 20-F
# filer, say -- an ANNUAL point shipped labelled quarterly, in the same payload where `revAnnual`
# said `annual` off the same points. The dict contradicted itself.
#
# `_pick` had already been forced to fix this once: its own comment records a Caterpillar figure
# whose wrong basis produced "a 4% gross margin against a real ~34%". The fix never propagated.

def _flow_pt(val, start, end, form="10-Q", fp="Q2", fy=2026):
    return {"val": val, "start": start, "end": end, "form": form, "fp": fp, "fy": fy,
            "accn": "0001234567-26-000001", "filed": end}


def test_an_annual_only_filer_is_not_labelled_quarterly():
    """The headline case. A 20-F filer tags no quarters, so _latest_flow falls through to its
    second arm and returns a 365-day point -- which used to be labelled `quarterly` by the
    caller regardless."""
    points = [_flow_pt(7.90, "2024-04-01", "2025-03-31", form="20-F", fp="FY", fy=2024),
              _flow_pt(8.71, "2025-04-01", "2026-03-31", form="20-F", fp="FY", fy=2025)]
    point, basis = sec_client._latest_flow(points)
    assert point["val"] == 8.71
    assert basis == "annual"


def test_a_quarterly_filer_still_reads_quarterly():
    """The positive control. Without it, a detector that returned 'annual' for everything would
    pass the assertion above and silently relabel every 10-Q filer in the universe."""
    points = [_flow_pt(1.90, "2026-01-01", "2026-03-31"),
              _flow_pt(2.02, "2026-04-01", "2026-06-30")]
    point, basis = sec_client._latest_flow(points)
    assert point["val"] == 2.02
    assert basis == "quarterly"


def test_a_half_year_point_is_named_as_neither_rather_than_guessed():
    """Why the detection is three-way. A 6-K H1 figure is not a quarter, and calling it one
    claims it covers a quarter of the year it actually covers half of. There is no honest
    two-way answer here, so the honest answer is no answer."""
    points = [_flow_pt(4.10, "2025-01-01", "2025-06-30", form="6-K", fp="H1", fy=2025)]
    point, basis = sec_client._latest_flow(points)
    assert point is not None, "the FIGURE is still usable -- it is the LABEL that is unknown"
    assert basis is None


def test_an_unnameable_basis_produces_no_basis_key_at_all():
    """An absent basis is a question the renderer can ask; a wrong one is a claim it repeats.
    _prov already omits a falsy basis, so the honest-absence behaviour needs no new branch."""
    point, basis = sec_client._latest_flow(
        [_flow_pt(4.10, "2025-01-01", "2025-06-30", form="6-K", fp="H1", fy=2025)])
    prov = sec_client._prov(point, "EarningsPerShareDiluted", basis=basis)
    assert "basis" not in prov
    assert prov["tag"] == "EarningsPerShareDiluted", "the rest of the provenance still ships"


def test_no_points_at_all_is_not_an_error():
    assert sec_client._latest_flow([]) == (None, None)


def test_the_payload_cannot_disagree_with_itself_about_one_set_of_points():
    """The contradiction that made this a correctness bug rather than a cosmetic one: the same
    annual points reached `sources.eps` as 'quarterly' and `sources.revAnnual` as 'annual'."""
    annual = [_flow_pt(8.71, "2025-04-01", "2026-03-31", form="20-F", fp="FY", fy=2025)]
    _, flow_basis = sec_client._latest_flow(annual)
    assert flow_basis == "annual"
    assert sec_client._flow_basis(annual[0]) == "annual"


def test_pick_emits_no_basis_for_a_duration_it_cannot_name():
    """_pick's own sort key used `basis != "quarterly"` to prefer annual figures. With a third
    value that expression treats an unnameable duration as if it were annual, so the key now
    tests `== "annual"` instead -- identical while there were two values, correct now there are
    three. The reachable consequence is here: a lone half-year point keeps its VALUE and loses
    its false label."""
    facts = _facts(Revenues=[
        {"val": 180.0, "start": "2026-01-01", "end": "2026-06-30", "form": "6-K",
         "fy": 2026, "fp": "H1", "accn": "b", "filed": "2026-07-30"},
    ])
    val, prov = sec_client._pick(facts, ("Revenues",), instant=False, unit="USD")
    assert val == 180.0
    assert "basis" not in prov, "an unnameable duration must not be reported as quarterly"
# --- Form 4 transaction codes (A2) ---------------------------------------------------------
#
# The product review flagged a 65,000-share sale printing at $0.00 and asked for missing prices to
# render as a dash. That was already the behaviour -- _parse_form4 sets `price_f = None` for an
# absent price and the panel renders a dash for null -- so the 0.00 on screen was a LITERAL zero in
# the filing. What the payload never carried is the thing that explains it: the transaction code.

def _form4_xml(code, price, *, ad="D", shares="1000", owner="Doe John"):
    price_el = f"<value>{price}</value>" if price is not None else ""
    return f"""<?xml version="1.0"?>
<ownershipDocument>
  <reportingOwner><reportingOwnerId><rptOwnerName>{owner}</rptOwnerName></reportingOwnerId></reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-05-14</value></transactionDate>
      <transactionCoding><transactionCode>{code}</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>{shares}</value></transactionShares>
        <transactionPricePerShare>{price_el}</transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>{ad}</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>"""


def test_a_gift_says_so_and_says_its_zero_price_is_not_consideration():
    """The exact row the review photographed. A gift at 0.00 is the filing being CORRECT, and the
    panel needs both halves to say so: a label naming the transaction, and the flag that stops the
    zero being rendered as a trade price."""
    row = sec_client._parse_form4(_form4_xml("G", "0"), "2026-05-15")[0]
    assert row["code"] == "G"
    assert row["label"] == "Gift"
    assert row["priceIsConsideration"] is False


def test_an_open_market_sale_keeps_its_price_and_is_marked_as_consideration():
    """The positive control. Without it the first assertion would also pass against a parser that
    marked every row False, which would suppress every real trade price in the table."""
    row = sec_client._parse_form4(_form4_xml("S", "212.34"), "2026-05-15")[0]
    assert row["label"] == "Open-market sale"
    assert row["priceIsConsideration"] is True
    assert row["price"] == 212.34


def test_a_tax_withholding_is_not_presented_as_a_trade():
    """`F` is the third code behind a plausible-looking zero, and the one most often mislabelled:
    issuers frequently DO state the market value used to compute the withholding, so the row can
    carry a real-looking price for shares the insider never sold."""
    row = sec_client._parse_form4(_form4_xml("F", "212.34"), "2026-05-15")[0]
    assert row["label"] == "Shares withheld for tax"
    assert row["priceIsConsideration"] is False


def test_an_unrecognised_code_is_returned_complete_rather_than_defaulted():
    """The no-fabrication case, and the one that fails against any implementation that falls back
    to a friendly description or assumes a default for the flag. An unknown code reaches the panel
    as a raw code the reader can look up -- the same choice _8K_ITEMS makes."""
    row = sec_client._parse_form4(_form4_xml("Q", "0"), "2026-05-15")[0]
    assert row["code"] == "Q"
    assert row["label"] is None
    assert row["priceIsConsideration"] is None
    assert row["shares"] == 1000


def test_a_footnote_dependent_code_admits_it_does_not_know():
    """`J` is 'other acquisition or disposition' and REQUIRES a footnote this parser does not read.
    Guessing either way would be asserting something no part of the filing was consulted for."""
    row = sec_client._parse_form4(_form4_xml("J", "1.00"), "2026-05-15")[0]
    assert row["label"] == "Other (see filing footnote)"
    assert row["priceIsConsideration"] is None


def test_an_award_is_an_acquisition_but_not_a_purchase():
    """The panel derived Buy/Sell from the acquired/disposed flag alone, so a grant read as 'Buy'.
    Both fields are needed: `ad` still says which direction, `label` says what it was."""
    row = sec_client._parse_form4(_form4_xml("A", "0", ad="A"), "2026-05-15")[0]
    assert row["ad"] == "A"
    assert row["label"] == "Grant or award"
    assert row["priceIsConsideration"] is False


# --- epsTTM says which basis it was actually built on (A1) ----------------------------------
#
# The product review asked why EPS (diluted) 2.02 and EPS (TTM) 8.71 sit on one panel without
# reconciling. Both are correct -- one is an as-filed quarter, the other four of them -- so the fix
# is a label rather than a recomputation. But the payload could not support that label: _eps_ttm
# falls back to the latest FISCAL YEAR when the quarters do not support a trailing figure, and the
# provenance beside it was one fixed sentence naming both routes without saying which was taken.
# A full year could therefore ship under a field named epsTTM with nothing able to contradict it.

def test_eps_ttm_reports_the_trailing_basis_and_the_period_it_closes_on():
    """"Trailing twelve months" is not checkable without knowing which twelve -- the same reason
    _flow_prov carries an end date."""
    points = [_q(1.00, 2025, 1), _q(1.10, 2025, 2), _q(1.20, 2025, 3),
              _annual_pt(4.60, 2025), _q(1.40, 2026, 1), _q(1.50, 2026, 2)]
    val, basis, end = sec_client._eps_ttm(points)
    assert basis == "ltm"
    assert end == "2026-06-30"
    assert val == pytest.approx(1.20 + 1.30 + 1.40 + 1.50)


def test_eps_ttm_admits_when_it_is_really_a_fiscal_year():
    """The fallback, and the one assertion the previous implementation could not make at all: it
    returned a bare float, so an annual figure and a trailing one were indistinguishable to every
    caller. A filer with two isolated quarters cannot support an LTM, and saying so is what stops
    the panel printing 'trailing twelve months' over a single year."""
    points = [_annual_pt(4.60, 2025), _q(1.40, 2026, 1)]
    val, basis, end = sec_client._eps_ttm(points)
    assert basis == "annual"
    assert val == 4.60
    assert end == "2025-12-31"


def test_the_epsttm_provenance_names_the_route_taken_not_the_routes_available():
    """The payload field the panel actually reads. Asserting the two descriptions DIFFER is the
    point -- a single sentence covering both cases is what shipped before, and it reads as
    complete provenance while telling the reader nothing that distinguishes the two figures."""
    ltm_prov = sec_client._eps_ttm_prov((6.00, "ltm", "2026-06-30"))
    annual_prov = sec_client._eps_ttm_prov((4.60, "annual", "2025-12-31"))

    assert ltm_prov["basis"] == "ltm"
    assert ltm_prov["end"] == "2026-06-30"
    assert ltm_prov["from"] == ["eps"]

    assert annual_prov["basis"] == "annual"
    assert annual_prov["end"] == "2025-12-31"
    assert "NOT" in annual_prov["derived"]
    assert ltm_prov["derived"] != annual_prov["derived"]


def test_no_eps_at_all_produces_no_provenance_rather_than_an_empty_claim():
    """A driver with no entry reads as untraceable, which is correct here -- an entry saying
    'derived from eps' when there is no eps would point an auditor at nothing."""
    assert sec_client._eps_ttm([]) is None
    assert sec_client._eps_ttm_prov(None) is None


# --- the instant basis is detected too -----------------------------------------------------

def test_a_balance_sheet_point_is_named_an_instant():
    """assets/liabilities/equity were labelled basis="instant" unconditionally. True in practice
    -- filers tag them as instants -- but asserted, not checked."""
    assert sec_client._instant_basis(
        {"val": 1.0, "end": "2026-06-30", "accn": "a"}) == "instant"


def test_a_point_with_a_duration_is_not_an_instant_whatever_its_tag_says():
    """The day a duration-bearing point appears under a balance-sheet tag, the old assertion
    would have called a three-month span a measurement at a date."""
    assert sec_client._instant_basis(
        {"val": 1.0, "start": "2026-04-01", "end": "2026-06-30"}) is None


def test_an_unusable_point_gets_no_instant_label_either():
    assert sec_client._instant_basis(None) is None
    assert sec_client._instant_basis({"val": 1.0}) is None


# --- Form 4 Table II: the derivative side the panel never showed ---------------------------

def _both_tables_xml():
    """One RSU vesting, as filers actually report it: Table II disposes the units and Table I
    acquires the shares. The SAME 30,104 shares, in both tables, for one event."""
    return """<?xml version="1.0"?>
<ownershipDocument>
  <reportingOwner><reportingOwnerId><rptOwnerName>Cook Timothy</rptOwnerName></reportingOwnerId></reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-06-15</value></transactionDate>
      <transactionCoding><transactionCode>M</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>30104</value></transactionShares>
        <transactionPricePerShare><footnoteId id="F1"/></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
  <derivativeTable>
    <derivativeTransaction>
      <securityTitle><value>Restricted Stock Unit</value></securityTitle>
      <conversionOrExercisePrice><footnoteId id="F1"/></conversionOrExercisePrice>
      <transactionDate><value>2026-06-15</value></transactionDate>
      <transactionCoding><transactionCode>M</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>30104</value></transactionShares>
        <transactionPricePerShare><footnoteId id="F1"/></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
      <expirationDate><footnoteId id="F3"/></expirationDate>
      <underlyingSecurity>
        <underlyingSecurityTitle><value>Common Stock</value></underlyingSecurityTitle>
        <underlyingSecurityShares><value>30104</value></underlyingSecurityShares>
      </underlyingSecurity>
    </derivativeTransaction>
  </derivativeTable>
</ownershipDocument>"""


def test_the_derivative_table_is_parsed_at_all():
    """It never was. An option exercise showed up in the panel as shares arriving from nowhere,
    and an RSU grant did not appear at all."""
    doc = sec_client._parse_form4_document(_both_tables_xml(), "2026-06-16")
    row = doc["derivative"][0]
    assert row["security"] == "Restricted Stock Unit"
    assert row["underlying"] == "Common Stock"
    assert row["underlyingShares"] == 30104
    assert row["code"] == "M"
    assert row["label"] == "Option exercise"


def test_the_two_tables_stay_separate_because_one_event_files_both():
    """The correctness reason for two lists rather than one. Concatenating them and summing
    shares reports 60,208 for a vesting of 30,104 -- twice the insider activity that happened."""
    doc = sec_client._parse_form4_document(_both_tables_xml(), "2026-06-16")
    assert len(doc["nonDerivative"]) == 1
    assert len(doc["derivative"]) == 1
    assert doc["nonDerivative"][0]["shares"] == doc["derivative"][0]["shares"] == 30104


def test_a_footnoted_price_is_absent_rather_than_zero():
    """Form 4 elements routinely carry a footnoteId INSTEAD of a value -- an exercise price "as
    described in footnote 1" is the norm on option and RSU rows. A 0 there would be a price the
    filing never stated, which is the defect this panel already had one of."""
    doc = sec_client._parse_form4_document(_both_tables_xml(), "2026-06-16")
    row = doc["derivative"][0]
    assert row["exercisePrice"] is None
    assert row["price"] is None
    assert row["expires"] is None


def test_a_real_exercise_price_still_comes_through():
    """The positive control -- without it, a parser returning None for everything would pass the
    assertion above and silently blank every genuine option strike."""
    xml = _both_tables_xml().replace(
        '<conversionOrExercisePrice><footnoteId id="F1"/></conversionOrExercisePrice>',
        "<conversionOrExercisePrice><value>142.50</value></conversionOrExercisePrice>")
    xml = xml.replace('<expirationDate><footnoteId id="F3"/></expirationDate>',
                      "<expirationDate><value>2032-04-01</value></expirationDate>")
    row = sec_client._parse_form4_document(xml, "2026-06-16")["derivative"][0]
    assert row["exercisePrice"] == 142.50
    assert row["expires"] == "2032-04-01"


def test_the_existing_table_one_contract_is_unchanged():
    """_parse_form4 is what every existing caller uses, and it must still return Table I only."""
    rows = sec_client._parse_form4(_both_tables_xml(), "2026-06-16")
    assert len(rows) == 1
    assert "security" not in rows[0], "Table I rows gain no derivative fields"


def test_a_document_with_no_derivative_table_is_not_an_error():
    doc = sec_client._parse_form4_document(_form4_xml("S", "212.34"), "2026-05-15")
    assert doc["derivative"] == []
    assert len(doc["nonDerivative"]) == 1


# --- the payload-level sourcing summary ----------------------------------------------------
#
# Distinct from the per-ratio provenance counts in `analysis.py`: this one is about the /api/sec
# payload the company page renders, so the panel can state its own sourcing in one line instead of
# leaving the reader to open every row.
#
# Two things make the headline number harder than it sounds, and both are pinned here. `sources`
# drops falsy entries, so a percentage over `len(sources)` scores a filer that reports FEWER
# drivers higher than one that reports them all -- coverage read as traceability. And "estimated"
# is the wrong word for the other side of the split: a derived figure is arithmetic over reported
# ones that names its inputs, so the count says `derived`.

def test_the_sourcing_summary_counts_over_declared_fields_not_over_the_sources_dict():
    """The denominator that matters. A filer reporting two figures with provenance and twenty
    fields of nothing must not score the same as one reporting all twenty-two."""
    out = {"rev": 10.0, "netIncome": 2.0, "assets": None, "inventory": None,
           "asOf": "2026-09-30", "trend": [], "sources": {}, "restated": {}}
    sources = {"rev": {"tag": "Revenues", "basis": "quarterly", "end": "2026-09-30"},
               "netIncome": {"tag": "NetIncomeLoss", "basis": "quarterly"}}
    got = sec_client._sourcing_summary(out, sources)
    assert got["figuresServed"] == 2
    assert got["reported"] == 2
    assert got["reportedPct"] == 100.0
    assert got["notReported"] == ["assets", "inventory"], "named, not silently dropped"


def test_a_derived_figure_is_counted_as_derived_and_never_as_estimated():
    out = {"rev": 10.0, "ebitda": 4.0, "asOf": None, "trend": [], "sources": {}, "restated": {}}
    sources = {"rev": {"tag": "Revenues"},
               "ebitda": {"derived": "operating income + D&A", "from": ["operatingIncome", "da"]}}
    got = sec_client._sourcing_summary(out, sources)
    assert (got["reported"], got["derived"], got["figuresServed"]) == (1, 1, 2)
    assert got["reportedPct"] == 50.0
    assert "estimated" not in got, "nothing here is estimated, and the key must not exist"


def test_a_figure_served_with_no_provenance_is_reported_as_untraced():
    """"Present in the payload, absent from the audit trail" is the state this exists to surface,
    and it must not be folded into either side of the reported/derived split."""
    out = {"rev": 10.0, "mystery": 3.0, "asOf": None, "trend": [], "sources": {}, "restated": {}}
    got = sec_client._sourcing_summary(out, {"rev": {"tag": "Revenues"}})
    assert got["untraced"] == 1
    assert got["figuresServed"] == 2
    assert got["reportedPct"] == 50.0, "an untraced figure must dilute the score, not vanish"


def test_the_summary_says_which_fields_restatement_was_even_checked_for():
    """Restatement history is built for revenue and EPS only. An empty `restatedFigures` is
    therefore not a payload-wide all-clear, and the summary has to say so or it implies one."""
    out = {"rev": 10.0, "asOf": None, "trend": [], "sources": {},
           "restated": {"rev": [{"end": "2025-12-31"}], "eps": []}}
    got = sec_client._sourcing_summary(out, {"rev": {"tag": "Revenues"}})
    assert got["restatementCheckedFor"] == ["eps", "rev"]
    assert got["restatedFigures"] == ["rev"]


def test_the_basis_count_is_separate_from_the_sourcing_count():
    """A figure can be read straight from a filing and still not identify the period it covers,
    so these are two different numbers and conflating them would overstate one of them."""
    out = {"rev": 10.0, "netIncome": 2.0, "asOf": None, "trend": [], "sources": {}, "restated": {}}
    sources = {"rev": {"tag": "Revenues", "basis": "quarterly"},
               "netIncome": {"tag": "NetIncomeLoss"}}
    got = sec_client._sourcing_summary(out, sources)
    assert got["reported"] == 2
    assert got["basisStated"] == 1


def _recent_annual(vals, *, form="10-K"):
    """Annual points, newest last, anchored on TODAY rather than a fixed year -- `_pick` drops
    anything more than _ABSOLUTE_STALE_MONTHS behind the calendar, so a fixture pinned to a
    literal year passes now and fails later for a reason unrelated to what it tests."""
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


def _recent_quarters(vals):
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


def _served_facts(monkeypatch, concepts):
    """Drive the real fetch_company_facts with one companyfacts document and no network."""
    payload = {"facts": {"us-gaap": concepts}}
    monkeypatch.setattr(sec_client, "_cik", lambda t: "0000320193")
    monkeypatch.setattr(sec_client, "_get",
                        lambda url, json=True: payload if "companyfacts" in url else None)
    return sec_client.fetch_company_facts("TEST")


def test_a_real_payload_traces_every_figure_it_serves(monkeypatch):
    """The assertion that earned this summary its keep. `cashAndEquivalents`, `totalDebtPrior` and
    `cashPrior` were each served with no provenance entry -- two of them had a source computed at
    the call site and discarded behind a leading underscore. Anything served must trace, and when
    it does not this names it rather than reporting a bare count."""
    facts = _served_facts(monkeypatch, {
        "Revenues": {"units": {"USD": _recent_annual([900e9, 1_000e9])
                               + _recent_quarters([260e9, 270e9, 280e9])}},
        "NetIncomeLoss": {"units": {"USD": _recent_quarters([60e9, 62e9, 64e9])}},
        "EarningsPerShareDiluted": {"units": {"USD/shares": _recent_quarters([2.10, 1.95, 2.02])}},
        "Assets": {"units": {"USD": _recent_quarters([300e9, 310e9, 320e9])}},
        "Liabilities": {"units": {"USD": _recent_quarters([200e9, 205e9, 210e9])}},
        "StockholdersEquity": {"units": {"USD": _recent_quarters([100e9, 105e9, 110e9])}},
        "CashAndCashEquivalentsAtCarryingValue": {
            "units": {"USD": _recent_quarters([20e9, 22e9, 24e9])}},
    })
    got = facts["sourcing"]
    assert got["untraced"] == 0, (
        "served with no provenance entry: "
        + ", ".join(sorted(k for k, v in facts.items()
                           if k not in sec_client._NON_FIGURE_KEYS
                           and isinstance(v, (int, float))
                           and k not in facts["sources"])))
    assert got["figuresServed"] == got["reported"] + got["derived"] + got["untraced"]
    assert got["reportedPct"] is not None


def test_an_empty_payload_carries_no_summary_to_argue_about(monkeypatch):
    """`fetch_company_facts` returns {} when it found nothing worth serving. A summary reading
    "0 of 0 figures, None%" on top of that would be a claim about nothing."""
    facts = _served_facts(monkeypatch, {"Assets": {"units": {"USD": _recent_quarters([1.0])}}})
    assert facts == {}


# --- filing_series: the corpus a comparison needs (A6) ---------------------------------------
#
# Offline: every _get is monkeypatched. The three cases below are the three filer shapes
# measured against live EDGAR, and they are genuinely different code paths:
#
#   Apple    four consecutive 10-Ks sit in `recent`            -> no extra request
#   JPMorgan `recent` spans one year and holds ONE 10-K; the   -> atom feed + one chunk fetch
#            prior one is in one of 69 paginated chunk files
#   XOM      the ticker resolves to a holding company with     -> fewer than two, and saying so
#            28 filings and no 10-K at all

def _submissions(forms, files=None):
    n = len(forms)
    return {
        "filings": {
            "recent": {
                "form": [f[0] for f in forms],
                "filingDate": [f[1] for f in forms],
                "accessionNumber": [f[2] for f in forms],
                "primaryDocument": [f[3] for f in forms],
                "reportDate": [""] * n, "acceptanceDateTime": [""] * n,
                "items": [""] * n, "primaryDocDescription": [""] * n,
            },
            "files": files or [],
        },
        "tickers": ["TEST"],
    }


@pytest.fixture
def cik(monkeypatch):
    monkeypatch.setattr(sec_client, "_cik", lambda t: "0000000123")
    monkeypatch.setattr(sec_client, "_archive_cik", lambda t, c, a: c)


def test_filing_series_reads_two_filings_out_of_recent(cik, monkeypatch):
    payload = _submissions([
        ("10-Q", "2026-05-01", "0000-4", "q2.htm"),
        ("10-K", "2026-02-01", "0000-3", "k26.htm"),
        ("8-K", "2025-06-01", "0000-2", "e.htm"),
        ("10-K", "2025-02-01", "0000-1", "k25.htm"),
    ])
    monkeypatch.setattr(sec_client, "_get", lambda url, **kw: payload)
    rows = sec_client.filing_series("TEST", "10-K", 2)
    assert [r["filed"] for r in rows] == ["2026-02-01", "2025-02-01"]
    assert [r["doc"] for r in rows] == ["k26.htm", "k25.htm"]
    assert rows[0]["url"].endswith("/00003/k26.htm")


def test_filing_series_ignores_the_forty_row_display_cap(cik, monkeypatch):
    """`filings` is truncated to _RECENT_MAX for display. Measured against live EDGAR those 40
    rows contained ZERO 10-Ks for AAPL, NVDA, JPM and XOM alike -- JPMorgan files so heavily
    that 40 rows spans a single day -- so a series built from them would always come up empty.
    """
    rows = ([("4", f"2026-08-{d:02d}", f"0000-f{d}", "f.htm") for d in range(1, 46)]
            + [("10-K", "2026-02-01", "0000-3", "k26.htm"),
               ("10-K", "2025-02-01", "0000-1", "k25.htm")])
    assert len(rows) > sec_client._RECENT_MAX
    payload = _submissions(rows)
    monkeypatch.setattr(sec_client, "_get", lambda url, **kw: payload)
    assert len(sec_client.filing_series("TEST", "10-K", 2)) == 2


def test_filing_series_falls_back_to_the_atom_feed_and_one_chunk(cik, monkeypatch):
    """JPMorgan's shape: one 10-K in `recent`, the prior one in a paginated chunk. The atom
    feed names it in one request; the chunk whose date range covers it supplies the primary
    document, so this is two extra fetches rather than a walk through 69 files."""
    payload = _submissions(
        [("10-K", "2026-02-13", "0000-new", "k26.htm")],
        files=[{"name": "CIK-001.json", "filingFrom": "2025-06-01", "filingTo": "2025-12-31"},
               {"name": "CIK-002.json", "filingFrom": "2025-01-01", "filingTo": "2025-05-31"}])
    chunk = {"accessionNumber": ["0000-old", "0000-other"],
             "primaryDocument": ["k25.htm", "x.htm"]}
    atom = ("<entry><accession-nunber>0000-old</accession-nunber>"
            "<filing-date>2025-02-14</filing-date>"
            "<filing-type>10-K</filing-type></entry>")
    fetched = []

    def fake_get(url, **kw):
        fetched.append(url)
        if "browse-edgar" in url:
            return atom
        if "CIK-002.json" in url:
            return chunk
        if "CIK-001.json" in url:
            raise AssertionError("fetched a chunk whose date range does not cover the filing")
        return payload

    monkeypatch.setattr(sec_client, "_get", fake_get)
    rows = sec_client.filing_series("TEST", "10-K", 2)
    assert [r["filed"] for r in rows] == ["2026-02-13", "2025-02-14"]
    assert rows[1]["doc"] == "k25.htm"
    assert sum(1 for u in fetched if "CIK-00" in u) == 1


def test_filing_series_returns_what_it_has_when_the_filer_has_only_one(cik, monkeypatch):
    payload = _submissions([("10-K", "2026-02-01", "0000-3", "k26.htm")])
    monkeypatch.setattr(sec_client, "_get",
                        lambda url, **kw: "" if "browse-edgar" in url else payload)
    assert len(sec_client.filing_series("TEST", "10-K", 2)) == 1


def test_filing_series_returns_nothing_for_a_filer_with_no_such_form(cik, monkeypatch):
    """ExxonMobil's ticker now resolves to ExxonMobil Holdings Corp: 28 filings, no 10-K."""
    payload = _submissions([("8-K", "2026-07-01", "0000-1", "e.htm")])
    monkeypatch.setattr(sec_client, "_get",
                        lambda url, **kw: "" if "browse-edgar" in url else payload)
    assert sec_client.filing_series("TEST", "10-K", 2) == []


def test_filing_series_excludes_amendments(cik, monkeypatch):
    """A 10-K/A restates part of the original. Comparing one against the previous annual
    report reports every unamended item as deleted."""
    payload = _submissions([
        ("10-K/A", "2026-03-01", "0000-a", "amend.htm"),
        ("10-K", "2026-02-01", "0000-3", "k26.htm"),
        ("10-K", "2025-02-01", "0000-1", "k25.htm"),
    ])
    monkeypatch.setattr(sec_client, "_get", lambda url, **kw: payload)
    rows = sec_client.filing_series("TEST", "10-K", 2)
    assert [r["doc"] for r in rows] == ["k26.htm", "k25.htm"]


def test_filing_series_is_empty_without_a_cik(monkeypatch):
    monkeypatch.setattr(sec_client, "_cik", lambda t: None)
    assert sec_client.filing_series("NOPE", "10-K", 2) == []


def test_filing_series_rejects_an_amendment_the_atom_feed_slips_in(cik, monkeypatch):
    """EDGAR's `type=` filter matches by PREFIX, so `type=10-K` returns 10-K/A as well --
    verified live, and Tesla's most recent entry under that filter IS an amendment. Trusting
    the filter hands back a restatement labelled as the original annual report, and diffing
    those reports every unamended item as deleted.
    """
    payload = _submissions(
        [("10-K", "2026-02-13", "0000-new", "k26.htm")],
        files=[{"name": "CIK-002.json", "filingFrom": "2025-01-01", "filingTo": "2025-12-31"}])
    chunk = {"accessionNumber": ["0000-amend", "0000-old"],
             "primaryDocument": ["amend.htm", "k25.htm"]}
    atom = (
        "<entry><accession-nunber>0000-amend</accession-nunber>"
        "<filing-date>2025-06-30</filing-date><filing-type>10-K/A</filing-type></entry>"
        "<entry><accession-nunber>0000-old</accession-nunber>"
        "<filing-date>2025-02-14</filing-date><filing-type>10-K</filing-type></entry>")

    def fake_get(url, **kw):
        if "browse-edgar" in url:
            return atom
        if "CIK-002.json" in url:
            return chunk
        return payload

    monkeypatch.setattr(sec_client, "_get", fake_get)
    rows = sec_client.filing_series("TEST", "10-K", 2)
    assert [r["doc"] for r in rows] == ["k26.htm", "k25.htm"]
    assert all("amend" not in r["accession"] for r in rows)


# --- fetch_insider_tables: same forty-row trap, from the other direction --------------------
#
# filing_series already ignores _RECENT_MAX for 10-Ks (above). fetch_insider_tables did not
# reuse it and built its Form 4 list straight from the truncated cached list -- verified live
# against real EDGAR data during the 2026-09-29 universe expansion: JPM, BAC, GS, MS and C all
# came back with ZERO insider rows, not because none exist, but because each bank's routine
# 8-K/FWP/424B filing volume alone fills the 40-row window within a single day.

def test_fetch_insider_tables_ignores_the_forty_row_display_cap(cik, monkeypatch):
    """A heavy filer's `recent` list: 44 same-day filings ahead of the two real Form 4s,
    reproducing the exact shape measured live for JPM/BAC/GS/MS/C. The old
    `_filings_for(ticker)[:40]` approach would see zero Form 4s here."""
    rows = ([("8-K", f"2026-09-{d:02d}", f"0000-e{d}", "e.htm") for d in range(1, 31)]
            + [("FWP", f"2026-09-{d:02d}", f"0000-w{d}", "w.htm") for d in range(1, 15)]
            + [("4", "2026-08-20", "0000-f2", "f2.htm"),
               ("4", "2026-08-10", "0000-f1", "f1.htm")])
    assert len(rows) > sec_client._RECENT_MAX
    payload = _submissions(rows)
    monkeypatch.setattr(sec_client, "_get", lambda url, **kw: payload)
    monkeypatch.setattr(sec_client, "_form4_xml", lambda cik, accn, doc: _form4_xml("S", "10.00"))

    out = sec_client.fetch_insider_tables("TEST", 2)
    assert len(out["nonDerivative"]) == 2


def test_fetch_insider_tables_survives_an_edgar_outage(cik, monkeypatch):
    """filing_series raises SECUnavailableError on a transient EDGAR failure (deliberately, so
    a diff cache can't pin a blip as a durable zero). fetch_insider_tables predates that
    contract and every existing caller treats its result as "no error, maybe no data" -- so
    this catches the raise rather than widening the contract as a side effect of the fix
    above."""
    def raising_get(url, **kw):
        raise AssertionError("should never reach a real fetch in this test")

    monkeypatch.setattr(sec_client, "_get",
                         lambda url, **kw: None if "submissions" in url else raising_get(url))
    out = sec_client.fetch_insider_tables("TEST", 2)
    assert out == {"nonDerivative": [], "derivative": []}
