# Modeling Copilot

A second copilot, separate from the AI console. That one answers questions about live data;
this one collects figures and hands back a downloadable Excel workbook.

**The agent builds nineteen things:** an income statement, a balance sheet, a cash-flow statement, a
linked three-statement model, an IB comparable-company analysis (comps), a DCF valuation, a
tranched debt schedule with a cash sweep, a ratio analysis, a leveraged buyout, a
precedent-transactions analysis, a merger model, a sum-of-the-parts, a debt-capacity and
covenant-headroom analysis, a 13-week cash flow, a budget variance, a real estate pro forma, an
FX hedge analysis, a bond pricing model, and a portfolio value-at-risk analysis. General
market/finance questions are out of scope here and are redirected to the terminal AI console
(⌘/Ctrl-J), which has the live-data tools.

The advertised list was widened one entry at a time as each model type was finished and tested
(`model_copilot._ADVERTISED`), rather than exposing everything in `schema.MODEL_TYPES` — which would
have offered a model the moment it existed in the engine. **That lock is now fully lifted:** every
type the engine can build is reachable, through `build_model` or through a tool of its own (comps
and ratios have their own, because they source their own figures rather than taking a spec of the
user's rows). A test asserts nothing is stranded, so a type added to the engine and left unexposed
fails the suite rather than quietly becoming dead weight a reader mistakes for a feature.

The statement builders were the last to be advertised. They had been complete and tested since v1
and held back by the comps+DCF scope lock, so nothing about them changed except that the copilot may
now offer them — plus the EBITDA reconciliation described in §3l, which they had been missing.

Code: `server/modeling/` (the engine), `server/routers/model_copilot.py` (the HTTP and LLM
surface), `zentinel-ai/src/routes/model.tsx` (the tab).

---

## 1. The problem this design solves

The known failure mode of this system is a model inventing a plausible figure and placing it
next to real ones, where the real figures make the invented one look verified. A spreadsheet
is the worst possible place for that to happen: a number sitting in a cell reads as
*computed* whether or not anything computed it, and an analyst who takes it downstream has
no way to tell the difference.

So the design does not ask the LLM to be careful. It removes the capability:

- **The LLM has exactly one path to the workbook** — the `build_model(spec)` tool.
- **A spec has no field for a derived figure.** There is nowhere to put a subtotal, a
  margin, an EBIT, a free cash flow or an enterprise value. `tests/test_modeling_engine.py`
  pins this: no section key or assumption key may collide with a derived-row key.
- **Every derived cell is written as an Excel formula** by `server/modeling/builder.py`.
  The only literals in a finished workbook are the actuals the user supplied and the
  assumption values they chose.
- **A missing input produces a question, not a guess.** `schema.validate` returns problems
  phrased as things to ask for, and `build_model` returns them to the model as
  `MISSING INPUTS — do not build yet, and do not supply these yourself.`

openpyxl does not evaluate formulas. That is the guarantee, not a limitation: nothing in
this process ever computes a number that lands in the file, so there is no path by which a
figure can appear that the spreadsheet cannot re-derive in front of the user.

### The font convention

Workbooks follow the standard banking convention, stated on each sheet in a footer legend:

| Colour | Meaning |
| --- | --- |
| **Blue** | a supplied input — someone typed it, or it was sourced from a filing |
| **Black** | a formula computed on this sheet |
| **Green** | a link from another sheet |

This is the layer that makes a model auditable at a glance: a reviewer can tell an assumption from
a calculation without clicking into cells. It is applied by `builder._mark_provenance`, a pass over
the finished sheet that reads each cell's own value — numeric literal, local formula, or formula
containing a `'Sheet'!` reference — rather than a rule each write site has to remember. So it covers
every existing template and every template added later, and it cannot miss a cell. Text is left
alone, since colouring a row label blue would assert the label was itself an input.

## 2. Line items are the user's; only accounting is fixed

There is no chart of accounts anywhere in this package. No `R&D`, no `SG&A`, no `PP&E`.

`server/modeling/schema.py` declares only the **shape** of each model — which sections
exist, how their subtotals roll into one another, which assumptions the maths needs. The
line items inside those sections come from the user, from SEC data, or from an uploaded
file, and keep their original labels. A utility's "Turbine capacity payments" and
"Wheeling and transmission fees" lay out as those rows, and the subtotal is a `SUM` over
exactly the rows that arrived.

What *is* fixed is the accounting:

| Relationship | How it is enforced |
| --- | --- |
| Section subtotal | `=SUM(<first row>:<last row>)` over the rows actually written |
| Gross profit / EBIT / net income | signed sums of section subtotals, as formulas |
| Tax | pre-tax income × the tax-rate assumption cell |
| Balance sheet ties | a visible `=assets−liabilities−equity` check row that must read 0 |
| Cash roll-forward | period *n* opening cash = period *n−1* closing cash |
| DCF discounting | `=1/(1+WACC)^n`, PV, terminal value, EV → equity → per share |

A relationship whose inputs are absent is **skipped**, not faked. An income statement with
no cost-of-revenue section simply has no gross-profit row, rather than a gross profit
silently equal to revenue.

The one place with a fixed row list is the DCF's free-cash-flow bridge (NOPAT + D&A − capex
− ΔNWC). That is a valuation *method*, not a chart of accounts, and its revenue base is
still the sum of the user's own revenue lines.

### Sign conventions — read off the data, not assumed

A cost block arrives in one of two conventions. An analyst typing figures uses positive
magnitudes; an exported statement carries costs as negatives (`(310.0)` → −310). Applying
`revenue − costs` to the second computes `revenue + costs` — not a formatting nit but a
wrong gross profit, in a file whose entire purpose is being right. **This was found by a
live run, not by review.**

So sections that a relationship *subtracts* are flagged `deduction=True` in the schema, and
`schema.orientation()` reads the convention off the supplied figures: all non-zero values
negative → the formula **adds** rather than subtracts. The detected convention is *disclosed*,
never applied silently — the section header reads
`Cost of revenue (supplied as negative figures)` and the build summary returns
`sectionsSuppliedAsNegatives` so the copilot can repeat it back.

A section that **mixes** signs is refused, not guessed at: "ask the user whether costs there
are positive magnitudes or already negative".

### No padding

An optional section consisting entirely of zero figures is refused —
*"omit the section entirely rather than padding it with a placeholder row"*. This is also a
live finding: asked for an income statement with no other-income data, the model invented an
"Other income/expense" line of zeros to fill the section. It changed no total, but it was a
line item nobody supplied sitting in a model someone has to audit.

The rule is scoped to *optional* sections on purpose. In a required section an all-zero
figure is ordinary data — a company with no debt has a zero liabilities line — and refusing
it would reject a true balance sheet.

## 3. Model types

Declared in `schema.MODEL_TYPES`. `*` marks a required section.

| `model_type` | Sections | Notes |
| --- | --- | --- |
| `income_statement` | `revenue*`, `cost_of_revenue`, `operating_expenses`, `other_income_expense` | Forecasts by growth assumption per section |
| `balance_sheet` | `assets*`, `liabilities*`, `equity*` | Presents supplied periods and proves they balance; does not forecast on its own (that needs working-capital and financing drivers this type does not ask for) |
| `cash_flow` | `operating*`, `investing`, `financing` | Opening cash is an assumption; later periods roll forward |
| `three_statement` | all of the above | Three linked sheets — see §5 |
| `dcf` | `revenue*` | FCF bridge, discounting, Gordon and/or exit-multiple terminal value, 5×5 sensitivity grid on WACC × whichever terminal method drives the bridge |
| `comps` | — (cross-sectional) | Peer table of trading multiples — see §3a |
| `debt_schedule` | `cash_available*` | Tranched debt, mandatory amortisation and a cash sweep — see §3b |
| `ratios` | — (driver map) | Profitability, liquidity, leverage and efficiency ratios — see §3c |
| `lbo` | `revenue*` | Sources and uses, projection, debt sweep, exit, MOIC and IRR — see §3d |
| `precedents` | — (transaction list) | Multiples paid in past deals, plus the control premium — see §3f |
| `merger` | — (two parties) | Pro-forma EPS, accretion/dilution and breakeven synergies — see §3g |
| `sotp` | — (segment list) | Each business valued on its own multiple, then summed — see §3h |

A DCF requires `forecast_periods` and at least one terminal method (`terminal_growth`,
`exit_multiple`, or both). When both are supplied the Gordon value drives the bridge and the
exit multiple sits beside it as a cross-check — the two are never averaged into a number
neither method produced.

**Scope lock.** Only `comps` (via `build_comps`) and `dcf` (via `build_model`) are offered to
the agent in v1: `_spec_doc()` advertises `dcf` alone, and the system prompt names comps + DCF
as the whole job. `income_statement`, `balance_sheet`, `cash_flow` and `three_statement` stay
in `schema.MODEL_TYPES` and keep their tests, so the engine is unchanged — they are simply not
reachable from the copilot. Re-advertising them is a one-line change to `_spec_doc()`.

### 3a. Trading comparables (comps)

