# mypy triage — what is safe to change and what is not

Measured on `main` at `00958c1` with `mypy server/ --ignore-missing-imports`.

**47 at the start. 35 remain** after two commits that cannot change behaviour. This file
classifies those 35 so the next step is a decision rather than a guess.

The reason it exists: the suite is **fully offline** — every upstream client is patched at
module level — so 1277 green tests do **not** prove a change is safe on a live path. Anything
touching `sec_client`, `llm` or `yf_client` can pass CI and still be wrong against real data,
and 12 of the 35 are in `modeling/templates.py`, where rule §3.2 says a plausible wrong number
is worse than a missing one. Green tests are necessary here, not sufficient.

## Done — provably inert (47 → 35)

| Commit | Errors | Why it cannot change behaviour |
| --- | --- | --- |
| Annotate 7 collection literals | 7 | Local variable annotations are never evaluated at runtime. The diff is `empty = {` → `empty: dict = {`. |
| `_is_num` → `TypeGuard[float]`, widen `_put`/`_kv` | 5 | Annotation-only. `_is_num` returns exactly what it returned before; `TypeGuard` just tells the checker what the `isinstance()` in its body already proved. `_put`/`_kv` declared `formula: str` while being legitimately called with bare numbers — the annotation was wrong, not the callers. |

## Class A — inert, pure annotation (no runtime effect at all)

Safe to do without asking. **10 errors.**

| Site | Error | Fix |
| --- | --- | --- |
| `routers/options.py:219,235,247` | `float \| None` assigned to `float` | The very next line is `if spot is None: raise HTTPException`. mypy flags the assignment *before* the guard it already has. Annotate the first binding `spot: float \| None`. |
| `routers/copilot.py:236` | `abs(Any \| None)` | The comprehension already filters `q.get("chg") is not None`; mypy cannot narrow through it into the tuple. Annotate the comprehension. |
| `routers/analysis.py:112` | `set.add(Any \| None)` | `seen` was inferred `set[str]`. Adding `None` is legal at runtime and the behaviour is unchanged; annotate `seen: set`. |
| `ferc_form1.py:208,237` | `len(object)` | `summary` is a bare `dict`, so its values are `object`. Annotate it. |
| `modeling/templates.py:882` | `dict.get(Any \| None)` | `.get()` with a `None` key returns the default at runtime. Annotate or cast. |
| `modeling/schema.py:1224` | `problems` redefined from line 1200 | Rename the second binding. Needs a read to confirm it is shadowing rather than deliberate reuse. |

## Class B — inert, but restructuring (behaviour identical *if* the call is pure)

**9 errors.** Each is the same shape: a `.get()` or helper called **twice**, where the first
call is the guard and the second is the use. mypy cannot connect them. Binding the result to a
local once fixes it and is behaviourally identical — *provided the call has no side effect*.

| Site | Error | Note |
| --- | --- | --- |
| `sec_client.py:525,529` (4) | `80 <= _dur_days(p) <= 100` | `(_dur_days(p) or 0) and 80 <= _dur_days(p) <= 100` — calls `_dur_days` twice. Bind once. Confirm `_dur_days` is pure first. |
| `risk_analytics.py:130` | `None - int` | `d.get("currentAssets") - ...` guarded by a separate `d.get("currentAssets") is not None`. Bind once. |
| `risk_analytics.py:226` (2) | comprehension is `List[object]` | Needs a read. |
| `modeling/schema.py:879,887` (2) | `sum(list[Any \| None])`, `v < 0` | Same guard-then-use split over the consideration mix. |

I would still call these Class B rather than A because they change the *shape* of the code,
not just its annotations. The risk is low and checkable, but it is not literally zero the way
Class A is.

## Class C — needs your decision (this is step 4)

**16 errors.** Each of these is mypy saying *a `None` can reach here*, and I cannot resolve
them without deciding whether that is true. Adding a guard changes behaviour; suppressing with
`type: ignore` asserts an invariant I have not proved.

### C1 · `llm.py:174,176` — possible live crash, highest priority

```python
usage.get("completion_tokens")   # usage: Any | None
```

Inside a logging call on the LLM retry path. If `usage` is ever `None`, this raises
`AttributeError` **while logging a failure** — turning a recoverable empty round into a crash,
in the one code path that only runs when something has already gone wrong. The offline suite
would never see it because the upstream is mocked.

**This is the one I would look at first**, and it may be a real bug rather than a typing
artefact.

### C2 · `modeling/templates.py:2721–2739` (7) — the 13-week cash sweep

`_put(sheet, r_draw, c, ...)` and six siblings, where the row variables are `Any | None`. They
are guarded by `if not r_draw: ... continue` earlier in the loop, so the invariant looks real —
but mypy cannot see it, and **an f-string interpolates `None` silently**, producing a formula
reading `None` rather than raising. That is precisely the failure mode rule §3.2 exists for: a
workbook that looks right.

An `assert` here would convert a silent bad formula into a loud error, which is arguably an
improvement — but it is a behaviour change in the modelling engine and yours to approve.

### C3 · `modeling/templates.py:830,831,1101,1514` (4) and `modeling/__init__.py:28` (2), `rag_index.py:83` (1)

Guard-in-one-place, use-in-another across a function boundary, where the invariant is probably
real but unproven. `modeling/__init__.py:28` is the clearest: `validate()` returns
`(model, problems)` and the code raises when `problems` is non-empty, so `model` is non-`None`
by construction — but that contract is not expressed in a type anywhere.

## Recommended order

1. **Class A** — 10 errors, zero risk, no approval needed.
2. **C1 (`llm.py`)** — investigate before anything else. If `usage` really can be `None`, that
   is a bug fix worth shipping on its own.
3. **Class B** — 9 errors, after confirming each helper is pure.
4. **C2/C3** — one commit each, with a workbook diffed before and after for anything in
   `templates.py`, and the formula harness plus no-fabrication audit run by name.

mypy becomes a CI gate only at the end, and only if the count reaches 0 — the same
measure-then-gate order ruff, bandit and gitleaks followed. Until then it should not be wired
into `tests.yml` at all: a permanently-failing job teaches people to ignore it.
