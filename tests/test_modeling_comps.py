"""Trading comparables: the cross-sectional multiples table, its validation, and the router
tools that assemble it from cached SEC facts + fundamentals.

Offline -- the caches are seeded, so no request touches EDGAR or Yahoo.

The behaviour worth pinning here is narrower than "it produces a file". A comps table is a
benchmark, so two things must hold or the workbook misleads: the peer statistics must exclude
the target (otherwise the target drags its own benchmark), and a company that does not report a
driver must drop out of those statistics rather than being counted as a zero.
"""

import io
import json

import openpyxl
import pytest

from server import modeling
from server.cache import cache
from server.modeling import schema, store
from server.routers import model_copilot as mc
from server.modeling import templates as T
from openpyxl.utils import get_column_letter as gl


def _prov(tag, fy=2025):
    return {"tag": tag, "form": "10-K", "fy": fy, "fp": "FY",
            "accn": "0000320193-25-000079",
            "url": "https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/"}


def _co(ticker, name="", **over):
    """A company row with every driver present; override to create gaps."""
    row = {"ticker": ticker, "name": name or ticker, "price": 250.0, "shares": 15_000.0,
           "mktCap": 3_750_000.0, "cash": 45_600.0, "debt": 82_700.0, "revenue": 416_200.0,
           "operatingIncome": 133_100.0, "da": 11_700.0, "netIncome": 99_800.0,
           "bookValue": 66_000.0, "asOf": "2025-09-27",
           "sources": {"revenue": _prov("Revenues"), "cash": _prov("Cash"),
                       "debt": _prov("LongTermDebt"),
                       "operatingIncome": _prov("OperatingIncomeLoss")}}
    row.update(over)
    return row


def _spec(target=None, peers=None):
    return {"model_type": "comps", "units": "USD millions",
            "target": target or _co("AAPL", "Apple"),
            "peers": peers if peers is not None else [_co("MSFT"), _co("GOOGL"), _co("NVDA")]}


def _sheet(spec):
    data, _summary = modeling.build(spec)
    assert data[:2] == b"PK"
    wb = openpyxl.load_workbook(io.BytesIO(data))
    return wb, wb["Comps"]


def _row_of(ws, ticker):
    for c in ws["A"]:
        if isinstance(c.value, str) and c.value.startswith(ticker + " "):
            return c.row
    raise AssertionError(f"no row for {ticker}")


def _label_row(ws, label):
    for c in ws["A"]:
        if c.value == label:
            return c.row
    raise AssertionError(f"no row labelled {label}")


# --- the engine -----------------------------------------------------------------------------

def test_every_multiple_is_a_formula_not_a_value():
    _wb, ws = _sheet(_spec())
    r = _row_of(ws, "AAPL")
    for column in tuple(gl(c) for c in (T._EVREV, T._EVEBITDA, T._EVEBIT,
                                        T._PE, T._PS, T._PB)):  # EV/Rev .. P/B
        v = ws[f"{column}{r}"].value
        assert isinstance(v, str) and v.startswith("="), f"{column}{r} is not a formula: {v!r}"


def test_market_cap_and_ev_are_derived_from_their_parts():
    _wb, ws = _sheet(_spec())
    r = _row_of(ws, "AAPL")
    assert ws[f"D{r}"].value == f"=B{r}*C{r}"      # mkt cap = price x shares
    assert ws[f"I{r}"].value == f"=F{r}-E{r}"      # net debt = debt - cash
    # EV = market cap + net debt + minority interest + preferred. The last two are claims
    # above the common equity: omitting them understated EV and every EV multiple, and
    # asymmetrically across a peer set, because only some peers carry them.
    assert ws[f"J{r}"].value == f"=D{r}+I{r}+N(G{r})+N(H{r})"
    assert ws[f"N{r}"].value == f"=L{r}+M{r}"      # EBITDA = op income + D&A


