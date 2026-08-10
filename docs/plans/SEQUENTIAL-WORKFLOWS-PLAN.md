# Plan — sequential workflows across the tab strip

**The problem, in one line.** The thirteen tabs are thirteen destinations and nothing connects
them. A user who wants to value a company has to already know that the path runs
OVERVIEW → company → EARN → MODEL → ANALYSER, and has to carry the ticker between them in their
head. The terminal knows the path. It has never said so.

Audited at `worktree-design-brief` (2026-08-10). Every "exists" / "does not exist" claim below was
checked against the code, not assumed. Re-check before acting on one.

**How to read this document.** §1–§9 are the design and the decisions — read them once, in order.
**§10–§13 are the implementation contract**: exact data shapes, the eight traps this codebase
actually sets, the deployment procedure, and the review checklist. If you are writing the code,
§10–§13 are the part you keep open, and **§11 is not optional reading** — two of those traps
produce code that passes review and fails in a browser.

---

## 1. The thing worth knowing before designing anything

**The vocabulary already exists, and it is already shaped like a list of workflows.**
`server/profile.py`'s `INTENTS` is a closed set of exactly the questions an analyst opens the
terminal to answer:

| Intent key | Label |
| --- | --- |
| `value_a_company` | Value a specific company |
| `monitor_positions` | Monitor positions and risk |
| `find_ideas` | Screen for ideas |
| `diligence_filings` | Read filings and disclosures |
| `track_macro` | Track macro and rates |
| `unstated` | Not stated |

The user is already asked for this on `/profile`, under the heading **"Working on right now."**
It is already bounded, already validated, already server-side, and already reaches both copilot
prompts as selected text rather than as interpolated user input.

And `_INTENT_SURFACES` (`profile.py:135`) already maps each intent onto surfaces:

```python
_INTENT_SURFACES: dict[str, tuple[str, ...]] = {
    "value_a_company": ("model",),
    "monitor_positions": ("portfolio", "heatmap"),
    "find_ideas": ("screener", "universe"),
    "diligence_filings": ("news",),
    "track_macro": ("econ", "world"),
    "unstated": (),
}
```

**So this feature is not a new taxonomy. It is a second, richer consumer of a field that already
exists and is currently used for one thing only** — deciding which tabs get promoted in the
strip. That matters for scoping: there is no vocabulary to invent, no new user question to ask,
and no migration. What is missing is depth (one or two surfaces is enough to promote, nowhere
near a sequence) and the notion of *position within* a sequence.

---

## 2. What exists today — checked, not assumed

| Piece | State | Where |
| --- | --- | --- |
| Bounded intent vocabulary | ✅ exists, 6 values | `server/profile.py` `INTENTS` |
| Intent → surfaces mapping | 🟡 exists but shallow — a promotion *set*, 1–2 entries, unordered | `profile.py:135` |
| Surface ordering that never hides | ✅ exists, test-enforced permutation | `profile.py` `surface_order` |
| Disclosure + one-click revert | ✅ exists | `terminal-tabs.tsx`, `lib/tab-order.ts` |
| Per-page AI context string | ✅ exists, every route passes one | `AppShell aiContext=` |
| **Any notion of a step, a sequence, or a position in one** | ❌ **absent** | — |
| **Any state carried between two tabs** | ❌ **absent** — each route reads its own params | — |
| `company` / `instrument` as addressable surfaces | ❌ **absent from `CANONICAL_SURFACES`** | `profile.py:118` |

That last row is the one that will cost time if it is discovered halfway through. **The tab strip's
surfaces and the routes a workflow needs are not the same set.** `CANONICAL_SURFACES` holds twelve
flat surfaces; the company detail page is `/company/$symbol`, parameterised, and deliberately not
in that list because it is *context*, not a destination (`terminal-tabs.tsx` pins it as tab 2 for
exactly this reason). Every workflow worth having passes through it. See P0-b.

---

## 3. The decision that governs everything below

**A workflow is offered, never imposed. It is a rail, not a wizard.**

This is not a style preference, it is the same rule the codebase has already committed to twice
and the reason both of those look the way they do:

- `surface_order` **reorders and never hides**, because a user who cannot see a surface cannot tell
  whether it is missing, broken, or merely deprioritised.
- the sector suggestion on `/profile` **proposes and never applies**, and its accept button fires
  the ordinary update call so there is no second path that could drift.
