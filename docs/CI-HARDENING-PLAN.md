# CI hardening — plan of action

Working plan for closing the partially-closed supply-chain findings in
[INDUSTRY-READINESS.md](INDUSTRY-READINESS.md). Status per finding lives in
`INDUSTRY-READINESS-TRACKER.csv`; this file records *how* the remaining work gets done and,
more importantly, the four places where the obvious fix breaks something.

Measured on `main` at `4c4723c`, not on a feature branch — see §0, because getting this wrong
is what made the first version of this plan aim at the wrong numbers.

## 0. Measure on `main`, or the numbers lie

Two baselines that were wrong in earlier notes, both because they were taken in the primary
checkout while it sat on `feat/statements-reachable-and-ebitda` rather than on `main`:

| | Reported earlier | Actual on `main` |
| --- | --- | --- |
| Test suite | 996 passed | **1277 passed** (42.7s) |
| `ruff check server/` (default rules) | 133 | **153** |
| `ruff check server/` (ruff.toml select) | 7 | **9** |

CI runs against `main` and against PR merge refs. A baseline taken anywhere else is not the
baseline CI will enforce. Re-measure in a worktree branched from `main` before planning
against a count.

## 1. The nine ruff violations — four break things if fixed mechanically

`ruff check server/` under `ruff.toml`'s pinned `E4/E7/E9/F` select. The naive fix column is
what `--fix`, or a careless hand, would do.

| Site | Rule | Naive fix | Correct fix | Risk |
| --- | --- | --- | --- | --- |
| `fred_client.py:19` | F841 `header` | delete the line | **Keep the call, drop the binding.** `next(reader, None)` *advances the CSV reader past the header row*. Delete it and the header is parsed as data on every FRED series. | High |
| `modeling/templates.py:585` | F841 `r_ps` | delete the line | **Keep the call, drop the binding.** `_kv()` writes a row and returns its number; this one writes **"Implied value per share"**. Deleting it removes that row from every DCF workbook. | High |
| `models.py:43` | E741 `l` | rename to `low` | **`# noqa: E741` + comment.** `HistoryPoint.l` is a Pydantic *wire field*: the frontend reads `p.l` / `c.l` in `chart-panel.tsx` (4 sites) and mirrors it in `lib/repositories/types.ts:38`. Renaming is a breaking API change across three frontend files. | High |
| `models.py:76` | E741 `l` | rename to `label` | Same — `MacroTile.l`, consumed as `m.l` in `routes/econ.tsx:48`, mirrored in `types.ts:73`. | High |
| `modeling/templates.py:233` | F841 `model` | delete | Delete. Plain `schema.MODEL_TYPES[...]` lookup, no side effect. | Low |
| `modeling/templates.py:21` | F401 `ASSUM_FILL` | drop from the import list | Same. Defined and used in `builder.py`; nothing imports it *from* `templates`. | Low |
| `routers/options.py:28` | F401 `Query` | drop from the import | Same. Appears only on the import line. | Low |
| `rag_index.py:99` | E702 | split the line | Same, preserving the nested indentation exactly. | Low |
| `rag_index.py:106` | E702 | split the line | Same. | Low |

The two `E741`s are false positives in effect. The rule exists because `l` reads like `1`;
this codebase deliberately uses terse wire keys for payload size, the same reason
`UniverseItem.s` carries the sector. Inline `noqa` is preferred over a `per-file-ignores`
entry: two lines instead of a whole file, and it documents the reason at the site.

## 2. Order of work, and the gate after each step

One commit per class, so a regression bisects to a single concern.

1. the two `F401`s
2. the two `E702`s
3. the two `E741` `noqa`s, with comments
4. `templates.py:233`, the safe `F841`
5. the two side-effecting `F841`s — **separately, last, each keeping the call**
6. drop `continue-on-error` from `lint-python`; update this file and `ruff.toml`

**Gate after every commit:** full suite (1277, ~43s) plus `ruff check server/` strictly
decreasing.

**Extra gate on step 5**, because it touches `server/modeling/`: `test_modeling_formulas.py`
(the single-pass acyclic harness that raises on a real cycle), `test_modeling_no_fabrication.py`,
and the twelve `test_modeling_*` files by name — not merely "the suite passed". A modeling
change that looks right on the page is the failure mode CLAUDE.md §3 exists to prevent.

**Rollback:** each commit stands alone. If step 5 reads riskier on closer inspection, ship
1–4, leave `continue-on-error` in place, and report S6 as still Partial rather than force a
close.

## 3. O7 — SAST and secret scanning without Advanced Security

CodeQL is plan-gated (Code Security is organization-only, Team or Enterprise; this repo is
private under a personal account). The *capabilities* are not gated:

- **bandit** for Python SAST — an ordinary pip package in `requirements-ci.txt`, its own job.
- **gitleaks** for secret scanning — a pinned action step.

**Both start advisory (`continue-on-error`).** A blocking scanner with an unmeasured baseline
turns every PR red, which is the mistake the ruff job already avoids. Measure first, write the
real number into the job comment, tighten later.

Expect bandit noise on this codebase: `B101` asserts, `B608` SQL string building, `B104`
binding, `B113` requests without a timeout.

**Anticipated, not a surprise:** CLAUDE.md records real OpenRouter and FERC keys in runtime
use, so a history scan may surface a genuine historical leak. If it does, the response is to
rotate the key, raised directly rather than left sitting in a CI log. Start with a
working-tree scan (`--no-git`) to keep the first run contained; decide about history
deliberately.

## 4. S6 remainder — coverage and pre-commit

- `pytest-cov` into `requirements-dev.txt` (its tree is just `coverage`, unlike pip-audit's),
  reported on the 3.13 leg only, **no threshold**. Measurement closes the "no coverage
  measurement" clause; a threshold is a separate decision.
- `.pre-commit-config.yaml` running ruff. Additive, touches no CI.

## 5. Deliberately not doing

- **mypy.** 15,466 never-typechecked lines; large baseline, separate decision. S6 stays
  Partial on this clause and the tracker says so.
- **S4, a hashed lock.** Must be compiled **for Linux**. Generated on Windows it omits
  `uvicorn[standard]`'s `uvloop` (POSIX-only) and adds Windows-only `colorama`, so
  `--require-hashes` would then fail on the runner. Needs `uv pip compile --python-platform
  linux` or generation inside CI.
- **S8 environments.** Inert with no deploy job (O4). Deferred on merit, not missed.
- **Admin or plan gated:** CodeQL/GHAS, GitHub-native secret scanning, Dependabot alerts,
  S1 branch protection.

## 6. Standing rules for this work

Work in a worktree branched from `main`; never push to `main`. Full suite before and after
every commit. One concern per commit. **No new blocking check whose baseline has not been
measured.** Any `server/modeling/` change is checked against the formula harness and the
no-fabrication audit by name.

One consequence worth stating: making ruff blocking is *informational* until S1 is solved.
With no branch protection, a red check does not actually prevent a merge here.
