"""The options endpoints.

`tests/test_options.py` proves the maths. What is proved here is the terminal's side of the
bargain: that the calculator says which inputs it OBSERVED and which were ASSUMED, and that when
it cannot observe something it refuses rather than invents. Volatility is the input the answer
turns on and the one thing no filing or feed can supply, so a response that presented it as data
would be the exact failure the modelling engine was kept clear of.
"""

from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import options as opt
from server.cache import cache
from server.routers import options as router_mod


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router_mod.router)
    return TestClient(app)


@pytest.fixture(autouse=True)
def curve(monkeypatch):
    # `_backend._data` (O1's KVBackend seam), not `cache._data` directly -- swapping in a
    # fresh copy of the in-process dict isolates whatever this test's cache.set() calls write
    # from every other test sharing the same global `cache` singleton.
    monkeypatch.setattr(cache._backend, "_data", dict(cache._backend._data), raising=False)
    for tenor, pct in (("1M", 5.30), ("3M", 5.25), ("6M", 5.10), ("1Y", 4.80),
                       ("2Y", 4.40), ("5Y", 4.10), ("10Y", 4.20), ("30Y", 4.50)):
        cache.set(f"yield:{tenor}", pct)


def _quotes(monkeypatch, mapping):
    monkeypatch.setattr(router_mod.stream_client, "merged_quotes", lambda: mapping)



def _today() -> date:
    """The same calendar day the endpoint measures from.

    `options._years_to` counts from `datetime.now(timezone.utc).date()`, so a test that builds
    an expiry out of the RUNNER's local `_today()` is asserting against a different clock.
    The two disagree for part of every day in any zone that is not UTC -- in UTC+5:30 it is the
    five and a half hours after local midnight -- and the two tests that pin the boundary cases
    (expiry yesterday, expiry today) failed in exactly that window, on main, every day.

    Using the implementation's own clock makes them deterministic wherever CI happens to run,
    which is what these assertions were always trying to say.
    """
    return datetime.now(timezone.utc).date()


IN_A_YEAR = (_today() + timedelta(days=365)).isoformat()


def body(**over):
    out = {"spot": 100.0, "strike": 100.0, "expiry": IN_A_YEAR,
           "volatility": 0.25, "kind": "call"}
    out.update(over)
    return out


# --- the calculator says what it knows and what it was told -----------------------------------

def test_every_input_comes_back_with_where_it_came_from(client):
    r = client.post("/api/options/price", json=body())
    assert r.status_code == 200
    d = r.json()
    for field in ("spotSource", "riskFreeRateSource", "dividendYieldSource", "volatilitySource"):
        assert d[field], f"{field} must say where the figure came from"


def test_the_volatility_is_labelled_as_a_choice_not_as_data(client):
    """The whole reason this is a terminal calculator and not a workbook."""
    d = client.post("/api/options/price", json=body()).json()
    assert "USER" in d["volatilitySource"].upper()
    assert "not observed" in d["volatilitySource"].lower()


def test_a_supplied_spot_is_never_presented_as_a_market_price(client):
    d = client.post("/api/options/price", json=body(spot=123.45)).json()
    assert d["spot"] == 123.45
    assert "caller" in d["spotSource"].lower()
    assert "live" not in d["spotSource"].lower().replace("not the live feed", "")


def test_a_live_quote_is_used_and_labelled_when_only_a_ticker_is_given(client, monkeypatch):
    _quotes(monkeypatch, {"NSC": {"p": 250.0}})
    d = client.post("/api/options/price",
                    json={k: v for k, v in body(ticker="NSC").items() if k != "spot"}).json()
    assert d["spot"] == 250.0
    assert "live" in d["spotSource"].lower()


def test_no_live_quote_refuses_rather_than_prices_off_something_stale(client, monkeypatch):
    """A fabricated underlying would make every greek on the page wrong, with nothing on it to
    show that. Refusing is the only honest option."""
    _quotes(monkeypatch, {})
    r = client.post("/api/options/price",
                    json={k: v for k, v in body(ticker="ZZZZ").items() if k != "spot"})
    assert r.status_code == 503
    assert "no live quote" in r.json()["detail"]


def test_neither_a_ticker_nor_a_spot_is_refused(client):
    r = client.post("/api/options/price",
                    json={k: v for k, v in body().items() if k != "spot"})
    assert r.status_code == 400


# --- the rate is matched to the tenor ---------------------------------------------------------

