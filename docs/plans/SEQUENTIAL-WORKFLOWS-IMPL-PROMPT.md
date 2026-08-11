# Implementation prompt — sequential workflows

Hand this to the implementing model verbatim. It deliberately does **not** restate the spec: a
prompt that duplicates its own specification drifts from it, and then two documents disagree about
the same feature. It routes to the spec and front-loads only what must not be missed.

---

## The prompt

Implement the sequential-workflow rail in this repository. **A complete specification already
exists. Your job is to implement it, not to redesign it.**

### Read these before writing any code

1. `docs/plans/SEQUENTIAL-WORKFLOWS-PLAN.md` — **§10, §11, §12 and §13 in full.** §11 ("The eight
   traps") is mandatory, not background: two of those traps produce code that passes review and
   fails in a browser. §1–§9 are the reasoning; skim them for context, but §10–§13 are the contract.
2. `CLAUDE.md` §3 — the rules that get a change reverted here.
3. `server/profile.py` in full. You are adding to it; `surface_order` and `prompt_lines` are the
   two functions your work sits beside, and both have docstrings that explain constraints you must
   preserve.
4. `zentinel-ai/src/lib/tab-order.ts` **and** `zentinel-ai/src/lib/first-run.ts`. These are the two
   store precedents, and they return **opposite** server snapshots on purpose. Understand why before
   you write a third store — TRAP 2 turns on exactly this.
5. `zentinel-ai/src/components/terminal-tabs.tsx` — in particular the comment explaining why tab
   numbers travel with the tab.

### Build in this order, one commit each

**Commit 1 — refactor only, zero behaviour change.** Lift the `TABS` array out of
`terminal-tabs.tsx` into `zentinel-ai/src/lib/tabs.ts` and import it back. Nothing else. This is
TRAP 1's prerequisite and it must land on its own, with the tab strip visually identical, so that
the refactor is provably behaviour-preserving before any feature logic depends on it.

**Stop and report after commit 1.** A short check, not the review gate — confirm the strip is
unchanged and the build is green, then continue. This exists to surface a hidden consumer of `TABS`
before feature logic sits on top of it.

**Commit 2 — server definitions (sub-plan A).** `_INTENT_STEPS` and `workflow_for()` in
`server/profile.py`, the one additive response key in `server/routers/profile.py`, the flag in
`server/config.py`, and tests. Nothing renders yet; the terminal is byte-identical.

**Commit 3 — the rail (sub-plan B).** `lib/workflow-progress.ts` and
`components/workflow-rail.tsx`, mounted with one line in `top-nav.tsx`.

**Commit 4 — carry the subject (sub-plan C).**

**Commit 5 — sub-plan D as a copy pass over commits 3 and 4.** No new UI. Read every string the
rail renders and remove anything that claims completion — checkmarks, percentages, "N of 5",
"done", "complete". §5.4 explains why this is correctness rather than tone.

### ══ FULL STOP: the review gate ══

**After commit 5, stop completely. Do not begin sub-plan E.** Hand the work over for review.

Before you hand it over, **walk §13.1's browser protocol** — all fourteen numbered rows — and
report the outcome of each. This is mandatory and it is not a formality: B and C have no automated
coverage of any kind, because this repo has no frontend test suite. A green `tsc` and a green
`npm run build` prove they compile, not that the rail works.

Two rows fail quietly and are the reason the protocol exists:

- **Row 1** — zero React hydration warnings in the DevTools console. This is the *only* place
  TRAP 2 is observable, and a mismatch there is a rejection rather than a note.
- **Row 9** — after changing intent, the new rail must appear. If dismissal was stored as a boolean
  instead of per-intent, this silently suppresses a workflow the user never saw (TRAP 8).

"All good" is not a report. Give the result per row, including the ones that passed.

**Only after the review clears:**

**Commit 6 — the AI console context (sub-plan E).** One file: `app-shell.tsx` for the `aiContext`
suffix, plus the prompt line inside `prompt_lines`. See TRAP 3 and TRAP 4 — each names the wrong
approach explicitly, and each wrong approach is the one that looks natural.

### Do not, under any circumstances

- **Add a migration, a table, or any change to `zlcg.db`.** Progress is `localStorage`. That
  database holds password hashes and E2EE key material and cannot be rebuilt. A diff containing a
  migration is rejected outright.
- **Put routes in the server-side table.** Surface keys only. TRAP 1.
- **Modify `surface_order` or `_INTENT_SURFACES`.** They stay separate from `_INTENT_STEPS` and a
  test enforces the permutation property. TRAP 6.
- **Change `terminal-tabs.tsx` rendering, or give any tab a workflow-derived class.** TRAP 7.
- **Edit route files to thread workflow context.** TRAP 3.
- **Render any completion claim** — no checkmark, no percentage, no "3 of 5", no "done". Steps are
  *visited*. §5.4 explains why this is a correctness rule and not a copy preference.
- **Rename, nest or restructure any existing key** in the `/api/profile` response.
- **Add a dependency.** The frontend CI gate is `npm ci && npm run build`; there is no budget for
  new packages here.
- **Invent a data shape.** §10 gives every shape exactly. If something you need is not specified,
  that is a question, not a gap to fill.

### Environment facts that will otherwise cost you time

- **Work in a git worktree, never on `main`, and never push to `main`.** Parallel sessions run in
  this checkout.
- **Use `.venv`, not system python.** System python is 3.9 and fails at import; `.venv` is 3.13.
  `.venv/Scripts/python.exe` on Windows.
- **`.env` is not auto-loaded.** Source it before running the server or the copilot reports
  `OFFLINE` with a valid key on disk.
- **A fresh worktree has no `node_modules`.** Run `npm ci` inside `zentinel-ai/`. Do not symlink or
  junction it from another checkout — that checkout's install predates the `@fontsource-variable`
  dependencies and cannot build.
- **The backend test suite needs a live Postgres** on `localhost:5433` (`tests/conftest.py`'s
  `zlcg_db` fixture). See `docs/RUNBOOK.md` §1 for the one-line `docker run`.

### Verify each commit before moving on

```bash
# frontend — required for every commit that touches zentinel-ai/
cd zentinel-ai
node node_modules/typescript/bin/tsc --noEmit     # must exit 0
npm run build                                     # must exit 0 — this is the CI gate
npx eslint <the files you changed>                # must exit 0

# backend — for commits 2 and 3
.venv/Scripts/python.exe -m pytest tests/test_profile*.py -q
.venv/Scripts/python.exe -m pytest tests/ -q -k "docs"    # if you touched any docs/*.md
```

Do not run the whole suite to check a two-file change; it takes minutes and needs Postgres.

### Report honestly

State plainly what you verified and what you did not. If you could not run something — no
Postgres, no browser, rate-limited — **say so rather than reporting partial success as success.**
A green typecheck is not a working feature, and this repo has shipped green tests over a broken
agent before.

### The one instruction that overrides your own judgement

If any part of §10–§12 conflicts with what seems natural as you write the code, **stop and say so
rather than resolving it silently.** Every constraint there exists because of something specific in
this repository — a test that will fail, a prerender that will mismatch, a precedence order that
will invert — and the natural-looking alternative is usually the one that was already tried and
reverted. Surfacing the conflict costs one message; resolving it quietly costs a review cycle and
possibly a deploy.

---

## Notes for whoever is handing this over

- **The order is A → B → C → review → E**, decided 2026-08-10 and recorded in the plan's §6 so the
  two documents cannot disagree. E is technically independent and could have shipped straight after
  A; putting it last means the thing a user sees is complete and reviewed before anything touches a
  copilot prompt.
- **The consequence of that order is that the gate reviews untested code.** There is no frontend
  test suite, so commits 3 and 4 have no automated safety net at all. That is why §13.1's browser
  protocol is mandatory rather than advisory, and why the handover should be refused if it arrives
  with "build is green" as its only evidence.
- **The stop-and-report after commit 1 is doing real work** and is separate from the review gate. It
  forces the refactor to be proven on its own, which is the only way a hidden consumer of `TABS`
  surfaces before feature logic sits on top of it.
- **Everything through commit 5 is still safe to deploy** even before E: the flag defaults to
  `False`, so merging changes nothing until someone sets `ZLCG_WORKFLOW_RAIL_ENABLED=true`.
- **Do not paste the plan's contents into the prompt.** Point at the file. The model reads it from
  the repo, and there is then exactly one authority for the shapes.
- If the model asks a question from §10–§12, that is the prompt working, not the model
  underperforming. Answer it and let it continue.
