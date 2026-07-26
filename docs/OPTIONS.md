# Options Calculator

A calculator in the terminal, beside the live quote on a company page. Black-Scholes for European
options, a binomial tree for American ones, the greeks, and implied volatility solved from a market
price.

## 1. Why this is not in the modelling engine

It was Phase 9 of the Task 11 roadmap (issue #37) and was **excluded from the modelling engine on
the merits**, not deferred. The argument is worth keeping here because it is the same argument that
shapes what this calculator shows.

The engine's promise is that *every driver traces to a source filing line item*. Black-Scholes'
inputs do not cooperate:

| Input | Provenance |
| --- | --- |
| Strike, expiry | The contract — fine |
| Risk-free rate | Treasury curve — sourced, fine |
| Spot | A live quote, **stale the moment a file is written** |
| **Volatility** | **Nowhere** |

Volatility is not in any filing and never will be, because it is not an accounting fact. It is also
not a minor input — it is the one the answer is most sensitive to. Every other model that met an
unsourceable driver had an escape: the DCF's discount rate became *derived* from beta and the
Treasury curve; SOTP and precedent transactions demand a user-named source per row. Volatility has
none.

Two structural blockers reinforced it. Implied volatility is a root-find, and the workbook test
harness is a single-pass acyclic walk with no fixed-point concept — the same veto that rules out
iterative circularity. And an option is not shaped like a spec: no company, no periods, no sections.

**Difficulty was never the issue.** A binomial tree is acyclic backward induction and would build in
that engine perfectly well. The issue is that a workbook whose Sources sheet read
`volatility: user-supplied` would be a guess wearing a citation.

Here the trade is different and honest. Someone pricing an option wants a number **now, beside a
live quote**; there is nothing to audit in a closed form over five inputs. So the obligation is not
provenance-to-a-filing, it is **saying which inputs were observed and which were assumed**.

## 2. What that means in practice

Every figure the API returns carries a `source`, and the response is built so the one number that
drives the answer cannot be mistaken for data:

```
spotSource            "live quote from the terminal's feed"
riskFreeRateSource    "Treasury curve, interpolated to 0.247 years"
dividendYieldSource   "annual dividend rate 1.08 over the live price"
volatilitySource      "CHOSEN BY THE USER -- not observed, and not derivable from any filing"
```

Three refusals follow from the same principle:

- **No live quote, no price.** `POST /api/options/price` returns 503 rather than falling back to a
  cached or stale underlying. Every greek on the page would be wrong and nothing on it would show
  that. A caller who genuinely wants a hypothetical passes `spot` explicitly, and the response then
  says the spot was theirs.
- **No Treasury curve, no assumed rate.** 503, with the same reasoning.
- **No default volatility.** The realised figures are offered as *suggestions*, plural, each with
  its window. The caller has to choose one, because choosing is the judgement the terminal cannot
  make.

An unknown dividend is treated as zero — but the response says so *and says which way it is wrong*:
`"no dividend data -- treated as zero, which OVERSTATES a call"`.

## 3. The rate is matched to the tenor

`options.interpolate_rate` interpolates linearly across the whole curve (`1M` … `30Y`) to the
option's own expiry. Pricing a one-month option off the 10-year yield is a real error whenever the
curve is steep or inverted, and both happen.

Outside the curve's range the nearest point is used rather than extrapolated: a 40-year option is
not something the terminal has data for, and running a trend line past the long end would invent
one. Gaps are handled the same way — a live run had only five of the nine tenors populated, and
interpolation between the survivors is the right degradation.

## 4. Volatility

`realisedVolatility` reports the annualised standard deviation of daily log returns over 30, 60 and
90 trading days, using the sample standard deviation and √252.

**A window is reported only if it is covered.** With 40 closes the 30-day figure appears and the
60- and 90-day ones read `null`. Computing a 90-day number from 40 closes and labelling it 90-day is
exactly the quiet mislabelling this terminal exists to avoid. Fewer than three closes gives `null`
rather than `0.0`, because zero would read as "this stock does not move", which is a claim.

**Implied volatility** is solved by bisection, not Newton-Raphson. Vega collapses toward zero for
deep in- or out-of-the-money options and Newton divides by it, so the fast method is least reliable
exactly where a user is most likely to be looking. Convergence is measured on the **volatility
bracket**, not the price difference — a test priced at 80% recovered 80.08% when the price tolerance
was the criterion, because deep out of the money the price barely moves with vol.

A price outside the no-arbitrage bounds returns `null` and an explanation. Clamping to the nearest
attainable figure would report a confident number for an impossible input.

## 5. European and American

European options are priced in closed form. American ones use a Cox-Ross-Rubinstein tree that takes
the max of exercising and holding at every node, so early exercise falls out rather than being
special-cased.

Two results the tests pin, because they are how you know the tree is right:

- An American **call** on a non-dividend-paying stock equals the European one — it is never worth
  exercising early. If the tree exercised anyway, this would break.
- An American **put** is worth strictly more, and a call on a stock paying a large enough dividend
  is too.

**Put-call parity is reported for European options and withheld for American ones.** It does not
hold for American options, and printing a non-zero "gap" would invite a reader to treat a correct
number as an error.

For an American option the **price** comes from the tree but the **greeks** are the Black-Scholes
ones. That is a real approximation, closer the less early exercise is worth, and the response note
says so rather than leaving the reader to assume otherwise.

## 6. HTTP surface

| Endpoint | Behaviour |
| --- | --- |
| `GET /api/options/inputs/{ticker}` | What the terminal can observe: live spot, dividend yield, the Treasury curve, realised volatility per window. Degrades rather than fails — a missing quote gives `spot: null` with the reason, and the curve is still useful. |
| `POST /api/options/price` | Price, greeks, the counterpart leg, the parity check, and optionally implied volatility from a `marketPrice`. 503 when a required *observable* is missing; 400 for a bad input. |

Greeks are returned in the units a trader reads — vega per 1% of volatility, rho per 1% of rate,
theta per calendar day. The pricing module keeps them per-unit; the scaling is presentation and
happens at the router so the maths stays dimensionally honest.

## 7. Tests

`tests/test_options.py` (60) proves the maths, and deliberately **not against itself** — a pricing
library that is self-consistent and wrong passes any test comparing one of its functions to
another. The checks are external:

- **Put-call parity**, which constrains the call and the put jointly, so a sign or discounting error
  that flattered both consistently still fails.
- **The binomial tree converging on Black-Scholes**, with a second test that more steps move it
  closer — otherwise the agreement is a coincidence of one step count.
- **Every greek against a finite difference** of the price function.
- **Implied volatility round-tripping** the volatility it was priced with, including deep out of the
  money where Newton would struggle.
- **A textbook worked example** (Hull: spot 42, strike 40, r 10%, σ 20%, half a year → 4.76 call,
  0.81 put).

`tests/test_options_api.py` (34) covers the terminal's side: that sources are always present, that
volatility is labelled as a choice, that a missing quote refuses, and that parity is shown for
European options and withheld for American ones.

Both suites are offline. The endpoints were additionally smoke-tested live against real quotes: an
AAPL 90-day at-the-money call at 33.6% realised volatility priced at 23.48 with delta 0.553 and a
put-call parity gap of −0.0, implied volatility round-tripped to 0.3359 exactly, and a deep
in-the-money American put came back at 87.70 against 85.91 European.

## 8. Not built

**A live options chain.** The terminal has no options market-data feed, so strikes, expiries and
traded prices are the user's to supply. Implied volatility works from a price they paste in.

**A volatility surface or skew.** It follows from a chain, and there is no chain.

**Exotics.** Barriers, Asians and the rest need path-dependent machinery that shares nothing with
the two models here, and nothing in the terminal asks for them.