def test_the_risk_free_rate_is_interpolated_to_the_expiry(client):
    """Not the 10-year for everything. This curve is inverted at the short end, so a one-month
    option priced off the long end would use a rate a full point too low."""
    short = client.post("/api/options/price", json=body(
        expiry=(_today() + timedelta(days=30)).isoformat())).json()
    long = client.post("/api/options/price", json=body(
        expiry=(_today() + timedelta(days=365 * 10)).isoformat())).json()
    assert short["riskFreeRate"] > long["riskFreeRate"]
    assert short["riskFreeRate"] == pytest.approx(0.053, abs=0.002)
    assert "interpolated" in short["riskFreeRateSource"]


def test_an_explicit_rate_overrides_the_curve_and_says_so(client):
    d = client.post("/api/options/price", json=body(riskFreeRate=0.01)).json()
    assert d["riskFreeRate"] == 0.01
    assert "caller" in d["riskFreeRateSource"].lower()


def test_no_curve_refuses_rather_than_assuming_a_rate(client, monkeypatch):
    for tenor in router_mod.YIELD_TENOR_ORDER:
        cache.set(f"yield:{tenor}", None)
    r = client.post("/api/options/price", json=body())
    assert r.status_code == 503
    assert "Treasury curve" in r.json()["detail"]


def test_a_missing_dividend_says_it_overstates_a_call(client, monkeypatch):
    """Treating an unknown dividend as zero is a choice with a direction, and the response names
    it rather than leaving the reader to work out which way they are wrong."""
    _quotes(monkeypatch, {"NSC": {"p": 250.0}})
    cache.set("fundamentals", {})
    d = client.post("/api/options/price",
                    json={k: v for k, v in body(ticker="NSC").items() if k != "spot"}).json()
    assert d["dividendYield"] == 0.0
    assert "OVERSTATES" in d["dividendYieldSource"]


def test_a_reported_dividend_becomes_a_yield(client, monkeypatch):
    _quotes(monkeypatch, {"KO": {"p": 50.0}})
    cache.set("fundamentals", {"KO": {"div": 2.0}})
    d = client.post("/api/options/price",
                    json={k: v for k, v in body(ticker="KO").items() if k != "spot"}).json()
    assert d["dividendYield"] == pytest.approx(0.04)


# --- the answer itself --------------------------------------------------------------------------

def test_the_price_matches_the_pricing_module(client):
    """The endpoint must not quietly do its own arithmetic."""
    d = client.post("/api/options/price", json=body()).json()
    expected = opt.black_scholes(100.0, 100.0, d["yearsToExpiry"], d["riskFreeRate"],
                                 0.25, d["dividendYield"], "call")["price"]
    assert d["price"] == pytest.approx(expected, abs=1e-6)


def test_put_call_parity_is_shown_and_reads_zero(client):
    """A free, strong check on the whole response, so it is on the page rather than in a test."""
    d = client.post("/api/options/price", json=body()).json()
    assert d["putCallParityGap"] == pytest.approx(0.0, abs=1e-6)
    assert d["counterpartPrice"] > 0


def test_time_value_is_the_price_less_intrinsic(client):
    d = client.post("/api/options/price", json=body(strike=80.0)).json()
    assert d["intrinsic"] == pytest.approx(20.0)
    assert d["timeValue"] == pytest.approx(d["price"] - d["intrinsic"])


def test_the_greeks_are_scaled_to_the_units_a_trader_reads(client):
    d = client.post("/api/options/price", json=body()).json()
    raw = opt.black_scholes(100.0, 100.0, d["yearsToExpiry"], d["riskFreeRate"], 0.25,
                            d["dividendYield"], "call")
    g = d["greeks"]
    assert g["vegaPer1Pct"] == pytest.approx(raw["vega"] / 100, abs=1e-6)
    assert g["rhoPer1Pct"] == pytest.approx(raw["rho"] / 100, abs=1e-6)
    assert g["thetaPerDay"] == pytest.approx(raw["theta"] / 365, abs=1e-6)
    assert g["thetaPerDay"] < 0, "a long option decays"


# --- American options ----------------------------------------------------------------------------

def test_an_american_put_prices_above_the_european_one(client):
    """The early-exercise premium, through the endpoint."""
    args = body(kind="put", spot=60.0, strike=100.0, volatility=0.25, riskFreeRate=0.08)
    eur = client.post("/api/options/price", json=dict(args, style="european")).json()
    ame = client.post("/api/options/price", json=dict(args, style="american")).json()
    assert ame["price"] > eur["price"]


def test_parity_is_not_reported_for_an_american_option(client):
    """It does not hold for them, and printing a non-zero 'gap' would invite the reader to treat
    a correct number as an error."""
    d = client.post("/api/options/price", json=body(style="american", kind="put")).json()
    assert d["putCallParityGap"] is None
    assert d["counterpartPrice"] is None


