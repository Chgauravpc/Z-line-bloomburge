"""Option pricing: Black-Scholes, a binomial tree for early exercise, and the greeks.

Deliberately **not** part of the modelling engine, and issue #37 records the argument at length.
The short version: that engine's promise is that every driver traces to a filing line item, and an
option's dominant input is **volatility**, which is not an accounting fact and never appears in a
filing. Here that is fine, because this is a calculator sitting beside a live quote rather than an
auditable workbook -- the user chooses the volatility and the answer is a number on screen, not a
citation. What the terminal owes them is to be explicit about which inputs are observed and which
are assumed, which `routers/options.py` does.

Everything in this module is a pure function of its arguments. No cache reads, no clock, no
network -- so every figure below is checked against closed-form identities and hand-worked values
rather than against itself.

Conventions, since these are the ones people get wrong:

  * Rates and volatility are **decimals per annum** (5% is 0.05), and `t` is in **years**.
  * `q` is a continuous dividend yield, not a cash amount.
  * Greeks are returned in **per-unit** terms -- vega per 1.00 of volatility, theta per year, rho
    per 1.00 of rate. Scaling vega and rho to "per 1%" and theta to "per day" is presentation, and
    is done at the router so the maths here stays dimensionally honest.
"""

from __future__ import annotations

import math

# A year of trading days. Used only to annualise realised volatility from daily closes, which is
# the one place a calendar convention has to be picked; 252 is the market standard.
TRADING_DAYS = 252

# Bisection bounds for implied volatility. 500% is far past anything a listed option trades at, so
# a solve that wants to leave the interval is telling us the price is not attainable rather than
# that the bracket is too tight.
_IV_LO, _IV_HI = 1e-6, 5.0
# Convergence is measured on the VOLATILITY bracket, not on the price difference. Deep out of the
# money the price is so insensitive to volatility that a price tolerance is met while the vol is
# still materially wrong -- a test priced at 80% recovered 80.08% that way. Bisection halves the
# bracket every pass, so 80 iterations takes 5.0 down to about 4e-24 and costs nothing.
_IV_TOL, _IV_MAX_ITER = 1e-10, 80

CALL, PUT = "call", "put"


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _check(spot: float, strike: float, t: float, sigma: float, kind: str) -> None:
    if kind not in (CALL, PUT):
        raise ValueError(f"kind must be {CALL!r} or {PUT!r}, got {kind!r}")
    if spot <= 0 or strike <= 0:
        raise ValueError("spot and strike must be positive")
    if t < 0:
        raise ValueError("time to expiry cannot be negative")
    if sigma < 0:
        raise ValueError("volatility cannot be negative")


def intrinsic(spot: float, strike: float, kind: str) -> float:
    return max(spot - strike, 0.0) if kind == CALL else max(strike - spot, 0.0)


def forward(spot: float, t: float, r: float, q: float = 0.0) -> float:
    """The forward price. What the spot is worth at expiry once carry is accounted for."""
    return spot * math.exp((r - q) * t)


def d1_d2(spot: float, strike: float, t: float, r: float, sigma: float,
          q: float = 0.0) -> tuple[float, float]:
    vol_t = sigma * math.sqrt(t)
    d1 = (math.log(spot / strike) + (r - q + 0.5 * sigma * sigma) * t) / vol_t
    return d1, d1 - vol_t