def test_peer_statistics_exclude_the_target():
    """The target must not appear in its own benchmark range."""
    _wb, ws = _sheet(_spec())
    target_row = _row_of(ws, "AAPL")
    median_row = _label_row(ws, "Median")
    formula = ws[f"{gl(T._EVEBITDA)}{median_row}"].value       # EV/EBITDA median
    assert formula.startswith("=MEDIAN(")
    first, last = formula[len("=MEDIAN("):-1].split(":")
    lo, hi = int(first[1:]), int(last[1:])
    assert lo > target_row, f"median range {formula} includes the target row {target_row}"
    assert hi - lo + 1 == 3, "the range must cover exactly the three peers"


def test_all_four_statistics_are_present():
    _wb, ws = _sheet(_spec())
    for label, fn in (("Median", "MEDIAN"), ("Mean", "AVERAGE"), ("Min", "MIN"), ("Max", "MAX")):
        r = _label_row(ws, label)
        assert ws[f"{gl(T._EVEBITDA)}{r}"].value.startswith(f"={fn}(")


def test_a_company_missing_a_driver_shows_nm_and_keeps_its_other_multiples():
    """A bank reports no clean EBITDA components: EV/EBITDA and EV/EBIT go n/m, the rest stand."""
    bank = _co("JPM", "JPMorgan", operatingIncome=None, da=None)
    _wb, ws = _sheet(_spec(peers=[_co("MSFT"), _co("GOOGL"), bank]))
    r = _row_of(ws, "JPM")
    assert ws[f"{gl(T._EVEBITDA)}{r}"].value == "n/m"
    assert ws[f"{gl(T._EVEBIT)}{r}"].value == "n/m"
    assert str(ws[f"{gl(T._EVREV)}{r}"].value).startswith("=")     # EV/Rev still computed
    assert str(ws[f"{gl(T._PE)}{r}"].value).startswith("=")        # P/E still computed


def test_a_negative_denominator_is_nm_rather_than_a_negative_multiple():
    loss_maker = _co("XYZ", "Loss Co", netIncome=-500.0)
    _wb, ws = _sheet(_spec(peers=[_co("MSFT"), _co("GOOGL"), loss_maker]))
    assert ws[f"{gl(T._PE)}{_row_of(ws, 'XYZ')}"].value == "n/m"   # P/E on a loss


def test_implied_valuation_deducts_net_debt_only_for_ev_multiples():
    _wb, ws = _sheet(_spec())
    ev_label = _label_row(ws, "EV/EBITDA: implied EV")
    bridge = ws[f"B{ev_label + 1}"].value
    assert bridge.startswith("=") and f"-{gl(T._NETD)}" in bridge, (
        "an EV multiple must bridge to equity")
    pe_label = _label_row(ws, "P/E: implied equity value")
    # An equity multiple already implies equity; net debt must not come off a second time.
    assert ws.cell(pe_label + 1, 1).value == "  implied value / share"


def test_sources_sheet_traces_filing_drivers_and_labels_market_data():
    wb, _ws = _sheet(_spec())
    src = wb["Sources"]
    rows = [[src.cell(r, c).value for c in range(1, 9)] for r in range(2, src.max_row + 1)]
    assert any(r[3] == "market data (yfinance)" for r in rows), "price/mkt cap must be labelled"
    assert any(r[3] == "Revenues" and r[4] == "10-K" for r in rows), "filing drivers need a tag"
    links = [c.hyperlink.target for row in src.iter_rows() for c in row if c.hyperlink]
    assert any("sec.gov/Archives/edgar" in u for u in links)


def test_driver_cells_carry_a_provenance_comment():
    _wb, ws = _sheet(_spec())
    r = _row_of(ws, "AAPL")
    assert ws[f"K{r}"].comment is not None, "the revenue cell should carry its filing note"
    assert "10-K" in ws[f"K{r}"].comment.text


