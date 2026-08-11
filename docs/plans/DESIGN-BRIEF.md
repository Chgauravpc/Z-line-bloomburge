# Z Terminal — Design Brief

**Who this is for:** an outside designer (Claude web, Figma, anyone) who has never seen this
codebase and needs to produce UI that drops into it without a rewrite.

**What it is:** the design system as it actually exists in `zentinel-ai/` today, plus the user
workflows the interface has to serve. Everything below was read out of the source, not
remembered. Where the shipped UI is rough, it says so rather than describing the intent.

**Read §2 before designing anything.** Those five rules are not stylistic preferences — each is
a bug this product already shipped, and a design that breaks one gets rejected on arrival no
matter how good it looks.

---

## 1. What the product is

A single-screen market terminal for financial analysts. Live equity quotes, macro data, SEC
filings, news, screening, portfolio risk, encrypted messaging, and two separate AI surfaces —
one that answers questions about what is on screen, one that builds Excel models.

The product tagline used in its own metadata: *"Bloomberg's power, Notion's clarity, an AI
analyst at your side."* That is the actual target. **Bloomberg-grade density, not a marketing
page.** Users keep this open all day on a large monitor and read it the way people read a
trading terminal: many numbers, small type, tight rows, monospace figures that align down the
column, colour used only to carry meaning.

Concretely, that means:

- Type in dense areas runs **10–13px**, not 14–16px. A 16px body font here reads as a toy.
- Rows are **tight** — `py-0.5` to `py-1.5`, not `py-3`.
- Whitespace is **not** the primary tool. Hairline rules and background steps separate things.
- Every number is monospace with tabular figures so columns align.
- Decoration that does not carry information is cut. No gradients on cards, no drop shadows
  except on genuinely floating layers (popover, drawer), no rounded-3xl, no hero imagery.

Users are logged-in professionals. There is no marketing site, no landing page, no onboarding
funnel. The first thing an authenticated user sees is the grid.

---

## 2. The five rules a design must not break

### 2.1 No mock data, ever. Panels have exactly three non-data states.

A panel is **loading**, **error**, or **empty** — or it has real data. There is no fourth state
where a plausible-looking number stands in for a real one. A previous version of this product had
a `withFallback` helper and a `mock-data.ts` file that quietly served invented figures when a
fetch failed; both were deleted, and the reason is the load-bearing principle of the whole
product: **a missing number is recoverable, a plausible wrong number is not.**

For a designer this means:

- **Never draw a mockup with invented numbers presented as though they were live.** If you need
  filler in a comp, label it as filler in the comp.
- **Design all three states for every panel you touch.** A design that only shows the happy path
  is half-delivered. The empty state in particular needs a real message and, where possible, a
  hint about what the user can do about it.
- **Never design a skeleton that resolves into a number.** Skeletons are grey bars. They do not
  animate into fake content.
- A figure the source does not provide renders as `n/m` or `—`, never `0`.

### 2.2 Adapt by ordering, never by hiding — and always say so.

The terminal personalises itself to the user's role and sectors. It reorders tabs, changes
screener defaults, changes alert thresholds. **It never removes anything from view.**

The reasoning: a user who cannot see a panel cannot tell whether it is empty, broken, or merely
deprioritised — which is the mock-data failure wearing a different hat, the interface asserting a
state that is not true. So anything demoted stays reachable, the screen says it has been
personalised, and there is a **one-click way back to the default**.

The shipped example, in the tab strip: a button reading `ARRANGED FOR YOU` / `DEFAULT ORDER`
that toggles between the two, with a tooltip naming the reason. Any personalisation you design
needs the equivalent.

### 2.3 The interface never asserts a rule the backend does not have.

Shipped example, from the registration form: the password strength meter is **advisory and
labelled as such**. The server's rules are exactly two — at least 8 characters, at most 72 bytes
— so those are reported as pass/fail facts, and everything above the minimum is a suggestion that
never blocks submission. A meter that refuses a password the backend would accept is the
interface lying about the system.

Same rule applies to validation, disabled buttons, and "required" markers. If the design shows a
constraint, the constraint has to be real.

### 2.4 Error messages distinguish causes the user would act on differently.

Shipped example, from login: a `429` rate-limit is rendered completely differently from a `401`
bad credential — because a user told "invalid username or password" while actually being
throttled will retype a correct password repeatedly and extend their own block. The throttle
state says so explicitly, gives a retry time, and adds *"your credentials were not checked, so
retyping will not help until then."*

Design errors as **things the user can act on**, not as red boxes.

### 2.5 Three AI surfaces, and they are different products. Do not merge them.

| Surface | How it opens | What it does |
| --- | --- | --- |
| **AI Console** | Right-hand slide-over, `F12` or `⌘/Ctrl-J`, or the toolbar button | Answers questions about live data on screen. Pulls real figures via tools rather than guessing. |
| **Modeling Agent** | Full page `/model`, via the `AI AGENTS` tab or `F11` | Collects figures through conversation and returns a downloadable Excel workbook where every derived cell is a live formula. |
| **Analyst Agent** | Full page `/analysis`, via the `AI AGENTS` tab or `F13` | Scores risk/return for one ticker and narrates it. |