def test_the_american_response_admits_its_greeks_are_european(client):
    d = client.post("/api/options/price", json=body(style="american", kind="put")).json()
    assert "European" in d["note"] and "approximation" in d["note"]


# --- implied volatility ----------------------------------------------------------------------------

def test_a_market_price_is_solved_back_to_a_volatility(client):
    priced = client.post("/api/options/price", json=body(volatility=0.42)).json()
    solved = client.post("/api/options/price",
                         json=body(volatility=0.25, marketPrice=priced["price"])).json()
    assert solved["impliedVolatility"] == pytest.approx(0.42, abs=1e-4)
    assert "market price" in solved["impliedVolatilityNote"]


def test_an_impossible_market_price_reports_none_and_explains(client):
    d = client.post("/api/options/price", json=body(marketPrice=1e6)).json()
    assert d["impliedVolatility"] is None
    assert "no-arbitrage" in d["impliedVolatilityNote"]


def test_no_market_price_means_no_implied_volatility_claimed(client):
    d = client.post("/api/options/price", json=body()).json()
    assert d["impliedVolatility"] is None and d["impliedVolatilityNote"] is None


# --- refusals ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [
    {"strike": -1.0}, {"strike": 0.0}, {"volatility": -0.1}, {"volatility": 9.0},
    {"kind": "straddle"}, {"style": "bermudan"}, {"marketPrice": -3.0},
])
def test_bad_inputs_are_refused(client, bad):
    assert client.post("/api/options/price", json=body(**bad)).status_code in (400, 422)


def test_an_expiry_in_the_past_is_refused(client):
    r = client.post("/api/options/price",
                    json=body(expiry=(_today() - timedelta(days=1)).isoformat()))
    assert r.status_code == 400
    assert "past" in r.json()["detail"]


def test_expiring_today_is_priced_at_intrinsic_rather_than_refused(client):
    d = client.post("/api/options/price",
                    json=body(expiry=_today().isoformat(), strike=90.0)).json()
    assert d["yearsToExpiry"] == 0.0
    assert d["price"] == pytest.approx(10.0)


# --- the inputs endpoint ------------------------------------------------------------------------------

def test_the_inputs_endpoint_offers_several_volatility_windows(client, monkeypatch):
    """Plural, and labelled with their windows -- not one number called 'the' volatility."""
    _quotes(monkeypatch, {"NSC": {"p": 250.0}})
    monkeypatch.setattr(router_mod.yf_client, "fetch_history", lambda *a, **k: None)
    d = client.get("/api/options/inputs/nsc").json()
    assert set(d["realisedVolatility"]) == {f"{w}d" for w in router_mod.VOL_WINDOWS}
    assert d["ticker"] == "NSC"
    assert d["spot"] == 250.0


def test_the_inputs_note_says_volatility_is_not_observed(client, monkeypatch):
    _quotes(monkeypatch, {"NSC": {"p": 250.0}})
    monkeypatch.setattr(router_mod.yf_client, "fetch_history", lambda *a, **k: None)
    d = client.get("/api/options/inputs/nsc").json()
    assert "VOLATILITY IS NOT" in d["note"]


def test_the_inputs_endpoint_reports_a_missing_quote_rather_than_failing(client, monkeypatch):
    """The curve and the windows are still useful without a spot, so this degrades instead of
    erroring -- but the spot is null and says why."""
    _quotes(monkeypatch, {})
    monkeypatch.setattr(router_mod.yf_client, "fetch_history", lambda *a, **k: None)
    d = client.get("/api/options/inputs/zzzz").json()
    assert d["spot"] is None
    assert "no live quote" in d["spotSource"]
    assert d["curve"]["10Y"] == pytest.approx(0.042)


def test_a_short_history_does_not_get_labelled_as_a_long_window(client, monkeypatch):
    """Computing a 90-day figure from 12 closes and calling it 90-day is the kind of quiet
    mislabelling this terminal is built to avoid."""
    import pandas as pd
    _quotes(monkeypatch, {"NEW": {"p": 10.0}})
    frame = pd.DataFrame({"Close": [10.0 + i * 0.1 for i in range(40)]})
    monkeypatch.setattr(router_mod.yf_client, "fetch_history", lambda *a, **k: frame)
    d = client.get("/api/options/inputs/new").json()
    assert d["realisedVolatility"]["30d"] is not None
    assert d["realisedVolatility"]["60d"] is None
    assert d["realisedVolatility"]["90d"] is None