- `FirstRun` is an **in-page panel, not a modal tour** — it does not block, does not step, and
  dismisses in one click.

A stepper that greys out tabs 6–13 until you finish step 2 breaks all three at once, and it breaks
them in a terminal whose primary navigation is a keyboard F-key. Concretely, the rail must:

1. **Never disable, hide, restyle or reorder a tab that is not in the sequence.** The other tabs
   are not "not part of your workflow", they are the terminal.
2. **Never gate a step on the one before it.** Steps are a suggested order, not a state machine.
3. **Be dismissible in one click, permanently, per browser** — the `tab-order.ts` precedent.
4. **Never claim a step is complete.** See §5.4; this is the sharpest trap in the whole feature.
5. **Say why it is there** and name the intent it came from, the way `because` already does.

---

## 4. Prerequisites — settle these before writing code

### P0-a · Decide where a workflow's *definition* lives, and where its *progress* lives.

They are different questions and the answers differ.

- **Definitions → server**, beside `_INTENT_SURFACES` in `server/profile.py`. They are keyed on a
  bounded vocabulary the server owns and validates, and the client must not be the thing deciding
  what "value a company" means — the same argument that put `surface_order` there rather than in
  the frontend.
- **Progress → client, in memory or `localStorage`.** Which step you are on is a fact about this
  browser tab in this sitting, like `tab-order.ts`'s preference and `just-registered.ts`'s flag.
  Putting it in Postgres buys cross-device resumption nobody asked for and costs a migration on
  the one irreplaceable database (CLAUDE.md rule §3.6, and §6.7's warning about per-user keys).

**Recommended: `localStorage` for progress, not memory.** Unlike `just-registered`, surviving a
reload is *correct* here — a user who refreshes mid-model has not abandoned the workflow. This is
the same reasoning that made `first-run.ts` sticky and `just-registered.ts` not; state that a
reload should preserve goes in storage, state a reload should clear does not.

### P0-b · Decide what a step is allowed to point at. This is the crux.

A step pointing only at a flat surface gives you a bookmark list. Every useful sequence passes
through `/company/$symbol`, which is not a surface. Two options:

1. **Surfaces only.** Trivial to build, and produces a valuation workflow that cannot say "now
   read the company you just picked" — it can only say "go to OVERVIEW". Rejected on the merits:
   it removes the single most valuable step from four of the five sequences.
2. **A step is either a surface key or a parameterised route with one named slot**, filled from
   workflow context (P0-c). `{"route": "/company/$symbol", "slot": "symbol"}`.

**Recommended: option 2.** A step with an unfilled slot renders as *pending* with the reason
("pick a name first") rather than as a dead link — which is the panel-state rule applied to
navigation: three honest states beat one that lies.

### P0-c · Decide the context object, and keep it bounded.

Minimum viable: **one subject ticker**. Not a free-text bag.

**It must be validated against the universe before it is stored**, reusing the gate this codebase
already applies in two places: `server/peers.py:15`'s `_UNIVERSE_BY_TICKER`, checked at
`peers.py:50`, and the same dict rebuilt in `server/routers/analysis.py:29` and enforced at
`analysis.py:255`. (Two copies of one lookup is itself worth a look while you are in there.) Two
reasons, and the second is the serious one: an unvalidated string reaches a route parameter, and
anything user-controlled that becomes a cache key is the unbounded-key-set leak rule §3.7 warns
`cache.py`'s `TTLCache` about.

Explicitly *not* in the context object: dates, filters, screener criteria, model specs. Each is a
plausible next ask and each one turns this from "the terminal remembers which company" into a
serialisation format with a migration problem. Ship one slot; add a second only when a real
workflow is blocked without it.

### P0-d · Decide what "the workflow is over" means, and do not guess it.

Three candidate answers — pick one in writing before building §5.5:
the user reaches the last step; the user dismisses the rail; or it never ends and simply stops
being shown once dismissed. **Recommended: the last two only.** "Reached the final step" is not
completion — see §5.4.

### P0-e · `unstated` gets no rail at all.

Not a fallback to a default workflow. A user who declined to say what they are working on has told
you something, and answering it with a guessed sequence is the fabrication rule in a new costume.
No intent set → the terminal behaves exactly as it does today.

---

## 5. Sub-plans

### 5.1 Sub-plan A — the definitions, server-side, no UI

Add an ordered sequence per intent beside `_INTENT_SURFACES`. Proposed content, using only routes
that exist today:

| Intent | Sequence |
| --- | --- |
| `value_a_company` | `universe` → `company/$symbol` → `earnings` → `model` → `analysis` |
| `monitor_positions` | `portfolio` → `universe` → `news` → `econ` |
| `find_ideas` | `screener` → `heatmap` → `universe` → `company/$symbol` → `model` |
| `diligence_filings` | `company/$symbol` → `analysis` → `news` → `model` |
| `track_macro` | `econ` → `world` → `heatmap` → `feed` |
| `unstated` | *(none — P0-e)* |

Each step carries a **label** and a **one-line reason** ("what this step is for"), because a rail
of bare tab names is the same bookmark list with extra chrome. Serve it on the existing
`GET /api/profile` response as a `workflow` key rather than a new endpoint — the page that needs
it already fetches that payload, and a second round trip buys nothing.

**Keep `_INTENT_SURFACES` as it is.** It answers a different question (what to promote in the
strip) and the two must be allowed to disagree: a macro workflow's *first* step is `econ`, but
promotion order is about what a user reaches for all day. Collapsing them into one table is the
obvious refactor and it is wrong — write that down next to both.

**Touches:** `server/profile.py`, `server/routers/profile.py`.
**Tests:** every sequence's surface keys are a subset of `CANONICAL_SURFACES` ∪ the parameterised
routes; every intent in `INTENTS` has an entry (the `set(SPECS) == set(MODEL_TYPES)` pattern from
`test_modeling_no_fabrication.py`, which is what stops a new intent from silently having no
sequence); `unstated` maps to empty.
**Done when:** `GET /api/profile` returns a sequence for a profile with an intent, an empty one
without, and the terminal renders byte-identically because nothing consumes it yet.

### 5.2 Sub-plan B — the rail

A single horizontal strip, **below the tab strip and above the ticker tape**, showing the
sequence with the current step marked. Not a sidebar, not a modal, not an overlay.

Design constraints, each inherited rather than invented:

- Visual language is the existing one: `mono`, 10–11px, `hairline-b`, `text-primary` for the
  active step, `text-muted-foreground` for the rest. It should read as a third header strip,
  because that is what it is.
- **Steps are links, always all of them.** No disabled state except an unfilled slot (P0-b),
  which renders as pending-with-a-reason.
- A `DISMISS` affordance at the right end, mirroring the tab strip's `ARRANGED FOR YOU` button
  position and behaviour.
- The rail names its own basis: *"Steps for: valuing a specific company"* — `because`, again.

**Do not touch `terminal-tabs.tsx`'s rendering.** The rail is additive. The moment it starts
restyling tabs to show which are "in" the workflow, tabs 6–13 acquire a visual state that means
nothing, and §3 rule 1 is broken.

**Touches:** new `components/workflow-rail.tsx`, `components/top-nav.tsx` (one line),
new `lib/workflow-progress.ts`.
**Tests:** none available — there is no frontend test suite (CI runs `npm run build` only). So
this one is verified by driving it: `npm run dev`, walk all five sequences, confirm the strip
never disables an unrelated tab and F1–F13 still navigate.
**Done when:** a user with an intent sees the rail, every step is clickable, dismissal is sticky,
and a user with no intent sees no rail and no layout shift.

### 5.3 Sub-plan C — carry the ticker

The step that makes this worth building. Picking a name on `universe` fills the context slot, and
every later `/company/$symbol` step in the sequence resolves to it.

- The slot is filled by an explicit act — clicking a row, starring a name, opening a company page
  — never inferred from what the user merely looked at.
- Validated against the universe on the way in (P0-c).
- Visible and clearable in the rail (`Subject: NVDA ×`), because a workflow carrying a ticker the
  user cannot see or change is a hidden variable.

**Watch for:** tab 2 already shows either the open company or the day's top performer as a
*preview*. The rail's subject and tab 2's label will sometimes differ, and that is correct — one
is "what you are working on", the other is "what is in front of you". Do not sync them; do not let
the rail write into tab 2's preview slot.

**Done when:** picking a name on step 1 makes step 2 a live link to that company, clearing it
returns step 2 to pending, and a reload preserves both.

### 5.4 Sub-plan D — visited, never completed

**The trap, stated plainly: the terminal can observe that a route was opened. It cannot observe
that the work was done.** A green check beside MODEL means "you loaded the modeling tab", and a
user reads it as "your model is built". That is the interface asserting a state that is not true —
the `withFallback` failure, one level up from data and into workflow.

So: steps are marked **visited**, with that word or a neutral dot, and never with a checkmark, a
progress percentage, or an "N of 5 complete" counter. The rail shows where you have been, not what
you have achieved.

The one exception worth allowing, because it is observable rather than inferred: a step whose
completion the backend genuinely knows. `model` is the only candidate — `audit.EVENTS`
(`server/audit.py:23`) already registers `model_built` and `model_downloaded`, so "a workbook was
built by this account" is evidenced rather than assumed. Even then, label it as what it is
("workbook built"), not as "step complete".

**Done when:** no surface in the rail can display a completion claim the server cannot evidence,
and the copy review confirms it.

### 5.5 Sub-plan E — the AI console knows which step you are on

Cheapest high-value consumer, and the pattern is already built. Every route passes `aiContext` to
`AppShell` (`"Overview · Markets"`, `"AAPL · Ticker detail"`), and the console displays it as
`Context · <page>` and sends it to `/api/copilot`.

Append the workflow step to that string — `"Overview · Markets · step 1 of 5, valuing a company"` —
so a question asked mid-workflow arrives with the user's own stated purpose attached.

**Watch for:** the CLAUDE.md §6.4 rule. Profile context belongs in the **prompt**, never in tool
descriptions, because the prompt is sent once per question and tool schemas go on every round. The
same applies here. And profile-derived emphasis must stay ranked below data caveats — a workflow
step is a preference, and a preference must never outrank "this figure is unavailable".

**Done when:** two users on the same page at different steps get materially different framing, and
a user with no intent gets a byte-identical prompt.

---

## 6. Sequencing

**Decided 2026-08-10: build the full visible feature first, review it, then add the copilot
context.** E is technically independent of B and C and could ship straight after A — but the
chosen order is A → B → C → **review gate** → E, so that the thing a user actually sees is
complete and reviewed before anything touches the copilot prompt.

```
P0-a  definitions vs progress ─┐
P0-b  what a step points at    ├─► A (definitions, server)
P0-c  the context object       │        │
P0-d  what "over" means        │        └─► B (the rail) ─► C (carry ticker)
P0-e  unstated gets nothing   ─┘                                │
                                                                ├─► D (visited, never done —
                                                                │      a copy pass over B and C)
                                                                │
                                                        ══ REVIEW GATE ══
                                                                │
                                                                └─► E (AI console context)
```

**P0-b is a hard gate on A**, not advice: the sequences in §5.1 are unbuildable if a step can only
name a flat surface, and four of the five change shape under option 1.

A before B before C is real ordering, not preference — B has nothing to render without A, and C's
subject slot is meaningless without B to display it. D is a copy-and-review pass over B and C
rather than a separate build, so it lands *before* the gate.

**The cost of this order, stated because it is real.** There is no frontend test suite — CI runs
`npm run build` and nothing more — so B and C arrive at the review gate with **no automated check
capable of catching a regression in them**. `tsc` and `build` prove they compile, not that the rail
works. The gate therefore has to include a browser walkthrough, and TRAP 2's failure mode
(hydration mismatch) is visible **only** in a browser console. A review that reads the diff and
runs the build has not reviewed B or C. See §13.1.

---

## 7. Risks

| Risk | Mitigation |
| --- | --- |
| **It becomes a wizard.** The pressure to gate step 3 on step 2 will arrive the first time someone skips a step and gets a worse result. | §3 rules 1 and 2, written into the component's own comment so the next reader meets the argument before the temptation. A terminal whose navigation is F1–F13 cannot have modal steps. |
| **A checkmark that means "visited" is read as "done".** The most likely way this ships something dishonest. | §5.4. No checkmarks, no percentages, no counters. Only `model` may claim anything, and only what the audit trail evidences. |
| **The rail and the personalised tab order disagree about what comes first.** | They are answering different questions (§5.1) and both say why they are there. Keep both tables; never collapse them. |
| **Non-step tabs acquire a meaningless visual state.** | The rail is strictly additive; it must not touch `terminal-tabs.tsx` rendering. |
| **The context slot grows into a serialisation format.** Dates, filters, screener criteria, model specs — each is one reasonable ask away. | P0-c ships exactly one slot. A second requires a named workflow that is blocked without it. |
| **A guessed workflow for a user who declined to state one.** | P0-e. No intent → no rail, and the terminal is unchanged. |
| **Progress survives but the data behind it does not** — resuming at "step 4, MODEL" for a ticker that has left the universe. | Re-validate the subject on read, not just on write. An invalid subject clears to pending with a reason, which is the panel-state rule again. |

---

## 8. Explicitly out of scope

- **Generated surfaces.** Already ruled out in CLAUDE.md §6.8 and unchanged by this: a workflow
  may only sequence tabs that exist as code.
- **Enforced ordering / blocking.** §3 rule 2.
- **Saved or shareable workflow runs.** A durable "my valuation of NVDA, 5 steps, 3 visited" is a
  document, and documents here mean the modeling engine's workbooks, which have their own
  no-fabrication guarantees. Do not grow a second, weaker one.
- **Usage-derived workflows** ("you always go here next"). No usage tracking exists; adding some
  is a data-collection decision, not a step in this plan — the same line §6 D already drew when it
  sourced suggestions from the watchlist instead.
- **A second intent question.** The vocabulary is settled (§1). If a sequence needs a distinction
  `INTENTS` cannot express, that is an argument for a sixth intent, not for free text.
- **Cross-device resumption.** P0-a. Revisit only if someone actually asks.

---

## 9. What this is worth, honestly

The rail is a navigation aid. It does not compute anything, does not make the data better, and a
user who already knows the path will dismiss it in the first minute — which is why dismissal is
one click and sticky.

What it does buy is the thing the first-run panel and the profile page are both already reaching
for and neither delivers: **a new user learning what the terminal is for by being shown the
path, rather than by finding thirteen tabs and guessing.** Sub-plan E is the part with a durable
payoff for experienced users, because a copilot that knows you are three steps into valuing a
company answers differently than one that knows only which page you are on.

The chosen order (§6) puts the visible feature first and E after the review gate, so the payoff
arrives in the opposite sequence: navigation help for new users first, copilot depth second.

---

## 10. Implementation contract — exact shapes

Nothing below is a suggestion. Where the plan above says "serve it on `GET /api/profile`", this is
the shape it means. Inventing a different one is the single most likely way the two halves of this
feature fail to meet.

### 10.1 Server — `server/profile.py`

One new function, beside `surface_order`, plus two module tables. No new endpoint.

```python
# A step names EITHER a flat surface (resolved to a route by the CLIENT -- see TRAP 1) or a
# parameterised route with one named slot. Never both. `why` is one short line; the rail is
# useless without it and becomes a bookmark list.
#
# Keep this table SEPARATE from _INTENT_SURFACES. That one answers "what to promote in the tab
# strip", this one answers "what order to do the work in", and they are allowed to disagree:
# track_macro starts at econ but a macro user reaches for `world` all day. Collapsing them is the
# obvious refactor and it is wrong.
_INTENT_STEPS: dict[str, tuple[dict, ...]] = {
    "value_a_company": (
        {"surface": "universe",  "why": "Pick the name."},
        {"route": "/company/$symbol", "slot": "symbol", "label": "Company",
         "why": "Read the detail and the filings panel."},
        {"surface": "earnings",  "why": "Check when it next reports."},
        {"surface": "model",     "why": "Build the workbook."},
        {"surface": "analysis",  "why": "Sanity-check the output."},
    ),
    # ... one entry per key in INTENTS, including "unstated": ()
}


def workflow_for(profile: dict | None) -> dict:
    """The suggested order of work for this profile's stated intent.

    Empty for an absent profile, for `unstated`, and for any intent not in the table -- the same
    defensive `.get(x or "", default)` shape `prompt_lines` uses, so a stored value that slipped
    past `validate` cannot raise. An empty `steps` means the client renders no rail at all, which
    is the documented behaviour for someone who declined to say what they are working on (P0-e).
    """
```

Return shape, exactly:

```python
{
    "intent": "value_a_company" | None,   # None when there is no workflow
    "label": "Value a specific company",  # INTENTS[intent], or "" when None
    "steps": [
        {"surface": "universe", "route": None, "slot": None,
         "label": "OVERVIEW", "why": "Pick the name."},
        {"surface": None, "route": "/company/$symbol", "slot": "symbol",
         "label": "Company", "why": "Read the detail and the filings panel."},
    ],
}
```

**Every key is always present on every step**, with `None` for the inapplicable one. Do not emit
sparse objects — the client then needs `in` checks on every access and one missing branch is a
blank rail.

### 10.2 Server — `server/routers/profile.py`

Add exactly one key to the existing response dict:

```python
"workflow": profile_mod.workflow_for(prof),
```

**Additive only.** `ProfileResponse` is consumed by three surfaces today
(`terminal-tabs.tsx` reads `layout`, `screener.tsx` reads `defaults`, `profile.tsx` reads
`options`). Adding a key is safe; renaming or nesting any existing key breaks all three.

### 10.3 Client — `lib/repositories/profile-repository.ts`

```ts
export type WorkflowStep = {
  surface: string | null;
  route: string | null;
  slot: string | null;
  label: string;
  why: string;
};

export type Workflow = {
  intent: string | null;
  label: string;
  steps: WorkflowStep[];
};

export type ProfileResponse = {
  // ... existing keys UNCHANGED ...
  /** Optional on purpose: a frontend deployed ahead of the backend must not crash. See §12. */
  workflow?: Workflow;
};
```

**`workflow` must be optional (`?`), not required.** This is a deployment-order property, not
TypeScript pedantry — see §12.

### 10.4 Client — `lib/workflow-progress.ts`

Mirror `lib/tab-order.ts` exactly: a class with `get`/`set`/`subscribe`, a `readStored()` guarded
by `typeof window === "undefined"`, a `try/catch` around both `localStorage` calls, and a
`useSyncExternalStore` hook. State to hold:

```ts
{ dismissedIntent: string | null;   // dismissal is PER INTENT -- see TRAP 8
  subject: string | null;           // the carried ticker, sub-plan C
  visited: string[] }               // step labels visited, NEVER "completed" -- §5.4
```

Storage key: `zt-workflow-progress`. One JSON blob, and **a parse failure clears rather than
throws** — a corrupt value must not take the header down.

---

## 11. The eight traps

Each of these is a mistake this specific codebase invites. The first two ship broken.

**TRAP 1 · Do not put routes in the server table.**
There are already **three** places that know about the tab set: `terminal-tabs.tsx`'s `TABS`
(surface → route → label), `lib/shortcuts.ts`'s `FUNCTION_KEYS` (F-key → route), and
`profile.py`'s `CANONICAL_SURFACES` (the keys). A fourth copy on the server drifts the first time
a route moves, and drifts silently. **The server sends surface *keys*; the client resolves them.**
Since `TABS` is currently a private const inside a component, the correct move is a small,
behaviour-preserving refactor as its **own commit** — lift `TABS` into `lib/tabs.ts`, import it
from `terminal-tabs.tsx` and the new rail, `npm run build` green and the strip visually unchanged
— before any rail logic is written. That is the same discipline CLAUDE.md §5.3 step 2 required of
`_write_debt_block`, and for the same reason.

**TRAP 2 · SSR and hydration. This one is certain, not hypothetical.**
The build prerenders `/` (`[prerender] Prerendered 1 pages: /`), and `localStorage` does not exist
there. If `useSyncExternalStore`'s third argument — the server snapshot — returns the *rail
visible* state, the prerendered HTML disagrees with the first client render and you get a
hydration mismatch plus a visible flash. **The server snapshot must return the state that renders
nothing.** `first-run.ts` returns `true` (dismissed) for precisely this reason and says so in a
comment; `tab-order.ts` returns `false` because for *that* store `false` is the quiet value. Pick
per store by asking "which value draws no new UI", not by copying whichever file you opened.

**TRAP 3 · Sub-plan E is one file, not seventeen.**
`aiContext` is passed per route to `AppShell` (17 call sites). Appending workflow context by
editing each one is 17 diffs that will drift apart, and the next new route will forget. `AppShell`
already receives `aiContext` and hands it to `<AiConsole context={aiContext} />` — compose the
workflow suffix **there**, in `app-shell.tsx`, and leave every route file untouched.

**TRAP 4 · E must extend the existing prompt block, not open a second one.**
`profile.prompt_lines()` returns sentences that are appended **last** to both copilot prompts and
framed as emphasis, deliberately ranked *below* data caveats so a preference can never outrank
"this figure is unavailable". A workflow line belongs **inside that list** — a `_WORKFLOW_PROMPT`
entry appended within `prompt_lines` — not injected at a new site. A second injection point
reorders the precedence and a stated preference starts beating a data caveat, which is the
fabrication rule failing by a routing mistake rather than a bad number.

**TRAP 5 · No migration. None.**
Progress is `localStorage` (P0-a). Anyone reaching for a `workflow_progress` table has misread the
plan, and `zlcg.db` is the one database here that cannot be rebuilt — password hashes and E2EE key
material. CLAUDE.md rule §3.6: append-only, never edit a shipped migration. **This feature adds
zero migrations and zero tables.** If a diff contains one, that alone is grounds to reject it.

**TRAP 6 · Do not touch `surface_order`.**
It is test-enforced to return a permutation of `CANONICAL_SURFACES` — it reorders and never
shortens. The rail reads the new `workflow` key and leaves `layout` alone. A rail that "helpfully"
reorders the strip to match its own sequence breaks the permutation test and §3 rule 1 together.

**TRAP 7 · The rail is additive to the header; it must not restyle tabs.**
Mount it in `top-nav.tsx` between `<TerminalTabs />` and `<TickerTape />` — one line. Do not pass
the sequence into `TerminalTabs`, and do not add an "in your workflow" class to tab items. The
moment a non-step tab acquires a different appearance, tabs 6–13 carry a visual state that means
nothing and the user cannot tell deprioritised from broken.

**TRAP 8 · Dismissal is per intent, and the subject is re-validated on read.**
Store `dismissedIntent`, not a boolean: a user who dismisses the macro rail and later switches
their intent to "value a company" has said nothing about the new one, and a global boolean silently
suppresses a workflow they never saw. Separately, the carried `subject` must be re-checked against
the universe **on read as well as on write** (§7's last row) — a stored ticker that has left the
universe resolves to pending-with-a-reason, never to a dead link.

---

## 12. Deployment

This ships to a live deployment, so the rollout matters as much as the code.

**Ship it inert.** Add a flag beside the others in `config.py`, following the established shape
(`STREAM_ENABLED`, `SEC_ENABLED`, `LLM_ENABLED` are all `_env_bool`):

```python
WORKFLOW_RAIL_ENABLED = _env_bool("ZLCG_WORKFLOW_RAIL_ENABLED", False)
```

**Default `False`.** When off, `workflow_for` returns `{"intent": None, "label": "", "steps": []}`
for everyone and the terminal is byte-identical to today. This is the same discipline the
Content-Security-Policy work used — ship it in report-only, verify in a real browser, then enforce
— and it is what makes the first deploy a non-event. Document the variable in `.env.example` and
`docs/RUNBOOK.md`, because CLAUDE.md's AC11 row records what happens when a required env var is
only discovered from a failure: an empty grid and an endless reconnect loop.

**Deploy order: backend first, then frontend.** The backend adds a key nothing reads, so it is safe
alone. The frontend tolerates the key's absence (§10.3's `workflow?`), so it is safe alone. Either
order works *only because* of that optional marker — which is why it is not negotiable.

**Rollback is a flag flip.** There is no data to unwind: progress lives in the user's browser and a
stale `zt-workflow-progress` key is inert once the rail stops rendering.

**Post-deploy checks, in order:**

1. `GET /api/healthz` → 200.
2. `GET /api/profile` for an account with **no** profile → 200, `steps: []`. This is the regression
   that matters most: the unpersonalised terminal is the default, not a special case.
3. `GET /api/profile` for an account **with** an intent, flag still off → `steps: []`.
4. Flip `ZLCG_WORKFLOW_RAIL_ENABLED=true`, restart, reload → the rail appears, every tab still
   navigates, F1–F13 still work, and no non-step tab changed appearance.
5. Dismiss it, reload → still dismissed. Change intent on `/profile`, reload → the new rail appears
   (TRAP 8).

**CI:** no new dependencies, so `npm ci && npm run build` is the frontend gate as today. Backend
tests need a live Postgres on `localhost:5433` (`tests/conftest.py`'s `zlcg_db` fixture) — that is
a documented local requirement, not something this feature changes.

---

## 13. Review checklist

What I will check when the code arrives, listed here so it can be self-checked first. A "no" on
any of the first five is a rejection rather than a comment.

- [ ] **No migration, no new table, no change to `zlcg.db`** (TRAP 5).
- [ ] **Server sends surface keys, never routes**, and `TABS` was lifted to a shared module in its
      own behaviour-preserving commit (TRAP 1).
- [ ] **Every `useSyncExternalStore` server snapshot returns the render-nothing value** (TRAP 2).
- [ ] **`workflow` is optional in the TS type** and the frontend renders correctly with the key
      absent entirely (§10.3, §12).
- [ ] **No completion claim anywhere** — no checkmark, no percentage, no "N of 5". Grep the diff for
      `complete`, `done`, `✓`, `%` in rail code (§5.4).
- [ ] `surface_order` untouched; `_INTENT_SURFACES` untouched and still separate from `_INTENT_STEPS`
      (TRAP 6, §5.1).
- [ ] `terminal-tabs.tsx` rendering unchanged; no tab gains a workflow-derived class (TRAP 7).
- [ ] Sub-plan E composed in `app-shell.tsx` only, not across route files (TRAP 3); and its prompt
      line goes inside `prompt_lines` (TRAP 4).
- [ ] `unstated`, `None`, and an unrecognised intent all yield `steps: []` without raising.
- [ ] Dismissal keyed on intent; `subject` re-validated on read (TRAP 8).
- [ ] Flag defaults to `False`, documented in `.env.example` and `RUNBOOK.md` (§12).
- [ ] `npm run build` and `tsc --noEmit` clean; `eslint` clean on new files.
- [ ] Comments explain *why*, not what — and the rail component carries the rail-not-wizard
      argument so the next reader meets it before the temptation (§7, row 1).

**One instruction that overrides local judgement:** if any part of §10–§12 conflicts with what
seems natural while writing the code, **stop and say so rather than resolving it silently.** Every
item here exists because of a specific thing in this repo — a test that will fail, a prerender that
will mismatch, a precedence order that will invert — and the natural-looking alternative is usually
the one that was already tried.

### 13.1 The review gate — browser protocol for B and C

**Mandatory, and it is not a formality.** B and C have no automated coverage (§6), so a green
`tsc` and `npm run build` prove only that they compile. Everything below must be walked in a real
browser and the results reported, including the negatives.

Bring the stack up:

```bash
docker start zlcg-pg     # or the docker run from RUNBOOK.md §1 if it does not exist yet
# backend, with .env sourced plus these three overrides:
#   DATABASE_URL=postgresql://postgres:postgres@localhost:5432/zlcg
#   ZLCG_WS_ALLOWED_ORIGINS=http://localhost:8080
#   ZLCG_REGISTRATION_MODE=open
.venv/Scripts/python.exe -m uvicorn server.main:app --host 127.0.0.1 --port 8000
cd zentinel-ai && npm run dev        # :8080
```

`ZLCG_WS_ALLOWED_ORIGINS` is not optional in this configuration: without it both WebSocket
upgrades are refused with 4403 and the grid sits empty behind a silent reconnect loop, which looks
exactly like a broken rail and wastes the session.

| # | Step | Pass condition |
| --- | --- | --- |
| 1 | Open the DevTools console, then load `/` | **Zero React hydration warnings.** This is the only place TRAP 2 is visible; a mismatch here is a rejection, not a note. |
| 2 | Log in with no profile set | No rail. No layout shift where it would be. |
| 3 | Set an intent on `/profile`, reload | Rail appears, naming its basis |
| 4 | Click every step in the rail | Each navigates; none is dead |
| 5 | Click tabs **not** in the sequence | All navigate, and **none looks different from before this feature** (TRAP 7) |
| 6 | Press F1–F13 | Every key still navigates as `lib/shortcuts.ts` says |
| 7 | Read the rail closely | No checkmark, no percentage, no "N of 5", no "done" (§5.4) |
| 8 | Dismiss the rail, reload | Still dismissed |
| 9 | Change intent on `/profile`, reload | **The new rail appears** — dismissal was per intent, not global (TRAP 8) |
| 10 | Pick a subject, check a `/company/$symbol` step | Resolves to that ticker |
| 11 | Clear the subject | That step returns to pending-with-a-reason, not a dead link |
| 12 | Reload mid-sequence | Subject and visited steps persist |
| 13 | `localStorage.setItem('zt-workflow-progress','{{{')` then reload | Rail recovers; the header does not go down (§10.4) |
| 14 | Flip the flag off, restart, reload | Terminal is byte-identical to before the feature |

Report the outcome of each numbered row. "All good" is not a report — row 1 and row 9 are the two
most likely to fail, and both fail quietly.