Comps is cross-sectional — companies are rows, multiples are columns — so it bypasses the
statement layout and has its own builder (`templates.build_comps`) and validation branch. The
spec is `{target: {...}, peers: [...]}` rather than periods and sections.

- **The agent supplies only tickers.** `get_peer_candidates(ticker)` returns same-sector names
  ranked by market-cap proximity for the user to edit; `build_comps(target, tickers)` then
  assembles every figure **server-side** from `sec:facts` + the `fundamentals` cache. The model
  never handles a number, so the no-invented-figures guarantee holds by construction here too.
  `get_comps_financials(tickers)` exists to *show* the figures for discussion — it is explicitly
  not an input path, because `build_comps` re-reads everything itself.
- **Only the sourced actuals are literals.** Price, shares, cash, debt, revenue, operating
  income, D&A, net income and book value are written as values. Everything else is a formula:
  `MktCap = Price × Shares`, `NetDebt = Debt − Cash`, `EV = MktCap + NetDebt`,
  `EBITDA = OpInc + D&A`, the six multiples (`EV/Rev`, `EV/EBITDA`, `EV/EBIT`, `P/E`, `P/S`,
  `P/B`), the peer statistics, and the target's implied valuation.
- **Peer statistics exclude the target.** Median, mean, min and max run over *exactly* the peer
  rows. Including the target would let it drag the benchmark it is being measured against.
- **A missing metric is `n/m`,** not a guess — the text goes in the multiple cell, and Excel's
  `MEDIAN`/`AVERAGE`/`MIN`/`MAX` skip text, so one gap drops that company out of the statistics
  instead of counting it as a zero. Banks (no clean EBITDA components) are the motivating case.
  A non-positive denominator is also `n/m`, since a negative P/E is not a multiple anyone quotes.
- **Traceability.** A **Sources** sheet maps each driver → XBRL tag, form, fiscal period,
  accession and EDGAR link, and each driver cell on the main sheet carries the same as an Excel
  comment. Price and market cap are labelled market data; the rest trace to a filing line.
- **Units.** `fundamentals.mc` is in billions and `sec:facts` are absolute USD; the router
  normalises everything to USD millions (price per share, shares in millions) so the implied
  per-share value comes out in dollars. Revenue and net income come from the **annual** fields —
  the headline `rev`/`netIncome` are the latest quarter, and a quarterly revenue against an
  annual EBITDA would overstate EV/Revenue roughly fourfold. Book value is total equity, not per
  share, so every absolute figure in a row shares one unit.
- **Bounded peer set.** 3–8 peers, each company once. A comps table is a judgement: two names is
  not a peer set and twenty is a sector index, and the median of either misleads.
- **`n` on every statistic row.** A median over two of seven peers is formatted identically to a
  median over seven, and for EV/EBITDA that happens routinely — banks and any filer without a
  clean D&A tag drop out. "Peer median 9.4x" that is the average of two names is a diligence
  finding, so the count is on the page.
- **A football field.** Low / median / high implied value per share by method, plus a stacked
  horizontal bar chart of the range (openpyxl has no floating-bar type; the first series is drawn
  with no fill, which is the standard construction). The deliverable a client expects is a range:
  a single number invites agreement, a range invites the argument the valuation is actually about.

#### Forward multiples

`Fwd P/E` and `Fwd EV/Rev` sit beside their trailing counterparts, off sell-side consensus for the
**current fiscal year** (FY1). Consensus is a different kind of figure from everything else in the
table — not as-filed, not derivable from a filing, revised weekly — so it is labelled as one in
four places: the column header carries `E`, the cell comment opens with *CONSENSUS ESTIMATE — not
an as-filed figure*, an `Estimate period` column names the fiscal year and the analyst count, and
the Sources sheet writes `CONSENSUS ESTIMATE (Yahoo Finance) — n analysts` with no form and no
accession, because there is no filing behind it.

Four decisions worth stating:

- **FY1, not FY2.** Yahoo's own `forwardPE` uses next year (`+1y`), which for a December filer in
  July is an estimate seventeen months out — further than "forward" means to anyone reading a
  comps table. FY1 is the year in progress, and the sheet names it rather than implying it.
- **Forward P/E is price ÷ consensus EPS**, both per share, where trailing P/E is market cap ÷ net
  income. The estimate exists only per share, and grossing it up by a share count the consensus
  was not built from would be an invented number. The implied-valuation block knows the
  denominator is per share (`per_share` on `_MULT_COLS`) and skips the net-debt bridge and the
  division by shares, which would otherwise be applied twice.
- **Non-USD consensus is dropped, not converted.** Canadian Pacific's consensus is in CAD; dividing
  it into a USD price gives a forward P/E wrong by the exchange rate, and an FX rate is another
  figure nobody supplied. The row reads `n/m`.
- **No coverage is `n/m`,** and the trailing multiples still stand. That is the honest answer for a
  small cap, and the peer-count row shows how many peers the forward median actually covers.

### 3b. Debt schedule and cash sweep

Tranches (`{label, opening, rate, amortisation?, priority?, sweepable?}`) repay in priority order:
mandatory amortisation first, then a sweep of whatever excess cash is left. Each facility's rate
and amortisation share are **input cells**, not numbers baked into the interest formula — a rate
inside `=B12*0.075` cannot be changed by whoever reviews the model.

**Interest is charged on the opening balance.** This is the decision the whole model hangs on.
Charging it on the closing balance is *circular* — interest consumes cash, cash drives the sweep,
the sweep sets the closing balance — and Excel would need iterative calculation to settle it.
Opening-balance interest makes period *n* depend only on *n−1*: a chain, not a cycle. Three
consequences worth stating, because they are easy to get wrong later:

- It is the convention a banker expects, so this is not a compromise for the tool's benefit.
- It is the only version this repo can **verify**. The formula evaluator is a single-pass walk with
  no fixed point; a genuinely circular workbook raises rather than converging (§10).
- A "circularity switch" would not rescue an average-balance version. Multiplying a circular term
  by a switch cell still recurses into that term. And if such a model were shipped, a passing
  formula test would only prove the *broken-loop* workbook right — Excel's seed value, not its
  converged answer.

Two caps, both load-bearing. The sweep is `MIN(cash in the pool, balance after amortisation)`:
without the first it repays money the business does not have, without the second it repays more
than it owes, and either way the deleveraging looks entirely plausible. Mandatory amortisation is a
share of the **original** principal (a term loan's 1%/yr), capped at what is still outstanding, so
a facility the sweep already cleared does not amortise into a negative balance. `sweepable: false`
marks a facility that cannot be prepaid — senior notes usually — which the sweep skips rather than
merely ranking last. The sheet carries a visible check row: total sweep less the pool it came from,
which must read zero.

**The pool and the sweep are reconciled**, because they diverge. The pool is what the business
*could* apply; the sweep is what it *did*, and once the sweepable facilities are repaid or excluded
the two part company. A live run had 322.6 available to sweep and 6.0 of debt repaid printed on the
same page with nothing connecting them — both figures right, the gap between them invisible. So
`Cash sweep applied` and `Excess cash no sweepable tranche could take` are now rows of their own,
the second reading zero in an ordinary schedule and naming the leak when there is one. A facility
excluded from the sweep also says so in its own heading (`Term Loan B  (EXCLUDED from the cash
sweep)`) instead of being identifiable only by a hardcoded zero four rows down, and the exclusion
comes back in `omitted_blocks` so the copilot has to mention it.

**A revolver with no `commitment` is reported as a missing facility.** Structurally a tranche
without one *is* a term loan, so the only signal that a facility was intended and lost is what the
caller named it — matched on "revolver", "RCF", "ABL" and the like. A live run asked for "a revolver
of 120 with a 250 commitment", the commitment never reached the spec, and the workbook shipped a
fixed 120 balance that could not draw, showed no undrawn capacity and charged no commitment fee,
with nothing anywhere saying so.

#### Linking the schedule into a three-statement model is not circular

Recorded before the code, because the first instinct on reading "the P&L's interest comes from the
debt schedule, and the schedule's sweep comes from the cash flow" is that it must be a loop — and
under §10's rules a loop is unshippable, so the question decides whether the feature exists at all.

It is a chain. With interest on the **opening** balance, period *n*'s interest is fixed by period
*n−1*'s close before anything in *n* happens:

```
closing_{n-1} ─► opening_n ─► interest_n ─► net income_n ─► CFO_n ─► pool_n ─► sweep_n ─► closing_n
                                   │                                              │
                                   └──► P&L interest expense                      ├─► balance-sheet debt
                                                                                  └─► cash-flow repayment
```

Every edge points forward or back to *n−1*. Two places a cycle *would* appear, both avoidable and
both worth naming because they are the natural things to reach for:

- **The sweep pool must read the operating subtotal, not ending cash.** Ending cash includes
  financing, financing includes the repayment, and the repayment is what the pool is being used to
  compute.
- **The schedule's opening cash must read the cash flow's *beginning* cash, not its ending cash.**
  Beginning cash is the prior period's close, which is already settled.

One trap that is arithmetic rather than structural: **the figure handed to the sweep must be
pre-interest.** The waterfall deducts interest itself, so a post-interest operating cash flow
charges it twice and understates every repayment — the same error §3d records for CFADS, arriving
from the other direction. The LBO gets this right by computing `cfads` as
`ebitda + tax + capex + nwc`, deliberately excluding its own interest row.

SEC drivers added for this: `interestExpense`, to calibrate a schedule's rates against what a
company actually pays, and `debtMaturities` — the non-dimensional five-year ladder. Per-tranche
detail (`DebtInstrumentFaceAmount` and friends) is *dimensional* and therefore absent from
`companyfacts` altogether, so tranche terms are user-supplied rather than sourced. Note
`interestExpense` falls back to `InterestPaidNet` — cash interest paid rather than the P&L accrual —
for filers like Caterpillar and NextEra that tag nothing else; the provenance records which concept
was used.

### 3c. Ratio analysis

`build_ratios(ticker)` assembles the drivers server-side from `sec:facts` — the copilot passes a
ticker and nothing else — and every ratio is a formula over them:

| Group | Ratios |
| --- | --- |
| Profitability | gross / EBITDA / net margin, ROE, ROA, ROIC |
| Liquidity | current ratio, quick ratio |
| Leverage | Debt/EBITDA, Debt/equity, interest coverage |
| Efficiency | DSO, DIO, DPO, cash conversion cycle |
| Working capital | net working capital |

Four things worth knowing:

- **Intermediate steps are rows, not hidden sub-expressions.** ROIC is preceded by its effective
  tax rate, its NOPAT and its invested capital. An ROIC whose tax rate you cannot see is an ROIC
  you cannot argue with.
- **A ratio whose drivers the filing does not provide is omitted entirely** — not shown as zero. A
  bank reports no cost of revenue and no classified balance sheet, so JPM's gross margin, current
  ratio, DSO, DIO and cash conversion cycle are genuinely uncomputable; a `0.0` there would read as
  "no margin" rather than "not disclosed".
- **Every division is guarded** (`=IF(denominator=0,"n/m",…)`), because a zero denominator is
  ordinary here: a debt-free company reports no interest expense. The guard names the denominator
  explicitly rather than inferring it from the formula text — DSO ends in `*365`, and a guard
  parsed from the last division would test `revenue*365` instead of `revenue`.
- **Gross margin prefers the filed `GrossProfit`** and falls back to `(revenue − cost of revenue)`
  for filers like Walmart that report the second but not the first. The reported line is the one an
  auditor checks, so it wins when both exist.

Ratios are annual throughout, and the column is labelled with the period the **annual** figures
cover — not `facts["asOf"]`, which is the latest *quarter's* end and would have put a quarterly date
on a column of full-year drivers.

Verified live: Apple's cash conversion cycle comes out at **−57 days** (it collects before it pays
suppliers), Coca-Cola's gross margin at 62% with 94 days of inventory, and JPMorgan's ROE at 16%
with every bank-incompatible ratio absent.