They look similar (all three are chat) and are constantly proposed for merging. They are not the
same job: one is a lookup assistant over a cache, one is a document builder with a hard rule that
the LLM never writes a computed number into a cell, one is a single-ticker report. Keep them
visually distinct and separately reachable.

The product itself makes this argument in copy — the `AI AGENTS` hub page opens with *"Three
different jobs, on purpose — not one agent with three settings."* If a design collapses them, it
is contradicting a claim already on screen.

---

## 3. Design tokens

Defined in `zentinel-ai/src/styles.css` as CSS custom properties, consumed through Tailwind v4's
`@theme inline`. Authored in **oklch**; hex equivalents computed below for tools that need them.

> Four tokens (`primary` / `accent` / `ring` / `ai`) are **outside the sRGB gamut** — they are
> deliberately vivid on a P3 display and clip to the listed hex on older ones. If you work in
> hex, the clipped value is what most users see; if your tool supports oklch, use the oklch.

### 3.1 Light theme

| Token | oklch | ≈ hex | Role |
| --- | --- | --- | --- |
| `background` | `oklch(1 0 0)` | `#FFFFFF` | Page ground |
| `surface` | `oklch(0.985 0 0)` | `#FAFAFA` | One step up — table headers, hover rows, sidebar |
| `surface-2` | `oklch(0.97 0 0)` | `#F5F5F5` | Two steps up — inactive meter segments, chips |
| `card` | `oklch(1 0 0)` | `#FFFFFF` | Panel fill |
| `foreground` | `oklch(0.16 0.01 260)` | `#0B0D12` | Primary text |
| `muted-foreground` | `oklch(0.5 0.01 260)` | `#606369` | Labels, secondary text |
| `primary` / `accent` / `ai` | `oklch(0.58 0.22 255)` | `#0074F7` * | Brand blue — active tab, CTA, AI |
| `primary-foreground` | `oklch(1 0 0)` | `#FFFFFF` | Text on primary |
| `border` / `input` | `oklch(0.92 0.004 260)` | `#E3E5E7` | Component borders |
| `hairline` | `oklch(0.9 0.004 260)` | `#DCDEE1` | Structural 1px rules |
| `up` | `oklch(0.6 0.17 145)` | `#279936` | Positive change |
| `down` / `destructive` | `oklch(0.6 0.2 27)` | `#DE3C37` | Negative change, errors |
| `ai-bg` | `oklch(0.58 0.22 255 / 0.06)` | 6% blue | AI-surface tint |

### 3.2 Dark theme

Dark is the one users actually run. **Design dark first; light must work, but dark is the
default posture of a terminal.** The dark ground is a near-black with a faint blue cast
(`chroma 0.008 @ hue 260`), not a neutral grey — that cast is what keeps it from looking flat.

| Token | oklch | ≈ hex | Role |
| --- | --- | --- | --- |
| `background` | `oklch(0.16 0.008 260)` | `#0B0D11` | Page ground |
| `surface` | `oklch(0.19 0.008 260)` | `#121417` | One step up |
| `surface-2` | `oklch(0.22 0.008 260)` | `#181B1E` | Two steps up |
| `card` / `popover` | `oklch(0.19 0.008 260)` | `#121417` | Panel fill |
| `foreground` | `oklch(0.97 0 0)` | `#F5F5F5` | Primary text |
| `muted-foreground` | `oklch(0.66 0.01 260)` | `#8F9298` | Labels, secondary text |
| `primary` / `accent` | `oklch(0.68 0.2 255)` | `#2C97FF` * | Brand blue |
| `ai` | `oklch(0.72 0.19 255)` | `#44A5FF` * | AI accent (slightly lighter than primary) |
| `primary-foreground` | `oklch(0.14 0.01 260)` | `#07090D` | Text on primary |
| `border` | `oklch(1 0 0 / 8%)` | white @ 8% | Component borders |
| `hairline` | `oklch(1 0 0 / 10%)` | white @ 10% | Structural rules |
| `input` | `oklch(1 0 0 / 12%)` | white @ 12% | Input borders |
| `up` | `oklch(0.72 0.19 145)` | `#43C251` | Positive change |
| `down` / `destructive` | `oklch(0.65 0.2 27)` | `#F14E46` | Negative change, errors |

\* outside sRGB, clipped as shown.

**Note the dark borders are alpha-white, not solid colours.** They compose over whatever surface
they sit on. Do not substitute a fixed grey.

### 3.3 Colour discipline

The palette is **four hues total**: neutral, blue, green, red. That is the whole system.

- **Blue is reserved.** It means one of exactly three things: this is active, this is
  interactive, or this is AI. Do not use blue for decoration or for a category.
- **Green and red are reserved for direction** — price up / price down, positive / negative. Red
  doubles as error (`destructive` and `down` are the same colour by design). **Never use green or
  red for anything that is not directional or a failure**, because a user scanning a grid reads
  colour before they read the number.
