"""Options calculator: live spot, a tenor-matched risk-free rate, and volatility the user chooses.

This lives in the terminal rather than in the modelling engine, and issue #37 records why at
length. The engine's promise is that every driver traces to a filing line item; an option's
dominant input is volatility, which is not an accounting fact and appears in no filing. A workbook
whose Sources sheet read "volatility: user-supplied" would be a guess wearing a citation.

Here the trade is different and honest. Someone pricing an option wants a number **now, beside a
live quote**, and there is nothing to audit in a closed form over five inputs. So the obligation is
not provenance-to-a-filing but **saying which inputs are observed and which are assumed** -- every
figure this router returns carries a `source`, and the one the answer is most sensitive to is
labelled as the user's choice rather than dressed up as data.

Two things this deliberately does not do:

  * **Invent a spot.** No live quote means no price, and the response says so. A stale or
    fabricated underlying would make every greek on the page wrong in a way nothing on it shows.
  * **Default the volatility silently.** Trailing realised volatility is offered as a *suggestion*
    with the window it came from, and the caller has to pass one.
"""

from __future__ import annotations

import asyncio
import math
from datetime import date, datetime, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from server import options, stream_client, yf_client
from server.cache import cache
from server.config import YIELD_TENOR_ORDER

router = APIRouter()

# Windows offered as realised-volatility suggestions, in trading days. Short enough to reflect the
# current regime, long enough that a single gap does not dominate; these are the conventional
# three, and offering several makes the choice visible rather than picking one silently.
VOL_WINDOWS = (30, 60, 90)

# Realised volatility needs daily closes. A year of them covers the longest window with room for
# holidays and the odd missing print.
_VOL_PERIOD = "1Y"

_DAYS_PER_YEAR = 365.0


def _curve() -> dict[str, float]:
    """The Treasury curve as decimals. Percent in the cache, decimals everywhere in the maths."""
    out = {}
    for tenor in YIELD_TENOR_ORDER:
        val = cache.get(f"yield:{tenor}")
        if isinstance(val, (int, float)):
            out[tenor] = val / 100.0
    return out


def _years_to(expiry: date, today: date | None = None) -> float:
    """Calendar years to expiry. Actual/365, which is the convention Black-Scholes is quoted on.

    "Today" is the **UTC** calendar day -- the convention everything else here dates by, including
    `asOf` below and `builder.prepared_line()` in the modelling engine. Worth stating because it
    is not free: it decides whether an option sitting on the boundary is live or expired, and
    anything comparing against a LOCAL date disagrees with it for part of every day. Not
    hypothetical -- the tests for the two boundary cases did exactly that, and failed for five and
    a half hours a day in UTC+5:30.

    **A US-listed option expires on a New York calendar day, not a UTC one**, so between 20:00 and
    midnight ET this reports an option expiring "today" in the market's own terms as still having a
    day to run. Left as UTC deliberately rather than changed in passing: `America/New_York` would
    be the first timezone convention in this codebase and needs `tzdata` on Windows, which is a
    decision about the whole terminal rather than about this function.
    """
    return (expiry - (today or datetime.now(timezone.utc).date())).days / _DAYS_PER_YEAR


def _live_spot(ticker: str) -> tuple[float | None, str]:
    quote = (stream_client.merged_quotes() or {}).get(ticker) or {}
    price = quote.get("p")
    if not isinstance(price, (int, float)) or price <= 0:
        return None, f"no live quote for {ticker} -- the terminal has no price to work from"
    return float(price), "live quote from the terminal's feed"


async def _realised(ticker: str) -> tuple[dict[str, float | None], int]:
    """Trailing realised volatility over each window, and how many closes were available."""
    try:
        frame = await asyncio.to_thread(yf_client.fetch_history, ticker, "1y", "1d")
    except Exception:
        return {f"{w}d": None for w in VOL_WINDOWS}, 0
    if frame is None or getattr(frame, "empty", True):
        return {f"{w}d": None for w in VOL_WINDOWS}, 0

    closes = [float(c) for c in frame["Close"].tolist()
              if isinstance(c, (int, float)) and c == c and c > 0]
    out = {}
    for window in VOL_WINDOWS:
        # window + 1 closes give `window` returns. Fewer means the window is not covered, and
        # silently computing it over whatever exists would label a 12-day figure as 90-day.
        out[f"{window}d"] = (options.realised_volatility(closes[-(window + 1):])
                             if len(closes) >= window + 1 else None)
    return out, len(closes)