### 3c′. Spreading a company's own statements

`build_spread(ticker, statement_type?)` is the same "pass a ticker, nothing else" contract as
`build_ratios`, but it lays out `sec:facts` as an actual `income_statement` / `balance_sheet` /
`cash_flow`, linked as one `three_statement` workbook by default (`statement_type` narrows it to
just one). One historical period — the latest the filer's own tags support — not a multi-year
spread.

**Deriving a row from two filed figures is not the same as inventing one.** `operating_expenses`
has no XBRL tag most filers use; the sheet derives it as `grossProfit − operatingIncome` (or
`revenue − operatingIncome` when there is no cost-of-revenue split), the same arithmetic
`fetch_company_facts` already uses server-side to compute `ebitda = operatingIncome + da`. Every
such row is labelled `Other …` or names its derivation, so a reader can tell a filed figure from a
residual between two filed figures at a glance — the same distinction the font convention (§1.1)
draws inside a single cell, made explicit in the label when two real numbers, not zero, produced
the row.

**The balance-sheet and cash-flow breakdowns are granular where the tags support it, and a single
total where they do not** (a bank's unclassified balance sheet has no current/non-current split —
same caveat as ratios). Cash, receivables, inventory, PP&E and payables each get their own row when
tagged; whatever is left over becomes an honestly-labelled `Other current assets` /
`Other non-current assets, incl. goodwill and intangibles` / `Other current liabilities` row rather
than a line pretending to a precision the filing does not have.

**Tax is an effective rate, not a typed assumption.** `taxExpense ÷ pretaxIncome`, both filed,
refused outside 0–65% (a loss year makes the ratio meaningless as a forward rate) — same reasoning
`get_cost_of_capital` applies to an implied cost of debt.

**The tie-out is two checks independent of anything the tool derived itself:**

| Check | What it compares | Why it can fail without a bug |
| --- | --- | --- |
| Balance sheet | `assets − liabilities − equity − NCI − preferred` | A noncontrolling interest or preferred tranche the filer tags separately from `StockholdersEquity` |
| Cash flow | `cashPrior + cfo + cfi + cff` vs reported ending `cash` | FX translation, or a discontinued operation the three flows do not carry |

Neither check is fabricated to pass: an input missing on either side reports the check as **"not
checked"**, never a false "ties". A mismatch means the *extraction* — the period, the tag, a
restatement — is off, not that a number is missing; §3c's ratio tie-out has no equivalent because
ratios never assert that two independently-sourced totals reconcile.

**What this is not:** a multi-year spread (one column only), a substitute for reading the actual
10-K, or an input path the way `get_comps_financials` explicitly is not one for comps — the model
must report the tie-out and any section the filing could not support, not present the workbook as
a clean completed statement.

### 3d. Leveraged buyout

`periods` holds the entry year and `forecast_periods` the holding period (at least two — an IRR over
one year is just the one-year return, and a sweep needs somewhere to deleverage into). The sheet runs
sources and uses → operating projection → the debt block from §3b → exit → returns.

**Sponsor equity is a plug, not an input**: total uses less the debt raised. A caller who could type
it could produce a sources-and-uses that does not balance, which is the first thing the block exists
to prove — and the sheet carries a `sources − uses = 0` check to show it.

Three modelling choices that a reader will otherwise have to reverse-engineer:

- **Cash available for debt service is stated pre-interest.** The sweep waterfall deducts interest
  itself; deducting it in CFADS as well would charge it twice and understate every repayment.
- **Cash taxes are floored at zero.** Leverage heavy enough to push pre-tax income negative must not
  produce a negative tax line — that would hand the sponsor a refund the model has no basis for.
- **Interest is on opening balances**, as in §3b, which is what keeps the whole model a chain rather
  than a circular solve.

**Returns come with a value-creation bridge**, because a single IRR hides whether the sponsor earned
it by growing the business, paying down debt, or simply selling at a higher multiple than it paid —
and those are not equally repeatable. The bridge is EBITDA growth at the entry multiple, plus
multiple expansion on exit EBITDA, plus debt paydown and retained cash, **less transaction fees**,
and it carries a check row proving it equals exit equity less the entry cheque. The fee line is there
because the first version of this model omitted it and was out by exactly the fee: a bridge that does
not add up invites the reader to trust an attribution quietly missing a piece.

Verified on a worked deal — 250 of entry EBITDA at 10× with 2,050 of debt, five years at 7% growth —
which produces a **3.3× MOIC and a 27% IRR**, and MOIC reconciles against IRR as `(1+r)^n`.

### 3e. The discount rate: supplied, or derived

A DCF takes **either** a `wacc` assumption **or** the six components to build one
(`risk_free_rate`, `equity_risk_premium`, `beta`, `cost_of_debt`, `market_equity`, `market_debt`).
All six or none — a partial set would discount at a rate assembled from some inputs and some
defaults, which is worse than asking for the rest.

When the components arrive, the sheet gains a **cost-of-capital block** that shows its working:

```
Cost of equity (CAPM: risk-free + beta x equity risk premium)
After-tax cost of debt (cost of debt x (1 - tax rate))
Total capital (equity + debt at market value)
  equity weight        debt weight
WACC (weighted average cost of capital)
Check: weights sum to 1 (must be 0)
```

The reason to write it out rather than take a number: WACC is the most contested input in a DCF and
the one most often simply asserted. A reader who can see the risk-free rate, the beta and the
weights can disagree with a *step* instead of distrusting the answer.

**One rate, one cell.** Whether WACC was supplied or derived, the discount factors, the Gordon
terminal value and the sensitivity grid all reference the same place. That mattered concretely: the
grid used to perturb the `wacc` assumption cell, which is empty on the derived path — it would have
perturbed a rate the model no longer uses and still produced a table that looked like a sensitivity
analysis.

#### The sensitivity grid perturbs whichever method drives the bridge

A 5×5 grid of implied value per share: WACC down the rows, and across the columns **terminal
growth** when Gordon drives the valuation, or the **exit multiple** when that does. Each cell
re-runs the entire valuation at its own pair of inputs as one formula — `SUMPRODUCT` over the FCF
row, plus a discounted terminal value, less net debt, over shares — so the grid recomputes with the
model instead of being a snapshot of it.