def black_scholes(spot: float, strike: float, t: float, r: float, sigma: float,
                  q: float = 0.0, kind: str = CALL) -> dict:
    """Price and greeks for a European option, with a continuous dividend yield.

    The two degenerate cases are handled explicitly rather than left to divide by zero, because
    both are reachable from a UI: an option at expiry, and a user who typed zero volatility.
    Neither is an error -- at expiry the option is worth its intrinsic value, and with no
    volatility it is worth the discounted intrinsic value of the *forward*, which is not the same
    thing and is the answer people expect to see.
    """
    _check(spot, strike, t, sigma, kind)
    disc_r, disc_q = math.exp(-r * t), math.exp(-q * t)

    if t == 0 or sigma == 0:
        fwd = forward(spot, t, r, q)
        price = disc_r * intrinsic(fwd, strike, kind)
        # Delta is the discounted probability of finishing in the money, which with no
        # uncertainty is 0 or 1. At the strike exactly it is undefined; 0 is the conventional
        # reading and the position is worthless either way.
        itm = (fwd > strike) if kind == CALL else (fwd < strike)
        sign = 1.0 if kind == CALL else -1.0
        return {"price": price, "delta": sign * disc_q if itm else 0.0, "gamma": 0.0,
                "vega": 0.0, "theta": 0.0, "rho": 0.0,
                "d1": None, "d2": None, "forward": fwd}

    d1, d2 = d1_d2(spot, strike, t, r, sigma, q)
    nd1, nd2 = _norm_cdf(d1), _norm_cdf(d2)
    pdf1 = _norm_pdf(d1)
    sqrt_t = math.sqrt(t)

    if kind == CALL:
        price = spot * disc_q * nd1 - strike * disc_r * nd2
        delta = disc_q * nd1
        theta = (-spot * pdf1 * sigma * disc_q / (2 * sqrt_t)
                 - r * strike * disc_r * nd2
                 + q * spot * disc_q * nd1)
        rho = strike * t * disc_r * nd2
    else:
        price = strike * disc_r * (1 - nd2) - spot * disc_q * (1 - nd1)
        delta = -disc_q * (1 - nd1)
        theta = (-spot * pdf1 * sigma * disc_q / (2 * sqrt_t)
                 + r * strike * disc_r * (1 - nd2)
                 - q * spot * disc_q * (1 - nd1))
        rho = -strike * t * disc_r * (1 - nd2)

    return {
        "price": price,
        "delta": delta,
        # Gamma and vega do not depend on call/put: the two differ by a forward, which is linear
        # in spot and has no volatility exposure.
        "gamma": disc_q * pdf1 / (spot * sigma * sqrt_t),
        "vega": spot * disc_q * pdf1 * sqrt_t,
        "theta": theta,
        "rho": rho,
        "d1": d1, "d2": d2,
        "forward": forward(spot, t, r, q),
    }


def binomial(spot: float, strike: float, t: float, r: float, sigma: float, q: float = 0.0,
             kind: str = CALL, steps: int = 500, american: bool = True) -> float:
    """Cox-Ross-Rubinstein tree. The reason it exists is early exercise.

    An American call on a non-dividend-paying stock is never worth exercising early, so it prices
    as European; an American **put** frequently is, and so is a call on a stock paying enough
    dividend. Rather than special-case those, the tree takes the max of exercising and holding at
    every node and lets the answer fall out.

    Backward induction over a recombining tree, so this is O(steps^2) and acyclic -- there is no
    iteration to converge, which is why it can be checked against Black-Scholes directly.
    """
    _check(spot, strike, t, sigma, kind)
    if steps < 1:
        raise ValueError("steps must be at least 1")
    if t == 0:
        return intrinsic(spot, strike, kind)

    dt = t / steps
    if sigma == 0:
        # No tree to build: the stock grows at the carry rate with certainty.
        return math.exp(-r * t) * intrinsic(forward(spot, t, r, q), strike, kind)

    u = math.exp(sigma * math.sqrt(dt))
    d = 1.0 / u
    disc = math.exp(-r * dt)
    p = (math.exp((r - q) * dt) - d) / (u - d)
    if not 0.0 <= p <= 1.0:
        # Only reachable with an absurd rate against a tiny volatility. A negative probability
        # would still produce a number, and it would be meaningless, so refuse instead.
        raise ValueError("no risk-neutral probability exists for these inputs "
                         "-- the carry rate is too large for this volatility and step count")

    # Terminal payoffs, then fold back. `values[i]` is the node with i up-moves.
    values = [intrinsic(spot * (u ** i) * (d ** (steps - i)), strike, kind)
              for i in range(steps + 1)]
    for step in range(steps - 1, -1, -1):
        for i in range(step + 1):
            hold = disc * (p * values[i + 1] + (1 - p) * values[i])
            if american:
                exercise = intrinsic(spot * (u ** i) * (d ** (step - i)), strike, kind)
                values[i] = max(hold, exercise)
            else:
                values[i] = hold
    return values[0]


