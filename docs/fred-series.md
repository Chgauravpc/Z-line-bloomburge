# FRED macro series reference

What each FRED-sourced macro number on the terminal actually measures, in what units, and the
caveats that decide whether it answers a given question. The terminal reports the *level*; this
is the *meaning*. The copilot reaches this file through `search_docs`, so a question like "is the
PCE figure core or headline?" or "is GDP growth annualized?" is answered from here rather than
guessed.

Sourced from FRED's public no-key CSV endpoint (`fred_client.py`); series IDs are pinned in
`config.FRED_YIELD_SERIES` and `config.FRED_MACRO_SERIES`. The CSV endpoint returns observations
only — no methodology — which is why this reference is maintained by hand.

## PCE inflation (PCEPI)

The **headline** PCE price index — all items, including food and energy. The terminal displays
its **year-over-year percent change**, computed in-app from the index level (see
`fred_client.fetch_latest_yoy_pct`), not a pre-computed rate.

Caveats that change the answer:
- This is **headline, not core**. Core PCE (which strips food and energy) is a *different* series
  (`PCEPILFE`) and is **not** what the terminal shows. If someone asks about "core PCE" or "the
  Fed's preferred core gauge," the displayed number is not it — say so.
- PCE is the Fed's preferred inflation gauge, but it is **not CPI**. PCE typically runs below CPI
  because of different weights and formula; do not treat the two as interchangeable.
- Monthly, seasonally adjusted, and revised — the latest month can move in later releases.

## Fed funds rate (DFF)

The **daily effective federal funds rate** — the volume-weighted median rate at which banks
actually lend reserves overnight, in percent. Seasonally unadjusted; a daily series.

Caveats:
- This is the **effective** market rate, *not* the FOMC's **target range** (the policy
  announcement). The effective rate trades inside the target band; they are close but not the
  same number. A question about "the Fed's target" is about the range, which this series does not
  give directly.
- Being daily, it can twitch around quarter-end and month-end funding pressures without any
  policy change.

## Unemployment rate (UNRATE)

The **U-3** unemployment rate — unemployed as a percent of the civilian labor force, seasonally
adjusted, monthly, from the BLS household survey.

Caveats:
- U-3 excludes discouraged and marginally attached workers and counts part-time-for-economic-
  reasons as employed. Broader measures (U-6) run higher; if asked about "real" or "underemploy-
  ment," U-3 is the narrow official rate.
- A labor-force denominator means the rate can fall because people *leave* the labor force, not
  only because they find work.

## Real GDP growth (A191RL1Q225SBEA)

**Real GDP, percent change from the preceding quarter, at a seasonally adjusted annual rate
(SAAR).** "Real" means inflation-adjusted (chained dollars).

Caveats:
- **Annualized**: the figure is the quarterly change *compounded to a yearly pace*, not the raw
  quarter-over-quarter change and not a year-over-year change. A 0.5% quarter shows as ~2.0%.
- Quarterly and heavily revised — advance, second, and third estimates for the same quarter can
  differ materially.

## Treasury yields (DGS1MO, DGS6MO, DGS1, DGS2, DGS20)

**Constant-maturity nominal Treasury yields**, in percent, from the Treasury's daily par yield
curve. The terminal fills the tenors yfinance does not expose (1M, 6M, 1Y, 2Y, 20Y) from these;
the others (3M, 5Y, 10Y, 30Y) come from market data. The 2s10s spread is derived, in basis
points.

Caveats:
- **Constant-maturity** = interpolated to a fixed tenor from actively traded issues; it is not
  the yield of one specific bond.
- **Nominal**, not real (not TIPS/inflation-linked). A question about real yields is a different
  series.
- An inverted curve (2s10s negative) is the classic recession signal, but it is a signal, not a
  forecast — describe it, do not predict from it.

## Not from FRED

The **VIX** and the **dollar index (DXY)** on the macro screen come from market data (yfinance),
not FRED, and carry no FRED methodology. Commodities, FX, and equity indices are likewise market
data. This file covers only the FRED-sourced series above.