Choosing the axis by *what drives the bridge* is what keeps the centre cell equal to the number
printed above it, and a test asserts exactly that. When both methods are supplied, Gordon drives and
the exit multiple is a cross-check, so growth stays the axis; a multiple axis would centre on a
value the model never printed. An exit-multiple-only DCF used to get **no grid at all** — defensible,
since a growth grid would have contradicted its own bridge, but it left the reader a single point
estimate for the assumption most open to argument in the room.

**Why not a native Excel two-variable Data Table.** openpyxl can write one (`DataTableFormula`), so
this is a choice rather than a limitation. A Data Table's interior cells contain `{=TABLE(r,c)}` —
a directive to Excel's what-if engine, not arithmetic. Two consequences, both disqualifying here:
the test harness cannot evaluate `TABLE()`, so we would ship a grid no test could check (the same
veto that rules out iterative circularity in §3b); and a reader clicking a cell would see nothing
about how the number was reached. The `SUMPRODUCT` grid is the more *native-featured* thing to
skip and the better artifact to keep — every cell shows its own working, which is what the rest of
this engine is for.

`get_cost_of_capital(ticker)` reports what the terminal holds — beta from fundamentals, the 10-year
Treasury as a risk-free rate, market equity and debt, and a cost of debt implied by interest expense
over total debt (an *average* rate, not a marginal one, and the tool says so). It is **read-only
reference**, unlike comps and ratios which assemble themselves: a DCF's assumptions are the user's
call, and the **equity risk premium is a house view the terminal cannot know**, so it is not offered
and has to be asked for.

### 3f. Precedent transactions

Deals as rows, multiples as columns — the comps layout applied to transactions, with `EV/Revenue`,
`EV/EBITDA`, `EV/EBIT` and the **control premium** (`offer price / unaffected price − 1`) as formulas,
median/mean/min/max over the deals supplied, and an implied value for a target.

**This is the one model type whose inputs the terminal cannot source, and that shapes everything
about it.** A transaction's enterprise value lives in a press release or a merger proxy, not in a
tagged XBRL fact. There is no `sec:facts` field for it and no tool that returns one. So the figures
come from the user or an upload — which makes this the most fabrication-prone model in the engine: a
plausible list of acquirers, targets and multiples is exactly the shape of thing a language model
produces from memory, and it is indistinguishable from research.

Three things exist because of that:

- **`source` is required on every transaction**, and the build is refused without it. The refusal
  says why, not just what: *"the terminal cannot source transaction multiples itself, so an unsourced
  deal must not be invented to fill the table."*
- **The source is printed in the row**, beside the multiple it produced. In a footnote it would be
  decoration; next to the figure it is evidence.
- **The sheet states that the deals are as supplied**, in the header note and again above the
  disclaimer, so a reader never mistakes them for something the terminal fetched.

None of that makes a fabricated deal impossible. It makes an *unsourced* one visible, and puts the
claim where the reader will see it next to the number.

**The premium route is reported separately, never blended.** A median EV/EBITDA applied to the
target's earnings and a median premium applied to the target's share price are answers to different
questions, and averaging them would produce a number neither method supports. On the worked example
they come out at 41.30 and 68.15 per share — a gap that is information, not an error to be smoothed
away.

A deal that discloses less shows `n/m` on the metrics it cannot support and keeps the rest: a private
target has no share prices, so it has no premium, but its revenue and EBITDA multiples still count —
and the statistics step over the `n/m` cells rather than treating them as zero.

### 3g. Merger model (accretion / dilution)

Pro-forma EPS against the acquirer standalone, so the answer is *accretion or dilution* rather than a
bare number. Both sides supply net income, pre-tax income, shares and price; the deal supplies an
offer price and a funding mix.

**The consideration mix is the spine, not a detail.** Cash costs foregone interest, new debt costs
real interest, and stock costs shares — three different ways to pay, each diluting something
different, which is exactly why the same deal can be accretive funded one way and dilutive funded
another. The three shares must sum to 1 and the build is refused otherwise: a mix summing to 0.9
funds nine tenths of the purchase price and still produces a confident EPS figure, with nothing on
the face of the model to say the deal was underfunded.

Two lines that are easy to leave out and change the answer when you do:

- **Interest foregone on cash used.** Omit it and every cash deal looks better than it is — the
  acquirer gives up the return it was earning on the balance it spent.
- **Stock issued at the acquirer's own price.** A higher-rated buyer dilutes itself less for the same
  cheque, which is the mechanical reason stock deals favour the expensive acquirer.

The sheet also **solves for the synergies that would make the deal EPS-neutral**, and that number is
usually more useful than the accretion itself: *"this needs 180m of synergies to break even"* is a
claim someone can test against the business, where *"3.4% accretive"* invites agreement. A negative
requirement means the deal works without synergies at all.

That breakeven is also the model's own strongest test: feeding it back in as the synergies input must
land pro-forma EPS exactly on standalone EPS. The identity runs through the mix, the new shares, both
interest lines and tax, so an error anywhere in the chain breaks it.

#### Purchase price allocation

Give the target's `book_equity` and the sheet allocates what the price actually bought:

```
Purchase price for the equity
  less  target book equity
Excess of purchase price over book value
  less  write-up of tangible assets to fair value
  less  identified intangible assets
  plus  deferred tax on the step-up
Goodwill created
Check: allocation less purchase price (must be 0)
```

**The deferred tax increases goodwill.** Fair-value step-ups are not deductible, so they carry a
DTL, and that liability is part of what the price bought. Omitting it understates goodwill by the
tax on every write-up.

**The reason to have this block is not the goodwill line — it is the amortisation.** Acquired
intangibles amortise, and that charge is real against pro-forma earnings. A merger model that skips
it reports every intangible-heavy deal as more accretive than it is. On the worked example in the
tests the difference is not marginal: **11.5% accretive becomes 8.7%** once a 600m intangible over
ten years is charged. So the amortisation feeds straight into pro-forma pre-tax income, and the
breakeven round-trip now runs through it.

The block is optional, and behaves the way everything else here does when a driver is missing. No
book equity → no allocation at all, rather than a plausible-looking wrong goodwill. Intangibles but
no useful life → no amortisation row, because an indefinite-lived intangible is not amortised and
inventing a life would be a charge nobody chose. The agent is told to ask for these figures, and to
say the accretion is stated *before purchase accounting* when the user does not have them, rather
than quietly dropping the point.

#### Pro-forma combined balance sheet

Give both parties `assets` and `liabilities` as well, and the sheet combines them:

```
Pro-forma assets      = both sides' assets + write-up + intangibles + goodwill
                        − cash paid − fees net of tax
Pro-forma liabilities = both sides' liabilities + new debt + deferred tax
Pro-forma equity      = acquirer equity + stock issued − fees net of tax
Check: assets less liabilities and equity (must be 0)
```

The target's own equity is **not** carried forward — it is replaced by what was paid for it, which
is the whole point of purchase accounting. A second check proves the equity implied by the target's
totals equals the book equity the allocation consumed, so the two halves of the sheet cannot end up
describing different companies. An inconsistency is *shown* rather than refused: a user may
legitimately allocate against a different figure, and the row makes that visible instead of
absorbing it.

**That the balance sheet balances is the model's structural proof**, the counterpart to the
breakeven round-trip on the earnings side. Goodwill and the deferred tax are exactly what make the
two halves meet, so an error in the allocation, the consideration mix or the funding shows up here
as a non-zero rather than as a plausible balance sheet. Tests hold it at zero for all-cash,
all-stock and mixed deals.

Transaction fees are netted to their after-tax amount on both sides. Fees are paid in cash but cost
equity only net of the relief, and the difference is a deferred tax asset — netting is the same
balance sheet with one row instead of two, and it keeps the identity exact. Both parties' totals
plus the allocation are required; absent any of them the block does not appear, rather than one
that balances only because something was plugged.

### 3h. Sum of the parts

Each business valued on its own metric and multiple, then summed, less a conglomerate discount if
one applies, less net debt, to a value per share. Segments also show their **share of total**, so a
reader can see which business is carrying the valuation — a SOTP where one segment is 80% of the
value is a different argument from four equal quarters.

**A negative segment is carried, not dropped.** Corporate overhead with negative EBITDA is ordinary
here, and it reduces the total. Validation deliberately accepts a negative *value* while refusing a
negative *multiple*: refusing the value would push the user into deleting the line, which overstates
the company by exactly the cost they were trying to disclose.

#### Why segments are supplied rather than sourced

`sec_client.fetch_segments` exists, and it is **still not good enough to build a valuation on** —
though it is a great deal better than it was, and both structural causes recorded here are fixed.

The original measurement across ten large filers was one clean result in ten and **no segment profit
anywhere**: HON gave 5 segments mixed with a corporate line, GE real segments plus a table header
and an eliminations row, NEE a single "Corporate And Eliminations", DIS 13 **revenue categories**
("Theme park admissions") rather than businesses, CAT one row that was a table header, and MMM,
JNJ, XOM, KO and PG nothing at all.