- **Everything else is neutral.** Hierarchy comes from `background` → `surface` → `surface-2`,
  from hairlines, and from `foreground` vs `muted-foreground`. Not from hue.
- **No sector/category colour scale exists yet.** If a design needs one (a heatmap, a chart with
  five series), that is new territory — say so explicitly and propose it as an addition rather
  than silently introducing hues.

### 3.4 Radius

`--radius: 0.5rem` (8px), with `sm` 4px / `md` 6px / `lg` 8px / `xl` 12px derived from it.
In practice: `rounded` or `rounded-md` on rows and chips, `rounded-lg` on panels and inputs.
Nothing is fully rounded except avatars.

---

## 4. Typography

Two self-hosted variable fonts, bundled by Vite (no request to Google Fonts — this is a CSP
requirement, not a preference, so **do not introduce a third font**).

- **Inter Variable** — `--font-sans`, everything prose and label.
  Feature settings on by default: `"cv02", "cv03", "cv04", "cv11", "ss01"`.
- **JetBrains Mono Variable** — `--font-mono`, applied via the `.mono` or `.tabular` class,
  which also sets `font-variant-numeric: tabular-nums`.

**Every number a user compares against another number is `.mono`.** Prices, percentages, ticker
symbols, dates in tables, keyboard hints. Prose is Inter.

### The size scale actually in use

There is no `text-base`. The terminal lives between 10 and 13px, with a couple of headline sizes.

| Size | Where |
| --- | --- |
| `10px` | Eyebrows, section labels, table headers, tab strip meta — always `uppercase` + `tracking-wider`/`tracking-[0.2em]` |
| `10.5px` | Dense secondary text, sidebar sector rows, fine print |
| `11px` | Tab labels, sidebar rows, small buttons, `kbd` |
| `11.5px` | Panel body copy, secondary buttons, page subtitles |
| `12–12.5px` | Panel state messages, shortcut rows |
| `13px` | Chat message text, form inputs — the largest "content" size |
| `15px` | Section headings inside panels, dialog titles |
| `text-2xl` (24px) | Page `h1` only, with `tracking-tight` |

Weights are `font-medium` and `font-semibold`. **`font-bold` appears almost nowhere** — the one
place is the `404` numeral. Emphasis comes from colour and case, not weight.

### The eyebrow pattern

Every page header uses the same three-part stack:

```tsx
<div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">Markets</div>
<h1 className="mt-1 text-2xl font-semibold tracking-tight text-foreground">Overview</h1>
<p className="mono mt-1 text-[11.5px] text-muted-foreground">{subtitle}</p>
```

Blue uppercase eyebrow → large tight title → monospace muted subtitle. Reuse it.

---

## 5. Layout skeleton

Every authenticated page renders inside `AppShell`. The measurements are exact.

```
┌──────────────────────────────────────────────────────────────────────────┐
│ TopNav — sticky, z-40, bg-background/90 + backdrop-blur                   │
│  ├ 56px row: [logo 40px] [CommandBar, centred, max-w-2xl] [controls §7.4] │
│  ├ TerminalTabs — horizontal strip, hairline-b, bg-surface/60             │
│  ├ WorkflowRail — CONDITIONAL, usually absent; see the note below         │
│  ├ TickerTape   — scrolling live quotes                                   │
│  └ NewsTicker   — scrolling headlines                                     │
├──────────────────────────────────────────┬───────────────────────────────┤
│ <main> scrolls independently             │ TerminalSidebar               │
│   mx-auto max-w-[1600px] px-4 py-5       │  224px, xl: and up only       │
│   (lg:px-6)                              │  hairline-l, bg-surface/40    │
│                                          │  below xl → a right Sheet,    │
│   page content                           │  280px, opened from toolbar   │
└──────────────────────────────────────────┴───────────────────────────────┘
   AI Console — fixed right overlay, 380px max, full height, z-50,
                over a z-40 background/40 backdrop-blur scrim
```

Key facts:

- **Content max width is 1600px.** This is a wide-monitor product.
- **The header is four stacked strips, or five when the workflow rail is on**, and is always
  sticky. It is tall; that is intentional and you should not try to reclaim it.
- **`WorkflowRail` renders nothing by default.** It is gated on `ZLCG_WORKFLOW_RAIL_ENABLED`,
  which ships `false`, *and* on the user having set an intent on `/profile`. So design for a
  four-strip header and treat the fifth as an optional extra row — a 10–11px `mono` strip on
  `bg-surface/40` with `hairline-b`, listing the steps of the user's stated workflow. Its rules:
  it only ever *suggests* an order, never disables a tab outside the sequence, and marks steps
  **visited** — never complete, because opening a page is not doing the work.
- **The sidebar disappears below `xl` (1280px)** and becomes a slide-over Sheet. It is not
  responsive-shrunk; it is relocated.
- **The AI console is an overlay, not a third column.** It covers content and traps focus.
- `<main>` and the sidebar scroll independently; the page as a whole does not.
- There is a **skip-to-content link** as the first focusable element. Keep it.

