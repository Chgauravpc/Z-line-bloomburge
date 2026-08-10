# Plan — sequential workflows across the tab strip

**The problem, in one line.** The thirteen tabs are thirteen destinations and nothing connects
them. A user who wants to value a company has to already know that the path runs
OVERVIEW → company → EARN → MODEL → ANALYSER, and has to carry the ticker between them in their
head. The terminal knows the path. It has never said so.

Audited at `worktree-design-brief` (2026-08-10). Every "exists" / "does not exist" claim below was
checked against the code, not assumed. Re-check before acting on one.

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

```
P0-a  definitions vs progress ─┐
P0-b  what a step points at    ├─► A (definitions, server) ─► B (the rail) ─► C (carry ticker)
P0-c  the context object       │                                    │
P0-d  what "over" means        │                                    ├─► D (visited, never done)
P0-e  unstated gets nothing   ─┘                                    └─► E (AI console context)

E is independently shippable after A. It needs the sequence, not the rail.
```

**P0-b is a hard gate on A**, not advice: the sequences in §5.1 are unbuildable if a step can only
name a flat surface, and four of the five change shape under option 1.

A before B before C is real ordering, not preference — B has nothing to render without A, and C's
subject slot is meaningless without B to display it. D is a copy-and-review pass over B and C
rather than a separate build. E can jump the queue.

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

Build A and E first if the budget is one sitting rather than several.