Both causes were ours rather than the filings'. Report selection scored the **whole** ShortName, so
"Business Segments and Geographic Information - Schedule of Geographical Information" read as a
segment table on the strength of its prefix — and `disaggregat` scored *highest*, favouring
revenue-by-product tables that are not segments at all. It now scores the **subject** (the part
after the note title) and demotes disaggregation to a last resort: the right table is chosen for
**9 of 9** filers that publish one. Separately the parser cleared its current segment on the first
revenue-ish row, so segment profit was unreachable; it now collects revenue and profit both, and
treats an aggregate heading as *clearing* the current member rather than becoming one.

| Filer | Now |
| --- | --- |
| KO | 5 segments, all with revenue and profit |
| PG | 6 segments, all with revenue and profit |
| DIS | 3 segments with profit — was 13 revenue categories |
| HON | 1 row; the real segments sit under a second axis this flat parser cannot follow |
| GE, NEE, CAT, MMM, JNJ, XOM | nothing |

Three in ten rather than one, and — the part that matters more — **the seven failures now return
nothing instead of something wrong**. No table headers, no eliminations rows, no revenue categories
dressed as segments. A caller can trust that a row it receives is a real segment; it cannot trust
that it will receive rows at all.

So SOTP still takes its segments from the user, each naming its source, exactly as precedent
transactions do. Three filers in ten is not a foundation for a model whose entire output is
per-segment value, and feeding it one anyway would produce a wrong valuation wearing the appearance
of a sourced one — the specific failure this engine exists to prevent.

What `fetch_segments` *is* good enough for is **suggesting** segments the user confirms, and
`get_segment_candidates(ticker)` now does that — the pattern comps already uses for peers. Four
things keep a suggestion from turning into a citation:

- **It gates on the universe before fetching.** `sec_client.memoized` caches per ticker and caches
  the empty result too, so an ungated tool would let arbitrary strings from a chat turn grow a
  cache dict with no eviction.
- **An empty result is reported as an empty result.** Seven filers in ten return nothing, and
  "no segments could be read" is not "the company has one segment" — the single most misreadable
  outcome here, so it carries an explicit `WARNING:` and states the coverage out loud.
- **It reports per segment which measures came back.** A row survives the parser only if it has
  revenue; segment profit is often absent. A SOTP values each part on a metric, so a revenue-only
  suggestion silently picks a revenue multiple for the user. Those segments are named in a warning
  rather than passed on quietly.
- **The filing reference is material, not a citation.** `form`, `filingDate` and `url` come back so
  the user can cite them; `_validate_sotp` still requires a `source` per segment and still refuses
  the build without one, and no build path reads this tool. A test pins that last part, because it
  is the whole guarantee.

### 3i. Debt capacity and covenant headroom

How much more could this company borrow before it trips a covenant? Two tests, run side by side:

```
leverage capacity  = max leverage x EBITDA - net debt
coverage capacity  = (EBIT / min coverage - existing interest) / rate on new debt
headroom           = MIN(the two)
```

**The model reports the tighter test, and names it.** Quoting the friendlier number is the whole
failure mode this model exists to prevent, so the binding covenant is its own labelled row
(`=IF(leverage capacity < coverage capacity, "leverage", "interest coverage")`) rather than something
the reader is left to infer by comparing two figures. It is also the actionable half of the answer:
leverage-bound means grow EBITDA or pay down debt, coverage-bound means refinance the rate.

Worked, from the tests: EBITDA 1,000, EBIT 700, debt 2,500, cash 200, interest 150, new-money rate
7%, covenants 4.0x and 3.0x. Net debt 2,300 → 2.30x levered, 4.67x covered. Leverage capacity 1,700;
coverage capacity 1,190. Headroom **1,190**, binding covenant **interest coverage** — the company
looks comfortable on leverage and is in fact constrained by what it can afford to service.

This is the only model type that is **point-in-time**: it has no sections, so it takes no periods.
Validation is conditional on `model.sections` for exactly this reason — a model with nothing to
spread across columns should not be made to invent a period label.

### 3j. 13-week cash flow

Weekly receipts and disbursements rolled forward from an opening balance. The first model whose
periods are weeks rather than quarters or years, which is why `MODELING_MAX_PERIODS` moved from 12
to 16 (13 weeks plus a little room; the cap now lives in `config` alone, where the schema used to
carry a second hardcoded copy that could drift from the one `uploads.py` reads).

**The deliverable is the low point, not the closing balance.** A company can finish the quarter
comfortably and still miss payroll in week nine, so the summary block reports the lowest weekly
closing balance, the largest shortfall against the minimum, the number of weeks below it, and — if a
revolver capacity is given — what is left undrawn at the trough. The shortfall row is
`=MAX(0, -(closing - minimum))` per week so a comfortable week reads zero rather than a negative
"surplus" that would net against a real shortage elsewhere. Weeks below minimum is a `COUNTIF` over
that row.

One naming point worth recording, because a test caught it rather than a review: the weekly opening
row was originally "Opening cash", which is also the label of the `opening_cash` assumption. Two
rows with one name in a workbook someone has to audit is the problem the DCF's bridge rows already
avoid, so it is now **"Cash at the start of the week"**, with a regression test pinning it.

### 3k. Budget variance

Actual against budget, line by line, with variance and variance-% as formulas. The percentage guards
its denominator (`=IF(budget=0, "n/m", variance/ABS(budget))`) and uses `ABS` so a negative budget
does not flip the sign of the percentage.

**`is_cost` is the whole model.** On a revenue line, over budget is good; on a payroll line, over
budget is bad. So the favourable/unfavourable flag inverts its test on cost rows:

```
revenue line:  =IF(variance >= 0, "favourable", "unfavourable")
cost line:     =IF(variance <= 0, "favourable", "unfavourable")
```

`is_cost` is optional in the schema and defaults to false, which is the right default for a bare
list of lines — but the agent is told, in the system prompt and again in the spec doc, to set it on
every expense row. Without it a department that overspent by 20% reads as favourable.

### 3l. EBITDA on the income statement

The P&L used to run Gross profit → EBIT with no EBITDA anywhere, which for a reference that treats
EBITDA as a headline figure was a real hole. It is now a **reconciliation from EBIT**, not a
subtotal above it:

```
Operating income (EBIT)
Add back: depreciation and amortisation
EBITDA
```

That ordering follows from the data we are given. D&A is a line the caller supplies *inside* a cost
section and tags `role="da"`, so it is already deducted by the time EBIT is struck. Presenting
EBITDA above EBIT would imply an operating-expense block that excludes it — which is not what the
user handed us. Adding it back below, exactly as a non-GAAP reconciliation does in a filing, states
the arithmetic honestly and leaves the user's own expense lines untouched.

**No tagged D&A means no EBITDA row at all.** Not an EBITDA equal to EBIT. A reader who sees the
label believes depreciation was accounted for, so a row that silently omitted it would be worse
than its absence — and the agent is told to ask which line is D&A rather than guess.

The add-back inherits its section's sign orientation, so D&A supplied as `50` and D&A supplied as
`−50` both add back `+50`. Without that, one of the two conventions would have reported EBITDA a
hundred adrift on a fifty-unit line.

### 3m. Scenario cases

Any model with an assumption block takes an optional `scenarios` field — a case name mapped to the
assumptions that case changes:

```json
"assumptions": {"revenue_growth": 0.06, "ebit_margin": 0.19, "wacc": 0.08},
"scenarios": {"upside":   {"revenue_growth": 0.10, "ebit_margin": 0.24},
              "downside": {"revenue_growth": 0.02, "wacc": 0.11}}
```

The base case **is** the `assumptions` block, so a case lists only what differs and may not be
called `base`. The workbook grows a `CASE` selector cell and a column per case, and each varied
assumption becomes `=CHOOSE($B$8, base, upside, downside)`. Change the one cell and the whole model
follows.

That works for one reason, and it is the reason the rest of this design exists: no cell downstream
holds a number, every formula reaches its driver through the assumption **cell**. So the FCF
bridge, the sweep waterfall, the returns, the accretion and the sensitivity grid all recompute on
the toggle without any of them knowing cases exist. Nothing in `templates.py` was changed to
support this beyond one line per hand-built assumption block.

Three things are deliberate:

- **Only varied assumptions become a choice.** An assumption no case touches stays an ordinary
  editable input. Wrapping all of them would imply variation that is not there.
- **A case that does not vary a driver repeats the base value** rather than leaving the cell
  blank. Each column has to be a complete, editable set of inputs on its own — a reader compares
  the three side by side, and half a column is not a case.
- **Every case is validated, not just the base.** The Gordon constraint is the reason: a downside
  that raises WACC and an upside that raises `g` can cross `g ≥ WACC` in a combination the base
  case never shows, and the reader would discover it by toggling to case 3 and reading a negative
  value per share. Validation refuses the spec naming the offending case.

`builder.Cases` is a separate object rather than a method on `Sheet` because five templates lay out
their own assumption block. Had the machinery lived inside `Sheet`, those templates would have
accepted a validated scenario spec and then shipped a file with no cases in it — the same class of
failure as a wrong figure, since the reader cannot tell. `test_every_model_type_either_takes_a_case_or_says_why_not`
walks all nineteen types and requires each to either emit a `CHOOSE` or refuse the spec.

The case index itself is the one number in the block nobody supplied. It is a selector, like a
column heading, not financial data, and the no-fabrication audit exempts it by label.