# --- evaluated formulas ---------------------------------------------------------------------

def test_the_multiples_actually_compute_the_right_numbers():
    """Structure is not correctness: evaluate the emitted formulas and compare against
    arithmetic done independently here, so an off-by-one reference cannot pass."""
    from tests.test_modeling_formulas import Evaluator

    wb, ws = _sheet(_spec())
    ev = Evaluator(wb, ws)
    r = _row_of(ws, "AAPL")
    c = _co("AAPL")

    mktcap = c["price"] * c["shares"]
    net_debt = c["debt"] - c["cash"]
    enterprise = mktcap + net_debt
    ebitda = c["operatingIncome"] + c["da"]

    assert ev.value(f"D{r}") == pytest.approx(mktcap)
    assert ev.value(f"I{r}") == pytest.approx(net_debt)
    assert ev.value(f"J{r}") == pytest.approx(enterprise)
    assert ev.value(f"{gl(T._EVREV)}{r}") == pytest.approx(enterprise / c["revenue"])
    assert ev.value(f"{gl(T._EVEBITDA)}{r}") == pytest.approx(enterprise / ebitda)
    assert ev.value(f"{gl(T._EVEBIT)}{r}") == pytest.approx(
        enterprise / c["operatingIncome"])
    assert ev.value(f"{gl(T._PE)}{r}") == pytest.approx(mktcap / c["netIncome"])
    assert ev.value(f"{gl(T._PS)}{r}") == pytest.approx(mktcap / c["revenue"])
    assert ev.value(f"{gl(T._PB)}{r}") == pytest.approx(mktcap / c["bookValue"])


def test_the_median_skips_an_nm_peer():
    """MEDIAN over a range holding n/m text must run over the numeric peers only."""
    from tests.test_modeling_formulas import Evaluator

    peers = [_co("MSFT"), _co("GOOGL"), _co("JPM", operatingIncome=None, da=None)]
    wb, ws = _sheet(_spec(peers=peers))
    ev = Evaluator(wb, ws)
    median_row = _label_row(ws, "Median")
    # JPM has no EBITDA, so the EV/EBITDA median covers MSFT and GOOGL -- identical here, so the
    # median is that one multiple. Counting JPM as a zero would halve it.
    base = _co("X")
    enterprise = base["price"] * base["shares"] + base["debt"] - base["cash"]
    ebitda = base["operatingIncome"] + base["da"]
    assert ev.value(f"{gl(T._EVEBITDA)}{median_row}") == pytest.approx(enterprise / ebitda)


# --- schema validation ----------------------------------------------------------------------

def test_validate_accepts_a_well_formed_comps_spec():
    model, problems = schema.validate(_spec())
    assert model.key == "comps" and problems == []


def test_validate_requires_a_bounded_peer_set():
    """Regression: the peer-count check compared against the builtin `len` rather than
    len(peers), so every otherwise-valid spec raised TypeError instead of validating."""
    _m, problems = schema.validate(_spec(peers=[_co("MSFT")]))
    assert any("between 3 and 8 peer companies" in p for p in problems)
    _m, problems = schema.validate(_spec(peers=[_co(f"R{i}") for i in range(9)]))
    assert any("between 3 and 8 peer companies" in p for p in problems)


def test_validate_rejects_a_company_appearing_twice():
    _m, problems = schema.validate(_spec(peers=[_co("AAPL"), _co("MSFT"), _co("GOOGL")]))
    assert any("appears twice" in p for p in problems)


def test_validate_rejects_a_row_with_no_price_or_market_cap():
    blank = _co("ZZZ", price=None, mktCap=None)
    _m, problems = schema.validate(_spec(peers=[_co("MSFT"), _co("GOOGL"), blank]))
    assert any("price or market cap" in p for p in problems)


