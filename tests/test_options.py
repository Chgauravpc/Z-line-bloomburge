"""Option pricing, checked against identities rather than against itself.

The danger with a pricing library is that it is self-consistent and wrong: every test compares one
function's output to another's, and a shared sign error survives the lot. So the checks here are
mostly **external** -- closed-form identities that must hold whatever the implementation does:

  * put-call parity, `C - P = S.e^-qT - K.e^-rT`, which no consistent-but-wrong pair can satisfy
  * the binomial tree converging on Black-Scholes for a European option
  * greeks matched against a finite difference of the price function
  * implied volatility round-tripping the volatility it was priced with
  * a textbook worked example with published values

Where a number is asserted directly it was computed by hand or taken from a standard reference,
and the comment says which.
"""

import math

import pytest

from server import options

CALL, PUT = options.CALL, options.PUT

# Hull, *Options, Futures and Other Derivatives*, the worked European call: spot 42, strike 40,
# r 10%, sigma 20%, half a year. The published answers are 4.76 for the call and 0.81 for the put.
HULL = dict(spot=42.0, strike=40.0, t=0.5, r=0.10, sigma=0.20)


def test_the_textbook_call_and_put_match_their_published_values():
    call = options.black_scholes(**HULL, kind=CALL)["price"]
    put = options.black_scholes(**HULL, kind=PUT)["price"]
    assert call == pytest.approx(4.76, abs=0.005)
    assert put == pytest.approx(0.81, abs=0.005)


@pytest.mark.parametrize("spot,strike,t,r,sigma,q", [
    (100.0, 100.0, 1.0, 0.05, 0.20, 0.0),
    (100.0, 120.0, 0.25, 0.03, 0.45, 0.02),
    (57.5, 40.0, 2.0, 0.045, 0.15, 0.031),
    (10.0, 250.0, 0.5, 0.01, 0.90, 0.0),      # far out of the money
    (250.0, 10.0, 0.5, 0.01, 0.90, 0.0),      # far in the money
    (100.0, 100.0, 1 / 365, 0.05, 0.20, 0.0),  # one day left
])
def test_put_call_parity_holds(spot, strike, t, r, sigma, q):
    """The strongest external check available: it constrains the call and the put jointly, so a
    sign or discounting error that flattered both consistently still fails it."""
    call = options.black_scholes(spot, strike, t, r, sigma, q, CALL)["price"]
    put = options.black_scholes(spot, strike, t, r, sigma, q, PUT)["price"]
    assert options.put_call_parity_gap(call, put, spot, strike, t, r, q) == \
        pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize("kind", [CALL, PUT])
def test_the_price_sits_inside_its_arbitrage_bounds(kind):
    """An option is worth at least its discounted intrinsic value and never more than the
    underlying (a call) or the discounted strike (a put)."""
    spot, strike, t, r, sigma, q = 100.0, 90.0, 1.5, 0.04, 0.3, 0.01
    price = options.black_scholes(spot, strike, t, r, sigma, q, kind)["price"]
    fwd = options.forward(spot, t, r, q)
    floor = math.exp(-r * t) * options.intrinsic(fwd, strike, kind)
    ceiling = spot * math.exp(-q * t) if kind == CALL else strike * math.exp(-r * t)
    assert floor - 1e-12 <= price <= ceiling + 1e-12


# --- the greeks, against finite differences of the price -------------------------------------

def _price(kind, **kw):
    base = dict(spot=100.0, strike=95.0, t=0.75, r=0.04, sigma=0.28, q=0.015)
    base.update(kw)
    return options.black_scholes(kind=kind, **base)["price"]


@pytest.mark.parametrize("kind", [CALL, PUT])
def test_delta_matches_a_bump_in_spot(kind):
    h = 1e-5
    numeric = (_price(kind, spot=100.0 + h) - _price(kind, spot=100.0 - h)) / (2 * h)
    assert options.black_scholes(100.0, 95.0, 0.75, 0.04, 0.28, 0.015, kind)["delta"] == \
        pytest.approx(numeric, abs=1e-6)