### 3n. Real estate pro forma

`build_model` with `model_type: "real_estate"` rolls a rent roll up to net operating income
(NOI), the way an income statement rolls revenue up to EBIT: sections are the caller's own rows
(`gross_potential_rent`, an optional `vacancy_credit_loss` and `other_income`, and
`operating_expenses`), and the engine writes only the subtotals and the two relationships —
`EGI = gross potential rent − vacancy/credit loss + other income` and `NOI = EGI − operating
expenses`.

**Property value is struck off NOI, never supplied.** `Property value = NOI / cap_rate` is a
formula, not an input field — the schema has no place to put a typed value, so a value and the
NOI beside it can never disagree. This is the same discipline the DCF applies to enterprise
value and comps applies to the implied share price: a valuation this engine can compute, it
computes, and never accepts as a literal.

**Debt service coverage and cash-on-cash are all-or-nothing.** They appear only when the caller
gives `loan_amount`, `interest_rate` and `amortization_years` together; a partial set is refused
in `validate()` with the same reasoning the DCF's `WACC_COMPONENTS` check uses — a loan amount
with no rate is not a partial mortgage, it is a debt-service row the reader cannot check.
Omitting all three builds happily (a cap-rate valuation needs no debt at all) and
`omitted_blocks()` reports the block as skipped, the same way a three-statement spec with no
capex driver reports its own missing schedule.

**The mortgage is a level payment, computed with `PMT`, deliberately NOT the tranched
cash-sweep debt schedule the LBO and `debt_schedule` model types share.** A single real-estate
loan amortises on its own fixed schedule with a constant annual payment; there is no second
facility to prioritise against and nothing for a sweep to do, so `=-PMT(rate, years, loan)` is
the whole debt block. DSCR and cash-on-cash are guarded the same way every ratio in this engine
is (`_guarded`): an all-cash purchase (`loan_amount: 0`) is a real input, debt service is
genuinely zero, and the sheet reads `n/m` rather than `#DIV/0!`.

Forecasting works exactly like every other section-based model: `gross_potential_rent`,
`vacancy_credit_loss` and `other_income` grow on `rent_growth`, `operating_expenses` on
`expense_growth`, and NOI, valuation, DSCR and cash-on-cash all project into the forecast
columns for free, because `write_statement` already drives any section carrying a `growth=` key.

### 3o. FX hedge analysis

`build_model` with `model_type: "fx_hedge"` is cross-sectional like comps and SOTP — rows are
`exposures`, not periods — and each row is valued **twice**: once entirely at the spot rate, as
if unhedged, and once blended across whatever share was locked in at a forward rate. The hedge
benefit or cost the sheet reports is the *difference* between those two computed values, never a
number the caller supplies directly.

**Receivables and payables carry opposite signs.** A receivable is money coming in — a stronger
foreign currency helps. A payable is money going out — a stronger foreign currency hurts. The
sign lives in the `direction` field (`"receivable"` → `+1`, `"payable"` → `-1`) and both the
unhedged and hedged formulas apply it, so the `Total net FX exposure` row is a genuine net
figure across the book rather than a sum that treats the two as if they moved together.

**A forward rate is required only for the hedged share of an exposure.** `hedge_ratio` defaults
to 0, and an exposure at 0 needs no forward rate at all — the hedged-value formula falls back to
the unhedged one, so an unhedged exposure's "benefit" is exactly 0 rather than undefined. The
moment `hedge_ratio` is above 0, `validate()` requires a `forward_rate`, for the same reason the
real-estate loan terms are all-or-nothing: a hedge the reader cannot see the rate for is not
auditable.

**The stress test is the ordinary scenario machinery, not a new sensitivity grid.** `spot_rate`
is declared as an assumption like any other, so `scenarios: {"stronger_dollar": {"spot_rate":
0.95}}` gets a `CASE` selector for free and every exposure's unhedged value, hedged value and
benefit recomputes on the toggle — the same mechanism §3m describes, reused rather than
reimplemented. This is also why the model type carries no dedicated two-variable sensitivity
table the way the DCF does: one variable (the spot rate) is the entire question a treasury
hedge analysis asks, and the existing case toggle already answers it.

### 3p. Bond pricing

`build_model` with `model_type: "bond_pricing"` prices a bond as the PV of a coupon schedule the
engine GENERATES from the bond's own terms — face value, coupon rate, coupons per year, years to
maturity — rather than a schedule the caller supplies row by row. There is nothing beyond those
four terms for a caller to hand the engine here, so asking for one would be pure friction; the
same reasoning that lets the DCF derive its discount-period counter rather than ask for it.

**It prices FROM a yield; it does not solve FOR one.** Reproducing Excel's `YIELD()` — given a
market price, find the rate that reproduces it — needs an iterative search, and rule 5 (§3 of
`CLAUDE.md`) rules out anything in this engine that needs one. `discount_rate` is always an
input, never a derived output; if a user has a price and wants the implied yield, that is
explicitly out of scope, not silently approximated.

**`years_to_maturity x coupons_per_year` must land on a whole number of coupon periods.** A
fractional period has no coupon date to attach to, so `validate()` refuses it rather than
rounding — the same reasoning the DCF applies to Gordon growth exceeding WACC: silently making
up a number that doesn't fit is worse than asking again.

**The credit-risk block is a reduced-form (hazard-rate) model, all-or-nothing on its two
inputs.** Given `credit_spread` and `recovery_rate` together, the sheet computes an implied
hazard rate (`spread / (1 − recovery)`), a one-year default probability (`1 − e^(−hazard)`), and
cumulative survival/default probabilities to maturity (`e^(−hazard × years)`) — closed-form, not
iterative, so it needs no goal-seek either. Neither assumption alone builds a partial version of
this block; both or neither, same reasoning as the real-estate loan terms and the DCF's
`WACC_COMPONENTS`. `EXP` was added to the formula test harness for this — the first model type in
this engine whose arithmetic needed it, added the same way `PMT`/`IPMT`/`PPMT` were: because a
genuine new formula pattern needed it, not preemptively.

### 3q. Portfolio value-at-risk

`build_model` with `model_type: "portfolio_var"` is parametric (variance-covariance) VaR,
cross-sectional like fx_hedge/SOTP — rows are `positions`, each with its own `value` and
`volatility`. Deliberately NOT historical-simulation VaR (this engine has nowhere to source raw
return history) and NOT Monte Carlo VaR (a random draw cannot be a deterministic Excel formula
that reproduces the same number on every open, which every other cell in this engine is built to
do).

**The z-score comes from `NORMSINV(confidence_level)`, never a hardcoded lookup.** A table of
"1.645 for 95%, 2.326 for 99%" would be exactly the kind of number nobody supplied that the
no-fabrication audit exists to catch, and it would silently stop working the moment a user asked
for a confidence level not in the table. Deriving it from the confidence level as a formula means
any probability strictly between 0 and 1 works, and the workbook shows its own working.

**Summing every position's own VaR gives the UNDIVERSIFIED total, and that is the whole sheet
unless the caller also supplies the portfolio's own volatility.** This is the one correlation
assumption that needs no input at all: assuming every position moves in lockstep (correlation 1)
is the conservative, assumption-free case, not a simplification hiding as a real figure — and the
row label says so. A genuinely diversified number needs either a full pairwise correlation
matrix (N positions need N(N−1)/2 correlations, which stops being askable past a handful of
names) or the portfolio's own measured volatility; given the second, the sheet also computes a
diversified VaR and the benefit between the two. Neither is invented if the caller does not have
it — the sheet simply stops at the undiversified figure and the tool description says so.

`SQRT` was added to the formula test harness alongside `EXP` and `NORMSINV` for the
square-root-of-time scaling from an annualised volatility to the given horizon
(`SQRT(time_horizon_days / 252)`) — the same 252-trading-day convention
`server/risk_analytics.py` already uses to annualise the Stock Analyser's own volatility figures,
reused here rather than a second calendar constant invented for this one sheet.

## 4. Conventions — what basis every figure is on

Most of the defects a finance review found in this engine were not arithmetic. The maths was
internally consistent and the *convention* was wrong or unstated: an annual cost beside a quarterly
revenue, a period-end balance in a return ratio, a year-end discount factor on cash flows that
arrive through the year. Every one of them was invisible from the number alone. So the convention
is stated here, and — where it matters to a reader — on the face of the sheet.