def test_validate_accepts_missing_drivers_because_they_render_nm():
    thin = _co("BANK", operatingIncome=None, da=None, bookValue=None)
    _m, problems = schema.validate(_spec(peers=[_co("MSFT"), _co("GOOGL"), thin]))
    assert problems == []


# --- router tools ---------------------------------------------------------------------------

@pytest.fixture
def seeded():
    """Tech names plus a bank, so sector filtering and n/m both have something to bite on."""
    caps = {"AAPL": 3000.0, "MSFT": 3100.0, "NVDA": 3300.0, "ORCL": 400.0, "JPM": 600.0}
    funds = {t: {"mc": mcap} for t, mcap in caps.items()}
    facts = {}
    for t in caps:
        f = {"revAnnual": 4.0e11, "operatingIncome": 1.2e11, "da": 1.0e10, "cash": 4.0e10,
             "totalDebt": 8.0e10, "netIncomeAnnual": 9.0e10, "shares": 1.5e10,
             "equity": 6.6e10, "epsTTM": 7.5, "asOf": "2025-09-27",
             "sources": {"revAnnual": _prov("Revenues")}}
        if t == "JPM":
            f["operatingIncome"] = f["da"] = None
        facts[t] = f
    cache.set("fundamentals", funds)
    cache.set("sec:facts", facts)
    cache.set("quotes", {t: {"p": 250.0} for t in caps})
    # Consensus for everyone but ORCL, so the "no analyst coverage" path is exercised by the
    # router too and not only by a hand-built spec. Absolute USD, as the fetcher returns it.
    cache.set("estimates", {t: {"fwdEps": 8.0, "fwdRevenue": 4.2e11,
                                "fwdPeriodEnd": "2026-12-31",
                                "fwdEpsAnalysts": 22, "fwdRevenueAnalysts": 20}
                            for t in caps if t != "ORCL"})
    store.workbooks.clear()
    yield
    cache.set("fundamentals", {})
    cache.set("sec:facts", {})
    cache.set("quotes", {})
    cache.set("estimates", {})
    store.workbooks.clear()


def test_peer_candidates_are_same_sector_and_exclude_the_target(seeded):
    out = json.loads(mc._get_peer_candidates("AAPL"))
    tickers = [c["ticker"] for c in out["candidates"]]
    assert "AAPL" not in tickers, "the target is not its own peer"
    assert "JPM" not in tickers, "a different GICS sector is not a peer"
    # Ranked by market-cap proximity: MSFT (3100) is nearer AAPL (3000) than ORCL (400).
    assert tickers.index("MSFT") < tickers.index("ORCL")
    assert all(c["marketCapB"] is not None for c in out["candidates"]), \
        "market cap comes from the fundamentals cache, not quotes"


def test_comps_financials_returns_none_for_missing_fields_not_a_guess(seeded):
    out = json.loads(mc._get_comps_financials(["AAPL", "JPM"]))
    by_ticker = {c["ticker"]: c for c in out["companies"]}
    assert by_ticker["JPM"]["operatingIncome"] is None
    assert by_ticker["JPM"]["da"] is None
    assert by_ticker["AAPL"]["operatingIncome"] is not None
    assert "do not pass these numbers" in out["note"]


def test_comps_financials_uses_the_annual_revenue_basis(seeded):
    """Quarterly revenue against annual EBITDA would overstate EV/Revenue roughly fourfold."""
    out = json.loads(mc._get_comps_financials(["AAPL"]))
    assert out["companies"][0]["revenue"] == pytest.approx(400_000.0)  # 4.0e11 -> millions


def test_build_comps_assembles_from_tickers_alone_and_sets_a_download(seeded):
    session = mc.Session(None)
    out = json.loads(mc._build_comps(session, "AAPL", ["MSFT", "NVDA", "JPM"]))
    assert out["status"].startswith("comps workbook built")
    assert out["peers"] == ["MSFT", "NVDA", "JPM"]
    assert out["driversMissingShownAsNM"]["JPM"] == ["operatingIncome", "da"]
    entry = store.workbooks.get(session.download["token"], owner=session.owner_id)
    assert entry["data"][:2] == b"PK"


