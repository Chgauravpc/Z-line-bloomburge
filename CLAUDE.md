# CLAUDE.md — Z-Line Capital Terminal

Read this first. It is the shared brief for every Claude conversation in this repo: what the
system is, the rules that get a change reverted, and the plan for the large feature currently
in flight. Update the ledger in §7 when you finish a piece of it.

Audited at `main` @ `f1efec5` (2026-07-26, after #56 landed). Every "absent" or "not wired" claim below was
checked against the code with a grep, not assumed. When you act on one, re-check it first —
a stale gap analysis is worse than none, because it sends someone to build a thing that exists.

---

## 1. What this is, in one screen

A single-process market terminal. FastAPI (`server/`) aggregates public data sources into an
in-memory cache and serves JSON; a TanStack Start React app (`zentinel-ai/`) renders it as a
Bloomberg-like console. One uvicorn process, one event loop, one origin.

Two things break that description, both deliberate: **encrypted messaging** (real users, Olm
E2EE, SQLite) and **FERC regulatory data** (an accumulating record with its own database and
ingestion pipeline, not a read-through cache).

Two AI surfaces, and they are different jobs — do not merge them:

| Surface | Route | Job |
| --- | --- | --- |
| **AI console** (F12) | `POST /api/copilot` | Answers questions about live data. Ten tools over the cache, FERC SQL, and filing text. |
| **Modeling copilot** (MODEL tab, F11) | `POST /api/model/chat` | Collects figures and returns a downloadable Excel workbook. Fifteen model types. |

Deep documentation lives in `docs/`: [ARCHITECTURE.md](docs/ARCHITECTURE.md) (process model,
cache, loops, LLM layer, frontend, security), [MODELING.md](docs/MODELING.md) (the modeling
engine, 923 lines and the single most important document here), [DATA-CONTRACTS.md](docs/DATA-CONTRACTS.md),
[SCHEMA.md](docs/SCHEMA.md), [RUNBOOK.md](docs/RUNBOOK.md).

## 2. Commands

```bash
# Tests — needs a LOCAL TEST POSTGRES since the D1 cutover (not fully offline; see
# RUNBOOK.md section 1's "Running the test suite locally" for the one-line docker run and
# why port 5433 rather than 5432). No API keys needed, and Supabase Auth doesn't add a network
# dependency either (AUTH11), even now that AUTH12 has put it in every authenticated request's
# path: tests/conftest.py's autouse `gotrue` fixture installs an in-process GoTrue
# (tests/fake_gotrue.py) that mints real ES256 tokens against a locally generated key pair,
# plus an in-process JWKS. The real Supabase project is never reached, and
# test_auth12_token_transport.py proves it by failing outright if `requests` is called at all.
# Run before every commit.
.venv/Scripts/python.exe -m pytest -q          # Windows
.venv/bin/python -m pytest -q                  # POSIX

# Backend
uvicorn server.main:app --reload               # :8000

# Frontend, working on it
cd zentinel-ai && npm run dev                  # :8080, proxies /api /ws /vendor to :8000

# Frontend unit tests (AUTH4) -- real Olm WASM crypto + a real (in-memory) IndexedDB, no
# mocking of either; only the network-backed keys repository is mocked. Vitest, added
# specifically for rewrapPickleKey, the highest-stakes function in the frontend -- get it
# wrong and a real user's message history becomes permanently undecryptable. NOT wired into
# CI yet: this session's git credentials lack the `workflow` OAuth scope needed to push a
# change to .github/workflows/tests.yml (same wall AUTH14 hit). Run it by hand until someone
# with that scope adds a step to the `frontend` job, right after "Lint".
cd zentinel-ai && npm test

# Frontend, running it for real
cd zentinel-ai && npm run build                # then uvicorn alone serves everything
```

Three environment facts that cost time if you learn them the hard way:

- **Use `.venv`, not system python.** System python here is 3.9 and fails at import — the
  codebase uses `X | None`. `.venv` is 3.13.
- **`.env` is not auto-loaded.** Source it before uvicorn or the copilot reports `OFFLINE`
  with a perfectly valid key sitting on disk.
- **Expect an empty grid for the first ~3–4 minutes.** The first 1,513-ticker sweep has to
  land. That is not a bug; see `docs/RUNBOOK.md`.

CI (`.github/workflows/tests.yml`) runs pytest on 3.10 and 3.13 plus a frontend `npm ci &&
npm run build`. The frontend job is not decorative: `server/spa.py` serves `zentinel-ai/dist/client`,
so a frontend that does not build is a deployment that does not work.

## 3. Rules that get a change reverted

These are not style preferences. Each one is a bug this repo already shipped and fixed.

1. **The LLM never writes a number into a cell.** The modeling engine's entire reason to exist.
   A spec has no field for a derived figure; every derived cell is an Excel formula; a missing
   input produces a question, not a guess. If a new model type cannot be expressed that way, it
   does not belong in the engine. See `MODELING.md` §1.
2. **A missing number is recoverable; a plausible wrong number is not.** Everywhere — FERC
   projection, SEC extraction, ratios, comps. Drop the metric, emit `n/m`, ask the user. Never
   compute something on a guessed basis.
3. **No mock or demo fallback in the frontend.** `withFallback` and `mock-data.ts` were deleted
   for hiding outages behind plausible numbers. Panels have three states: loading, error, empty.
4. **Timeouts sit above the *measured* cost of the call they guard**, never above a guess. This
   trap has fired twice (45s cap on a 60–70s sweep; 180s cap on a 216s sweep) and both times the
   cache never populated at all.
5. **Nothing in the modeling engine may require Excel's iterative calculation.** The formula test
   harness (`tests/test_modeling_formulas.py`) is a single-pass acyclic walk with no fixed point;
   a genuine cycle raises rather than converging. A "circularity switch" does not rescue this — a
   passing test would prove the broken-loop seed value right, not the converged answer. This is
   why debt interest is charged on the **opening** balance.
6. **Never edit a shipped migration.** `PRAGMA user_version`, append-only. A database that already
   ran it will not re-run it.
7. **Do not add user-controlled keys to `cache.py`.** It is named `TTLCache` and has neither TTL
   nor eviction. Correct for a fixed key set; an unbounded memory leak the moment it is not.
8. **Test the agent, not just the engine.** Green engine tests have sat on top of a blank-turn bug
   before. Drive the real LLM over HTTP and open the artefact.

## 4. Where things live

| Concern | Path |
| --- | --- |
| Model shapes — sections, subtotals, required assumptions. **No line items.** | `server/modeling/schema.py` |
| openpyxl layer: caller figures as literals, everything else as formulas | `server/modeling/builder.py` |
| One builder per model type (2,625 lines) | `server/modeling/templates.py` |
| Modeling HTTP + LLM tool surface | `server/routers/model_copilot.py` |
| AI console tools and prompt | `server/routers/copilot.py` |
| Tunables and the 1,513-ticker universe | `server/config.py` |
| Modeling tests (12 files) | `tests/test_modeling_*.py`, `tests/test_model_copilot.py` |
| MODEL tab | `zentinel-ai/src/routes/model.tsx` |

---

## 5. Delivered: Modeling Agent v3 — the linked operating model

> **Built.** Kept because the reasoning is still load-bearing — the interest chain, the
> pre-interest trap and the role mechanics all constrain anything added to the engine next.
> The ledger in §8 records what landed. The feature now in flight is §6.

### 5.1 Why it was chosen, and what it fixed

Issue #37 (Modeling Agent v2) is **delivered**: fifteen model types, all reachable, all building
workbooks of live formulas, and green throughout. What follows was not a continuation of that
roadmap — it was the gaps that survived it, each re-verified by grep at `f1efec5`:

| Gap | Evidence | Why it matters |
| --- | --- | --- |
| **`role="debt"` is dead code** | `ROLES` at `schema.py:37` includes it; `schema.validate` rejects anything outside that tuple; **zero** consumers in `builder.py` or `templates.py` | A caller can set it and nothing happens. Issue #37 flagged this in January and it is still true. It is also only a third of what the link needs — see §5.3 step 1. |
| **The debt schedule is not wired into `three_statement`** | `templates.build_three_statement` links cash and retained earnings only; its `linker()` has no debt branch | `schema.py`'s own comment on `DEBT_SCHEDULE` says it exists "before either consumer" and "gives three-statement interest its circularity". One consumer (LBO) arrived; the other never did. The schema currently promises a link the code does not make. |
| **No capex / depreciation schedule** | **zero** occurrences of `SLN(`, `DDB(`, `IPMT(`, `PPMT(`, `INDEX(` in `templates.py` | The formula harness already supports all of them (`MODELING.md` §Tests). The prerequisite is met; only the templates never used it. A three-statement model whose D&A is a single supplied row cannot roll forward PP&E. |
| **Segment suggestion is not wired to SOTP** | `fetch_segments` appears in `routers/copilot.py:257` and **not once** in `model_copilot.py` | `MODELING.md` §3h ends: "good enough to **suggest** segments for the user to confirm, which is the pattern comps already uses for peers. That is the natural next step and is not wired up." |

Together these are one feature, not four fixes: **a three-statement model that actually operates** —
where debt, interest, PP&E and depreciation roll forward against each other instead of being four
independent sheets the user reconciles by hand. That is the difference between a presentation of
supplied figures and a model.

> **Assumption, stated because the request did not name a feature.** "This large feature" was read
> as the Financial Modeling Agent — the only open issue, and what every commit since Phase 3 has
> been building. If you meant something else, §1–4 and §7 still hold and only this section changes.

### 5.2 Prerequisites — do these before any sub-plan

**P0-a · Land the in-flight branch.** ⏳ *Down to one commit, PR open.* PRs #53, #55 and #56 have
landed the Phase 5/6 work, scenario cases and forward multiples. What remains is `619b5f2` (sweep
waterfall reconciliation and the lost-revolver report) — **PR #58**, verified to merge cleanly into
`main` with 1089 tests green. Sub-plan A edits `_write_debt_block`, which that commit also edits,
so land #58 before starting A rather than resolving the same conflict twice.

**P0-b · Decide the interest question, once, in writing.** Do not start A without it. The answer
this repo's precedent gives — and the one the plan below assumes:

> Interest is charged on the **opening** balance, so period *n* depends only on *n−1*. Within a
> period the chain is `interest_n = f(closing_{n−1})` → `net income_n` → `CFO_n` → `sweep_n` →
> `closing_n`. Every arrow points forward. **There is no cycle**, so the three-statement link is
> buildable and testable under rule §3.5 without iterative calculation.

Traced explicitly, because "it must be circular" is the objection you will get and a hand-wave
will not settle it. `opening_n = closing_{n−1}` → `interest_n = opening_n × rate` → P&L interest
← that → `net income_n` → `CFO_n` → `pool_n` → `sweep_n` → `closing_n` → balance-sheet debt, and
cash-flow financing ← `mandatory_n + sweep_n`. Every edge points forward or to *n−1*. The two
places a cycle would actually appear, both avoidable: the pool must read the **operating**
subtotal, never `ending_cash` or net change in cash (those include financing, which depends on
the sweep); and the schedule's opening cash must read the cash flow's **beginning** cash, not its
ending cash. Both are covered in §5.3 3a/3b. The harness raises on a genuine cycle, so write the
formula test first and let it arbitrate.

Write that reasoning into `MODELING.md` before the code, not after. The next reader's first
instinct will be that linking a debt schedule into a P&L must be circular, and they will be wrong
for a reason that takes twenty minutes to re-derive.

**P0-c · Decide what happens when a user supplies interest *and* tranches.** Two sources for one
figure is the fabrication hazard in its purest form. Recommended: **refuse the spec** with a
question ("you gave both an interest line and a tranche list — which drives the model?"), the way
a mixed-sign cost section is refused. Do not silently let one win.

**P0-d · Nothing new is needed in the formula harness.** Verified by reading it: `SLN`, `DDB`,
`PMT`, `IPMT`, `PPMT`, `CHOOSE` and `IF` all have module-level `def`s in
`tests/test_modeling_formulas.py`, alongside `NPV`/`IRR`/`XIRR`. If you do need another, that is
where it goes.

**P0-e · Fix the three-statement forecast column first. It is broken today.** This is not a
planning gap, it is a live defect on an advertised model type, and A cannot be built on top of it
because A's three links all land in this column.

`schema.CASH_FLOW` is `supports_forecast=False`, and `build_three_statement` overrides that flag
for the **balance sheet only**. So the cash flow sheet's derived rows — `Net cash from operations`,
`Beginning cash`, `Net change in cash`, `Ending cash` — are never written in forecast columns,
and the balance sheet's `role="cash"` row links to the resulting blank. Built and evaluated
through the harness, a `three_statement` with one historical and one forecast period gives:

| Row | FY2025 (hist) | FY2026 (forecast) |
| --- | --- | --- |
| Total assets | 315 | **0** |
| Total liabilities | 200 | **0** |
| Total equity | 115 | 625 |
| `Check: assets − liabilities − equity (must be 0)` | 0 | **−625.0** |

**The balance sheet visibly does not balance in the forecast column**, which is the one thing that
model type exists to prove. The cash tie-out *does* read 0 there — because it compares a link to an
empty cell against that same empty cell. A check passing for that reason is the case
`test_modeling_formulas.py` already warns about: a check that cannot fail proves nothing.

Why the suite is green, three independent near-misses:
`test_three_statement_cash_tie_out_evaluates_to_zero` evaluates `col=2`, the historical column.
`test_three_statement_links_by_role_not_by_label` asserts the formula *string* at `col=3` and never
evaluates it. And `SPECS["three_statement"]` in `tests/model_specs.py` carries only
`periods`/`sections`/`assumptions` — **no `forecast_periods`** — so the no-fabrication audit never
builds a forecast column at all. Every assertion is true; none reaches the bug. Adding
`forecast_periods` to that spec is the cheapest way to keep it caught.

**The fix is a design decision, not a flag flip.** Setting `supports_forecast=True` for the cash
flow in the composite makes the derived rows write, but the operating/investing/financing sections
carry no `growth=` driver, so their items stay blank and CFO forecasts as 0 — a balanced sheet
built on a cash flow of nothing. Deciding what drives forecast CFO (net income + D&A − ΔNWC off
the income statement, or caller-supplied forecast values) is the actual work, and it is the same
question A's sweep needs answered, since the sweep pool reads CFO. Settle it here, once.

Add the missing regression while you are in there: evaluate both checks in **every** column, not
just the historical one.

### 5.3 Sub-plan A — consume `role="debt"`, link the schedule into `three_statement`

*The keystone. B and C both read better once this exists; neither blocks on it.*

**Read `builder.write_statement` and `templates._write_debt_block` before you start.** The five
steps below are shaped by four mechanics in those two functions that are not obvious from the
outside, and each one moves work that would otherwise be discovered halfway through:

- `linker(sheet, role, c)` is consulted **only for rows that carry a `role`**, and **only for
  forecast columns** (`builder._write_item`). Supplied actuals are never overwritten — which is
  the behaviour you want, but it means a link is expressible only where a role exists.
- `_write_debt_block` writes into the sheet it is handed, at that sheet's cursor, and references
  its cash row as a bare `{col}{row}` with **no sheet qualifier**. Both existing call sites
  (`build_debt_schedule`, `build_lbo`) pass a row on the same sheet.
- It reaches `minimum_cash` and `sweep_pct` through `sheet.assumption(...)`, which returns an
  unqualified `$B$<row>` — so those assumptions must live on whichever sheet the block lands on.
- `schema.DEBT_SCHEDULE` is `supports_forecast=False` and makes `cash_available` a **required**
  section.

1. **Add the roles the links actually need.** This sub-plan is not only "consume `role="debt"`" —
   that role covers the balance-sheet row alone. The P&L interest line and the cash-flow repayment
   line are ordinary caller-supplied items, so the linker cannot reach them without a role of their
   own. Add `interest` and `debt_repayment` to `ROLES`, and validate each the way `da` is
   validated — `interest` only inside a deduction section, `debt_repayment` only inside `financing`.
2. **Re-signature `_write_debt_block` to take a qualified cash reference.** Change `cash_row: int`
   to a reference *string* the caller builds (`'Cash Flow'!B14` in the composite, plain `B14` from
   the two existing callers). This is a required refactor, not an optional tidy: without it the
   block cannot sit on its own sheet and read CFO from another. Do it as its own commit with the
   existing debt and LBO tests green before anything else changes.
3. **Give the schedule a sheet inside the composite.** When a `three_statement` spec carries
   `tranches`, `build_three_statement` adds a fourth sheet and calls the re-signatured
   `_write_debt_block`. Three consequences to handle: the sheet needs its own assumptions block
   carrying `minimum_cash` and `sweep_pct`; the block must span the **forecast** columns, so it
   cannot inherit `supports_forecast=False` unchanged; and `cash_available` must stop being
   required when CFO supplies it, which is a conditional in `schema.validate` of the same kind
   `credit_capacity` already needed for periods.

   **3a · The cash figure you feed it must be PRE-interest, and a cash-flow CFO is not.** This is
   the step most likely to ship a wrong number that looks right. `_write_debt_block`'s pool is
   `MAX(0,(cash_open + cash_row − interest − mandatory − min_cash) × sweep_pct)` — it deducts
   interest **itself**. The LBO respects this: `proj["cfads"] = ebitda + tax + capex + nwc`, with
   the `interest` row deliberately excluded and a comment saying deducting it twice would
   "understate every repayment" (`MODELING.md` §3d says the same). Wire a post-interest operating
   figure into `cash_row` and interest is charged twice, every repayment is too small, and the
   deleveraging is entirely plausible on the page. Either link a **pre-interest** figure or add
   interest back on a visible row on the schedule — do not do it silently. Note the engine's cash
   flow takes *caller-supplied* operating rows rather than an indirect-method reconciliation, so
   the basis is whatever the user typed: this has to be **specified and asked for**, not inferred.

   **3b · Decide which cash balance is authoritative. Today there would be two.** The schedule
   keeps its own: `r_cash_open` seeded from the `minimum_cash` assumption, then prior close, with
   `r_cash_close = cash_open + cash_row − interest − swept`. The cash flow statement independently
   rolls `beginning_cash` (from the `opening_cash` assumption) to `ending_cash`, and the balance
   sheet's `role="cash"` ties to *that* one. Left alone the composite has two cash balances with
   different seeds that will disagree, the sweep runs against a balance the balance sheet never
   shows, and the existing cash tie-out still reads 0 because it never looks at the schedule.
   Point the schedule's `r_cash_open` at the cash flow's `beginning_cash` and let the cash flow
   own the roll-forward. That stays acyclic — `beginning_cash_n` is `ending_cash_{n−1}`, which is
   backward-looking.
4. **Then link the three rows, by role, never by label** (forecast columns only):
   - P&L `role="interest"` ← `='Debt Schedule'!<total interest>`
   - Cash flow `role="debt_repayment"` ← `='Debt Schedule'!<total debt repaid>`, signed as an outflow
   - Balance sheet `role="debt"` ← `='Debt Schedule'!<total closing debt>`
5. **Extend the tie-out.** The balance sheet already proves cash agrees with the cash flow
   (`templates._tie_out`). Add the same visible proof for debt: `balance-sheet debt − schedule
   closing debt`, must read 0.

**Delete `role="debt"` from `ROLES` if you do not finish this.** A declared-and-unread role is a
promise to a caller that nothing keeps. Issue #37 said "either wire them or drop them" and the
third option — leave it — has now been taken twice.

**Touches:** `templates.build_three_statement`, `templates._write_debt_block`,
`templates._tie_out`, `schema.ROLES`, `schema.THREE_STATEMENT`, `schema.validate`,
`model_copilot._spec_doc()`. (Cited by symbol, not line — P0-a moves several of these a few
hundred lines.)
**Tests:** step 2 must leave `test_modeling_debt.py` and `test_modeling_lbo.py` green unchanged —
that is what proves the refactor was behaviour-preserving. Then a new `test_three_statement_debt_link`
asserting the three links resolve, the debt tie-out reads 0, and `test_modeling_formulas.py`
completes without raising `circular reference through …`.

**Done when:** a spec with `tranches` and a `role="debt"` row produces a four-sheet workbook whose
interest, repayment and closing debt are cross-sheet formulas; both tie-out rows read 0; the
no-fabrication audit still passes; and toggling a scenario case still moves every downstream sheet.

### 5.4 Sub-plan B — capex and depreciation schedule

*Independent of A. Do it second because A proves the linking pattern.*

1. A `capex_schedule` block: opening PP&E, additions, depreciation, closing PP&E, rolling forward.
   Follow `_write_debt_block`'s shape — a hand-built block appended after `write_statement` at the
   sheet's cursor — and inherit §5.3 step 2's constraint: if it lands on its own sheet, every
   reference out of it must be qualified, because `sheet.assumption()` and the block helpers all
   emit unqualified same-sheet refs.
2. Depreciation as `SLN` (straight line) or `DDB` (declining balance), the method an **input cell**
   and not a number baked into a formula — same rule the debt schedule's rates follow.

   **You cannot switch a function name from a cell, so this is `CHOOSE`/`IF` over both arms.**
   The naive implementation branches in Python and emits only the chosen function, which bakes the
   method into the formula and fails the "switchable from a cell" criterion silently — the
   workbook looks right and the selector does nothing. Verified working in the harness:
   `=CHOOSE($B$5,SLN($B$1,$B$2,$B$3),DDB($B$1,$B$2,$B$3,B4))` and the `IF` equivalent both
   evaluate to `240.0` on cost 1000 / salvage 100 / life 5 / period 2. Both arms are always
   computed, which is fine here because neither can divide by zero — unlike the `n/m` guards,
   which is why those use `IF` (the harness expands `IF` textually so only the taken arm runs).

   **`DDB` takes a `period` argument `SLN` does not**, so the block needs an asset-age counter row.
   That means a literal seed of `1` in the first column with `=prior+1` after it — exactly the DCF
   discount-period situation. `tests/test_modeling_no_fabrication.py` allows one exemption,
   `_COUNTER_SEED = {("dcf", "Discount period (years)", 1.0)}`, matched on model key, row label
   *and* value, so the counter needs its own entry **per model type the block appears in**. Keep
   the label distinct from the DCF's so the exemption stays narrow.

   Everything else the block needs must arrive as a caller assumption — salvage, life, the method
   selector. A hardcoded salvage of 0 or a default life fails the audit, and it should: a
   depreciation charge nobody chose is a fabricated figure.
3. Feed it into the model that needs it: depreciation → the P&L's D&A add-back (`role="da"`, §3l),
   capex → the cash flow's investing section, closing PP&E → the balance sheet. **The same role
   constraint as §5.3 step 1 applies** — `da` already exists, but the capex and PP&E rows are
   caller-supplied items the linker cannot reach, so this adds `capex` and `ppe` to `ROLES`. Once A
   has landed, that pattern is established rather than invented.
4. **Follow the existing skip rule.** No capex block supplied → no schedule, and the D&A row stays
   whatever the user gave. Never a depreciation line the user did not choose.

**Watch for:** the `role="da"` sign orientation, and it is sharper than the docs make it sound.
`schema.INCOME_STATEMENT` already consumes the role — `Derived("da_addback", …, ((1, "role:da"),),
requires=("role:da",))` feeding `Derived("ebitda", …)` — so the P&L end of B needs **no new role**,
only a linked forecast value on the existing `role="da"` row. But `builder._sum_formula` multiplies
each term by `sheet.orientations["role:da"]`, which is detected from the **historical supplied
figures** of the section that row sits in. So a schedule that writes a positive depreciation into a
forecast cell whose section was supplied as negatives gets its sign flipped, and EBITDA comes out
wrong by twice D&A with nothing on the sheet to show it. Match the link's sign to the section's
detected orientation, and test both conventions.

**Extend the audit's own specs, or the block is not audited at all.**
`test_the_audit_covers_every_model_type` asserts `set(SPECS) == set(schema.MODEL_TYPES)`, so a new
model *type* needs an entry in `tests/model_specs.py`. A capex *block* inside existing types needs
no new entry — which is the trap: the existing `three_statement` and `income_statement` specs carry
no capex input, so the block never builds under the audit and the guarantee silently stops covering
it. Add the capex inputs to those specs in the same change.

**Done when:** PP&E rolls forward as formulas, toggling the method cell actually changes the
depreciation figure (assert both values, not just that a `CHOOSE` was emitted), a three-statement
model with a capex block still balances, and the no-fabrication audit exercises the block.

### 5.5 Sub-plan C — sourced segments for SOTP

*Smallest, most independent, and the one with a working template to copy.*

**Read `model_copilot._get_peer_candidates` first.** It is the template, and it does three things
the obvious implementation would miss:

- **It gates on the universe before fetching anything.** `_UNIVERSE_BY_TICKER.get(t)` returns a
  refusal string for an unknown ticker. Keep that gate — `sec_client.memoized` stores
  `store[ticker] = fetch(ticker)` under a per-ticker key and caches the empty result too, so an
  ungated tool lets arbitrary strings from a chat turn grow a cache dict that has no eviction
  (rule §3.7, one level down).
- **It returns a JSON string, and the `note` field is where the honesty lives.** It already carries
  a conditional `WARNING:` branch telling the model to say plainly that no candidate shares the
  target's industry. That is the existing mechanism for item 3 below — use it rather than inventing
  one.
- `MAX_PEER_SUGGESTIONS` caps the shortlist.

1. Add `get_segment_candidates(ticker)` shaped that way — candidates **for the user to confirm**,
   not an input path, and `build_model` does not read it. Source from `sec_client.fetch_segments`
   via `sec_client.memoized("sec:segments", …)`, the same call `copilot.py:257` makes.
2. **The honesty requirement is the feature, not a caveat on it.** Coverage is 3 of 10 large filers.
   Put that in the `note`, with a `WARNING:` branch when the fetch returns nothing.
   `schema._validate_sotp` requires a non-empty `source` per segment and already refuses with the
   right reasoning ("the terminal cannot read segment financials out of filings reliably, so they
   must not be invented"). Keep it — a suggested segment the user confirmed is still a
   user-supplied segment. Do not let a suggestion become a citation.

   **Report per-segment what you actually got, because profit is optional.** `_parse_segment_table`
   builds rows as `{"segment": name, "values": [...], "profit": [...]}` and keeps a row only
   `if measures.get("values")` — so **revenue is required and segment profit may be absent**. SOTP
   values each part on a metric, and a revenue-only suggestion silently pushes the user onto a
   revenue multiple. Say per segment which measures came back rather than returning a bare list of
   names. `fetch_segments` also returns `form`, `filingDate` and `url`, which are what the user
   needs in order to *name* a source — offer them as material for the user's own citation, never
   as the citation itself.
3. **Fix the tool roster before adding to it.** `tests/test_copilot_tools.py` iterates
   `copilot.TOOL_SCHEMAS` **only** — `model_copilot.TOOL_SCHEMAS` is unguarded, and three of its
   eight descriptions now contradict their implementations. These are prompt text, so each is a
   live behaviour bug:

   | Tool | The description says | The code does |
   | --- | --- | --- |
   | `get_peer_candidates` | "same GICS sector, ranked by market-cap proximity" | SIC industry first, market cap only *within* a tier. The docstring documents sector+size ranking as the discarded approach that gave Norfolk Southern a peer set of Honeywell and Northrop. |
   | `build_model` | opens "Build a **DCF** valuation workbook (model_type 'dcf')" | reaches all 13 advertised types; the rest of its own description lists them. A leftover from the v1 scope lock, which is documented as fully lifted. |
   | `get_comps_financials` | "for use as comps model inputs" | the docstring says read-only, "NOT for feeding back into a build". The description invites exactly the use the guardrail forbids. **Bounded**, in fairness: `build_comps` re-reads every figure server-side, so nothing the model retypes can reach a cell. The cost is wasted rounds and a guardrail whose prompt text argues against itself — not a fabricated number. Fix it, but rank it below the other two. |

   `build_model`'s description also advertises `role` "one of cash, retained_earnings, debt, da and
   links statements together" — so `role="debt"` is not merely dead, it is **promised to the model
   in prompt text**. §5.3 removes that gap; until then the prompt is wrong.

4. Extend the docstring-match test to the modeling roster. The reason it was never extended is
   mechanical: `_tools(session)` wraps most implementations in session-bound lambdas, so
   `__doc__` is unreachable through it. Compare against a plain name→function map instead. Note
   the two files follow **different conventions** — `copilot.py` keeps docstring and description
   identical, `model_copilot.py` writes descriptions as prompt text and docstrings for engineers,
   and two of its implementations have no docstring at all. Do not force them equal; assert what
   actually matters, which is that a description makes no claim the implementation contradicts.

**Also stale, and someone doing this work will read it:** the comment block above the SOTP schema
(`schema.py` ~line 417) still records the *original* segment measurement — "returned clean segments
for one", "five returned nothing". `fetch_segments`' own docstring and `MODELING.md` §3h carry the
corrected 3-of-10. Fix the comment in the same change.

**Done when:** the copilot can offer segments for a filer that publishes them, says plainly when it
cannot, no build path accepts a segment that skipped user confirmation, and no tool description in
either roster contradicts its implementation.

### 5.6 Sequencing

```
P0-a  land the branch ─┐
P0-b  interest decision ├─► P0-e  fix the forecast column ─► A (debt link) ─► B (capex/depn)
P0-c  conflict rule    ─┘         (three-statement balance check)

                          C (segments) — independent, any time
```

**P0-e is a hard gate on A**, not advice. A's three links all write into the forecast column that
does not currently work, and A's new debt tie-out would read 0 for the same wrong reason the cash
tie-out does today. Fixing it also settles what drives forecast CFO, which A's sweep pool needs.

A before B: B's depreciation feeds the same sheets A teaches you to link, and A establishes the
role-plus-qualified-reference pattern B reuses. C is parallel and is the right thing to hand a
second conversation — though its item 3 (the contradictory tool descriptions) is worth doing on its
own regardless, since it is a live prompt bug affecting the copilot today.

### 5.7 Risks, and what to do about each

| Risk | Mitigation |
| --- | --- |
| **An accidental circular reference in A.** The most likely failure, and the harness raises rather than silently converging — which is the good outcome. | Write the formula test first. If it raises, the link direction is wrong, not the harness. |
| **A second sweep implementation.** `_write_debt_block` genuinely does not fit the composite as written (§5.3 step 2), and copying it is the path of least resistance at exactly the moment you find that out. | Refactor it, in its own commit, with the debt and LBO tests green and unchanged. Two sweeps is two places for the two caps that are the whole correctness of a sweep to drift apart — which is the reason the function was factored out in the first place. |
| **Scenario cases silently stop working.** Cases (`builder.Cases`, `MODELING.md` §3m) are on `main` now, and work only because every formula reaches its driver through an assumption *cell*. A new template that hardcodes a value breaks the toggle invisibly, and the reader cannot tell. | `test_every_model_type_either_takes_a_case_or_says_why_not` walks all nineteen types. Keep any new block inside it. |
| **A suggested segment read as a sourced one.** | §5.5 items 3 and 4. This is the exact objection `MODELING.md` §3h raises against sourcing segments at all. |
| **Green tests on a broken agent.** | Drive the real LLM over HTTP and open the workbook. The free model in particular invents plausible fields beside real tool data. |

### 5.8 Explicitly out of scope

Do not reopen these without new information — each has a written argument behind it:

- **Options pricing** in the engine. Excluded on the merits (`MODELING.md` §Not built), built as a terminal
  calculator instead. Volatility has no filing to point at and implied vol is a root-find.
- **Iterative / average-balance interest.** Rule §3.5.
- **A native Excel two-variable Data Table** for sensitivity. `{=TABLE(r,c)}` is untestable here and
  shows the reader nothing.
- **PDF upload.** A misread figure is precisely what the engine exists to prevent.
- **A line-by-line pro-forma combined P&L.** Would be assembled almost entirely from figures the
  user typed twice; filings do not tag expenses at that level.

---

## 6. The next large feature: the adaptive terminal

**One terminal, many shapes.** The base and its data stay shared; what changes per customer is
which tools, dashboards, alerts, templates and research outputs are put in front of them, driven
by their **role, intent and industry**.

Two decisions are already made, and the rest of this section assumes them:

- **Declared, then AI-suggests, user-confirms.** The user states role and industry; the AI may
  propose refinements and the user accepts or rejects them. This is the pattern the codebase
  already uses twice — `get_peer_candidates` and `get_segment_candidates` both suggest and require
  confirmation — and it is what keeps every adaptation traceable to something a human agreed to.
- **Re-arrange what exists; do not generate new surfaces.** Tab order and visibility, screener
  defaults, alert thresholds, which model types are offered first, and extra context in the two
  copilot prompts. A configuration layer over the terminal that is already built and tested.

### 6.1 What is actually there today — checked, not assumed

Verified at `f1efec5`. The short version: **there is no user layer to extend, so this is a new
foundation rather than a modification of one.**

| Surface | State |
| --- | --- |
| `zlcg.db` | `users`, `sessions`, `identity_keys`, `one_time_keys`, `messages`. **No profile, role, industry or preference anywhere.** |
| Migrations on `zlcg.db` | **None.** `db.py` is one `CREATE TABLE IF NOT EXISTS` block with **zero** occurrences of `user_version` — unlike `ferc.db` and `rag.db`, which are versioned. |
| Auth plumbing | `auth.get_current_user` and `get_current_user_optional` exist as Cookie dependencies — and are used by **exactly three routers**: `auth`, `keys`, `messages`. |
| Both copilots | Read **no cookie at all**. `model_copilot.Session` carries `upload_token` and `ticker`; neither router knows who is asking. |
| Per-user state | Three browser-local `localStorage` stores — `watchlist.ts`, `positions.ts`, `orders.ts`. None reaches the server. |
| Tabs | A hardcoded `TABS` array in `components/terminal-tabs.tsx`. |
| Nearest thing to "industry" | The GICS sector on each universe row (`UniverseItem.s`), 11 values, tagged in `config.py`. A filter, not a profile. |

> **Superseded 2026-07-31 by the auth & authorization hardening plan** (§9 below). The "auth
> plumbing … exactly three routers" row is no longer true: every data router now requires a
> session (A1, `server/main.py`'s `AUTHENTICATED` list), so `get_current_user` is used far
> more widely. Both copilots still read the OPTIONAL dependency, unchanged — A1 added a
> router-level STRICT gate in front of them, which is a different property (see §9's note on
> why that is not a contradiction). Left here rather than rewritten because the reasoning
> that led to P1-c below is still correct and still the reason the copilots read `Optional`.

> **Superseded again, 2026-08-07, by D6 (industry-readiness tracker).** The "Per-user state"
> row above is no longer true either: `watchlist.ts` and `positions.ts` are deleted outright
> (not kept as a local fallback — `watchlist_items`/`positions` tables, migration 8, are now
> the only copy), and `order-ticket.tsx`/its store are reintroduced server-backed after being
> removed twice for "shaped like a broker" (see `server/routers/demo_orders.py`'s own
> docstring — still explicitly a DEMO log, never routed anywhere, same as the original). This
> was a deliberate call, not scope creep: the tracker names positions/orders/watchlist
> together, and the decision was to sync all three rather than carve orders back out. See the
> ledger below.

### 6.2 Prerequisites

**P1-a · Give `zlcg.db` a migration mechanism before adding a single column.** It is the
irreplaceable database — password hashes and E2EE key material — and it has no versioning.
`CREATE TABLE IF NOT EXISTS` cannot alter a table that already exists, so the moment a profile
table needs a second column there is no way to add one to a live database. Mirror
`ferc_store`'s `PRAGMA user_version` ladder, and remember rule §3.6: append, never edit.

**P1-b · Decide what a profile *is*, in writing, before storing one.** Role, industry and intent
must be **bounded vocabularies**, not free text. Two reasons, and the second is the serious one:
they key into configuration lookups, and anything free-text that reaches a system prompt is an
injection surface. Reuse the **existing 11 GICS sectors** for industry rather than inventing a
second taxonomy that will drift from `config.py`.

**P1-c · Authenticate the surfaces that will personalise — with the *optional* dependency.**
Both copilot handlers (`copilot.ask`, `model_copilot.chat`) declare `get_current_user_optional`
so a signed-out caller resolves to `user=None` rather than a 401 **at the handler layer**. This
was written when that layer was the only guard in front of them.

> **Corrected 2026-07-31, corrected again 2026-08-10 (AUTH10).** "Everything except MSG works
> logged-out" stopped being true of the API the moment A1 landed (§9) — every data router
> requires a session, full stop, and A1 did **not** carve out an exception for `copilot.router`
> or `model_copilot.router`. The 2026-07-31 correction said this was still true "of the
> personalisation layer specifically," which was wrong: `server/main.py` wires both copilot
> routers through the strict `AUTHENTICATED` dependency at `include_router()`, so an anonymous
> request is refused **before** the handler's own optional dependency ever runs. `user` cannot
> actually resolve to `None` in the live app today — that branch is reachable only if this
> router is ever mounted without the router-level guard (which is exactly what
> `tests/test_copilot_identity.py` does, in isolation, and that file now says so explicitly).
> **There is currently no anonymous access to either copilot**, full stop, same as every other
> data route. The frontend already gated the whole terminal behind login before A1
> (`<LoginGate>` in `__root.tsx`), so no real user's experience changed when A1 landed, and none
> changes now either — this correction is about what the code and its own tests claim, not
> about a behaviour change. If anonymous copilot access is ever wanted again (P1-c's original
> goal), it needs `copilot.router`/`model_copilot.router` carved out of `AUTHENTICATED`
> explicitly, the same way `auth`/`stream`/`messages` already are — not merely an optional
> dependency the router-level wiring has made unreachable.

**P1-d · Decide where the profile lives.** Server-side (follows the user across browsers, needs
auth) or `localStorage` like the three existing stores (works logged-out, does not follow).
Recommended: **server-side, with the local stores left exactly as they are** — they are a
different thing, and migrating them is not part of this.

### 6.3 Sub-plan A — the profile

Table keyed on `users.id`, behind the new migration ladder. `GET`/`PUT /api/profile` using
`get_current_user`. An onboarding step that asks role and industry once, and a settings surface to
change them. **No consumer yet** — this sub-plan ends with the data stored and readable.

**Done when:** a profile survives a restart and a new browser, and the terminal is byte-identical
for a user who has not set one.

### 6.4 Sub-plan B — feed it to the copilots first

*Do this before any UI work.* It is the cheapest consumer, the easiest to reverse, and it answers
the question the rest of the feature rests on: **is this data actually useful?**

Thread `get_current_user_optional` into `/api/copilot` and `/api/model/chat`, and append the
profile to the system prompt — which for the AI console means extending `_build_system_prompt()`,
already assembled per request from three parts, so there is a seam. A utility analyst asking about
"capacity" means something different from a software analyst, and the FERC caveats matter far more
to one than the other.

**Watch for:** the prompt is sent once per question and tool schemas go on every round (§7 of
`ARCHITECTURE.md`), so profile context belongs in the **prompt**, never in tool descriptions.

**Done when:** two users with different profiles get materially different answers to the same
question, and a user with no profile gets exactly today's answer.

### 6.5 Sub-plan C — re-arrange the surfaces

Tab order and visibility, default screener filters, default sector on the six filtering tabs,
alert thresholds, and the order model types are offered in. `TABS` stops being a constant and
becomes data with the current array as the default.

**The rule that makes this safe: adapt by ORDERING, not by HIDING — and never silently.** A user
who cannot see a panel cannot tell whether it is empty, broken or merely deprioritised. That is
the `withFallback` failure in a new costume (rule §3.3): the interface asserting a state that is
not true. Anything demoted stays reachable, and the screen says it has been personalised with a
one-click way back to the default.

### 6.6 Sub-plan D — the AI suggests, the user confirms

Only after C. The model proposes a change ("you have opened utilities eleven times this week —
default the screener to them?"), the user accepts or rejects, and **nothing changes until they
do.** Copy `get_peer_candidates` exactly: a shortlist with a `note` explaining the basis, a
`WARNING:` branch when the evidence is thin, and no path from suggestion to applied state that
skips the user.

### 6.7 Risks

| Risk | Mitigation |
| --- | --- |
| **A wrong inference is invisible.** The user never sees the panel they were never shown, so a bad adaptation cannot be reported and reinforces itself. | §6.5's rule. Order, never hide; always disclose; always one click back. |
| **Free-text profile fields reaching a system prompt.** Direct injection into both copilots. | P1-b: bounded vocabularies. If free text is ever wanted, it goes in a field the prompt quotes as data, never as instruction. |
| **Per-user data in `cache.py`.** It is named `TTLCache` and has neither TTL nor eviction (rule §3.7); a per-user key set is exactly the unbounded leak it warns about. | Profiles live in SQLite. If a read-through cache is wanted, it needs eviction first. |
| **A migration mistake on the irreplaceable database.** | P1-a, plus rule §3.6. Back up `zlcg.db` before the first run; it is the one file here that cannot be rebuilt. |
| **Personalisation as a substitute for coverage.** Quietly narrowing what a user sees can hide that a data source is down. | The three panel states (loading / error / empty) stay untouched. Personalisation reorders them; it never replaces one. |

### 6.8 Out of scope for now

**Generated surfaces** — dashboards or panels the AI composes that do not exist as code. It is the
version of this that collides hardest with the no-fabrication and no-mock-data rules, and it
cannot be reached from here without first proving the profile is useful (B) and that reordering
helps (C). Revisit after both.

## 7. Working agreements

- **Isolate before editing.** Parallel sessions run in this checkout — during the writing of this
  file another one committed `619b5f2` underneath me. Use a worktree; never push to `main`.
- **Verify before you commit, and say when you are blocked.** Rate-limited, missing a key, could
  not reach an upstream — surface it rather than reporting partial success as success.
- **Match the surrounding prose.** These docs explain *why*, name the live incident that caused a
  rule, and state what was measured rather than what was assumed. A comment that only restates the
  code is noise here.
- **Ask for steps or docs and you get the finished text**, not a plan to write it.

## 8. Ledger — update this when you finish a piece

| Item | State | Notes |
| --- | --- | --- |
| Issue #37 — Modeling Agent v2 | ✅ Delivered | 15 types, all reachable |
| P0-a land `feat/statements-reachable-and-ebitda` | ⏳ PR #58 | Down to ONE commit (`619b5f2`) -- #53/#55/#56 landed the rest. Conflicts with `main` resolved, mergeable, CI green. Merging is a human's call |
| P0-b interest decision written into `MODELING.md` | ✅ Done | `MODELING.md` §3b — the chain drawn edge by edge, plus the two cycle traps and the pre-interest trap |
| P0-c interest-vs-tranches conflict rule | ✅ Done | Resolved by construction: the interest ROW is driven by the schedule rather than competing with it, so there are never two sources |
| P0-e three-statement forecast column | ✅ Done | Totals stop where the drivers do; links still project; omission names the blocking rows. Reopened by sub-plan A, which supplied the missing liability driver |
| C item 3 — three contradictory tool descriptions | ✅ Done | All three rewritten; `TOOL_IMPLS` added so the roster is checkable past `_tools`' lambdas, with pins that fail on each old text |
| Sub-plan A — debt link into `three_statement` | ✅ Done | Four-sheet workbook, three links by role, debt tie-out reads 0, no cycle. `cash_available` required and pre-interest (option 1) |
| Sub-plan B — capex / depreciation schedule | ✅ Done | PP&E rolls forward, method switchable from a cell via CHOOSE over both arms, `ppe`/`capex` roles, audit exercises the block |
| Sub-plan C — sourced segment suggestions | ✅ Done | `get_segment_candidates`, universe-gated, reports coverage and per-segment measures; `source` still required and no build path reads it. Roster pins now cover every tool, so a new one cannot skip the guard |
| **§6 adaptive terminal** — P1-a `zlcg.db` migrations | ✅ Done | `user_version` ladder mirroring `ferc_store`; migration 1 is the verbatim `IF NOT EXISTS` baseline so live databases adopt it as a no-op. Verified on a copy of the real one (PR #61) |
| P1-b profile vocabulary written down | ✅ Done | `server/profile.py`. Bounded role/intent, industries DERIVED from `config.UNIVERSE`, and the profile SELECTS prompt text rather than becoming it — injection is structurally unavailable, not merely validated (PR #62) |
| P1-c authenticate with the OPTIONAL dependency | ✅ Done | Both copilots resolve the caller and read nothing yet. Swapping in the strict dependency turns four tests red, including the anonymous 401 (PR #63) |
| P1-d where the profile lives | ✅ Done | **Server-side**, keyed on `users.id`; the three localStorage stores untouched. Consequence, stated: personalisation needs an account, and a logged-out visitor keeps today's terminal |
| §6 A — the profile itself | ✅ Done | Migration 2 + `GET`/`PUT /api/profile` + a settings page. The ONBOARDING step §6.3 asks for now exists, closed by ROUTING rather than a modal tour: registering navigates to `/profile` while logging in navigates to `/`, and an in-memory `just-registered.ts` flag switches that page into the last step of signup (Welcome eyebrow, an explicit "none of this is required", a `Continue to terminal` button). Not persisted on purpose -- a reload mid-signup lands on an ordinary profile page, which is what it then is. Cost, accepted: both branches navigate explicitly, so a deep link is no longer resumed after login |
| §6 B — feed it to the copilots | ✅ Done | Profile appended LAST to both prompts and framed as emphasis, so a preference cannot outrank a data caveat. A user who set nothing gets a byte-identical prompt; a broken profile table answers unpersonalised rather than 500ing |
| §6 C — re-arrange surfaces | 🟡 Part | **3 of the 5 things §6.5 lists.** Done: tab order, screener sector default, alert threshold -- ordering never hides, and filters may only ever WIDEN. Not done: the default sector on the other five filtering tabs (universe, earnings, feed, heatmap, news), and the order model types are offered in |
| §6 D — AI suggests, user confirms | ✅ Done | Suggests sectors from the WATCHLIST -- no usage tracking exists, and adding some is a data-collection decision rather than a step in this plan. Aggregate counts only leave the browser; thin evidence is labelled; accepting is an ordinary `PUT /api/profile`, so there is no apply path at all |
| **Authentication & authorization hardening** (§9, docs/plans/AUTH-HARDENING-PLAN.md) | ✅ Delivered | All 7 phases. A1 route auth, A2 per-user LLM budget, A3 owner-bound modeling artefacts, A5 invite-gated registration, A6 rate limiting, A7 security headers, A9 session lifecycle, A10 audit trail, A11 docs gate, D5 user-directory search, D8 one-time-key caps. **Decided against Supabase as an identity provider at the time — reversed 2026-08-09, see AUTH1 below and ARCHITECTURE.md §9** |
| **AUTH1 — reversal: Supabase Auth owns identity, VPS Postgres owns application data** | ✅ Done | `docs/ARCHITECTURE.md` §9 names the boundary and which database owns which identifier; no migration or query may reference `auth.users`/`auth.uid()`/`auth.jwt()` (enforced starting with AUTH6). Also reverses D1's hosting half — `zlcg.db`'s application tables are moving off Supabase-managed Postgres onto a self-hosted Hostinger VPS, tracked as its own `DB*` work outside this AUTH register, not part of AUTH1 itself. Pure decision + doc record, no code changed |
| **AUTH4 — decided: password-only Supabase sign-in + an app-owned password-reset flow that re-wraps the Olm pickle key** | 🟡 Part | Decision made and recorded (ARCHITECTURE.md §9). `OlmMessenger.rewrapPickleKey(oldPassword, newPassword)` (`zentinel-ai/src/lib/olm/messenger.ts`) built and tested standalone: re-pickles the account, every peer session, and re-encrypts every stored message in one atomic `idbPutMany` transaction — an interrupted call leaves everything exactly as it was under the OLD password, never a mix of old and new. `messenger.test.ts` (new Vitest suite, first frontend unit tests in this repo, real Olm WASM + real in-memory IndexedDB) covers a full round trip including a second peer actually decrypting a post-rewrap message, a wrong-old-password refusal that mutates nothing on disk, and a legacy plaintext row passed through untouched. **Not done**: disabling non-password sign-in methods in the Supabase dashboard (manual, tracked in RUNBOOK's TLS-deploy checklist, not yet confirmed) and the actual reset-flow UI that calls `rewrapPickleKey` — both wait on AUTH12 and a real Supabase sign-in integration existing at all. `npm test` not yet wired into CI (workflow-scope wall, same as AUTH14) |
| **AUTH7 — decided in writing: no existing accounts to import (2026-08-10 snapshot)** | 🟡 Part | Checked directly against the real production database: `users` and every identity-adjacent table (`identity_keys`, `one_time_keys`, `messages`, `sessions`, `user_profiles`) are empty — nothing to migrate, nothing a forced reset could destroy. **Explicitly a snapshot, not a standing fact** — registration is open (`ZLCG_REGISTRATION_MODE=invite`), so this must be re-checked immediately before the actual cutover; see ARCHITECTURE.md §9 for the exact re-check and what changes if it comes back non-zero. **Separately surfaced by the same check, unrelated to AUTH7 itself but recorded since it's real and actionable**: production's schema is behind two already-merged migrations — `invite_codes`/`auth_events` (migration 3) and `watchlist_items`/`positions`/`demo_orders` (migration 8, D6) don't exist there yet. Not fixed here; see ARCHITECTURE.md §9's note on why (AUTH1 is replacing this database anyway) |
| **AUTH6 — RLS policies read `app.user_id`, never `auth.uid()`** | 🟡 Part | The rule is now enforced mechanically rather than by convention: `RLS_USER_ID_SETTING` in `server/db.py` is the one spelling, and `tests/test_rls_policy_shape.py` fails on `auth.uid()`, `auth.jwt()`, `request.jwt.claims`, `auth.users` or `USING (true)` appearing in ANY migration -- the whole failure chain AUTH6 describes, banned at every link. The canonical predicate (`user_id = current_setting('app.user_id', true)::uuid`) is proven fail-closed against a real Postgres: an unscoped connection reads ZERO rows, a scoped one reads exactly its own (the positive control, without which the first assertion would also pass against a policy that returns nothing to anyone), and an empty-string claim fails closed too. **Not done, and blocked rather than skipped**: enabling RLS on real tables is DB5, which depends on DB1 (self-hosted Postgres on the VPS -- does not exist yet) and PG8's three roles. Measured and pinned by a test: the role the app connects as has `rolbypassrls = true`, so policies added today would be decorative in exactly the sense DB6 warns about -- present in `pg_policies`, enforcing nothing. **Recorded for whoever writes DB5's policies**: the shape must be PER TABLE. `messages` is participant-scoped (sender OR recipient), and `users`/`identity_keys`/`one_time_keys` need deliberate CROSS-USER read policies or `GET /api/keys/claim/{username}` returns nothing and no new E2EE conversation can start |
| **AUTH8 — one implementation per auth feature; the loser deleted** | ✅ Done | Audited AC5/AC7/AC8 against the code after AUTH12. **AC7 and AC8 were already resolved by AUTH12** -- it deleted `create_session`, `user_for_token`, `delete_sessions_for_user`, `hash_password`/`verify_password` and the token hash, citing AUTH8's own failure as the reason; the provider wins both. **AC5 is a deliberate split, not a duplicate**: the app owns the invite gate and the virgin-database admin rule, the provider owns the credential (`supabase_client.admin_create_user`). What AUTH8 actually found left: the app's session-expiry answer **survived as configuration and documentation after its code was deleted** -- `SESSION_IDLE_TIMEOUT_DAYS`/`SESSION_TOUCH_INTERVAL_SEC` still defined, `ZLCG_SESSION_IDLE_TIMEOUT_DAYS` still in `.env.example`, and two RUNBOOK sections still explaining a 401 by an idle timeout nothing enforced. An operator raising it got silence; anyone debugging a 401 was sent after a mechanism that no longer exists. All removed. New `test_every_documented_env_var_is_actually_read_by_the_server` is the reverse of the existing CD2 coverage test and is what stops a knob outliving its code again -- it validated the whole template, so no other stale setting is hiding. `AUTH-HARDENING-PLAN.md` gained a superseded marker on A9 rather than being rewritten (it is a historical record) |
| **AUTH9 — two-phase cross-boundary erasure + the reconciliation job** | ✅ Done | AUTH12 had already implemented the ordering in `routers/account.py` (application data, then the identity, 502 rather than a false success). What was missing -- and what `account.py` itself flagged as "does not exist yet" -- is `server/reconcile.py`. **The two directions are deliberately asymmetric, and that is the whole design**: an identity with no application data is an interrupted erasure the user already asked for, so the job DELETES it; application rows with no identity could equally be a healthy account whose identity a listing failed to return, and deleting a live user's messages on that evidence is unrecoverable, so the job only REPORTS. Defaults to `dry_run=True` -- a job that deletes by default cannot be run once to see what it would do. `supabase_client.admin_list_users` pages and RAISES rather than returning a possibly truncated list, because a short listing turns every live account into a false orphan in the reporting direction. Seven tests, including AUTH9's headline criterion done properly: phase two is made to actually fail and the job then completes the erasure, rather than hand-building the orphan state a test author imagined. **Not blocked on DB11 after all** -- deletion is explicit DELETEs, not cascade-driven, so DB2's timestamptz was never on this path |
| **AUTH5 — every application table re-keyed from the integer `users.id` to a UUID** | ✅ Done | Migration 9 (`_UUID_USER_KEYS`). All twelve user foreign keys moved in one data-preserving pass: `sessions`, `identity_keys`, `one_time_keys`, `messages.sender_id`/`recipient_id`, `user_profiles`, `auth_events`, `invite_codes.created_by`, `identity_key_history`, `watchlist_items`, `positions`, `demo_orders`. **The decision AUTH5 asks for**: the local `users` row stays as a PROJECTION of the identity — `routers/messages.py` joins it for the usernames the MSG tab renders and there is nowhere else on this side of the boundary to get them. Data-preserving rather than drop-and-recreate even though AUTH7 proved production is empty: a migration that destroys rows on someone else's database is not something to ship on a snapshot. `users.id DEFAULT gen_random_uuid()` keeps `auth.py`'s registration untouched until a Supabase sign-in flow writes the verified `sub` instead. `migrate_to_postgres.py` is version-pinned rather than broken — it lands the legacy copy on version 8 (still integer-keyed), verifies row counts, then lets 9 re-key it; `init_db(up_to=N)` exists for that and nothing else. Four new tests in `test_db_migrations.py` pin the criterion AUTH5 states (“no application table keys on an integer user id”), that all twelve foreign keys still point at `users` after the re-key, that two users come out as two DISTINCT uuids with every relationship intact, and that registration still works with no id supplied |
| **D3 — first-write-wins on identity keys + automatic TOFU pinning** | ✅ Delivered | `POST /api/keys/rotate-identity` + `identity_key_history` (migration 5), layered alongside the manual fingerprint verification PR #92 already shipped. `publish_keys` refuses a changed identity key with 409 instead of silently overwriting it |
| **D1 — `zlcg.db` moved from SQLite to Postgres/Supabase** | ✅ Delivered, hosting reversed by AUTH1 | `server/db.py` rewritten on `psycopg`; every zlcg.db-touching query in `auth.py`/`audit.py`/`ratelimit.py`/`admin_cli.py`/`routers/{auth,admin,health,keys,messages,profile}.py` ported. Hard cutover, no SQLite fallback — the ~25 test files that used to spin up a per-test SQLite file now reset a shared test Postgres schema instead (`tests/conftest.py`'s `zlcg_db` fixture); CI's `pytest`/`coverage`/`docker-build` jobs each run a `postgres:16-alpine` service container. `server/migrate_to_postgres.py` is the one-shot data migration for an existing deployment's real accounts. **This was a database-hosting decision, not an identity-provider one** — that distinction is still correct and is exactly why AUTH1 could reverse the hosting half (Supabase-managed Postgres → self-hosted Hostinger VPS) without touching the identity-provider rejection's own reasoning, which is what got reversed separately. The actual re-hosting migration is tracked outside this AUTH register (`DB*` rows) |
| **D6 — positions, watchlist and demo orders moved from browser localStorage to the server** | ✅ Delivered | Migration 8 (`watchlist_items`, `positions`, `demo_orders`). Two deliberate reversals, decided explicitly rather than drifted into: `positions.ts`'s prior "local, on purpose, no custody" docstring is reversed (the file itself is deleted, not kept as a fallback — the server copy is now the only one); and the order-ticket feature, removed twice for being "shaped like a broker" (commit `924d2a3` and its recovery-undo), is reintroduced -- still explicitly a DEMO log that routes nothing to any market, same framing as the original, just server-backed now for the same cross-device/survives-clearing-data reason positions and the watchlist moved. `server/routers/{watchlist,positions,demo_orders}.py`; frontend hooks `use-watchlist.ts`/`use-positions.ts`/`use-demo-orders.ts` replace the deleted `lib/{watchlist,positions}.ts` |
| **AC13 — collapse the two `claim_keys` 404s** | ✅ Done | `server/routers/keys.py`'s `claim_keys` raises the same `_NO_KEYS` message for "no such user" and "no keys published", matching `get_identity`'s wording so the two endpoints cannot be diffed against each other. New test asserts the parsed bodies are equal, not just that both are 404 |
| **AC11 — Origin check on both WebSocket upgrades** | ✅ Done | `server/middleware.py`'s `websocket_origin_allowed`, checked before `accept()` in both `stream.py`'s `/ws/quotes` and `messages.py`'s `/ws/messages`, refusing with `4403`. A missing `Origin` is deliberately allowed (no browser omits it; non-browser clients and the test suite's `TestClient` do). `ZLCG_WS_ALLOWED_ORIGINS` added for reverse-proxy/dev-proxy deployments where `Host` and the real browser origin diverge — confirmed live against a real uvicorn + `npm run dev`: without the allowlist, Vite's `changeOrigin` proxy rewrites `Host` to the backend but leaves `Origin` as the Vite origin, and the handshake is refused; this is certain, not conditional, so `ZLCG_WS_ALLOWED_ORIGINS=http://localhost:8080` is documented as required in both `.env.example` and `docs/RUNBOOK.md` (including how a misconfigured allowlist actually presents: an empty grid and an endless reconnect loop, since the frontend's `onclose` handlers ignore the close code) |
| **AC0 — the anonymous-access sentence now says what the code does** | ✅ Done | Editorial only, no code or test changes. The decision itself was already made in code by AC1 and AC3 and written up on 2026-07-31 (the "Corrected" block below P1-c); the qualification now sits **in** P1-c's opening sentence instead of four lines below it, so a reader who stops at the end of the paragraph gets the right answer |
| **AUTH12 — where the access token lives, and both WebSockets kept working** | ✅ Done | The cutover, not just the transport decision: `auth.get_current_user` verifies a Supabase JWT instead of looking up `sessions`. Two `HttpOnly` cookies — `zlcg_at` at `Path=/` (so it reaches both WS handshakes; a browser WebSocket cannot send an `Authorization` header) and `zlcg_rt`, `SameSite=Strict`, path-scoped to `/api/auth/refresh`. Sign-in is server-side (`server/supabase_client.py` proxies GoTrue) **specifically so there is no Supabase client in the SPA bundle** — that makes AUTH3's "only `signInWithPassword`, ever" structural rather than a dashboard setting, and keeps both API keys off the browser (AUTH14). Three things the register's row does not name, each found in the build: a socket outlives its token, so the handshake schedules a close at `exp` under a distinct **4402** (refresh-and-reconnect) rather than 4401 (stop and re-login); `iat` has one-second resolution, so `tokens_valid_after` (**migration 11** -- U4's `_ACCOUNT_EMAIL` reached `main` first and keeps index 10) stores the start of the NEXT second and `change_password` waits for that boundary before minting the caller's replacement, or it hands back a token its own revocation refuses; and `register()` now spans two databases, so it refuses locally first, then creates the identity, then projects it — with a compensating delete, because an orphaned identity permanently blocks its own username. **The seam that kept this small**: every GoTrue call goes through one injectable `_transport`, and `tests/fake_gotrue.py` mints real ES256 tokens the real verifier really verifies — all 21 test files that authenticate via `POST /api/auth/register` are untouched. **AUTH8 partly resolved as a consequence** (a cutover cannot leave two answers to "is this session valid"): AC5's invite gate wins and stays, AC7's session table loses (`create_session`/`delete_session`/`delete_sessions_for_user`/`user_for_token` and `GET /api/auth/sessions` deleted — a route that could only return `[]` is rule §3.3 in a new costume), AC8's password change stays app-owned because AUTH4 needs both passwords in the browser at once. Rate limiting stays app-side: GoTrue gives neither A6's per-username lockout nor its 401-not-429 property. AUTH13's explicit "sign-in unavailable" state is built (third `SessionState` status + gate screen), and both sockets' `onclose` now act on the close code instead of reconnect-looping. Two things the plan did not anticipate and a self-review caught: the cutover turned `admin_cli.py`'s `reset-password` into a **silent no-op** (it wrote a `password_hash` nothing reads and printed success — now it sets the password at the provider, warns that an operator reset destroys the Olm history since nobody has the old password to re-wrap with, and has the tests it never had); and the CSRF answer had been *written into two docstrings but never built* — `middleware.CrossOriginWriteGuard` now really does refuse cross-origin writes, so `SameSite=Lax` is not the only thing standing there the day the SPA and API split origins. 1899 backend passed / 35 skipped; frontend `tsc` clean, build green, `npm test` 9 passed. **Not done, and deliberately**: the browser-against-a-real-Supabase-project pass (§3.8 — no project is provisioned yet), and AUTH9's orphan-reconciliation job |
| **AUTH12 review fixes** (plan §12) | ✅ Done | A review of the branch found four things on a green suite, two of them confirmed by running them rather than reading. **(1)** `logout-all` and `change_password` did not revoke at all when the provider's `/logout` leg failed: `supabase_client.sign_out` never raised, both routes returned `{"ok": true}`, and `POST /api/auth/refresh` consulted **no local state whatsoever** — so a held `zlcg_rt` answered 204 and `/api/auth/me` answered 200 two seconds later. `tokens_valid_after` cannot catch that in principle, because the re-minted token's `iat` is NEWER than the cutoff. Fixed by making the *intent* durable: `users.pending_signout_at` (migration 12) plus a `strict=` flag, and the refresh route both refuses an account carrying the flag and retries the sign-out with the token it just obtained — clearing it only on success, never on a login, which would hand the attacker's chain back. Converges as soon as the provider is reachable; `logout-all` now answers 502 rather than claiming success. **(2)** A suspended account put BOTH sockets into a hot loop — 4401 → refresh (succeeds) → reconnect → 4401, with no backoff on that path, one GoTrue call per turn for as long as the tab is open. That is the endless-reconnect symptom §5.4 was written to end, reached from the other direction; the plan said "ONE refresh attempt" and nothing enforced the one. Fixed at both ends: `RefreshGate` in `ws-close.ts` (re-armed by a socket OPENING, not by a refresh succeeding — only the first is evidence the server accepts this account) and the server-side refusal. **(3)** A missing `SUPABASE_ANON_KEY` reached `login` as a `SupabaseAuthError`, i.e. as a wrong password: the indistinguishable 401 **plus** an increment of the per-username lockout counter, so one unset variable told every user their password was wrong and then locked their username. Now `SupabaseUnavailable` → the 503 and the "sign-in unavailable" screen that already existed. Nothing caught it because `fake_gotrue` ignores the apikey header. **(4)** Migration 11's own comment described the cutoff as truncated DOWN — the vulnerability, not the design — while §10.1, `revoke_tokens_for_user` and ARCHITECTURE §9 all said next second; the next person to "fix" the `+ interval '1 second'` would have reopened the window `wait_until` closes. Corrected and pinned by a test that reads the migration text AND both writers' source. Each behaviour fix was checked to FAIL against the pre-fix code (6 of 14 new tests do), so none of them is a test that cannot fail. 268 auth tests green; frontend `tsc` clean, build green, `npm test` 14 passed |
| **AC6 (reachable half) — admin surface to list and suspend/reinstate accounts** | 🟡 Part | `GET /api/admin/users` (paginated, ordered, no `password_hash`) and `PUT /api/admin/users/{username}/active` in `server/routers/admin.py`. Two guards mirroring `set_role`'s: an admin cannot suspend themselves, and the last active admin cannot be suspended. Suspension mirrors `admin_cli.deactivate` exactly -- flips `is_active` AND deletes the account's session rows in the same transaction -- proven by a test that suspends a live session and confirms the SAME client is refused on its next request. A follow-up review found `set_role`'s own last-admin guard counted a **deactivated** admin as still available (`AND is_active = 1` was missing) -- reachable today by deactivating the only other admin then demoting yourself over HTTP, and this task is exactly what turns that from "needs shell access" into one authenticated request. Fixed in both guards, with `test_cannot_demote_the_last_active_admin_when_the_other_is_suspended`. Suspend/reinstate reuse the existing `audit.EVENTS` registry (`"deactivated"`, plus a new `"reactivated"`) rather than inventing unregistered names. A second review round found the `is_active = 1` fix was still racy -- a read-then-write with no row to lock, so two concurrent demotions/suspensions of different admins could each see one admin remaining and both commit, zero admins from two individually-legal requests. Both guards now share one `pg_advisory_xact_lock` key (`_LAST_ADMIN_LOCK_KEY`), the same mechanism `routers/auth.py`'s bootstrap-admin check already uses for the identical reason; this is the one part of the task no test can honestly prove without real concurrency, so it is stated here rather than implied by a green suite. The same round also caught that `read_audit`'s (and this route's own draft) bare `limit: int = 100` had no bound -- `limit=-1` reached Postgres as `LIMIT -1` and 500'd on a request that looks valid -- fixed with `Query(100, ge=1, le=1000)` on both routes, with a test that `-1` is a 422. **Still `Part`**: the `Done when` clause needing a database-layer refusal is DB5 (Postgres row-level security), `Open`, `Blocking`, depending on DB4 -- deliberately not attempted here, since a wrong RLS policy on `identity_keys`/`one_time_keys` breaks E2EE session setup. Account deletion also stays out (AUTH9's job; self-service deletion already exists) |
| **Sequential workflows across the tab strip** (docs/plans/SEQUENTIAL-WORKFLOWS-PLAN.md, docs/plans/SEQUENTIAL-WORKFLOWS-IMPL-PROMPT.md) | ✅ Delivered | All of A-E, in the plan's order (A -> B -> C -> review gate -> E), six commits. A: `_INTENT_STEPS`/`workflow_for()` in `server/profile.py`, additive `workflow` key on `GET /api/profile`, kept separate from `_INTENT_SURFACES`. B: `components/workflow-rail.tsx` + `lib/workflow-progress.ts`, mounted in `top-nav.tsx` between the tab strip and the ticker tape; `TABS` first lifted to `lib/tabs.ts` in its own behaviour-preserving commit so the rail can resolve a surface to a route without a fourth copy of it (TRAP 1). C: the one parameterised step (`/company/$symbol`) fills its subject from an explicit act -- opening a company page, watched centrally in the rail rather than threaded into `company.$symbol.tsx` -- re-validated against the universe on every read, not just on write (TRAP 8). D: a copy-pass audit found nothing to fix -- no checkmark, percentage or "N of 5" was ever written; steps render as a neutral dot, "visited" or not. E: `app-shell.tsx` composes a `"· <intent>, on: <that step's purpose>"` suffix onto `aiContext` (one seam, not seventeen route-file diffs -- TRAP 3). **Deliberately not an ordinal.** An earlier revision said `"step N of M"`, which is a positional fact rather than the completion claim §5.4's checklist greps rail code for -- but it is fed to a MODEL rather than shown to a user, and a model reading "step 3 of 5" has every reason to infer steps 1-2 are done, which is the one inference this whole feature is built to prevent. The step's own purpose grounds the answer just as well with no number to over-read. Do not "restore" the counter: `app-shell.tsx`'s own comment carries the argument, and `profile.py`'s `_WORKFLOW_PROMPT_LINE` is appended inside the existing `prompt_lines` list so it inherits the below-the-data-caveats ranking rather than opening a second injection site (TRAP 4). Ships inert behind `ZLCG_WORKFLOW_RAIL_ENABLED` (default `false`); no migration, no new table (TRAP 5). The review gate's fourteen-row browser protocol (section 13.1) was walked against a real uvicorn + `npm run dev` + local Postgres, not simulated -- zero hydration warnings, dismissal confirmed per-intent rather than global, a corrupted `zt-workflow-progress` value confirmed to recover rather than take the header down, and the flag-off case confirmed byte-identical. Full backend suite: 1849 passed / 35 skipped / 0 failed from this change |
| **Readiness Register A1/A2/A3** — EPS basis exposed, Form 4 transaction codes, provenance summary | ✅ Done | **Register v2 IDs, NOT the tracker CSV's A1/A2/A3** (those are the auth items, delivered under §9). **A1 was scoped "label only" and could not be**: `basis="quarterly"` on `rev`/`netIncome`/`eps` was ASSERTED, and `_latest_flow`'s second arm accepts a point of ANY duration -- so an annual-only filer (a 20-F with one 365-day EPS point) served its FISCAL YEAR labelled quarterly, in the same dict where `revAnnual` said `annual` off the same points. Rendering that basis, which is exactly what A1/I5 asked for, would have put a false period on the screen. Same defect `_pick` was fixed for (the Caterpillar 4%-vs-34% gross margin); the fix never reached `_latest_flow`, which had zero test coverage. `_flow_basis` now MEASURES it and returns None on an interim rather than naming the commonest guess -- None being what `_prov`, `templates._prov_note` and `_BASIS_LABELS` already handle. `_pick`'s ranking key moved from `basis != "quarterly"` to `== "annual"`: identical on both paths that existed before, but an unknown basis can no longer inherit the full-year preference and outrank a fresher quarter (a test proves the naive version regresses). `_eps_ttm` returns `(value, prov)` like `_pick`/`_pick_ltm`: the LTM path states `basis: ltm` plus the end `_ltm` already computed and used to discard; the annual fallback cites its FILING and says `annual`, so a fiscal year can no longer be presented as trailing. Before this, 8.42 trailing to 2026-09-30 and 7.90 (a year, nine months stale beside a Q3 `eps`) were byte-identical in provenance -- any "TTM" label was a guess. **A2's payload half was already done** -- `code` and `ad` were parsed, carried through `fetch_insider_form4`, returned wholesale by `/api/sec`, and already typed in `SecInsiderTx`. The live defect was the RENDER: `sec-panel.tsx` did `ad === "A" ? "Buy" : "Sell"` under a column headed Type, and `ad` is acquired/disposed -- so a share grant read as an insider Buy at $0.00, shares withheld for tax read as a Sell (the classic Form 4 misread), and a row whose code element is missing fell into the else branch and was asserted to be a sale. `_FORM4_CODES` (20 codes, `label` + `impliesPrice`) drives the column the way `_8K_ITEMS` drives filing items, `label: None` for an unmapped code; green/red is reserved for P and S; and a zero price is dashed ONLY where the code implies no consideration, so a zero on a PURCHASE -- the one worth looking at -- stays visible. **A3 counts over the payload's own declared fields, not `len(sources)`**: `sources` drops falsy entries, so a percentage over it scores a filer reporting ten FEWER drivers higher than one reporting them all, which is coverage read as traceability. Reported vs derived, never "estimated" (a derived figure is arithmetic naming its inputs), and `reportedPct` is documented as not a confidence score. Writing it found three figures served with no provenance at all -- `cashAndEquivalents`, `totalDebtPrior`, `cashPrior`, two of which had a source computed at the call site and thrown away behind a leading underscore; fixed, so `untraced` is 0 and a test asserts it by NAME. `get_quote` also states each EPS period now (docstring and schema description together, per the pin), since the model was handed 2.02 beside 8.71 as bare numbers -- the same confusion this work fixed for the panel. 22 new tests, **20 of which fail against the pre-change source**; the two that do not are the quarterly positive control and the ranking-preservation guard. 1994 passed / 35 skipped; frontend `tsc` clean, 20 vitest, build green, eslint clean. **Not done**: no browser pass (the sourcing line and the Type column were verified through the payload and the build, not on screen), and derivative-table transactions are still unparsed, so option exercises never reach the panel at all |

## 9. Delivered: Authentication & Authorization Hardening

> **Built.** Kept as its own section, the way §5 is, because the reasoning behind two calls
> here is still load-bearing for anyone touching auth next: the decision against Supabase,
> and the fact that A1's router-level dependency was a no-op for every real user because the
> frontend already gated the whole terminal behind login. The full plan, phase by phase, with
> every finding re-verified against the code, lives in `docs/plans/AUTH-HARDENING-PLAN.md` —
> it is worth reading before extending any of this, since it also records what was
> deliberately left out and why (§11 there).

**What shipped, in one screen.** Every data router now requires a session
(`server/main.py`'s `AUTHENTICATED` list, applied once at `include_router()` rather than per
endpoint) — three routers are excluded on purpose (`auth`, and `stream`/`messages` for their
WebSockets) and the exclusion is enforced by `tests/test_auth_authorization.py`, which walks
the OpenAPI schema and fails by name if a new route ever forgets the dependency. Registration
is closed behind invite codes by default (`ZLCG_REGISTRATION_MODE=invite`); the virgin-
database rule makes the very first account on a fresh clone an admin automatically, and
`server/admin_cli.py` is the door for every deployment after that. Login, registration, key
publish/claim and message send are all rate-limited on top of a new SQLite-backed primitive
(`server/ratelimit.py`) rather than a process dict — the keys are IP/user-derived, so a dict
would be the exact unbounded-key-set leak rule §3.7 warns `cache.py`'s `TTLCache` against.
The per-account OpenRouter budget (`llm_budget.py`) now has a per-USER ceiling alongside it,
so one caller cannot spend the whole day's quota alone. Modeling uploads and workbooks are
bound to their owner, closing a shared-URL leak (the token itself was already unguessable).
Every state change worth knowing about — logins, lockouts, registrations, invite use, role
changes, rate-limit refusals, key claims, message sends (never the ciphertext), model
builds/downloads — lands in an audit trail (`auth_events`), readable at `GET
/api/admin/audit`. Security response headers ship on every response, including a
Content-Security-Policy built from the actual built frontend shell rather than guessed, in
report-only mode until verified in a browser. The interactive API docs are off by default and
admin-only when enabled.

**The single most important fact for anyone re-litigating A1:** the frontend has always
gated the whole terminal behind login (`zentinel-ai/src/routes/__root.tsx`'s `<LoginGate>`,
which renders a "Terminal Access Required" screen until `/api/auth/me` returns a username).
Enforcing auth server-side was therefore a no-op for every real user — it closed a direct-API
hole, not a product change. Do not read "every route now requires a session" as a UX
regression to justify walking back; it never changed what anyone using the actual terminal
experiences.

**The Supabase-as-identity-provider decision, briefly** (full reasoning in ARCHITECTURE.md
§9): considered and rejected, **then reversed 2026-08-09 by AUTH1.** The rejection below is
kept as the historical record of why every local finding at the time (A1–A11) argued against
it — that reasoning was correct, and its one real objection (a cross-database join `users`
split out from four other tables cannot do) is exactly what the reversal's boundary is
designed to make moot by never attempting the join at all. Supabase Auth now owns identity;
application data — including the tables D1 below moved onto Supabase's Postgres — is moving
to a self-hosted Hostinger VPS Postgres instead, with no foreign key between the two
databases. See ARCHITECTURE.md §9's new "Identity provider — reversed 2026-08-09 (AUTH1)"
section for which database owns which identifier and the `auth.users`/`auth.uid()` rule that
follows from it. **This also supersedes the "Unmodified by D1" note that used to sit here**:
D1's hosting choice and the identity-provider question were argued as independent at the
time, and they still are as *questions* — but AUTH1 answers both of them together, so D1's
Supabase-Postgres hosting is itself being undone as part of the same move, not left standing.

**D1 — `zlcg.db` on Postgres/Supabase, briefly:** delivered separately from the above.
`zlcg.db` (accounts, sessions, E2EE keys, messages, profiles) now runs on a managed Postgres
instance (Supabase in production) rather than a local SQLite file, purely for the
backup/PITR/encryption-at-rest that instance provides natively (docs/RUNBOOK.md §5.1) — the
gap D1 in `docs/INDUSTRY-READINESS-TRACKER.csv` named. Every line of `auth.py`'s own bcrypt/session
logic is unchanged and still runs in this process; nothing about this is Supabase Auth, SSO,
or an external identity provider. All six tables moved together as one unit, which is why the
cross-database-join objection above does not apply here.

**What is explicitly NOT built, and should not be re-proposed without new information** (§11
of the plan has the full list and the argument behind each): multi-tenancy / row-level
security beyond `user`/`admin`; SSO, SAML, SCIM, MFA/TOTP; password reset by email (there is
no email column, and `admin_cli.py reset-password` covers a handful of known people); an
audit-log UI (the table plus the admin endpoint is the answer); a global per-IP rate limiter
on every route (argued against — the abusable routes are bounded individually, and a limiter
loose enough not to break the grid protects nothing); Supabase (or any) as an **identity
provider** — SSO/email verification/hosted auth, see the decision above, now delivered
separately as D1's *data-hosting* move (`zlcg.db` itself now runs on Postgres/Supabase — do
not read this bullet as still true of that); enforcing the CSP without a browser check
first; per-session revocation (only "list mine" and "sign out everywhere" exist — a token
prefix would be the obvious next step and the wrong
one, narrowing a brute force for no benefit the user can act on).