---

## 6. Component patterns to reuse

These are the real conventions. Matching them is what makes a design mergeable.

### 6.1 Panel

```tsx
<section className="rounded-lg border border-hairline bg-card">…</section>
```

That is it. No shadow, no gradient, no header bar unless the panel needs one. Padding is `p-3`
or `p-4`. Panels are separated by `mb-4`/`mb-5`, not by large gaps.

### 6.2 Section label (inside panels and the sidebar)

```tsx
<div className="mb-1.5 px-3 text-[10px] font-semibold tracking-wider text-primary uppercase">
  Watchlist
</div>
```

### 6.3 Hairline utilities

Custom Tailwind utilities, used constantly instead of Tailwind's `border-b`:

`hairline-b` · `hairline-t` · `hairline-r` — a 1px rule in `var(--color-hairline)`.
(`hairline-l` is used in markup but has no `@utility` definition; that instance sets
`border-left` inline. Worth knowing if you write one.)

### 6.4 Data table

```tsx
<thead className="sticky top-0 z-10 bg-surface text-[10px] font-medium
                  tracking-wider text-muted-foreground uppercase">
  <th scope="col" className="px-3 py-1.5 text-left font-medium">Symbol</th>
  <th scope="col" className="px-3 py-1.5 text-right font-medium">Last</th>
</thead>
```

- Headers are **sticky**, `surface`-filled, 10px uppercase muted.
- Labels left, **numbers right**, all numerics `.mono`.
- Row padding `py-1.5`, hover `hover:bg-surface`.
- Rows are links to `/company/$symbol` where a symbol is present.

### 6.5 Directional value

```tsx
<span className={`mono ${chg >= 0 ? "text-up" : "text-down"}`}>{fmtPct(chg)}</span>
```

Null renders as `—`, never `0`.

### 6.6 Price flash

Live ticks flash the cell background for 500ms — `flash-up` / `flash-down` keyframes,
`color-mix` at 35% of `up`/`down` fading to transparent. If you design a live-updating surface,
this is the established feedback and you should use it rather than inventing a pulse.

### 6.7 The three panel states

From `components/panel-state.tsx` — use these components, do not re-roll them.

- **`PanelLoading`** — either a centred `Loader2` spinner with a label, or `rows` grey
  `animate-pulse` bars. `aria-busy="true"`.
- **`PanelError`** — `TriangleAlert` in `text-down`, a plain-language sentence, optional Retry
  button. `role="alert"`. The sentence is derived from the status code (401 → "Your session has
  expired. Log in again.", 5xx → "The server had a problem. This is usually temporary.", network
  failure → "Can't reach the terminal backend. Check that it's running.").
- **`PanelEmpty`** — `Inbox` icon, a message, an optional hint line.

### 6.8 Buttons

There is no heavy button system in daily use. Two shapes cover nearly everything:

```tsx
// Primary
className="rounded-md bg-primary px-3 py-2 text-[13px] font-medium text-primary-foreground
           transition hover:opacity-90 disabled:opacity-50"

// Secondary / tertiary
className="rounded-md border border-hairline bg-background px-2.5 py-1.5 text-[11.5px]
           text-foreground transition hover:border-primary/40"
```

`components/ui/` holds a full shadcn/ui set (Radix + `class-variance-authority`), but most of it
is unused. **Prefer the plain patterns above** — reaching for a shadcn `Button` variant where the
codebase uses a plain className is a mismatch, not an upgrade. Do use the shadcn primitives for
genuinely hard things: `Dialog`, `Sheet`, `Popover`, `Select`, `Tooltip`, `ScrollArea`.

### 6.9 Icons

`lucide-react`, sized `h-3 w-3` to `h-4 w-4`. Larger than 4 is rare. Common ones: `Sparkles`
(AI, always), `Terminal`, `Search`, `TriangleAlert`, `Inbox`, `Loader2`, `X`, `Keyboard`,
`CornerDownLeft`.

### 6.10 Toasts

`sonner`, mounted at `position="bottom-left"`, `theme="system"`.

---

## 7. Navigation model

Three ways to move, all live simultaneously. A design must not break any of them.

### 7.1 The tab strip

A horizontal row of numbered tabs under the command bar, defined in `lib/tabs.ts`. Numbers travel
**with** the tab and are never recomputed from position, so a retired tab leaves a **gap** rather
than causing a renumber. That is why the sequence below skips 2, 3, 12 and 13.

| # | Label | Route |
| --- | --- | --- |
| 1 | `OVERVIEW` | `/` — pinned first. Absorbed the former SCREENER's filters (sector, cap band, day move, P/E) |
| 4 | `PORT&RISK` | `/portfolio` |
| 5 | `HEATMAP` | `/heatmap` |
| 6 | `MSG` | `/messages` |
| 7 | `ECON` | `/econ` |
| 8 | `EARN` | `/earnings` |
| 9 | `WORLD` | `/world` |
| 10 | `NEWS` | `/news` |
| 11 | `AI AGENTS` | `/ai-agents` — a frontend-only hub; reoccupies the slot SCREENER vacated |