def implied_volatility(price: float, spot: float, strike: float, t: float, r: float,
                       q: float = 0.0, kind: str = CALL) -> float | None:
    """The volatility that reproduces a traded price, by bisection. None if there is not one.

    Bisection rather than Newton-Raphson on purpose. Vega collapses toward zero for deep
    in- or out-of-the-money options, and Newton divides by it -- so the fast method is least
    reliable exactly where a user is most likely to be looking. Bisection cannot diverge, and a
    few hundred iterations of a closed form is not a cost worth optimising.

    Returns None rather than a number when the price is outside the no-arbitrage bounds, which is
    the honest answer: no volatility produces it, and clamping to the nearest bound would report a
    confident figure for an impossible input.
    """
    _check(spot, strike, t, 0.0, kind)
    if price <= 0 or t <= 0:
        return None

    lo_price = black_scholes(spot, strike, t, r, _IV_LO, q, kind)["price"]
    hi_price = black_scholes(spot, strike, t, r, _IV_HI, q, kind)["price"]
    if price < lo_price or price > hi_price:
        return None

    lo, hi = _IV_LO, _IV_HI
    for _ in range(_IV_MAX_ITER):
        if hi - lo < _IV_TOL:
            break
        mid = 0.5 * (lo + hi)
        if black_scholes(spot, strike, t, r, mid, q, kind)["price"] > price:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def realised_volatility(closes: list[float], periods_per_year: int = TRADING_DAYS) -> float | None:
    """Annualised standard deviation of log returns. None when there is not enough data.

    The sample standard deviation (n-1) rather than the population one: these closes are a sample
    of the process, not the whole of it. Two closes give one return and no dispersion to measure,
    so the floor is three.
    """
    prices = [float(c) for c in closes if isinstance(c, (int, float)) and c > 0]
    if len(prices) < 3:
        return None
    rets = [math.log(b / a) for a, b in zip(prices, prices[1:])]
    mean = sum(rets) / len(rets)
    var = sum((x - mean) ** 2 for x in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(periods_per_year)


def interpolate_rate(curve: dict[str, float], years: float) -> float | None:
    """A rate for an arbitrary tenor, linearly interpolated across the Treasury curve.

    Matching the tenor matters: pricing a one-month option off the 10-year yield is a real error
    when the curve is steep or inverted. Outside the curve's range the nearest point is used
    rather than extrapolated -- a 40-year option is not a thing the terminal has data for, and
    running a trend line past the long end would invent one.

    `curve` maps tenor labels ('1M', '2Y', '10Y') to rates as decimals.
    """
    points = sorted(
        (yrs, rate) for label, rate in (curve or {}).items()
        if (yrs := _tenor_years(label)) is not None
        and isinstance(rate, (int, float))
    )
    if not points:
        return None
    if years <= points[0][0]:
        return points[0][1]
    if years >= points[-1][0]:
        return points[-1][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x0 <= years <= x1:
            if x1 == x0:
                return y0
            return y0 + (y1 - y0) * (years - x0) / (x1 - x0)
    return points[-1][1]


def _tenor_years(label: str) -> float | None:
    text = str(label).strip().upper()
    if len(text) < 2:
        return None
    unit, number = text[-1], text[:-1]
    try:
        value = float(number)
    except ValueError:
        return None
    if unit == "M":
        return value / 12.0
    if unit == "Y":
        return value
    if unit == "W":
        return value / 52.0
    if unit == "D":
        return value / 365.0
    return None


def put_call_parity_gap(call_price: float, put_price: float, spot: float, strike: float,
                        t: float, r: float, q: float = 0.0) -> float:
    """`C - P - (S.e^-qT - K.e^-rT)`, which must be zero for European options.

    Exposed rather than kept in the tests because it is the cheapest possible check on a set of
    inputs, and a caller pricing both legs may as well see it.
    """
    return (call_price - put_price
            - (spot * math.exp(-q * t) - strike * math.exp(-r * t)))