def test_build_comps_refuses_an_unbounded_peer_set(seeded):
    session = mc.Session(None)
    assert "between 3 and 8 peers" in mc._build_comps(session, "AAPL", ["MSFT"])
    assert session.download is None


def test_build_comps_ignores_the_target_repeated_among_peers(seeded):
    session = mc.Session(None)
    out = json.loads(mc._build_comps(session, "AAPL", ["AAPL", "MSFT", "NVDA", "JPM"]))
    assert out["peers"] == ["MSFT", "NVDA", "JPM"]


# --- a cell note must describe the whole figure -------------------------------------------

def test_a_summed_figure_names_both_of_its_filing_lines():
    """Total debt is often long-term plus the current portion. A note naming only the long-term
    half sends a reader to a number smaller than the cell they are checking."""
    from server.modeling.templates import _source_note
    src = {"tag": "LongTermDebtNoncurrent", "form": "10-K", "fy": 2025, "fp": "FY",
           "accn": "0000320193-25-000079", "basis": "instant",
           "plus": {"tag": "LongTermDebtCurrent", "form": "10-K", "fy": 2025, "fp": "FY",
                    "accn": "0000320193-25-000079"},
           "note": "long-term debt plus the current portion; both lines listed"}
    note = _source_note("debt", False, src, None)
    assert "LongTermDebtNoncurrent" in note and "LongTermDebtCurrent" in note


def test_a_computed_figure_is_labelled_derived_not_filed():
    from server.modeling.templates import _source_note
    note = _source_note("ebitda", False,
                        {"derived": "operating income + D&A", "from": ["operatingIncome", "da"]},
                        None)
    assert note.startswith("Derived:")
    assert "XBRL" not in note, "a computed figure must not claim a filing tag"


def test_a_quarterly_driver_discloses_its_basis():
    from server.modeling.templates import _source_note
    note = _source_note("operatingIncome", False,
                        {"tag": "OperatingIncomeLoss", "form": "10-Q", "fy": 2025, "fp": "Q3",
                         "accn": "x", "basis": "quarterly"}, None)
    assert "Period basis: quarterly" in note


# --- a row must be on one footing -------------------------------------------------------------

def test_a_driver_on_a_different_basis_is_dropped_rather_than_divided():
    """`_pick` falls back to the latest flow of any duration when a filer tags no full year, so an
    operating income could silently be a single QUARTER sitting beside an annual revenue. That is
    a roughly fourfold error, and on the page it reads as 'expensive on EBITDA' rather than as a
    mistake -- so the driver is dropped and the multiple reads n/m."""
    cache.set("sec:facts", {"ZZ": {
        "revAnnual": 1_000e6, "operatingIncome": 60e6, "da": 20e6, "netIncomeAnnual": 50e6,
        "equity": 400e6, "cash": 10e6, "totalDebt": 100e6, "shares": 100e6,
        "sources": {
            "revAnnual": {"tag": "Revenues", "basis": "ltm", "end": "2026-03-31"},
            # A quarter, and a different period end. Both disqualify it.
            "operatingIncome": {"tag": "OperatingIncomeLoss", "basis": "quarterly",
                                "end": "2026-03-31"},
            "da": {"tag": "DepreciationDepletionAndAmortization", "basis": "ltm",
                   "end": "2026-03-31"},
            "netIncomeAnnual": {"tag": "NetIncomeLoss", "basis": "ltm", "end": "2026-03-31"},
        },
    }})
    cache.set("fundamentals", {"ZZ": {"mc": 5.0}})
    cache.set("quotes", {"ZZ": {"p": 50.0}})
    figures = mc._comps_figures("ZZ")
    assert figures["revenue"] == pytest.approx(1000.0), "revenue is the row's own footing"
    assert figures["operatingIncome"] is None, "a quarterly figure must not sit beside an LTM row"
    assert figures["da"] == pytest.approx(20.0), "matching basis and period survives"