@pytest.mark.parametrize("kind", [CALL, PUT])
def test_gamma_matches_a_second_bump_in_spot(kind):
    h = 1e-3
    numeric = (_price(kind, spot=100 + h) - 2 * _price(kind) + _price(kind, spot=100 - h)) / h ** 2
    assert options.black_scholes(100.0, 95.0, 0.75, 0.04, 0.28, 0.015, kind)["gamma"] == \
        pytest.approx(numeric, abs=1e-6)


@pytest.mark.parametrize("kind", [CALL, PUT])
def test_vega_matches_a_bump_in_volatility(kind):
    h = 1e-6
    numeric = (_price(kind, sigma=0.28 + h) - _price(kind, sigma=0.28 - h)) / (2 * h)
    assert options.black_scholes(100.0, 95.0, 0.75, 0.04, 0.28, 0.015, kind)["vega"] == \
        pytest.approx(numeric, abs=1e-4)


@pytest.mark.parametrize("kind", [CALL, PUT])
def test_rho_matches_a_bump_in_the_rate(kind):
    h = 1e-7
    numeric = (_price(kind, r=0.04 + h) - _price(kind, r=0.04 - h)) / (2 * h)
    assert options.black_scholes(100.0, 95.0, 0.75, 0.04, 0.28, 0.015, kind)["rho"] == \
        pytest.approx(numeric, abs=1e-3)


@pytest.mark.parametrize("kind", [CALL, PUT])
def test_theta_matches_the_passage_of_time(kind):
    """Theta is the derivative with respect to time to expiry, negated -- an option decays as the
    clock runs down. Getting the sign wrong here is the classic error and it looks plausible."""
    h = 1e-6
    numeric = -(_price(kind, t=0.75 + h) - _price(kind, t=0.75 - h)) / (2 * h)
    assert options.black_scholes(100.0, 95.0, 0.75, 0.04, 0.28, 0.015, kind)["theta"] == \
        pytest.approx(numeric, abs=1e-3)


def test_gamma_and_vega_do_not_depend_on_call_or_put():
    """They differ by a forward, which is linear in spot and carries no volatility exposure."""
    args = (100.0, 95.0, 0.75, 0.04, 0.28, 0.015)
    c = options.black_scholes(*args, CALL)
    p = options.black_scholes(*args, PUT)
    assert c["gamma"] == pytest.approx(p["gamma"])
    assert c["vega"] == pytest.approx(p["vega"])


def test_a_call_delta_is_positive_and_a_put_delta_negative():
    args = (100.0, 95.0, 0.75, 0.04, 0.28, 0.015)
    assert 0 < options.black_scholes(*args, CALL)["delta"] < 1
    assert -1 < options.black_scholes(*args, PUT)["delta"] < 0


# --- degenerate inputs, both reachable from a UI ---------------------------------------------

@pytest.mark.parametrize("kind", [CALL, PUT])
def test_at_expiry_the_option_is_worth_its_intrinsic_value(kind):
    for spot in (80.0, 100.0, 120.0):
        got = options.black_scholes(spot, 100.0, 0.0, 0.05, 0.3, 0.0, kind)
        assert got["price"] == pytest.approx(options.intrinsic(spot, 100.0, kind))
        assert got["gamma"] == 0.0 and got["vega"] == 0.0


@pytest.mark.parametrize("kind", [CALL, PUT])
def test_zero_volatility_prices_off_the_forward_not_the_spot(kind):
    """With no uncertainty the payoff is known, but it is the payoff on the FORWARD. Using spot
    would misprice every option whenever rates are not zero."""
    spot, strike, t, r = 100.0, 100.0, 1.0, 0.10
    got = options.black_scholes(spot, strike, t, r, 0.0, 0.0, kind)["price"]
    expected = math.exp(-r * t) * options.intrinsic(spot * math.exp(r * t), strike, kind)
    assert got == pytest.approx(expected)
    # A call struck at spot is worth something here; only pricing off spot would make it zero.
    assert (got > 0) if kind == CALL else (got == pytest.approx(0.0))