| Question | The engine's answer | Where the sheet says so |
| --- | --- | --- |
| **Trailing or fiscal year?** | **LTM** wherever the filer's quarters or year-to-date figures support one, built as `FY − (Q1+Q2+Q3)` stitching or `prior FY + YTD − prior YTD`. Falls back to the fiscal year, never silently. | `Income period` column: "LTM to 2026-06-30" or "FY to 2025-12-31", per row |
| **Basic or diluted shares?** | Market cap uses shares **outstanding** against a price today; the weighted-average **diluted** count is shown beside it with the gap as a percentage. Not applied, because substituting a period-average count into a market cap trades a small dilution error for a period-mixing one, and a treasury-stock dilution needs option strikes that `companyfacts` does not carry. | `Diluted sh (wtd avg)` and `Dilution` columns |
| **Trailing or forward multiple?** | Both. Forward is **FY1** (the fiscal year in progress) off sell-side consensus, never mixed into a trailing column. | `E` in the header, `Estimate period` column, cell comments |
| **Gross or net debt?** | Comps net debt is `Debt − Cash − short-term investments`; restricted cash is never netted. Ratios show **both** gross and net leverage. Credit capacity lets the covenant choose, and caps the cash netting. | `Cash`, `Debt`, `Net Debt` columns; `COVENANT DEFINITIONS USED` block |
| **What is in "total debt"?** | Noncurrent + current maturities **as at one balance-sheet date**. `LongTermDebt` already includes the current portion and is not added to; a current portion tagged at a different date is left out and the omission is written into the provenance note rather than summed across two balance sheets. | Cell comment on the `Debt` column; Sources sheet names both lines |
| **Period-end or average balances?** | Return ratios (ROE, ROA, ROIC) use an **average** balance where a comparable balance 9–15 months back exists, and are explicitly labelled period-end when it does not. | The ratio row's own label |
| **Mid-year or year-end discounting?** | **Mid-year** by default — cash flows arrive through the year, and discounting them all at a full year understates the explicit period by about 4.4% at a 9% WACC, always in the same direction. Selectable. | `Discounting convention` row |
| **Which terminal value?** | Whichever the caller supplied; when both, Gordon drives the bridge and the exit multiple appears as a cross-check. Terminal-year working capital is re-sized to the perpetuity growth rate, not the forecast rate. | `Implied exit multiple`, `Implied perpetuity growth`, `Terminal value as % of enterprise value` |
| **Does the price date match the figures?** | No, and it must not pretend to. The share price is market data as at the quotes sweep; the income figures run to their own period end. The two dates are printed separately. | `Prepared` line, `as of` in the price comment, `Income period` column |
| **Costs positive or negative?** | Read off the caller's data per section, never assumed, and refused when a section mixes both. | `sectionsSuppliedAsNegatives` in the build summary |
| **Are estimates and actuals distinguishable?** | Always. A consensus figure is labelled an estimate in the header, the cell comment, the period column and the Sources sheet, and carries the number of contributing analysts. | all four |

The rule behind the table: **when the engine cannot establish the convention, it produces `n/m` or
a question — never a figure on a guessed basis.** A driver whose period does not match its row's
revenue is dropped rather than divided into it; a multiple with no denominator is `n/m`; a missing
assumption becomes something to ask the user for. A number on the wrong basis is worse than no
number, because the reader cannot tell.

## 5. Statements are linked by role, not by label

A three-statement model has to know which balance-sheet row is cash. It cannot know that
from the label, because the user names it whatever their company names it — "Cash and cash
equivalents", "Treasury float", "Cash & ST investments".

So a row may carry an optional `role` from `schema.ROLES`
(`cash`, `retained_earnings`, `debt`, `da`). The **label stays the user's**; the role
is how the engine knows which relationship to enforce:

- `role="cash"` → forecast columns take `='Cash Flow'!<ending cash>`
- `role="retained_earnings"` → forecast columns roll forward with `'Income Statement'!<net income>`
- `role="da"` → identifies the depreciation and amortisation line so the P&L can reconcile to
  EBITDA (§3l). Only valid inside a **deduction** section, and validation refuses it elsewhere:
  the row drives an add-back, so on revenue it would add back D&A that was never taken out.