def test_the_row_is_dated_by_its_income_figures_not_by_a_stray_quarter():
    """The row used to be stamped with the latest quarterly revenue end while carrying annual
    figures -- and the comps sheet then used that same date to label the live SHARE PRICE,
    telling a reader the valuation was struck at a fiscal quarter end."""
    cache.set("sec:facts", {"ZZ": {
        "revAnnual": 1_000e6, "asOf": "2026-06-30",
        "sources": {"revAnnual": {"tag": "Revenues", "basis": "ltm", "end": "2026-03-31"}},
    }})
    cache.set("fundamentals", {"ZZ": {"mc": 5.0}})
    cache.set("quotes", {"ZZ": {"p": 50.0}})
    figures = mc._comps_figures("ZZ")
    assert figures["asOf"] == "2026-03-31"
    assert figures["basis"] == "ltm"


def test_book_value_reaches_the_sheet_with_provenance():
    """It is the P/B denominator and it had none, so the Sources sheet manufactured a blank
    'SEC filing' row -- asserting a filing source while providing nothing checkable."""
    cache.set("sec:facts", {"ZZ": {
        "revAnnual": 1_000e6, "equity": 400e6,
        "sources": {"revAnnual": {"tag": "Revenues", "basis": "ltm", "end": "2026-03-31"},
                    "equity": {"tag": "StockholdersEquity", "form": "10-Q",
                               "end": "2026-03-31"}},
    }})
    cache.set("fundamentals", {"ZZ": {"mc": 5.0}})
    cache.set("quotes", {"ZZ": {"p": 50.0}})
    assert mc._comps_figures("ZZ")["sources"]["bookValue"]["tag"] == "StockholdersEquity"


# --- forward multiples ------------------------------------------------------------------

def _est(tk, eps=None, rev=None, end="2026-12-31", n_eps=20, n_rev=18, **over):
    """A company row carrying sell-side consensus for the current fiscal year."""
    return _co(tk, fwdEps=eps, fwdRevenue=rev, fwdPeriodEnd=end,
               fwdEpsAnalysts=n_eps, fwdRevenueAnalysts=n_rev, **over)


def _fwd_spec():
    return _spec(target=_est("AAPL", eps=10.0, rev=450_000.0, end="2026-09-27",
                             n_eps=41, n_rev=39),
                 peers=[_est("MSFT", eps=15.0, rev=320_000.0, n_eps=44, n_rev=44),
                        _est("GOOGL", eps=11.0, rev=410_000.0, n_eps=52, n_rev=50),
                        _est("NVDA", eps=6.0, rev=280_000.0, n_eps=60, n_rev=58)])


def test_forward_multiples_are_formulas_over_the_estimate_columns():
    _wb, ws = _sheet(_fwd_spec())
    r = _row_of(ws, "MSFT")
    # Forward P/E is price over consensus EPS -- both per share. Trailing P/E is market cap over
    # net income, and mixing the two constructions would be wrong in the share count.
    assert ws[f"{gl(T._FWD_PE)}{r}"].value == f"={gl(T._PRICE)}{r}/{gl(T._FWD_EPS)}{r}"
    assert ws[f"{gl(T._FWD_EVREV)}{r}"].value == f"={gl(T._EV)}{r}/{gl(T._FWD_REV)}{r}"


def test_forward_multiples_evaluate_to_the_right_numbers():
    from tests.test_modeling_formulas import Evaluator

    wb, ws = _sheet(_fwd_spec())
    ev = Evaluator(wb, ws)
    r = _row_of(ws, "MSFT")
    c = _co("MSFT")
    enterprise = c["price"] * c["shares"] + c["debt"] - c["cash"]
    assert ev.value(f"{gl(T._FWD_PE)}{r}") == pytest.approx(c["price"] / 15.0)
    assert ev.value(f"{gl(T._FWD_EVREV)}{r}") == pytest.approx(enterprise / 320_000.0)


