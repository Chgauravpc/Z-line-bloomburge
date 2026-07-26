# CLAUDE.md — Z-Line Capital Terminal

Read this first. It is the shared brief for every Claude conversation in this repo: what the
system is, the rules that get a change reverted, and the plan for the large feature currently
in flight. Update the ledger in §7 when you finish a piece of it.

Audited at `main` @ `684b539` (2026-07-26). Every "absent" or "not wired" claim below was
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
# Tests — 1002 passing on main, fully offline, no secrets needed. Run before every commit.
.venv/Scripts/python.exe -m pytest -q          # Windows
.venv/bin/python -m pytest -q                  # POSIX

# Backend
uvicorn server.main:app --reload               # :8000

# Frontend, working on it
cd zentinel-ai && npm run dev                  # :8080, proxies /api /ws /vendor to :8000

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

## 5. The large feature: Modeling Agent v3 — the linked operating model

### 5.1 Why this is next, and how it was chosen

Issue #37 (Modeling Agent v2) is **delivered**: fifteen model types, all reachable, all building
workbooks of live formulas, 1002 tests green. What follows is not a continuation of that roadmap —
it is the three gaps that survived it, each verified by grep at `684b539`:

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

**P0-a · Land the in-flight branch.** `feat/statements-reachable-and-ebitda` carries seven commits
not on `main` (Phase 5a/5b facilities, scenario cases, forward multiples, sweep reconciliation).
Sub-plan A edits `_write_debt_block`, which those commits also edit. Merge first or resolve the
same conflict twice.

**P0-b · Decide the interest question, once, in writing.** Do not start A without it. The answer
this repo's precedent gives — and the one the plan below assumes:

> Interest is charged on the **opening** balance, so period *n* depends only on *n−1*. Within a
> period the chain is `interest_n = f(closing_{n−1})` → `net income_n` → `CFO_n` → `sweep_n` →
> `closing_n`. Every arrow points forward. **There is no cycle**, so the three-statement link is
> buildable and testable under rule §3.5 without iterative calculation.

Write that reasoning into `MODELING.md` before the code, not after. The next reader's first
instinct will be that linking a debt schedule into a P&L must be circular, and they will be wrong
for a reason that takes twenty minutes to re-derive.

**P0-c · Decide what happens when a user supplies interest *and* tranches.** Two sources for one
figure is the fabrication hazard in its purest form. Recommended: **refuse the spec** with a
question ("you gave both an interest line and a tranche list — which drives the model?"), the way
a mixed-sign cost section is refused. Do not silently let one win.

**P0-d · Nothing new is needed in the formula harness.** Verified: `SLN`, `DDB`, `PMT`, `IPMT`,
`PPMT`, `CHOOSE`, `IF`, `NPV`, `IRR`, `XIRR` are all already supported. If you do need another,
it is usually a module-level `def` in `tests/test_modeling_formulas.py`.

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
2. Depreciation as `SLN` (straight line) or `DDB` (declining balance), the method an **input cell**
   and not a number baked into a formula — same rule the debt schedule's rates follow.
3. Feed it into the model that needs it: depreciation → the P&L's D&A add-back (`role="da"`, §3l),
   capex → the cash flow's investing section, closing PP&E → the balance sheet. **The same role
   constraint as §5.3 step 1 applies** — `da` already exists, but the capex and PP&E rows are
   caller-supplied items the linker cannot reach, so this adds `capex` and `ppe` to `ROLES`. Once A
   has landed, that pattern is established rather than invented.
4. **Follow the existing skip rule.** No capex block supplied → no schedule, and the D&A row stays
   whatever the user gave. Never a depreciation line the user did not choose.

**Watch for:** the `role="da"` sign orientation. D&A supplied as `50` and as `−50` must both add
back `+50` — `MODELING.md` §3l records this and a generated schedule has to inherit it too.

**Done when:** PP&E rolls forward as formulas, the depreciation method is switchable from a cell,
and a three-statement model with a capex block still balances.