@pytest.mark.parametrize("bad", [
    dict(spot=-1.0), dict(strike=0.0), dict(t=-0.5), dict(sigma=-0.1), dict(kind="straddle"),
])
def test_impossible_inputs_are_refused_rather_than_priced(bad):
    args = dict(spot=100.0, strike=100.0, t=1.0, r=0.05, sigma=0.2, q=0.0, kind=CALL)
    args.update(bad)
    with pytest.raises(ValueError):
        options.black_scholes(**args)


# --- the binomial tree -----------------------------------------------------------------------

@pytest.mark.parametrize("kind", [CALL, PUT])
def test_the_tree_converges_on_black_scholes_for_a_european_option(kind):
    """Two independent methods agreeing is worth more than either agreeing with itself."""
    args = (100.0, 95.0, 1.0, 0.05, 0.25, 0.02)
    closed = options.black_scholes(*args, kind)["price"]
    tree = options.binomial(*args, kind, steps=2000, american=False)
    assert tree == pytest.approx(closed, rel=2e-3)


def test_more_steps_move_the_tree_closer():
    """If they did not, the tree would not be converging on anything and the agreement above
    would be a coincidence of one step count."""
    args = (100.0, 95.0, 1.0, 0.05, 0.25, 0.02)
    closed = options.black_scholes(*args, CALL)["price"]
    coarse = abs(options.binomial(*args, CALL, steps=25, american=False) - closed)
    fine = abs(options.binomial(*args, CALL, steps=1000, american=False) - closed)
    assert fine < coarse


def test_an_american_put_is_worth_more_than_a_european_one():
    """The early-exercise premium, and the reason the tree exists. A deep in-the-money put is the
    clearest case: the holder would rather have the strike now than at expiry."""
    args = (60.0, 100.0, 1.0, 0.08, 0.25, 0.0)
    american = options.binomial(*args, PUT, steps=800, american=True)
    european = options.binomial(*args, PUT, steps=800, american=False)
    assert american > european
    assert american >= options.intrinsic(60.0, 100.0, PUT) - 1e-9


def test_an_american_call_on_a_non_dividend_payer_is_never_exercised_early():
    """A standard result, and a good check that the tree is not exercising when it should hold:
    with q = 0 the American call must equal the European one."""
    args = (100.0, 95.0, 1.0, 0.05, 0.25, 0.0)
    american = options.binomial(*args, CALL, steps=800, american=True)
    european = options.binomial(*args, CALL, steps=800, american=False)
    assert american == pytest.approx(european, rel=1e-9)


def test_a_large_dividend_makes_early_exercise_worth_it_for_a_call():
    """The exception to the rule above: enough carry cost and the call is exercised early."""
    args = (150.0, 100.0, 1.0, 0.02, 0.20, 0.15)
    assert options.binomial(*args, CALL, steps=800, american=True) > \
        options.binomial(*args, CALL, steps=800, american=False)


def test_the_tree_refuses_inputs_with_no_risk_neutral_probability():
    with pytest.raises(ValueError):
        options.binomial(100.0, 100.0, 1.0, r=2.0, sigma=0.01, q=0.0, kind=CALL, steps=5)


# --- implied volatility ------------------------------------------------------------------------

@pytest.mark.parametrize("kind", [CALL, PUT])
@pytest.mark.parametrize("sigma", [0.05, 0.2, 0.65, 1.4])
def test_implied_volatility_recovers_the_volatility_it_was_priced_with(kind, sigma):
    spot, strike, t, r, q = 100.0, 105.0, 0.6, 0.035, 0.01
    price = options.black_scholes(spot, strike, t, r, sigma, q, kind)["price"]
    assert options.implied_volatility(price, spot, strike, t, r, q, kind) == \
        pytest.approx(sigma, abs=1e-5)