Tabs 4–11 **reorder** per profile; tab 1 is pinned. Active tab is solid `bg-primary` with
`text-primary-foreground`; inactive is muted text on hover-`surface`. Style: `mono`, 11px,
`font-semibold`, `tracking-wide`, separated by `hairline-r`.

**Retired, and worth knowing so you do not design them back in:** `LIVE FEED` (3) — its only
distinguishing content was a *synthetic* Bid/Ask spread; `SCREENER` (11) — merged into OVERVIEW;
tab `2` — the top-mover preview slot; and the company page's depth ladder, also simulated.

**Pages with no tab of their own.** `MODEL` (12) and `ANALYSER` (13) lost their tabs but **kept
their pages**. They are reachable from the AI AGENTS hub, from `F11`/`F13`, and via
`resolveSurfaceRoute` in `lib/tabs.ts`. `AI AGENTS` is the mirror case — a tab with no server-side
surface, so personalisation never promotes or demotes it.

**Not in the strip but reachable:** `/profile` — settings rather than a market surface, entered
from the toolbar badge (§7.4) and documented in full at §8.6 — and `/instrument/$symbol`.

### 7.2 Function keys

Bound globally, separate mapping from the tab numbers (this trips people up — **the strip
numbers and the F-keys are deliberately unrelated**).

`F1` Universe · `F3` Portfolio & Risk · `F4` Heatmap · `F5` Messages · `F6` Econ/Macro ·
`F7` Earnings · `F8` World Markets · `F9` News & Alerts · `F10` AI Agents · `F11` Modeling ·
`F12` Toggle AI Console · `F13` Stock Analyser

**`F2` is retired** with LIVE FEED and now does nothing — a gap, matching the tab strip's. `F10`
was Screener and is now AI Agents. `F11` and `F13` are how MODEL and ANALYSER stay one keystroke
away despite having no tab.

Plus: `⌘/Ctrl-K` focus command bar · `⌘/Ctrl-J` toggle AI console · `Esc` close AI console ·
`?` open the shortcut reference (suppressed while typing in an input).

The shortcut dialog is generated from the same array the handler uses, so it cannot go stale —
if you add a shortcut, add it there.

### 7.3 The command bar

A single input, centred in the header, `max-w-2xl`, `h-10`, that **auto-detects what you typed**
and shows the detected mode as a chip on the right:

| Chip | Trigger | Behaviour |
| --- | --- | --- |
| `⌘K` | empty | idle |
| `SYM` | 1 word, ≤6 letters | symbol autocomplete → company page |
| `CMD` | a known verb | `HEAT ECON EARN WORLD NEWS MSG RISK UNI` (plus `UNIVERSE`/`OVERVIEW`/`HEATMAP`/`EARNINGS`/`MESSAGES`/`PORTFOLIO` aliases), or `WATCH <SYM>` |
| `ASK` | anything longer | natural-language prompt |

Focused state: `border-primary/60` + `ring-2 ring-primary/15`. The dropdown is a `popover`-filled
panel at `top-11` with a `hairline-t` footer reading *"Auto-detects symbol vs. command vs.
natural language."* Placeholder text rotates every 3.8s through five examples.

### 7.4 The toolbar cluster

Right-aligned in the 56px header row, `gap-1`. Six controls, and one of them is the only
permanent door to a whole page — so this cluster carries more weight than it looks.

The shared shape for icon buttons: **`h-8 w-8`, `rounded-md`, `text-muted-foreground`, hover
`bg-surface` + `text-foreground`, a `lucide` icon at `h-4 w-4`.** Every one has both an
`aria-label` and a `title`.

| Control | Icon | Behaviour | Visibility |
| --- | --- | --- | --- |
| `StatusPill` | `Terminal` | Backend health + market clock — see below | `md:` and up |
| `ShortcutsButton` | `Keyboard` | Opens the shortcut dialog (same as `?`) | `sm:` and up |
| `AiConsoleToggle` | `Sparkles` | Toggles the AI console. **Active state is `bg-primary/15 text-primary`** — the only toolbar button with an on-state | always |
| `MobileSidebarToggle` | `PanelRight` | Opens the sidebar Sheet | **`xl:hidden`** — only when the sidebar is gone |
| `ThemeToggle` | `Sun`/`Moon` | Light ⇄ dark. This is the **only** theme control in the product | always |
| `ProfileBadge` | avatar + name | Links to `/profile` | always |
| *(logout)* | `LogOut` | Ends the session immediately, no confirm | always |

**`StatusPill`** is the most distinctive element here and worth designing around rather than
replacing. It is a bordered pill showing, in order: a 6px status dot (`bg-up` + `animate-pulse`
when online, `bg-down` when not), a blue `Terminal` glyph, the word `LIVE` or `OFFLINE`, and a
monospace `NYSE · HH:MM:SS ET` clock ticking every second in America/New_York regardless of the
user's own timezone. Offline flips the whole pill to `border-down/40 bg-down/10 text-down`.