### 5.5 Sub-plan C — sourced segments for SOTP

*Smallest, most independent, and the one with a working template to copy.*

1. Add `get_segment_candidates(ticker)` to `model_copilot.py`, shaped exactly like the existing
   `get_peer_candidates` — it returns candidates **for the user to confirm**, it is not an input
   path, and `build_model` does not read it.
2. Source from `sec_client.fetch_segments` via `sec_client.memoized("sec:segments", …)`, the same
   call `copilot.py:257` already makes.
3. **The honesty requirement is the feature, not a caveat on it.** Coverage is 3 of 10 large filers
   (`MODELING.md` §3h). The tool must say so in its own result text, and the SOTP sheet must keep
   requiring a user-named `source` per segment — a suggested segment the user confirmed is still a
   user-supplied segment. Do not let a suggestion become a citation.
4. Tool descriptions are prompt text. An understated description is a silent capability loss —
   this has already happened once with `get_quote`. `tests/test_copilot_tools.py` asserts every
   schema description matches its docstring; keep that true.

**Done when:** the copilot can offer segments for a filer that publishes them, says plainly when it
cannot, and no build path accepts a segment that skipped user confirmation.

### 5.6 Sequencing

```
P0-a  land the branch ─┐
P0-b  interest decision ├─► A (debt link) ─► B (capex/depreciation)
P0-c  conflict rule    ─┘
                          C (segments) — independent, any time
```

A before B: B's depreciation feeds the same three sheets A teaches you to link. C is parallel and
is the right thing to hand a second conversation.

### 5.7 Risks, and what to do about each

| Risk | Mitigation |
| --- | --- |
| **An accidental circular reference in A.** The most likely failure, and the harness raises rather than silently converging — which is the good outcome. | Write the formula test first. If it raises, the link direction is wrong, not the harness. |
| **A second sweep implementation.** `_write_debt_block` genuinely does not fit the composite as written (§5.3 step 2), and copying it is the path of least resistance at exactly the moment you find that out. | Refactor it, in its own commit, with the debt and LBO tests green and unchanged. Two sweeps is two places for the two caps that are the whole correctness of a sweep to drift apart — which is the reason the function was factored out in the first place. |
| **Scenario cases silently stop working.** Cases arrive with P0-a (`builder.Cases`, `MODELING.md` §3m) and work only because every formula reaches its driver through an assumption *cell*. A new template that hardcodes a value breaks the toggle invisibly, and the reader cannot tell. | `test_every_model_type_either_takes_a_case_or_says_why_not` walks all fifteen types — it ships with P0-a, so land that branch before adding a sixteenth block, or the new one escapes the check. |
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

## 6. Working agreements

- **Isolate before editing.** Parallel sessions run in this checkout — during the writing of this
  file another one committed `619b5f2` underneath me. Use a worktree; never push to `main`.
- **Verify before you commit, and say when you are blocked.** Rate-limited, missing a key, could
  not reach an upstream — surface it rather than reporting partial success as success.
- **Match the surrounding prose.** These docs explain *why*, name the live incident that caused a
  rule, and state what was measured rather than what was assumed. A comment that only restates the
  code is noise here.
- **Ask for steps or docs and you get the finished text**, not a plan to write it.

## 7. Ledger — update this when you finish a piece

| Item | State | Notes |
| --- | --- | --- |
| Issue #37 — Modeling Agent v2 | ✅ Delivered | 15 types, all reachable, 995 tests green |
| P0-a land `feat/statements-reachable-and-ebitda` | ⬜ Open | 7 commits ahead of `main` |
| P0-b interest decision written into `MODELING.md` | ⬜ Open | Recommendation in §5.2 |
| P0-c interest-vs-tranches conflict rule | ⬜ Open | Recommend refusing the spec |
| Sub-plan A — debt link into `three_statement` | ⬜ Open | Keystone |
| Sub-plan B — capex / depreciation schedule | ⬜ Open | After A |
| Sub-plan C — sourced segment suggestions | ⬜ Open | Independent; good for a parallel session |