def _dividend_yield(ticker: str, spot: float | None) -> tuple[float | None, str]:
    """Annual dividend rate over price. A yield, since that is what the maths takes."""
    funds = (cache.get("fundamentals") or {}).get(ticker) or {}
    rate = funds.get("div")
    if not isinstance(rate, (int, float)) or not spot:
        return None, "not available"
    if rate <= 0:
        return 0.0, "no dividend reported"
    return round(rate / spot, 6), f"annual dividend rate {rate} over the live price"


class InputsResponse(BaseModel):
    ticker: str
    asOf: str
    spot: float | None
    spotSource: str
    dividendYield: float | None
    dividendYieldSource: str
    curve: dict[str, float]
    realisedVolatility: dict[str, float | None]
    realisedVolatilityWindowsUsed: int
    note: str


@router.get("/api/options/inputs/{ticker}", response_model=InputsResponse)
async def get_inputs(ticker: str):
    """Everything the terminal can observe, each labelled with where it came from.

    Volatility is offered here as trailing realised figures, plural and with their windows, rather
    than as one number called "the" volatility. The caller picks; that is the point.
    """
    t = (ticker or "").upper().strip()
    if not t:
        raise HTTPException(400, "a ticker is required")

    spot, spot_source = _live_spot(t)
    div, div_source = _dividend_yield(t, spot)
    realised, n_closes = await _realised(t)

    return InputsResponse(
        ticker=t,
        asOf=datetime.now(timezone.utc).isoformat(),
        spot=spot,
        spotSource=spot_source,
        dividendYield=div,
        dividendYieldSource=div_source,
        curve=_curve(),
        realisedVolatility=realised,
        realisedVolatilityWindowsUsed=n_closes,
        note=("Spot, the curve and the dividend yield are observed. VOLATILITY IS NOT -- the "
              "realised figures are what the stock has done, not what it will do, and choosing "
              "among them is the judgement this calculator cannot make for you."),
    )


class PriceRequest(BaseModel):
    ticker: str | None = None
    spot: float | None = Field(None, gt=0)
    strike: float = Field(..., gt=0)
    expiry: date
    volatility: float = Field(..., ge=0, le=5.0)
    kind: str = "call"
    style: str = "european"
    riskFreeRate: float | None = None
    dividendYield: float | None = None
    marketPrice: float | None = Field(None, gt=0)
    steps: int = Field(500, ge=10, le=2000)


class PriceResponse(BaseModel):
    ticker: str | None
    asOf: str
    spot: float
    spotSource: str
    strike: float
    expiry: str
    yearsToExpiry: float
    riskFreeRate: float
    riskFreeRateSource: str
    dividendYield: float
    dividendYieldSource: str
    volatility: float
    volatilitySource: str
    kind: str
    style: str
    price: float
    intrinsic: float
    timeValue: float
    forward: float
    greeks: dict[str, float]
    impliedVolatility: float | None
    impliedVolatilityNote: str | None
    putCallParityGap: float | None
    counterpartPrice: float | None
    note: str