def test_a_company_with_no_analyst_coverage_reads_nm_and_keeps_its_trailing_multiples():
    """Which is the honest answer for a small cap, and the reason the estimate is optional."""
    peers = [_est("MSFT", eps=15.0, rev=320_000.0), _est("GOOGL", eps=11.0, rev=410_000.0),
             _co("TINY")]
    _wb, ws = _sheet(_spec(target=_est("AAPL", eps=10.0, rev=450_000.0), peers=peers))
    r = _row_of(ws, "TINY")
    assert ws[f"{gl(T._FWD_PE)}{r}"].value == "n/m"
    assert ws[f"{gl(T._FWD_EVREV)}{r}"].value == "n/m"
    assert str(ws[f"{gl(T._PE)}{r}"].value).startswith("=")
    assert ws[f"{gl(T._FWD_PERIOD)}{r}"].value is None


def test_the_peer_count_reports_how_many_peers_the_forward_median_covers():
    """A forward median over two of four peers must not be presented like one over four."""
    from tests.test_modeling_formulas import Evaluator

    peers = [_est("MSFT", eps=15.0, rev=320_000.0), _co("TINY1"), _co("TINY2")]
    wb, ws = _sheet(_spec(target=_est("AAPL", eps=10.0, rev=450_000.0), peers=peers))
    ev = Evaluator(wb, ws)
    n_row = _label_row(ws, "n (peers with the multiple)")
    assert ev.value(f"{gl(T._FWD_PE)}{n_row}") == 1
    assert ev.value(f"{gl(T._PE)}{n_row}") == 3


def test_every_estimate_says_it_is_an_estimate():
    """Consensus is not an as-filed figure, and nothing about a number in a spreadsheet says so
    on its own. It is labelled in the header, in the cell comment, in the period column and on
    the Sources sheet -- a reader must not be able to mistake it for something a filing states.
    """
    wb, ws = _sheet(_fwd_spec())
    r = _row_of(ws, "MSFT")
    for c in (T._FWD_EPS, T._FWD_REV):
        note = ws.cell(r, c).comment
        assert note is not None and "CONSENSUS ESTIMATE" in note.text
        assert "not an as-filed figure" in note.text
        assert "analysts: 44" in note.text
        assert "E" in str(ws.cell(5, c).value)
    assert ws.cell(r, T._FWD_PERIOD).value == "FY1E to 2026-12-31 · 44 analysts"

    src = wb["Sources"]
    rows = [[src.cell(rr, cc).value for cc in range(1, 8)] for rr in range(6, src.max_row + 1)]
    est = [x for x in rows if x[1] in ("EPS FY1E", "Revenue FY1E")]
    assert len(est) == 8, "every company's two estimates belong on the sources sheet"
    for row in est:
        assert "CONSENSUS ESTIMATE" in row[3] and "analysts" in row[3]
        # No form, no accession, and above all not the "SEC filing" default -- there is no
        # filing behind a consensus, and naming one would be the fabrication this sheet exists
        # to rule out.
        assert not row[4] and not row[6]


def test_the_period_column_shows_a_range_when_the_two_consensus_counts_differ():
    _wb, ws = _sheet(_fwd_spec())
    assert ws.cell(_row_of(ws, "AAPL"), T._FWD_PERIOD).value == (
        "FY1E to 2026-09-27 · 39-41 analysts")