It is a live honesty signal, not decoration — the same principle as §2.1. If the backend is
unreachable the user is told, rather than left reading a stale grid.

**`ProfileBadge`** is a 24px circular `bg-primary/10` avatar showing the first two characters of
the username uppercased, plus the username at `text-xs` (hidden below `sm:`). It links to
`/profile` with an `activeProps` highlight.

Two details a redesign must preserve:

- **It is the only permanent link to `/profile` anywhere in the UI.** The other link lives in the
  first-run panel, which renders on `/` alone and whose dismissal is sticky per browser — and the
  affordance that brings that panel back lives *on the profile page*. Before this badge was
  wired, one click on Dismiss locked a user out of their own profile until they guessed the URL.
  **Do not remove this link, and do not make it the second entry point to something.**
- **Signed out, the badge is inert rather than a link** (it renders `guest`), because
  `/api/profile` answers 401 without a session and a link would promise a page it cannot open.

---

## 8. User workflows

### 8.1 First contact — the login gate

The **entire terminal** is behind login. `<LoginGate>` wraps the router outlet, so an
unauthenticated visitor never sees any part of the product.

1. `/api/auth/me` is checked. While it settles, a centred logo + `Establishing session…` is
   shown — the shell is held back deliberately so a valid-cookie reload does not flash the login
   screen.
2. If unauthenticated: a centred `max-w-sm` card, `min-h-[420px]`, with a 72px logo, the label
   `Terminal Access Required`, and a two-up Log in / Register segmented toggle.
3. Register mode reveals the advisory strength meter (three segments, `bg-down`/`bg-primary`/
   `bg-up`).
4. Submit button reads `Connect` / `Connecting…`.
   **The two modes land in different places:** logging in goes to `/` (the grid a returning user
   came for), registering goes to `/profile` (a new account has no profile, and nothing else would
   send it looking for one). Registering also sets an in-memory flag that turns `/profile` into
   the closing step of signup — see §8.6.
5. Two footnotes, both load-bearing: the MSG tab will ask for this password again to unlock
   encryption keys held only in this browser; and **there is no self-serve password reset**,
   because accounts carry no email address — it says to ask an administrator rather than
   offering a link that leads nowhere.

Registration is invite-gated by default in deployment.

### 8.2 First run inside the terminal

On the Overview tab, above the grid, a dismissible welcome panel — `border-primary/30
bg-primary/[0.04]`, three cards in a `sm:grid-cols-3`:

1. *The grid fills in over a few minutes* — the first sweep covers ~1,500 tickers, and panels
   show loading/error/empty rather than a placeholder number.
2. *Three different AI surfaces* — the console, and the two agents behind the `AI AGENTS` tab.
3. *F1–F13 jump between tabs* — plus `⌘/Ctrl-K`.

Then three actions: See all shortcuts · Set your role and sectors · Dismiss.

**It is an in-page panel, not a modal tour.** It does not block the terminal, it does not step
through anything, dismissal is one click, and it can be brought back from `/profile`. If you
redesign onboarding, keep those properties — a blocking multi-step tour would be a regression.

### 8.3 The daily loop

The habitual path, which the layout is optimised for:

```
Land on OVERVIEW (universe grid, live ticks, and the filters SCREENER used
to own: sector, cap band, day move, P/E)
   → glance at the right sidebar: Mkt Pulse (breadth, avg chg), Watchlist,
     Alerts, Top Gainers, Top Losers, Earn Soon, Sector performance
   → narrow with the filters, or ⌘K and type the ticker
   → click anywhere on the row → company page
   → question about the move → F12 → ask the AI console, which carries page
     context ("AAPL · Ticker detail") into the prompt
   → deeper work → F4 heatmap, F7 earnings, F10 AI agents → F11 model
```

**The filtering step used to be a tab of its own.** Narrowing now happens in place on OVERVIEW,
and the panel heading names the active cap band ("Mega Cap Companies") while the subtitle carries
the honest count ("59 of 1549 companies"). Do not reintroduce a separate screening destination.

Sidebar rows are all links to the company page. Every sidebar section has a real empty state
(*"Star a symbol in Overview"*, *"No active alerts"*, *"Nothing scheduled"*).

### 8.4 Asking the AI console

Opens as a 380px right overlay over a blurred scrim. Header: a blue-tinted `Sparkles` badge,
`AI Console`, and a second line reading `Context · <page>` — **the console always tells the user
what it thinks it is looking at**, and that context string is sent to the backend.

Body is a chat thread: user turns are `bg-primary` bubbles right-aligned at `max-w-[85%]`;
AI turns are a `Z-LINE COPILOT` label above a bordered `background` card at `max-w-[92%]`
rendering markdown. Pending state is `Sparkles` + `thinking…`.

Footer: three suggestion chips, then the input row with a `Sparkles` prefix and a square send
button. `Esc` closes, focus returns to whatever opened it, and Tab is trapped inside while open.

Errors are printed into the thread as `COPILOT ERROR: <message>` rather than swallowed.

### 8.5 Building a model

The `/model` page, full width, no sidebar chrome of its own:

1. Header — `Z LINE GPT` eyebrow (20px, `tracking-[0.2em]`, blue), `Formula-driven Excel models`
   as h1, and a monospace subtitle listing all nineteen model types.
2. An explainer panel stating the guarantee: every derived cell is a live Excel formula, each
   driver traces to its SEC filing on a Sources sheet, the copilot never writes a computed
   number, and a figure the filing does not provide reads `n/m` rather than `0`. It also points
   users to the AI console for live prices — **the two surfaces actively route to each other.**
3. A fixed-height (`h-[540px]`) chat panel. Empty state offers starter prompts.
4. **Drag-and-drop file attach anywhere on the page** — an `.xlsx`/`.csv` drop shows a dashed
   blue full-bleed overlay reading *"Drop an .xlsx or .csv to use as inputs."* Attached files
   render as a chip with filename, a summary, and a remove `X`.
5. Conversation continues until the model has every required input — **a missing input produces a
   question, not a guess** — then returns a downloadable workbook.

### 8.6 Personalising — the `/profile` page

**Not in the tab strip, and deliberately so** — it is settings, not a market surface. Three ways
in: the toolbar `ProfileBadge` (permanent, §7.4), a link in the first-run welcome panel
(transient), and **registration, which routes here directly** (§8.1). Nothing else links to it.

**It has two personalities, and the difference is the whole onboarding flow.** An in-memory flag
(`lib/just-registered.ts`, set only by the register branch of the login gate) switches the page
between them:

| | Ordinary visit | Straight after registering |
| --- | --- | --- |
| Eyebrow | `PROFILE` | `WELCOME` |
| Extra copy | — | *"Your account is ready. Answering these three questions now means the terminal opens closer to your work — but none of it is required…"* |
| Footer | — | A `hairline-t` bar with a primary **`Continue to terminal →`** button and a note that the grid takes a few minutes to fill |

Two properties of that footer are deliberate and should survive a redesign. It appears **only**
during signup — on a normal visit the tab strip is already the way out, and a button duplicating
it would just be a worse `OVERVIEW` tab. And it **works with every choice left untouched**,
because the copy promises the step is optional and a button that refused to proceed would make
that copy a lie (§2.3).

The flag is not persisted, which is the correct behaviour rather than a gap: a reload mid-signup
lands on an ordinary profile page, which is exactly what it then is. Persisting it would greet
someone opening their own settings a week later with a finish-signing-up button.

**Page states**, all three real and all three shipped:

- *loading* → `<PanelLoading />`
- *error / no session* → `<PanelEmpty>` reading *"Sign in to tell the terminal what you work on.
  Everything else works without an account."* (unreachable in practice behind `<LoginGate>`, kept
  so the page cannot render a broken form)
- *loaded* → the form below

**Header** uses the standard eyebrow stack: `PROFILE` / *"What you work on"* / the monospace
subtitle *"The terminal arranges itself around this. It never hides anything — it only changes
what comes first."*, with `Currently arranged for <reason>.` appended when personalisation is
active. That sentence is the §2.2 disclosure obligation being met in copy — keep it.

**Four sections**, each a `mono` 11px muted label above its content, `mb-6` apart:

| Section | Content |
| --- | --- |
| **Role** | single-select chips |
| **Working on right now** | single-select chips (the user's current *intent*) |
| **Sectors you follow** | multi-select chips, wrapped `flex-wrap gap-2` |
| **Getting started** | prose + a text button, *"Show the welcome panel again"*, which resets the first-run panel |

Chip shape: `h-8 rounded-md border px-3 text-[11.5px]`. Selected is `border-primary bg-primary
text-primary-foreground`; unselected is `border-hairline text-muted-foreground` with a
`hover:text-foreground`. **Every change saves immediately** — there is no Save button and no
dirty state to design.

All three vocabularies are **bounded and server-supplied** (`options.roles`, `options.intents`,
`options.industries`). There is no free-text field anywhere on this page, and adding one would be
a security regression, not a feature: free text on a profile reaches both copilot system prompts,
which is a prompt-injection surface. Sectors are derived from the live universe's GICS sectors,
not a second hand-maintained taxonomy.

**The suggestion card** sits above the sections when available: a plain `border-hairline bg-card`
panel with the suggestion's own explanatory `note`, then `Add <sectors>` (primary) and `No
thanks` (bordered). Below the sectors section, a muted text button asks for one — reading
*"Suggest from my watchlist"*, or, when the watchlist is empty and the button is disabled,
*"Add names to your watchlist and the terminal can suggest sectors"* (the disabled state explains
itself rather than just greying out).

Three properties of this card are the point of it, and any future AI suggestion should copy all
three:

1. **It proposes and never applies.** Accepting fires the ordinary profile-update call — the same
   one the chips fire — so there is no separate apply path that could drift from what the user
   was shown.
2. **It states its evidence** in the `note`, and flags when that evidence is thin.
3. **Only aggregate counts leave the browser.** The endpoint receives `{Utilities: 4, Energy: 2}`,
   never the ticker list.

**Effects of a saved profile:** tab order, OVERVIEW's default sector (`universe_defaults`
server-side — named `screener_defaults` until that tab was merged away), and alert thresholds.
Filters may only ever *widen*. All of it is reversible in one click from the tab strip's
`ARRANGED FOR YOU` / `DEFAULT ORDER` toggle.

### 8.7 Messaging

`/messages` is genuinely end-to-end encrypted (Olm), with keys held only in the local browser —
which is why it asks for the password a second time. It has a contact list, thread view, and a
fingerprint **verify badge**. It is the one tab that is not market data, and it should look like
it belongs to the same product without pretending to be a panel of numbers.

---

## 9. Known rough edges

Stated so a designer does not mistake a gap for a decision:

- **The command bar's `ASK` suggestions do nothing.** In `intent === "prompt"` mode the dropdown
  renders three AI action buttons whose only handler is `onMouseDown → preventDefault`. They are
  not wired to the copilot. A real fix is either wiring them or removing them.
- **`F13` does not exist on most keyboards**, and the ANALYSER tab is now gone too — so for nearly
  every user the Analyst Agent is reachable *only* through the `AI AGENTS` hub. That makes the hub
  load-bearing rather than a convenience.
- **`F5` and `F12` collide with browser reload and devtools.** The app claims them first and
  usually wins; the shortcut dialog admits this and points at `⌘/Ctrl-J` as the fallback.
- **`F2` is a live no-op.** It was Live Feed; nothing took the slot, so pressing it does nothing.
- **Ticker count is stated inconsistently** — the grid and welcome panel say 1,549 (measured
  live), `CLAUDE.md` says 1,513. Treat as "about 1,500" in any copy you write.
- **Cap-band counts look implausibly small** while the fundamentals sweep is still landing: bands
  other than "All" require a known market cap by design, so "Small · <$2B" can read `1 of 1549`
  on a cold start. Correct behaviour — an unknown cap is not "small" — but do not design a layout
  that assumes those buckets are populated.
- **`components/ui/` is mostly unused shadcn scaffolding.** Its presence is not an endorsement.
- **The `hairline-l` class is used but never defined** as a utility; that one call site sets
  `border-left` inline.
- **There is no categorical colour scale**, so any multi-series chart or sector map currently has
  nothing principled to draw from.
- **The subtitle slot on the Overview page header is empty** (`subtitle=""`).
- **A deep link is not resumed after login.** Both auth branches navigate explicitly, so someone
  opening a shared `/company/NVDA` link lands on the overview instead of the page they wanted.
  A deliberate trade for the register→profile routing, and a one-line change to revisit.
- **`/profile` has no exit outside signup.** The `Continue to terminal` button is gated on the
  just-registered flag, so a user who lands there from the toolbar badge leaves via the tab strip.
  Correct for now — see §8.6 — but it means the page's only affordance is "change something".

---

## 10. Working brief for a design pass

**Stack it has to land in:** React 19, TanStack Start + TanStack Router (file-based routes),
TanStack Query, Tailwind CSS **v4** (CSS-first config via `@theme inline` — there is no
`tailwind.config.js`), Radix/shadcn primitives, lucide-react, sonner.

**Deliver as code, not pictures.** HTML or JSX with Tailwind classes ports directly; a PNG has to
be re-derived and the details get lost. If you must hand over a static comp, hand over the
markup too.

**Use the token names, not the hex.** `bg-card`, `text-muted-foreground`, `border-hairline`,
`text-up`, `text-down`, `bg-surface`. Hard-coded colours break dark mode and will be rewritten.
If you genuinely need a colour the palette does not have, **say so explicitly and propose it as
an addition** — do not slip it in.

**Every screen you design needs its loading, error and empty states designed too.** Half a design
is the happy path.

**Checklist before handing back:**

- [ ] Works in both themes, dark checked first
- [ ] Type sits in the 10–13px band for dense areas; nothing bumped to 14–16px "for readability"
- [ ] All numbers `.mono`; labels left, figures right
- [ ] Colour carries meaning only — blue = active/interactive/AI, green/red = direction/error
- [ ] Loading, error and empty states all specified
- [ ] No invented numbers presented as live data
- [ ] Nothing hidden that used to be visible; anything demoted is still reachable and disclosed
- [ ] Keyboard reachable; focus visible; the skip link survives
- [ ] Fits inside `max-w-[1600px]`, and degrades below `xl` where the sidebar becomes a Sheet
- [ ] No new font, no external asset request (CSP blocks them)

**When handing back, name the target route** (`/`, `/model`, `/ai-agents`, …) so it can be wired
to the right file without guessing.

> **Currency note.** This brief was re-checked against `main` after the tab-strip rework that
> removed LIVE FEED, SCREENER, the MODEL and ANALYSER tabs, the top-mover preview slot and the
> company page's depth ladder, and added the `AI AGENTS` hub. If a section still describes a
> surface you cannot find in `lib/tabs.ts`, trust the code — and fix the brief, because a stale
> brief sends a designer to build a screen that already went away.