@router.post("/api/options/price", response_model=PriceResponse)
def price_option(req: PriceRequest):
    kind = (req.kind or "").lower().strip()
    style = (req.style or "european").lower().strip()
    if kind not in (options.CALL, options.PUT):
        raise HTTPException(400, "kind must be 'call' or 'put'")
    if style not in ("european", "american"):
        raise HTTPException(400, "style must be 'european' or 'american'")

    ticker = (req.ticker or "").upper().strip() or None

    # Declared `| None` because the live-quote branch below can yield None and is guarded one
    # line later. Without this mypy infers `float` from the first branch and reports the guarded
    # assignment as an error. A bare annotation emits no bytecode inside a function.
    spot: float | None
    # An explicitly supplied spot wins -- someone may be pricing a hypothetical -- but it is
    # labelled as theirs so the output never implies a market price it did not use.
    if req.spot is not None:
        spot, spot_source = float(req.spot), "supplied by the caller, not the live feed"
    elif ticker:
        spot, spot_source = _live_spot(ticker)
        if spot is None:
            raise HTTPException(
                503, f"no live quote for {ticker}. Pass `spot` explicitly to price a hypothetical "
                     f"-- pricing off a stale or invented underlying would make every figure here "
                     f"wrong with nothing on the page to show it")
    else:
        raise HTTPException(400, "either `ticker` (for a live spot) or an explicit `spot`")

    years = _years_to(req.expiry)
    if years < 0:
        raise HTTPException(400, f"{req.expiry} is in the past")

    rate: float | None
    if req.riskFreeRate is not None:
        rate, rate_source = float(req.riskFreeRate), "supplied by the caller"
    else:
        rate = options.interpolate_rate(_curve(), years)
        if rate is None:
            raise HTTPException(
                503, "the Treasury curve is unavailable, so there is no risk-free rate to use. "
                     "Pass `riskFreeRate` explicitly rather than have one assumed")
        # Tenor-matched, not the 10-year: pricing a one-month option off the long end is a real
        # error whenever the curve is steep or inverted.
        rate_source = f"Treasury curve, interpolated to {years:.3f} years"

    div: float | None
    if req.dividendYield is not None:
        div, div_source = float(req.dividendYield), "supplied by the caller"
    elif ticker:
        div, div_source = _dividend_yield(ticker, spot)
        if div is None:
            div, div_source = 0.0, "no dividend data -- treated as zero, which OVERSTATES a call"
    else:
        div, div_source = 0.0, "no ticker given -- treated as zero"

    sigma = float(req.volatility)
    american = style == "american"

    if american:
        price = options.binomial(spot, req.strike, years, rate, sigma, div, kind,
                                 steps=req.steps, american=True)
        # Greeks come from the closed form. For a European option that is exact; for an American
        # one it is the European sensitivity, which is a real approximation and is said so in the
        # note rather than left for the reader to assume otherwise.
        greeks = options.black_scholes(spot, req.strike, years, rate, sigma, div, kind)
    else:
        greeks = options.black_scholes(spot, req.strike, years, rate, sigma, div, kind)
        price = greeks["price"]

    # The counterpart leg, so put-call parity can be shown rather than asserted. European only:
    # parity does not hold for American options, and printing a "gap" for them would invite the
    # reader to treat a correct number as an error.
    counterpart = None
    parity_gap = None
    if not american:
        other = options.PUT if kind == options.CALL else options.CALL
        counterpart = options.black_scholes(spot, req.strike, years, rate, sigma, div,
                                            other)["price"]
        call_p, put_p = ((price, counterpart) if kind == options.CALL
                         else (counterpart, price))
        parity_gap = options.put_call_parity_gap(call_p, put_p, spot, req.strike, years, rate, div)

    implied = None
    implied_note = None
    if req.marketPrice is not None:
        implied = options.implied_volatility(req.marketPrice, spot, req.strike, years, rate,
                                             div, kind)
        implied_note = (
            f"solved from a market price of {req.marketPrice}"
            if implied is not None else
            f"no volatility reproduces {req.marketPrice} at this spot and strike -- the price is "
            f"outside the no-arbitrage bounds, so none is reported rather than one clamped to the "
            f"nearest attainable figure")

    intrinsic = options.intrinsic(spot, req.strike, kind)
    scale = math.exp(-div * years)

    return PriceResponse(
        ticker=ticker,
        asOf=datetime.now(timezone.utc).isoformat(),
        spot=round(spot, 6),
        spotSource=spot_source,
        strike=req.strike,
        expiry=req.expiry.isoformat(),
        yearsToExpiry=round(years, 6),
        riskFreeRate=round(rate, 6),
        riskFreeRateSource=rate_source,
        dividendYield=round(div, 6),
        dividendYieldSource=div_source,
        volatility=sigma,
        volatilitySource="CHOSEN BY THE USER -- not observed, and not derivable from any filing",
        kind=kind,
        style=style,
        price=round(price, 6),
        intrinsic=round(intrinsic, 6),
        timeValue=round(price - intrinsic, 6),
        forward=round(options.forward(spot, years, rate, div), 6),
        greeks={
            "delta": round(greeks["delta"], 6),
            "gamma": round(greeks["gamma"], 8),
            # Per 1% of volatility and per 1% of rate, and theta per calendar day: the units a
            # trader reads. The maths stays per-unit; this is presentation.
            "vegaPer1Pct": round(greeks["vega"] / 100.0, 6),
            "thetaPerDay": round(greeks["theta"] / _DAYS_PER_YEAR, 6),
            "rhoPer1Pct": round(greeks["rho"] / 100.0, 6),
        },
        impliedVolatility=(round(implied, 6) if implied is not None else None),
        impliedVolatilityNote=implied_note,
        putCallParityGap=(round(parity_gap, 9) if parity_gap is not None else None),
        counterpartPrice=(round(counterpart, 6) if counterpart is not None else None),
        note=("Greeks are Black-Scholes sensitivities. For an American option the PRICE comes from "
              f"a {req.steps}-step binomial tree that allows early exercise, but the greeks are "
              "the European ones -- an approximation, and a closer one the less early exercise is "
              "worth." if american else
              f"European option, priced in closed form. Put-call parity is shown as a check and "
              f"must read zero. Discounted forward {round(spot * scale, 4)} at the chosen "
              f"volatility of {sigma:.1%}."),
    )