def test_implied_volatility_works_where_newton_would_struggle():
    """Deep out of the money, vega is nearly zero and Newton-Raphson divides by it. Bisection is
    slower and cannot diverge, which is the trade this module deliberately makes."""
    spot, strike, t, r, sigma = 100.0, 400.0, 0.1, 0.03, 0.8
    price = options.black_scholes(spot, strike, t, r, sigma, 0.0, CALL)["price"]
    assert price > 0
    assert options.implied_volatility(price, spot, strike, t, r, 0.0, CALL) == \
        pytest.approx(sigma, abs=1e-4)


@pytest.mark.parametrize("price", [0.0, -5.0, 1e9])
def test_an_unattainable_price_returns_none_rather_than_a_number(price):
    """No volatility produces it. Clamping to the nearest bound would report a confident figure
    for an impossible input, which is the failure this terminal exists to avoid."""
    assert options.implied_volatility(price, 100.0, 100.0, 1.0, 0.05, 0.0, CALL) is None


def test_a_price_below_intrinsic_has_no_implied_volatility():
    """It is an arbitrage, not a quote."""
    deep = options.intrinsic(200.0, 100.0, CALL) * 0.5
    assert options.implied_volatility(deep, 200.0, 100.0, 1.0, 0.05, 0.0, CALL) is None


# --- realised volatility -----------------------------------------------------------------------

def test_realised_volatility_recovers_a_known_series():
    """A series alternating by a fixed log step has a standard deviation we can write down: the
    returns are +k and -k about a mean of roughly zero, so the sample sd is about k."""
    k = 0.01
    closes = [100.0 * math.exp(k * (i % 2)) for i in range(101)]
    got = options.realised_volatility(closes)
    assert got == pytest.approx(k * math.sqrt(options.TRADING_DAYS), rel=0.01)


def test_a_flat_series_has_no_volatility():
    assert options.realised_volatility([50.0] * 40) == pytest.approx(0.0)


@pytest.mark.parametrize("closes", [[], [100.0], [100.0, 101.0]])
def test_too_little_data_gives_none_rather_than_zero(closes):
    """Zero would read as 'this stock does not move', which is a claim. None is the truth."""
    assert options.realised_volatility(closes) is None


def test_non_numeric_and_non_positive_closes_are_dropped():
    good = options.realised_volatility([100.0, 101.0, 102.0, 103.0])
    mixed = options.realised_volatility([100.0, None, 101.0, 0.0, 102.0, "x", 103.0])
    assert mixed == pytest.approx(good)


# --- the yield curve ---------------------------------------------------------------------------

CURVE = {"1M": 0.0530, "3M": 0.0525, "6M": 0.0510, "1Y": 0.0480,
         "2Y": 0.0440, "5Y": 0.0410, "10Y": 0.0420, "30Y": 0.0450}


def test_a_rate_is_interpolated_between_the_curve_points():
    """Matching the tenor matters: pricing a one-month option off the 10-year is a real error
    when the curve is inverted, as it is here at the short end."""
    assert options.interpolate_rate(CURVE, 1.5) == pytest.approx((0.0480 + 0.0440) / 2)
    assert options.interpolate_rate(CURVE, 1.0) == pytest.approx(0.0480)


def test_the_curve_is_not_extrapolated_past_its_ends():
    """A 40-year option is not something the terminal has data for, and a trend line past the long
    end would invent one."""
    assert options.interpolate_rate(CURVE, 0.001) == pytest.approx(CURVE["1M"])
    assert options.interpolate_rate(CURVE, 40.0) == pytest.approx(CURVE["30Y"])


def test_an_empty_or_unusable_curve_gives_none():
    assert options.interpolate_rate({}, 1.0) is None
    assert options.interpolate_rate({"bogus": 0.05, "10": None}, 1.0) is None


def test_partial_curves_still_interpolate():
    """Tenors go missing when a source is late, and the answer should degrade rather than fail."""
    assert options.interpolate_rate({"1Y": 0.04, "5Y": 0.05}, 3.0) == pytest.approx(0.045)