def test_forward_pe_implies_a_share_price_directly():
    """Its denominator is already per share, so bridging for net debt or dividing by the share
    count -- both of which the other methods do -- would apply each a second time."""
    from tests.test_modeling_formulas import Evaluator

    wb, ws = _sheet(_fwd_spec())
    ev = Evaluator(wb, ws)
    row = _label_row(ws, "Fwd P/E (FY1E): implied value / share")
    median_row = _label_row(ws, "Median")
    peer_fwd_pe = 250.0 / 11.0            # the median of 250/15, 250/11, 250/6
    assert ev.value(f"{gl(T._FWD_PE)}{median_row}") == pytest.approx(peer_fwd_pe)
    assert ev.value(f"B{row}") == pytest.approx(peer_fwd_pe * 10.0)


def test_the_football_field_carries_the_forward_methods():
    _wb, ws = _sheet(_fwd_spec())
    methods = []
    r = _label_row(ws, "VALUATION RANGE (implied value per share)") + 2
    while ws.cell(r, 1).value:
        methods.append(ws.cell(r, 1).value)
        r += 1
    assert "Fwd EV/Rev (FY1E)" in methods and "Fwd P/E (FY1E)" in methods


def test_no_estimates_anywhere_means_no_forward_columns_on_any_row():
    """The existing spec shape must keep working untouched: no consensus, no estimate cells,
    and n/m in the two forward multiples rather than an empty column that reads as zero."""
    _wb, ws = _sheet(_spec())
    for r in range(6, 10):
        assert ws.cell(r, T._FWD_EPS).value is None
        assert ws.cell(r, T._FWD_REV).value is None
        assert ws.cell(r, T._FWD_PE).value == "n/m"
        assert ws.cell(r, T._FWD_PERIOD).value is None


def test_the_router_puts_the_cached_consensus_on_the_row(seeded):
    """End to end through `_comps_figures`: revenue reconciled to USD millions with everything
    else on the row, EPS left per share, and a ticker with no coverage carrying neither."""
    out = json.loads(mc._get_comps_financials(["AAPL", "ORCL"]))
    by_ticker = {c["ticker"]: c for c in out["companies"]}
    assert by_ticker["AAPL"]["fwdRevenue"] == pytest.approx(420_000.0)
    assert by_ticker["AAPL"]["fwdEps"] == pytest.approx(8.0)
    assert by_ticker["AAPL"]["fwdPeriodEnd"] == "2026-12-31"
    assert by_ticker["ORCL"]["fwdRevenue"] is None and by_ticker["ORCL"]["fwdEps"] is None


def test_the_build_result_lists_every_multiple_the_sheet_actually_has(seeded):
    """Read off `_MULT_COLS`, not restated. The hand-written list this replaced went stale the
    moment the forward multiples were added, and a live run then had the model describing forward
    EBITDA, EBIT and free-cash-flow multiples that do not exist -- it had nothing truthful to
    read, so it filled the gap from memory."""
    session = mc.Session(None)
    out = json.loads(mc._build_comps(session, "AAPL", ["MSFT", "NVDA", "JPM"]))
    assert out["multiples"] == [label for _c, label, _m, _ev, _ps in T._MULT_COLS]
    assert any("Fwd" in m for m in out["multiples"])


def test_the_build_result_says_what_the_forward_columns_are_on(seeded):
    basis = json.loads(mc._build_comps(mc.Session(None), "AAPL", ["MSFT", "NVDA", "ORCL"])
                       )["forwardMultiplesAreConsensusEstimates"]
    assert basis["AAPL"] == "consensus for the fiscal year ending 2026-12-31, 20-22 analysts"
    # ORCL has no coverage in the fixture, so it must not claim any.
    assert "ORCL" not in basis


def test_the_build_result_reports_no_coverage_rather_than_an_empty_field(seeded):
    cache.set("estimates", {t: {} for t in ("AAPL", "MSFT", "NVDA", "JPM")})
    out = json.loads(mc._build_comps(mc.Session(None), "AAPL", ["MSFT", "NVDA", "JPM"]))
    assert "read n/m" in out["forwardMultiplesAreConsensusEstimates"]