- `role="debt"` → declared but **not yet consumed**; it is the interface the debt schedule will
  read (issue #37, Phase 1). A `net_income` role also used to be offered and was never read — the
  linker reaches the income statement through the derived `net_income` row key, not a role — so it
  was removed rather than left to imply a link that never happened.

Roles are registered when the sheet is **planned**, not when it is written. A derived row that
`requires` a role could otherwise never see it: the `present` set is built before any row is
written, so `role:da` would have appeared one pass too late and the EBITDA row would never have
materialised. A role also inherits its section's sign orientation, which is what lets the add-back
come out positive whether the user typed D&A as 50 or as −50.

The balance sheet then carries a visible tie-out row —
`balance-sheet cash − cash-flow ending cash`, which must read 0 — so the sheets are *shown*
to agree rather than asserted to.

### The capex and depreciation schedule

Give a `three_statement` a `capex` object — `{opening_ppe, additions, life, salvage, method}` — and
it gains a fourth (or fifth) sheet rolling PP&E forward: opening, additions, gross base,
depreciation, closing. Depreciation drives the row tagged `role="da"`, additions drive
`role="capex"` in investing, and the closing balance drives `role="ppe"` on the balance sheet.
Opt-in, like the debt schedule: no `capex`, no schedule, and the D&A row stays whatever the user
wrote. A depreciation line nobody chose is exactly the thing this engine does not do.

**The method is a cell, and that costs a `CHOOSE` over both arms.** An Excel formula cannot take
its function name from a cell, so straight-line and declining-balance are both computed and the
selector picks:

```
=CHOOSE($B$8, SLN(gross base, salvage, life), DDB(gross base, salvage, life, asset age))
```

Deciding the method in Python and emitting one function would produce a workbook that looks
identical and ships a selector wired to nothing — the reader changes the cell, the model does not
move, and there is nothing on the page to explain why. That is the same class of failure as a
wrong figure, since the reader cannot tell. `DDB` needs to know which period of the life it is in
and `SLN` does not, which is the only reason the asset-age row exists; it is a counter seeded at
1 with `=prior+1` after it, the same construction as the DCF's discount period and exempted from
the no-fabrication audit the same way — by model key, row label **and** value.

**Nothing is defaulted, including salvage.** Zero is the usual answer and still has to be the
user's answer: salvage and life set the depreciation charge, which sets EBIT, which sets tax. A
defaulted life would fail the no-fabrication audit, correctly.

**What it depreciates is stated on the sheet.** The charge is on the **gross** asset base —
opening PP&E plus everything added since — not the written-down balance, and every addition is
depreciated over the same life from the period it arrives. Per-asset vintages would need a life
for each addition, which this block does not collect. That is a real limitation, so it is in a
note row rather than in this file only.

The `role="da"` sign hazard from §3l applies with more force here than to a supplied row: the
add-back reads the row's orientation, so a generated charge arriving with the wrong sign would put
EBITDA out by twice the depreciation while every figure on the page still looked reasonable. The
link derives its sign from the section it lands in, and a test asserts the add-back comes out at
`+85` whether the caller's cost block is positive or negative.

### Only the linked rows project, so the totals stop where the drivers do

Two roles link, and a balance sheet has more rows than that. Everything else has no forecast
basis, which for a while produced the worst available outcome: the subtotals were written across
the forecast column anyway, `SUM` read the undriven rows as zero, and a one-forecast-period model
showed **assets 0, liabilities 0, equity 625 and an `assets − liabilities − equity` check of
−625**. The single relationship this model type exists to prove, false on the face of the sheet.

Three assertions covered that column and all three were true. The tie-out test evaluated the
historical column. The role-link test asserted a formula *string* in the forecast column and never
evaluated it. And the no-fabrication audit's own `three_statement` spec carries no
`forecast_periods`, so it never built a forecast column at all. The lesson is narrow and worth
keeping: **a check is only tested where it is evaluated**, so
`test_three_statement_checks_hold_in_every_column_not_just_the_first` now walks every column and
requires every check written in it to be zero.

What happens now: the **links still project** — they are correct, and they are the mechanism the
debt and capex schedules will extend. The **totals stop** at the last column that can carry an
honest one (`builder.write_statement`'s `totals_through`), because a subtotal is a claim about
every row in its range, and one that silently zeroes half of them is wrong rather than missing. A
missing total a reader can see; a wrong one they cannot.

`schema.balance_sheet_forecastable` decides, and `omitted_blocks` reports the omission naming the
caller's own blocking labels — *"'Regulatory assets', 'First mortgage bonds' have none"* — so the
copilot can say which row to fix rather than leaving the reader to notice absent columns.

**No real spec satisfies it yet.** `liabilities` is a required section and there is no liability
role, so every balance sheet currently has at least one undriven row. `FORECAST_DRIVEN_BS_ROLES`
is the list that changes: `debt` joins it when the debt schedule is wired in, `ppe` when the capex
schedule is, and the forecast columns come back on their own.

## 6. Inputs

Three sources, in the order the copilot should reach for them:

1. **`get_sec_financials(ticker)`** — as-filed figures from the terminal's own `sec:facts` cache,
   in **two separate blocks**: the latest *quarter* (revenue, net income, EPS) alongside
   point-in-time balance-sheet totals, and a *full-year* income statement down to net income —
   cost of revenue, gross profit, operating income, D&A, interest and tax. Keeping them apart is
   not tidiness: pairing an annual cost against a quarterly revenue produces a margin wrong by
   about four times, and a flat payload would not have told the model which basis it held.

   Still a **seed, not a complete statement**. Operating expenses are not broken out — filers do
   not tag them at this level — so the tool says so in its own result to stop the model backing
   them out of the totals.

   This used to read "there is no cost or expense breakdown in SEC company facts", which
   overstated the limit: `CostOfRevenue`, `IncomeTaxExpenseBenefit`, `AssetsCurrent`,
   `InventoryNet` and the rest are all in the `companyfacts` JSON this module already downloads
   whole — they simply were not pulled. The ratio layer (§3c) pulls them and the income statement
   now surfaces them. What is genuinely unavailable is *dimensional* detail: anything reported on
   an axis (per-tranche debt terms, per-segment operating income) is flattened out of
   `companyfacts` and has to come from the filing's own tables instead.

   **Two extraction defects, both found by probing real filers rather than by review, and neither
   of which looked like an error.** `_pick` walked the tag list and took the first tag with *any*
   data, so a filer that had migrated concepts served its old one forever: Microsoft reported
   `CostOfRevenue` through FY2017 and `CostOfGoodsAndServicesSold` since, and we returned the
   FY2017 figure of 34.3bn beside FY2025 revenue of 281.7bn — gross margin 28% too high, and
   entirely plausible on the page. It now ranks candidates (annual before quarterly, then most
   recent period, then tag order) so freshness wins while the tuple's preference still decides
   between concepts reported for the *same* period.

   Separately, a concept a filer has abandoned kept being served indefinitely. Caterpillar tagged
   `GrossProfit` only quarterly and stopped in 2020, so the quarterly fallback offered a Q4-2020
   figure against FY2025 revenue — a 4% gross margin where the real one is about 34%. Exxon's
   `InventoryNet` stopped in 2012. Anything more than `_STALE_MONTHS` (24) behind the filer's own
   most recent reporting is now dropped, because absent is the honest answer: a missing driver
   becomes a question, and a stale number is a guess wearing a citation. Across a twelve-filer
   probe this corrected 16 values and dropped 13 — every one of the drops verified as abandoned
   data, several of them years old.
2. **`get_uploaded_inputs()`** — an `.xlsx` or `.csv` the user dragged in. Expected shape is
   a label column then one column per period, first row a header. Accounting formats parse
   (`1,200.5`, `(45.0)` → −45.0, `$`/`€`/`£`, trailing `%` → decimal); anything that does
   not parse as a number is **skipped and reported**, never coerced — silently reading a
   footnote marker as a figure is how a wrong number gets into a model.
3. **Asking the user.** The default, and the correct move whenever the first two come up
   short.

## 7. HTTP surface

| Endpoint | Behaviour |
| --- | --- |
| `POST /api/model/chat` | One turn. `{question, history, ticker?, uploadToken?}` → `{answer, download?}`. Always HTTP 200; failures are in-band, like `/api/copilot`. |
| `POST /api/model/upload` | Multipart `.xlsx`/`.csv`. Always HTTP 200 — a rejection is `{error}`, which the user needs to read, not an error status. |
| `GET /api/model/download/{token}` | Streams the workbook. 404 with a plain-text "rebuild the model" message once the TTL has passed. |

`download` appears **only** on the turn where a workbook was actually built, so the frontend
cannot render a stale link.

## 8. Storage: there isn't any

Uploads and generated workbooks live in a process-local TTL dict (`server/modeling/store.py`),
capped by count and evicted oldest-first. Nothing touches the filesystem.

This is deliberate. Neither is a *record*: an upload is the user's own file on its way into
one request, and a workbook is a download they are about to take. Persisting either would
mean writing user financial data to disk beside `zlcg.db` for no reason. A restart drops
both, and the user rebuilds in one turn.

Uploads are also capped on the way in (`MODELING_UPLOAD_MAX_BYTES`, and a bounded read in
the handler so an oversize body cannot allocate before the size check runs).

## 9. Config

All in `server/config.py`, prefixed `MODELING_`. `MODELING_ENABLED` gates the router and the
tools the same way `SEC_ENABLED` and `FERC_ENABLED` gate theirs. Notable values:
`MODELING_UPLOAD_MAX_BYTES` (2MB), `MODELING_UPLOAD_EXTS` (`.xlsx`, `.csv` — no PDF),
`MODELING_MAX_PERIODS` (16 — raised from 12 for the 13-week cash flow; `schema.py` reads it from
config rather than keeping its own copy), `MODELING_MAX_FORECAST_PERIODS` (10),
`MODELING_WORKBOOK_TTL_SEC` (30 min), `MODELING_UPLOAD_TTL_SEC` (1 hour).

No new secret. The LLM key is still `OPENROUTER_API_KEY`, read at call time by
`server/llm.py`, and the daily request budget in `server/llm_budget.py` is shared with the
AI console.

## 10. Tests

- `tests/test_modeling_engine.py` — layout and structure. Feeds deliberately unusual labels
  ("Coal and fuel oil purchased", "Wheeling and transmission fees") and asserts those exact
  strings drive the layout, that no canonical line item appears alongside them, that
  subtotal ranges grow with the rows given, that derived cells are formulas, and that an
  incomplete spec names what to ask for.
- `tests/test_modeling_formulas.py` — **evaluates the generated formulas** and compares
  against arithmetic computed independently in the test. Without this the engine could emit
  a well-formed workbook full of off-by-one references and every structural test would still
  pass. It also checks the balance check *can* read non-zero when a sheet does not balance —
  a check that cannot fail proves nothing.

  The supported subset is cell refs (absolute or not), ranges, cross-sheet refs, arithmetic, and
  these worksheet functions: `SUM`, `AVERAGE`, `MEDIAN`, `MIN`, `MAX`, `SUMPRODUCT`, `NPV`, `IRR`,
  `XIRR`, `PMT`, `IPMT`, `PPMT`, `SLN`, `DDB`, `CHOOSE`, `IF`. Adding one is normally just a
  module-level `def` in that file: `_expr` ends in `eval()` with no globals dict, so names resolve
  against the test module, and a range substitutes to an array object. `IF` is the exception — it
  is expanded textually so only the taken arm is evaluated, because the usual reason to emit `IF`
  is a divide guard and Python would evaluate both arms.

  **A model that needs Excel's iterative calculation cannot be verified here at all.** The
  evaluator is a single-pass walk with no fixed point, and a genuine cycle raises
  `circular reference through …`. That is why the debt schedule charges interest on the *opening*
  balance — period *n* referencing *n−1* is a chain, not a cycle. Note also that a
  "circularity switch" cell does not rescue a circular formula: multiplying a circular term by a
  switch still recurses into it. If a switch-broken circular model were ever shipped, a passing
  formula test would only prove the *broken-loop* workbook right — Excel's seed value, not its
  converged answer — and claiming otherwise would be the exact "looks verified but isn't" failure
  this engine exists to prevent.
- `tests/test_model_copilot.py` — the tool layer, upload parsing, and the HTTP surface.

## 11. Not built (deliberately)

*(LBO and M&A were both listed here, and later the merger model's missing purchase-price
allocation and pro-forma combined statements. All of it exists now — see §3d and §3g. Nothing on
the issue #37 roadmap remains outstanding; what stays below is excluded on the merits.)*

**A pro-forma combined income statement, line by line.** The merger model combines earnings at the
pre-tax line and works down to EPS, which is the question a deal is judged on, and it combines the
balance sheet in full because that is where the allocation has to prove itself. A line-by-line
combined P&L would need both parties' full expense breakdowns — which filings do not tag (§6) — so
it would be assembled almost entirely from figures the user typed twice. The EPS bridge answers the
same question from data that exists.

**Forecasting a balance sheet.** Needs working-capital and financing drivers neither
`balance_sheet` nor `three_statement` collects today. **This entry used to say "forecast a balance
sheet through `three_statement`, where the links supply them", and that was wrong** — the links
supply exactly two rows, and a balance sheet is not two rows. See §4 for what shipped as a result.
Supply the periods directly instead.

**PDF upload.** Extracting a statement from a PDF is a parsing problem with its own failure
modes, and a misread figure here is exactly the outcome the whole design exists to prevent.

**Options pricing.** Excluded, not deferred — it lives in the terminal instead (issue #50). Not for
difficulty: a binomial tree is acyclic backward induction and would build here fine. The reason is
provenance. Black-Scholes' dominant input is **volatility**, which is not in any filing and never
will be, because it is not an accounting fact; strike and expiry come from the contract, spot is
stale the moment the file is written, and only the risk-free rate is genuinely sourced. Every other
model that met an unsourceable driver had an escape — the discount rate became *derived* (§3e), SOTP
and precedents demand a user-named source per row — and volatility has none. A Sources sheet reading
"volatility: user-supplied" is a guess wearing the appearance of a sourced model, which is the same
objection §3h records against `fetch_segments`.

Two structural blockers reinforce it. Implied volatility is a root-find, and the formula harness is a
single-pass acyclic walk with no fixed-point concept — the same veto as interest circularity in §3b,
where a passing test would prove only the seed value right, not the converged one. And an option is
not shaped like a spec: no company, no periods, no sections, and for the binomial a triangular grid
builder unlike anything in `templates.py`.

If a workbook is ever genuinely wanted, the honest artifact is a **sensitivity grid** — value across
a spot x volatility matrix, every cell a live formula, the assumption grid being the point — not a
price.
