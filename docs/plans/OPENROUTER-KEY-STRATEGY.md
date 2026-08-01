# OpenRouter key, budget and spend — the free→paid plan

Audited at `c3d6f7d` (2026-08-01, after #83, #84, #85 and #86 landed). Every claim below about the
current code was checked by reading it at that commit, and the file:line citations are from it.
Where this document asserts something about **OpenRouter's own API**, it says so explicitly and
marks it unverified — this repo's rule §3.2 ("a missing number is recoverable; a plausible wrong
number is not") applies to an external API surface exactly as it applies to a cell in a workbook.

> **This is a revision, not a first pass.** The previous version was audited at `143c7c6` and PR #86
> (auth hardening) landed a large part of what it treated as open. **Do not read the old citations;
> they are stale.** What shipped, and what it removes from this plan:
>
> | Was a finding here | What landed | Status |
> | --- | --- | --- |
> | `GET /api/analysis/{ticker}` spends money with no cookie | `main.py:425-450` registers every router but three with `dependencies=AUTHENTICATED`; both analysis routes also take `user=Depends(get_current_user)` directly (`analysis.py:251`, `:275`) | **Closed** |
> | Nothing about the LLM is env-configurable | `config.py:14-38` `_env_str`/`_env_int`/`_env_bool`, and dozens of `_env_*` reads including the whole LLM block (`:1734-1750`) | **Closed**, and broader than this plan asked for |
> | One shared counter, per process, forgotten on restart | `llm_budget.py` rewritten on `ratelimit.py`: an account bucket **and** a per-user bucket, both rows in `zlcg.db` | **Closed** |
> | No attribution — `_post` does not know who is asking | `llm_budget.subject_for(user, request)` computed at all four call sites and threaded into `_post` as `subject` | **Closed** |
> | A per-IP throttle in front of the LLM routes | Superseded — see §2's cut table | **Withdrawn** |
>
> **What none of it changes is the thesis.** Everything that shipped counts **requests**. There is
> still no dollar anywhere in `server/`: `git grep -i "llm_spend\|cost_usd\|LLM_DAILY_COST_CAP\|
> unpriced\|llm_usage"` over `server/`, `tests/` and `docs/` at `c3d6f7d` returns **nothing**. A
> request-count cap does not bound spend against a metered model, and that is the entire reason this
> document still exists. The difference is that Phase 1 is now a layer on top of working
> infrastructure rather than a foundation — persistence, midnight rollover, per-user attribution and
> a bucket abstraction are all built, tested and in production shape. The estimate drops accordingly
> (§3.7), and Phase 0 is down to one business action and one afternoon.

**Scope.** The OpenRouter key: what it costs, who is allowed to spend it, how spend is measured, and
what has to be true before a paid key replaces the free one. Five things this document deliberately
does **not** redesign — they appear here only as dependencies:

| Not redesigned here | Where it lives | Why it appears below |
| --- | --- | --- |
| **A1 / A6** — authentication and rate limiting | **Delivered** in #86 (`docs/plans/AUTH-HARDENING-PLAN.md`) | §1.1 and §1.2 credit what landed. §3.5's per-user caps are no longer blocked on anything. |
| **O1** — single-process state | backlog 3.1, 2 w | Determines whether an in-process spend counter is acceptable. §3.4 answers: the hot total may live in process, the ledger may not. |
| **O3** — observability | backlog 3.4, 1 w, and `docs/plans/DEPLOYABILITY.md` §4 | §5 specifies only what *this* feature needs to emit, not the platform to emit it into. |
| **Containerisation and deployment** | `docs/plans/DEPLOYABILITY.md` | §6.2's "the flip is atomic" argument rests on B7 (one replica, enforced). Do not re-plan deployment here. |
| **D9's full secret manager** | backlog 2.12, 3 d | §3.8 argues it is **not** a prerequisite for going paid, and says what is. |

---

## 1. What is actually there today — checked, not assumed

### 1.1 Four LLM-spending surfaces, all now behind a session

| Surface | Entry point | Calls | Auth today |
| --- | --- | --- | --- |
| AI console | `POST /api/copilot` (`copilot.py:693`) | `run_tools` with the full tool roster (`:726`) | router-level `AUTHENTICATED`; route takes `get_current_user_optional` |
| Modeling copilot | `POST /api/model/chat` (`model_copilot.py:1218`) | `run_tools` ×1, retried once on a blank turn (`:1258`, `:1266`) | router-level `AUTHENTICATED`; route takes `get_current_user_optional` |
| Stock Analyser report | `GET /api/analysis/{ticker}` (`analysis.py:248`) | `_narrate` → `run_tools(messages, [], {})` (`:149`) | router-level **and** route-level `get_current_user` (`:251`) |
| Stock Analyser follow-up | `POST /api/analysis/{ticker}/ask` (`analysis.py:274`) | `run_tools` with tools (`:309`) | router-level **and** route-level `get_current_user` (`:275`) |

The unauthenticated-`GET`-spends-money path this document opened with is **gone**. `main.py:425`
defines `AUTHENTICATED = [Depends(auth.get_current_user)]` and every `include_router` carries it
except three deliberate ones — `auth_router` (`:433`), `messages` (`:438`, its own cookie check) and
`stream` (`:439`, because a WebSocket route cannot use an HTTP dependency, so `ws_quotes` checks the
cookie manually before `accept()` at `stream.py:34-39`). `tests/test_auth_authorization.py` holds it
there with a route table that fails on any path the app serves and the table does not list, so a new
router that forgets `dependencies=AUTHENTICATED` is named by a red test rather than discovered.

Two consequences worth carrying forward:

- **The two copilots still declare `get_current_user_optional` at the route.** That is not a hole —
  the router-level strict dependency runs first — it is the P1-c seam (`CLAUDE.md` §8) left in place
  so the personalisation code can keep treating `None` as an ordinary state. It does mean
  `subject_for`'s `ip:` fallback (`llm_budget.py:55`) is defence in depth rather than a live path,
  and its own docstring says so.
- **Anonymous LLM traffic no longer exists.** That deletes a whole row from the old Phase 1 design:
  there is no shared anonymous pool to bound (§3.5).

### 1.2 The budget that shipped — two ceilings, persisted, attributed. And the unit is still requests.

`server/llm_budget.py` was rewritten wholesale. The `_day`/`_count` module globals are gone. What
replaced them is good, and it is worth naming precisely rather than skimming:

- **Two ceilings, not one.** `note_request(subject)` increments an account bucket and a per-user
  bucket on every upstream call (`:58-66`). `decline_reason(subject)` checks the account ceiling
  first, then the per-user one, and **returns the sentence that names which was hit** (`:69-93`) —
  because "you have used your share" and "the deployment's day is spent" are different problems with
  different fixes.
- **Backed by SQLite, so a restart does not forget.** Both buckets are rows in `zlcg.db`'s
  `usage_counters` (`db.py:178-185`) through `server/ratelimit.py`. The module docstring
  (`llm_budget.py:9-14`) states the reasoning explicitly and correctly: the old process-dict counter
  documented restart-forgetting as *deliberate and safe* because the 429 backstop catches an
  overshoot in the safe direction, and **that reasoning does not survive a per-user ceiling sized at
  two tool loops** — a restart that forgot it would let one caller spend their day's share twice.
  `tests/test_llm_budget.py:74-87` pins it.
- **Midnight rollover for free.** The UTC date is embedded in the bucket name (`:35-40`), so a new
  day is a bucket nobody has written to. No rollover code, nothing to get wrong at a boundary.
- **Attribution is already wired.** `subject_for(user, request)` (`:43-55`) returns `user:<id>` or
  `ip:<addr>`, is computed at all four handlers, and is threaded through `run_tools(..., subject=)`
  into `_post` (`llm.py:41`). Six tests in `tests/test_llm_budget_per_user.py` cover it.
- **Headroom is applied to the account ceiling only**, and the code says why: the per-user ceiling is
  already sized at `LLM_MAX_TOOL_ROUNDS × 2`, so subtracting a loop's headroom from it would waste a
  sixth of it (`:76-79`).

This is the right shape, and Phase 1 should not touch it. **But the unit is requests**, and against
a paid model that bounds nothing:

1. **A request is not a cost.** A six-round modeling conversation carrying a 4,000-token cap
   (`config.LLM_MAX_TOKENS`, `config.py:1736`) and a full tool-schema payload on every round costs
   many times a one-round `_narrate` call with no tools at all (`analysis.py:149`). The counter
   records `1` for each. Against a `:free` slug that is exactly right — the constraint being
   defended is a flat per-day account rate limit, where every request genuinely does cost the same.
2. **It counts attempts, not completions.** `note_request` fires *before* the POST (`llm.py:42`) and
   again before the connection retry (`:48`). A 404 on a withdrawn slug, a timeout, a refusal — all
   increment. Correct for a rate limit, wrong for spend, where a failed call is billed at nothing.
3. **It counts, it does not stop.** `note_request` calls `ratelimit.take(...)` twice and **discards
   both `Decision` return values** (`llm_budget.py:64-66`). The decision is taken elsewhere, once,
   before the question starts — see §1.3. That is a deliberate design, not an oversight, and it is
   the property Phase 1's hard breaker has to change for money.

### 1.3 One question can spend twenty-four requests, and the ceiling is checked once

All four handlers call `decline_reason` at the top and never again (`copilot.py:711`,
`model_copilot.py:1228`, `analysis.py:281`; the report route reaches it inside `_narrate` at
`analysis.py:134`). Nothing in `llm.py` consults it mid-loop. **The guard is a courtesy to the next
caller, not a cap on this one.**

The worst case is larger than the headroom assumes, and the arithmetic is read straight off the code
rather than measured in production:

- the tool loop runs `max_rounds` = `LLM_MAX_TOOL_ROUNDS` = **6** (`config.py:1738`, `llm.py:116`);
- each round runs an inner retry loop of `_EMPTY_ROUND_RETRIES + 1` = **4** attempts, because a
  reasoning model returning neither content nor a tool call happens on roughly one call in three and
  an identical retry clears it (`llm.py:94-97`, `:139`);
- each attempt is one `_post`, and therefore one `note_request`.

So **one question can charge up to 24 requests**, and the modeling copilot's blank-turn retry
(`model_copilot.py:1266`) can double that to 48. A withdrawn primary slug adds a second `_post` per
attempt through the model chain (`llm.py:141-149`). Against that:

- `LLM_DAILY_SOFT_STOP_HEADROOM = LLM_MAX_TOOL_ROUNDS` = 6 (`config.py:1744`), so the account
  ceiling can be overshot by up to 4× its headroom;
- `LLM_DAILY_REQUEST_BUDGET_PER_USER = 12`, described in its own comment as "two full
  `LLM_MAX_TOOL_ROUNDS` tool loops" (`config.py:1745-1750`) — which holds only if every round
  answers on its first attempt. A user at 11 of 12 can still start a question that spends 24.

**This is an A2 observation, not primarily a spend one**, and it belongs to whoever owns
`AUTH-HARDENING-PLAN.md` — the fix there is either to size the ceilings against the real worst case
or to charge the empty-round retries differently. It appears here because it is the strongest
available argument for §3.6: a threshold checked only before a question starts cannot bound a
question that spends 24 requests, and under a metered model those are 24 billed requests.

### 1.4 Usage data arrives on every response and is still thrown away

`_post` returns the parsed body (`llm.py:83`). Reading the whole file: the body's `usage` object is
touched in **exactly one place** — the blank-turn warning log at `llm.py:167-172`, which reads
`completion_tokens` to report how many tokens a silent round burned. `prompt_tokens` appears nowhere
in `server/`. On a normal, successful call nothing is logged and nothing is kept.

**So the system already receives, on every single call, the numbers a cost budget needs, and keeps
none of them.** Unchanged since the last pass, still the cheapest item on this plan, and still the
prerequisite for sizing anything (§2, item 0.5).

### 1.5 The tunables are env-driven now — and three still are not

`config.py:14-38` adds `_env_str`, `_env_int` and `_env_bool`, and the LLM block reads through them:

| Constant | Env var | Default |
| --- | --- | --- |
| `LLM_MODEL` (`config.py:1734`) | `ZLCG_LLM_MODEL` | `openai/gpt-oss-20b:free` |
| `LLM_MODEL_FALLBACK` (`:1735`) | `ZLCG_LLM_MODEL_FALLBACK` | `nvidia/nemotron-3-super-120b-a12b:free` |
| `LLM_MAX_TOKENS` (`:1736`) | `ZLCG_LLM_MAX_TOKENS` | `4000` |
| `LLM_DAILY_REQUEST_BUDGET` (`:1743`) | `ZLCG_LLM_DAILY_REQUEST_BUDGET` | `50` |
| `LLM_DAILY_REQUEST_BUDGET_PER_USER` (`:1750`) | `ZLCG_LLM_DAILY_REQUEST_BUDGET_PER_USER` | `12` |

Three judgement calls in that change came out the way this plan wanted, and a new one should not
undo them:

- **`LLM_ENABLED` and `ANALYSIS_ENABLED` stayed Python constants.** `config.py:1787-1790` states the
  rule: a feature gate is *"a Python constant, not an env var, checked at router-registration
  time."* A gate flippable from the environment is a gate whose state nobody can read off the source.
- **`LLM_DAILY_SOFT_STOP_HEADROOM` stayed derived** — still `= LLM_MAX_TOOL_ROUNDS` (`:1744`), so it
  cannot drift from the round cap it exists to cover.
- **There is no unlimited sentinel.** `RUNBOOK.md:621-623` says so outright: a `0`-means-unlimited
  convention is one typo away from removing a spend ceiling on a metered API; to lift a ceiling you
  set a large number. **Phase 1's dollar cap must follow the same convention** — `0` means zero
  dollars, which makes it a usable kill switch (§6.3).

Still literals, and correctly so for now: `LLM_TIMEOUT_SEC`, `LLM_MAX_TOOL_ROUNDS`, `LLM_APP_URL` and
`LLM_APP_TITLE` (`:1737-1740`). `LLM_MAX_TOOL_ROUNDS` is the one worth a second look when the cost
cap lands, because it is the multiplier in §1.3's arithmetic.

There is also no `_env_float`. §3.3 and §4.3 both need one; it is five lines in the shape of
`_env_int`.

### 1.6 The runbook and `.env.example` now assert the cutover needs no code change

This is the sharpest finding in the revision, because it is a documented claim a future operator will
act on.

`RUNBOOK.md:601-624` added a section titled *"The OpenRouter free-to-paid cutover"*, giving the
recipe as four environment variables and a restart, and ending:

> **`server/llm.py` and `server/llm_budget.py` need no further changes for this.** The only files the
> cutover touches are `.env` … and, if the numbers above ever change, this file.

`.env.example` repeats it: *"No code change needed on either side of that cutover."*

**That is true of the request counter and false of the deployment.** Nothing in the recipe bounds
money. Setting `ZLCG_LLM_DAILY_REQUEST_BUDGET=1000` on a paid slug authorises a thousand requests a
day of unknown cost, and per §1.3 the enforcement it gets is a check taken once per question against
a question that can spend 24. The recipe is a correct *mechanical* description of the cutover and an
incorrect *sufficient* one.

Both sentences must be qualified in the same change as §3.6's breaker, and until then the pointer
belongs in `RUNBOOK.md` §9 — see §4.4. This is not a criticism of the auth-hardening work, which was
scoped to requests and did requests properly; it is what happens when the last document to touch a
subject scopes it narrowly and the reader takes the closing sentence at face value.

### 1.7 The key itself

`llm.py:24-25` reads `os.environ.get("OPENROUTER_API_KEY", "")` at call time and `_headers()`
(`:32-38`) calls it per request. Nothing caches it, nothing writes it to disk, and `.env.example`
documents the call-time read as deliberate — with the useful contrast that everything
`ZLCG_`-prefixed is read at **import** and needs a restart. D9 agrees the call-time read is the right
pattern. §3.8 explains why it nonetheless buys almost nothing for rotation.

### 1.8 The analyser's spend is attributed to whoever asked first

`_narrate`'s docstring (`analysis.py:129-132`) now says this explicitly, and it is a real constraint
on §3.5 rather than a footnote: `analysis_store.reports` caches the finished report **per ticker**
(`analysis.py:258-262`), so the first requester of a ticker pays the LLM call and every later reader
gets it free. *"Per-user LLM-budget accounting for the analyser is therefore approximate by
construction, not by accident — it charges whoever happened to be first."*

Carry that into the dollar ledger unchanged, and **write it in the column comment**. A per-user spend
figure that silently over-charges the first reader of each ticker is the kind of plausible-looking
wrong number rule §3.2 is about; the same figure with its basis stated is a usable one.

### 1.9 Embeddings are not on this key

`server/embeddings.py:21-24` reads `EMBEDDINGS_API_KEY` (or `OPENAI_API_KEY`) and posts to
`config.EMBEDDINGS_API_URL` = Voyage AI (`config.py:1773`). Separate provider, separate key, separate
one-time free grant, and no request budget of any kind. **Nothing in this document applies to it** —
worth stating, because "the LLM key" is ambiguous in conversation and the two are metered on
completely different terms. If embeddings ever go paid, that is its own plan.

---

## 2. Phase 0 — what is left of it

Two items. Both are safe today, neither is wasted if the paid switch never happens.

**What was cut in this revision, and why.** Recorded rather than deleted, so nobody re-derives it:

| Cut | Reason |
| --- | --- |
| **0.2 · LLM tunables from the environment** | Done, and done better — #86/#84 moved dozens of settings, not three, through shared `_env_*` helpers with a `ZLCG_` namespace, and kept the two judgement calls this plan asked for (§1.5). |
| **0.3 · Close the unauthenticated GET spend path** | Done. Every router bar three is `AUTHENTICATED`, and both analysis routes carry the strict dependency at the route as well (§1.1). The proposed degraded-report behaviour is moot — there is no anonymous caller to degrade for. |
| **0.4 · A per-IP throttle on the four LLM routes** | **Superseded, not deferred.** What shipped is strictly better than what this proposed: a per-*user* ceiling beats a per-IP one (an IP is shared and spoofable, a session is not), it is persisted rather than held in a TTL store, and `ratelimit.client_ip` (`ratelimit.py:126-139`) already handles the `X-Forwarded-For` trap this document warned about — untrusted by default, last hop only, behind `ZLCG_TRUST_PROXY_IP`, with `--proxy-headers --forwarded-allow-ips` now in `RUNBOOK.md:563-564`. Building a cruder IP-keyed version now would be a downgrade. |

### 0.1 Make the $10 purchase now — 15 minutes, $10

`RUNBOOK.md:246` and `.env.example` both record the policy: a one-time $10 purchase raises a `:free`
account from 50 to 1,000 requests/day, permanently, regardless of whether the $10 is ever spent.
`RUNBOOK.md:525` lists it in Open Gaps with an effort column of literally "$10". **A pure business
action — no code change touches it, which is why it survived this revision untouched.**

Do it now rather than at launch, for three reasons that are not "we might need it":

- It is a fixed, bounded, one-time cost with **no recurring spend exposure while every configured
  slug ends in `:free`** — the code requests `LLM_MODEL` and `LLM_MODEL_FALLBACK` and nothing else
  (`llm.py:86-91`), both `:free` today (`config.py:1734-1735`). Credit sitting unspent is not a risk
  surface; it is prepaid headroom. (With the caveat in §6.2, which is the one thing to check first.)
- **It unblocks Phase 1's own testing.** You cannot exercise a cost-accounting module against a
  flat-rate free slug — there is no cost to account for. Credit on the account is what lets you make
  a handful of deliberate paid-slug calls and check the accounting against the provider's own figure
  before any real traffic depends on it.
- 20× headroom converts the free tier from "exhausts during a normal test afternoon" into something a
  small beta can run on, which changes the *when* in §6's decision framework. Note the per-user
  ceiling then becomes the binding constraint for an individual tester long before the account one
  does — 12/day is two clean tool loops (§1.3) — so raise
  `ZLCG_LLM_DAILY_REQUEST_BUDGET_PER_USER` in the same change. Both are env vars now, so this is a
  restart, not a deploy.

**Verify before paying:** that OpenRouter still applies the 50→1,000 policy at the same price. This
is a provider policy, not an API, and it can change without notice. Read their limits page; do not
take this document's word for a number it inherited from `RUNBOOK.md`.

### 0.5 Record what a question actually costs — 3 h

**The only engineering item left in Phase 0, and everything numeric in Phase 1 is sized from it.**

`_post` already holds the response body containing `usage`, and reads exactly one field from it, on
exactly one failure path (§1.4). Log the whole thing on every successful call, at INFO, one line — in
`_post`, after the body parses clean and the upstream-`error` branch has been passed
(`llm.py:70-83`), so a body carrying `error` is not logged as a success:

```python
# server/llm.py, in _post, immediately before `return body`
usage = (body.get("usage") or {}) if isinstance(body, dict) else {}
log.info("openrouter ok: model=%s subject=%s prompt_tokens=%s completion_tokens=%s "
         "total_tokens=%s finish=%s",
         payload.get("model"), subject, usage.get("prompt_tokens"),
         usage.get("completion_tokens"), usage.get("total_tokens"), choice_finish(body))
```

Four things this must get right, and three of them are cheaper now than they were:

- **Log `subject`, not a user id.** It is already a parameter of `_post` (`llm.py:41`) and already the
  attribution key everywhere else, so the log lines partition the same way the budget does and no new
  plumbing is needed. It is `user:<id>` or `ip:<addr>` — an integer and an address, not a name or an
  email, which keeps a log file out of a privacy question it does not need to be in.
- **Log the *effective* model, `payload["model"]`, not `config.LLM_MODEL`.** The chain rewrites it in
  place on a 404 failover (`llm.py:142`), and a fallback slug's cost is the one you will want to
  explain later.
- **Do not log the messages.** They contain filing text, uploaded workbook figures and whatever the
  user typed. The token counts are the measurement; the payload is not.
- **A missing `usage` object logs as `None`, not `0`.** Same rule as everywhere else here: an absent
  figure and a zero figure are different facts, and a log line that collapses them makes the week of
  data unusable for sizing.

**Then run it for at least a week of representative use before choosing any threshold in Phase 1.**
What comes out of it: the per-question token distribution by surface, the ratio between a `_narrate`
call and a six-round modeling conversation, and how often the empty-round retry (§1.3) actually fires
— which is the multiplier on both the request ceiling and the future dollar one. Setting a spend cap
from an assumed token count is the same mistake as the 45s timeout over a 60–70s sweep (`CLAUDE.md`
§3.4): a number above a guess instead of above a measurement.

### Phase 0 effort and sequencing

| # | Item | Effort |
|---|---|---|
| 0.1 | **One-time $10 OpenRouter purchase**, and raise `ZLCG_LLM_DAILY_REQUEST_BUDGET_PER_USER` with it. Verify the policy still stands before paying. | 15 m + $10 |
| 0.5 | **Log token usage on every successful call.** The measurement everything in Phase 1 is sized from. | 3 h |

Order: **0.5 first**, because a week of data has to accumulate while Phase 1 is built. 0.1 is
independent — do it the day this plan is accepted. Phase 0 is now under half a day of engineering.

---

## 3. Phase 1 — a dollar ceiling beside the request ceiling

### 3.1 The shape of the problem

A request-count cap does not bound spend. Everything else follows from that sentence, and none of #86
changes it — it made the request cap durable, attributable and two-tiered, all of which are
improvements to a control measured in the wrong unit for money.

So: **`llm_budget.py` is not extended and not modified.** A rate limit remains a real constraint on a
paid account, requests-per-day remains the correct unit for it, and the tests across
`tests/test_llm_budget.py` and `tests/test_llm_budget_per_user.py` currently prove it works. A second
module accounts for money in the unit money comes in, and the two run side by side.

| | Rate guard (**shipped**) | Spend guard (new) |
| --- | --- | --- |
| Unit | requests | tokens → USD |
| Hook | `note_request(subject)` **before** the POST (`llm.py:42`, `:48`) | `note_usage()` **after** a 200 with a clean body |
| Counts | attempts, including failures | completed calls only |
| Threshold | `decline_reason()`, once per question | soft (decline new) **and** hard (abort mid-loop) |
| Store | `usage_counters` rows, one integer per bucket | `llm_usage` detail rows + a hot in-process total |
| Attribution | `subject_for(user, request)` | **the same function, reused verbatim** |
| Rollover | UTC date in the bucket name | **the same trick, copied** |

### 3.2 Capture usage at the right hook point — 2 h

Leave `note_request` exactly where it is. Add, in `_post`, at the same place 0.5's log line goes —
after the body parses clean and after the upstream-`error` branch (`llm.py:70-83`):

```python
llm_spend.note_usage(model=payload.get("model"), usage=body.get("usage"), subject=subject)
```

The 404 / 429 / non-200 paths return before this, which is correct: a withdrawn slug and a rate
rejection cost nothing. The recursive transient-502 retry (`llm.py:79-81`) reaches it through the
inner call, so both attempts are accounted separately — also correct, because both reached a provider
and both were billed.

**Attribution is nearly free now.** The previous version of this plan proposed threading a new
`surface=` argument through `run_tools` and four call sites *and* inventing a way to identify the
user. `subject` is already a parameter of `_post` and already carries identity, so only the *surface*
is missing — and it is worth adding for the same reason `decline_reason` names which ceiling was hit:
"the modeling copilot costs 8× the analyser" is the sentence that decides §4's per-surface model
choice, and a total cannot say it. Add `surface: str | None = None` to `run_tools`, pass it at the
four call sites, hand it to `_post`. A `NULL` surface is a legitimate, readable state — "an older
call site" — not a value to invent.

### 3.3 `server/llm_spend.py` — the accounting module — 1 d

A new module, not an extension of `llm_budget`. The rate guard is small, correct and covered; leaving
it untouched is what keeps the free-tier behaviour provably unchanged across this work.

```python
# server/llm_spend.py
"""Cost accounting for OpenRouter calls, in dollars rather than requests.

Separate from llm_budget on purpose: that module guards a REQUEST-RATE limit and counts
attempts before they are made. This one guards SPEND and counts only calls that completed,
because a 404 on a withdrawn slug is billed at nothing. Merging them would force one of the
two to use the wrong hook point.

What IS shared, deliberately: llm_budget.subject_for() is the attribution key here too, so a
dollar ceiling partitions exactly the way the request ceiling does; and the UTC date is
embedded in the day key the same way (llm_budget.py:35-40), so midnight rollover needs no
code. What is NOT shared is the store -- see OPENROUTER-KEY-STRATEGY.md section 3.4 for why
usage_counters cannot hold this.
"""

# Model slug -> (USD per 1M prompt tokens, USD per 1M completion tokens).
# Hand-entered from the model's pricing page, one line per slug this deployment can reach.
# A `:free` slug is priced at (0.0, 0.0) EXPLICITLY -- that is a known price of zero, which
# is a different fact from "no price on file", and the two must not collapse.
PRICES: dict[str, tuple[float, float]] = { ... }   # config.LLM_MODEL_PRICES

def note_usage(model: str, usage: dict | None, *, subject: str,
               surface: str | None = None, reported_cost: float | None = None) -> None: ...

def spent_today(subject: str | None = None) -> float:
    """USD across calls we could price. NOT a total -- read it with unpriced_today()."""

def unpriced_today() -> int:
    """Completed calls today whose slug had no entry in PRICES. An unknown cost is not a
    zero cost; this is the number that keeps spent_today() from reading as a full total."""

def decline_reason(subject: str) -> str | None: ...   # soft: refuse a NEW question
def hard_limit_reached() -> bool: ...                 # hard: abort one already in flight
def trip_reason() -> str | None: ...
```

Note the signature convention: `decline_reason(subject) -> str | None` rather than a boolean,
mirroring `llm_budget.decline_reason` (`llm_budget.py:69-93`) so the four handlers keep one shape for
both guards and the user gets a sentence naming which ceiling stopped them. Two guards that report
differently is two things for a handler to get wrong.

**The no-fabrication rule, transposed to money.** If a slug has no entry in `PRICES`, do **not** apply
a default rate, an average, or the price of a similar model. Record the tokens, increment
`unpriced_today()`, write `cost_usd = NULL`, and let the operator see `"$3.41 across 47 calls, plus
12 calls at an unknown rate"` instead of a confident wrong total. This is rule §3.2 verbatim: the
missing figure is recoverable — you add the price and re-derive from the stored token counts —
whereas a plausible wrong total that under-reads by 40% is what gets discovered on an invoice.

**And an unpriced call must be able to trip the breaker.** `hard_limit_reached()` returns true when
`spent_today() >= LLM_DAILY_COST_CAP_USD` **or** `unpriced_today() >= LLM_UNPRICED_CALL_LIMIT`. An
unpriced call means a slug changed under you — which on a paid account is exactly when you most want
to stop, not carry on at an unknown rate. A small limit (say 20) with a loud log line.

**Where prices come from, and what is not verified.** The price table is a config constant, hand
entered per slug, and the deployment can only ever reach the slugs in its own model chain — two
today. Two lines of hand-entered numbers is a smaller and more auditable surface than a live price
fetch, and a price change is a deploy-time event, not a runtime one. `LLM_DAILY_COST_CAP_USD` itself
is env-driven through a new `_env_float` (§1.5), following the no-unlimited-sentinel rule at
`RUNBOOK.md:621-623`: `0` means zero dollars.

> **Unverified, and must be checked against OpenRouter's current API documentation before any code
> depends on it.** I believe, but have not verified in this environment, that (a) OpenRouter's models
> listing returns per-model pricing, (b) a chat-completions request can opt into having cost returned
> alongside token usage in the response, and (c) there is a per-generation lookup that returns a
> completed call's cost. **Do not code against any endpoint path, query parameter or response field
> named from memory — mine or anyone's.** Read the current docs, confirm the shape, then wire it. The
> design above deliberately does not depend on any of the three: if provider-reported cost turns out
> to be available, pass it as `reported_cost=`, prefer it over the table, and store
> `cost_source='provider'`. A divergence between the two beyond a tolerance is a WARNING log line and
> a monitoring signal — never a silent overwrite of one by the other.

### 3.4 Persistence: reuse `ratelimit.py`'s pattern, not its table — 0.5 d

**The reasoning that justified persisting the request counter applies identically here, and harder.**
`llm_budget.py:9-14` argues that a restart forgetting a per-user ceiling would let one caller spend
their share twice, so the count goes in `zlcg.db`. Money has the same failure and no backstop:
OpenRouter does not refuse a request because you have spent a lot today; it bills you. A deploy loop,
a crash, or an operator restarting to pick up a config change zeroes an in-process spend counter every
time, silently and without bound. That is the *opposite* of the request counter's pre-#86 failure,
which was at least bounded by the provider's own 429.

So the question is not whether to persist but what to reuse. Four things reuse cleanly:

- **`llm_budget.subject_for()` verbatim.** The dollar ceiling then partitions exactly the way the
  request ceiling does — per user, per account — with no new identity code and no second definition
  of "who is paying" to drift.
- **The day-key discipline.** `llm:spend:<YYYY-MM-DD>:account` / `:<subject>`, so midnight rollover is
  a key nobody has written to (`llm_budget.py:16-18`, `:35-40`). Copy the trick, not the table.
- **`zlcg.db`, `get_db()` and the `PRAGMA user_version` ladder.** `db.py`'s `MIGRATIONS` list has
  three entries at `c3d6f7d`, so this is **migration 4**. Rule §3.6: append, never edit. Back up
  `zlcg.db` before its first run — it is the one file here that cannot be rebuilt.
- **The housekeeping prune hook.** `main.py`'s `refresh_housekeeping` already calls `ratelimit.prune`
  and `audit.prune` on a `HOUSEKEEPING_REFRESH_SEC` loop and at startup. Retention becomes one more
  line there rather than a scheduler.

**`usage_counters` itself cannot be the store, and the reasons are concrete rather than aesthetic:**

1. **`count` is `INTEGER NOT NULL`** (`db.py:178-185`). Micro-dollars in an integer would work
   arithmetically and destroy the distinction the whole honesty argument rests on: an unpriced call
   must record as "tokens known, cost unknown", and a single non-null integer column can only say
   zero.
2. **`take()` has no amount parameter** (`ratelimit.py:42`). It increments by exactly one. Adding an
   amount changes a primitive that the login lockout, the registration limit and the LLM request
   budget all depend on — a bug introduced there is an auth bug, and that is a bad trade for reusing
   forty lines.
3. **One row per bucket, no per-call detail.** The reason to store tokens at all is that a wrong price
   is *recoverable*: fix `PRICES`, re-derive the history. An aggregate cannot be re-derived, which
   turns rule §3.2's recoverable missing number into an unrecoverable wrong one.
4. **`prune` deletes anything untouched for `USAGE_COUNTER_RETENTION_SEC` = 3 days.** Correct for a
   rate-limit window and fatal for a ledger that has to be reconciled against a monthly invoice
   (§5.3). Retention is a different decision for a different table.

```sql
-- server/db.py, migration 4. Rule §3.6: append, never edit a shipped migration.
CREATE TABLE llm_usage (
    id                INTEGER PRIMARY KEY,
    ts                TEXT    NOT NULL,   -- ISO8601 UTC, full timestamp
    day               TEXT    NOT NULL,   -- YYYY-MM-DD UTC; the budget key
    subject           TEXT    NOT NULL,   -- llm_budget.subject_for(): 'user:<id>' | 'ip:<addr>'.
                                          -- Deliberately the raw key and NOT a users FK: a deleted
                                          -- user must not delete the record of what they spent.
    surface           TEXT,               -- 'copilot'|'model'|'analysis_report'|'analysis_ask'|NULL
                                          -- NOTE analysis_report is charged to whoever requested a
                                          -- ticker FIRST -- analysis_store caches the finished
                                          -- report per ticker (analysis.py:129-132, :258-262). The
                                          -- figure is approximate by construction, not by accident.
    model             TEXT    NOT NULL,   -- the EFFECTIVE slug, post-failover (llm.py:142)
    prompt_tokens     INTEGER,
    completion_tokens INTEGER,
    cost_usd          REAL,               -- NULL = unpriced. NEVER 0.0 as a stand-in for unknown;
                                          -- 0.0 is the real, known price of a :free slug.
    cost_source       TEXT                -- 'provider' | 'table' | NULL
);
CREATE INDEX llm_usage_day         ON llm_usage(day);
CREATE INDEX llm_usage_day_subject ON llm_usage(day, subject);
```

Verified at `c3d6f7d`: no `llm_usage` table, and no `llm_spend`, `cost_usd` or `unpriced` identifier
exists anywhere in `server/` or `tests/`, so none of this collides with what shipped.

Append-only, so one write path serves three consumers: the breaker, §5's monitoring and the audit
trail. Volume is at most 24 rows per question (§1.3), so a busy day is thousands of rows, which
SQLite does not notice.

**Keep a hot in-process running total** so the breaker check on the request path is not a `SELECT` per
call, and **recompute it from the table at startup** for the current UTC day. That one line is what
makes restart-forgetting go away; the table is what makes it recoverable. Note the asymmetry with
`llm_budget`, which reads SQLite on every check: it can afford to, because it is consulted once per
question, whereas the breaker is consulted once per `_post`.

Retention: ninety days, pruned from `refresh_housekeeping` alongside the other two, behind
`ZLCG_LLM_USAGE_RETENTION_DAYS`. Ninety days is a few hundred thousand rows and answers every question
anyone will ask of it, including a quarterly reconciliation.

### 3.5 Per-user and per-account caps — 0.5 d, and no longer blocked on anything

The old version of this section split recording from caps because per-user caps were unenforceable
until A1 landed. **A1 has landed** (§1.1), so the split is gone and so is one of the three caps:

| Constant | Meaning | Sized from |
| --- | --- | --- |
| `ZLCG_LLM_USER_DAILY_COST_CAP_USD` | Per signed-in account | Monthly ceiling ÷ 30 ÷ expected daily actives |
| ~~`LLM_ANON_DAILY_COST_CAP_USD`~~ | **Deleted.** Every LLM route requires a session; `subject_for`'s `ip:` fallback is defence in depth, not a traffic class (`llm_budget.py:43-55`). There is no anonymous pool left to bound. | — |
| `ZLCG_LLM_DAILY_COST_CAP_USD` | Global, the backstop | Monthly budget sign-off ÷ 30 |

Check them in the same order `llm_budget.decline_reason` does — account first, then per-user — and
return the same shape of sentence, so a user learns which ceiling stopped them. Two ceilings that
report identically is a support ticket.

**One thing to size honestly:** the per-user dollar cap inherits §1.3's overshoot. A user one cent
under their cap can start a question that spends 24 requests' worth. The soft cap needs headroom the
way the account request ceiling does — but headroom sized in dollars needs 0.5's week of data, which
is precisely why 0.5 gates this. Until then the hard breaker (§3.6) is what actually bounds the
overshoot, and that is the honest division of labour between the two: the soft cap is a courtesy, the
breaker is the cap.

### 3.6 The hard circuit breaker — 1 d

**The one genuinely new mechanism in this plan.** Nothing that shipped does this, and nothing in the
request-count design was ever meant to.

The soft guard stays where it is: top of the four handlers, declines a **new** question, returns the
existing in-band `BUSY` message alongside `llm_budget.decline_reason`. The hard breaker goes in
`llm.py:_post`, before the POST — the same place `note_request` fires, and therefore the one place
that sees every upstream call including the ones inside a loop:

```python
# server/llm.py, first lines of _post
if llm_spend.hard_limit_reached():
    raise LLMBudgetExhaustedError(llm_spend.trip_reason())
llm_budget.note_request(subject)
```

Four properties it must have:

1. **It aborts a conversation already in flight.** That is the whole reason it is not the soft guard.
   §1.3's arithmetic is the argument: 24 requests past a threshold checked once is the failure being
   prevented, and on a metered model those are 24 billed requests.
2. **The abort is visible.** Each of the four handlers catches `LLMBudgetExhaustedError` exactly the
   way it already catches `LLMRateLimitError` (`copilot.py:727`, `model_copilot.py:1267`,
   `analysis.py:150`, `:310`) and returns a message naming the cause. A partial answer returned as if
   complete is rule §3.3's failure — the interface asserting a state that is not true — and in a
   copilot that means a half-finished analysis read as a finished one. Note `_narrate` already
   swallows `LLMRateLimitError` and returns `None` (`analysis.py:150-151`), degrading the report to
   `narrative: null` with an `_ai_confidence` reason of *"AI narrative unavailable this request"*
   (`analysis.py:174-176`) — that is the correct handling for the report route and it should catch
   the new exception the same way. The three conversational surfaces must **not**; they say so.
3. **It trips once and stays tripped for the UTC day**, with a documented manual reset
   (`llm_spend.reset_breaker()` plus a RUNBOOK line), rather than re-evaluating per call. A cost
   estimate that oscillates around the threshold otherwise lets traffic through in bursts, which is
   both confusing and expensive.
4. **It is testable offline**, like every other guard here — a fake usage payload through
   `note_usage`, no network. Model on `tests/test_llm_budget.py`, including a test that a
   **mid-conversation** trip surfaces as a message rather than a truncated answer. That test is the
   one that distinguishes this from the soft guard; without it the breaker is untested where it
   matters.

### 3.7 Phase 1 effort and sequencing

| # | Item | Effort | Change vs. the `143c7c6` plan |
|---|---|---|---|
| 1.1 | **Capture usage after a completed call.** `note_usage()` in `_post`; `surface=` threaded from `run_tools`; `note_request` untouched. | 2 h | ↓ `subject` already threaded |
| 1.2 | **`server/llm_spend.py`.** Price table in config, unpriced calls recorded not guessed, soft and hard thresholds. | 1 d | ↓ reuses `subject_for`, the day-key trick, `_env_*` |
| 1.3 | **`llm_usage` table**, migration 4 on the existing ladder; hot total recomputed at startup; retention pruned from the existing housekeeping loop. | 0.5 d | ↓ ladder, `get_db`, prune hook all exist |
| 1.4 | **Per-subject and per-surface recording** on all four surfaces. | 0.25 d | ↓ was 1 d; attribution shipped |
| 1.5 | **Hard circuit breaker** in `_post` + `LLMBudgetExhaustedError` handled in all four routers. | 1 d | unchanged — genuinely new |
| 1.6 | **Per-user and account cost caps.** No longer blocked on A1. | 0.5 d | unblocked |
| 1.7 | **Model chain and per-surface model selection** (§4). | 0.5 d | ↓ env plumbing exists; needs `_env_list` |
| 1.8 | **Spend metrics and the provider cross-check** (§5). | 0.5 d | ↓ `require_admin` and an admin router exist |
| 1.9 | **Rotation runbook** written and rehearsed once (§3.8). | 4 h | unchanged — a process, not code |

**Total: ~5 days**, one developer, down from ~8 — and with no external dependency left, since A1 is
done. Roughly two of the three days saved are #86's infrastructure and one is scope that no longer
exists (the anonymous pool, the per-IP throttle).

```
0.5 (measure) ──── a week of data ────┐
                                      ▼
1.1 (capture) ─► 1.2 (accounting) ─► 1.3 (persist) ─► 1.5 (breaker) ─► FLIP TO PAID
                       │                   │
                       │                   └─► 1.4 (attribution) ─► 1.6 (caps)
                       └─► 1.8 (metrics)
1.7 (model chain) ── independent, any time
1.9 (rotation)   ── independent, must be DONE before the flip
```

**1.5 is a hard gate on the flip.** A paid key without a breaker is an unbounded liability with a
courtesy message in front of it. 1.6 is *not* a gate — the global cap in 1.2/1.5 bounds total spend
regardless of how it is attributed.

### 3.8 Secret management for the key itself

**The call-time read buys less than it looks like it does.** `llm.py:24-25` reads `os.environ` fresh
on every call, which is genuinely the right pattern for keeping the key off disk and out of import
state. But `os.environ` in a running process cannot be changed from outside that process. Editing
`.env` does nothing to a running uvicorn — `RUNBOOK.md:39-41` says nothing loads `.env` for you, and
`.env.example` now draws the same distinction explicitly between the three call-time keys and
everything `ZLCG_`-prefixed, which is read at import. **So there is no hot rotation today, and the
fresh read is not what would provide one.**

Two ways to get one, and the recommendation is the first:

**(a) Restart-based rotation. Recommended.** Create the new key at OpenRouter → put it in `.env` →
restart uvicorn → verify → revoke the old key at OpenRouter. The cost is one process restart.

That cost is already the platform's floor: `--workers 1` is not a placeholder (`RUNBOOK.md:572`),
`DEPLOYABILITY.md` B7 makes one replica an enforced constraint rather than a convention, every restart
drops all in-flight state, and the quote cache takes 3–4 minutes to repopulate (`CLAUDE.md` §2).
Zero-downtime deploy is backlog 3.7 and follows from 3.1. **So a rotation that needs a restart is
exactly as expensive as a deploy, and this app cannot do a zero-downtime deploy of anything. Do not
build key hot-reload to solve a problem the platform has anyway.**

**(b) In-process reload — a SIGHUP handler or admin endpoint that re-reads a file into `os.environ`.**
Recommended against for Phase 1. It adds a code path that *writes* a credential into process state,
which is precisely the thing the current design correctly avoids and D9 credits it for. Revisit only
alongside 3.1, when zero-downtime is actually achievable.

**Is backlog 2.12 (full secret manager, 3 d) a hard prerequisite for going paid? No — and the argument
matters, because "there is money on it now" is the intuitive answer.**

What a secret manager prevents is a leaked long-lived credential. Going paid changes the *consequence*
of a leak (money instead of quota) but not its *probability* — the key sits in the same `.env`, on the
same host, read the same way. What bounds the consequence is a cap, and there are two, at different
levels:

- **Provider-side.** *Unverified: I believe OpenRouter supports a per-key credit limit, so that a
  single key can be issued with a hard spend ceiling regardless of the account balance. Check their
  key-management documentation before relying on it.* If it exists, use it — it is the only control
  that bounds a *leaked* key, because a thief is not running your code and your app-side cap is
  irrelevant to them.
- **App-side.** §3.6's breaker, which bounds what *your own code* can spend by accident. That is the
  runaway-loop case, which is the likelier one — and §1.3 is the measurement of how large a runaway
  loop actually is here.

A secret manager bounds neither. So: **paid can go live on a documented manual rotation runbook plus a
provider-side key limit, with 2.12 deferred to its existing Phase 2 slot.** What is *not* deferrable,
and is 1.9's 4 hours:

- A written rotation procedure in `RUNBOOK.md` §1, **rehearsed once against a throwaway key** before
  the flip. An untested rotation procedure is a document, not a capability.
- A revocation step verified to actually stop traffic — create key B, deploy it, revoke key A, and
  confirm a request made with A now fails. Revocation is the only control that works after a leak, and
  the only way to know it works is to have done it.
- A written statement of where the key is and is not: `.env` on the host (mode 0600), the operator's
  password manager, and nowhere else. Explicitly: not in shell history (`set -a && source .env` puts
  no key in history; `OPENROUTER_API_KEY=sk-... uvicorn ...` does), and not in a log — `llm.py` logs
  `resp.text[:300]` on two paths (`:62`, `:68`) and an upstream error echoing an `Authorization`
  header would land there, so **grep the logs once after the flip** and confirm no `sk-or-` prefix
  appears. 0.5's new INFO line must be checked in the same pass; it logs `subject` and token counts
  and deliberately nothing else.
- A stated rotation cadence, and a rotation on any suspicion. Quarterly is defensible; the number
  matters less than that one is written.

---

## 4. Model tier and fallback once paid — 0.5 d

### 4.1 The existing chain is an *availability* fallback, not a cost or quality one

`_model_chain()` (`llm.py:86-91`) returns `[primary, fallback]` and `run_tools` walks it in exactly
one situation: `LLMModelUnavailableError`, raised on a 404 (`llm.py:60-63`), meaning the slug was
withdrawn. It is not consulted on a 429, on a budget condition, or on a bad answer. Free slugs
disappearing without notice is a real and frequent event, and this handles it — keep it.

Going paid introduces a **second, different** trigger, and conflating them is the mistake to avoid:

| Trigger | Condition | Desired behaviour |
| --- | --- | --- |
| Availability | 404, slug withdrawn | Next model in the chain. **Exists today; unchanged.** |
| Budget pressure | Approaching `ZLCG_LLM_DAILY_COST_CAP_USD` | Downgrade to a cheaper model rather than refuse — a cheaper answer beats no answer. **New.** |

### 4.2 Should a paid deployment still fall back to a `:free` slug?

**Yes for availability, but the choice of slug is constrained by a measurement already in the repo,
not by price** — and that constraint is sharp enough to be the main finding of this section.

`config.py:1727-1733` records it, and the comment survived the env-var refactor intact: nemotron
*"does so for a single trivial tool, but with this codebase's real tool sets it writes an imitation of
a call — `{"tool": "get_financial_data", ...}` as message TEXT, naming a tool that does not exist —
and loops until the round limit."* Measured on the modeling copilot's own `build_comps` prompt:
gpt-oss-20b called it once and returned a workbook; nemotron produced no tool call and no file.

Under a flat-rate free tier that is a bad answer at zero marginal cost, and the comment concludes
correctly that *"a wrong-shaped answer still beats no answer."* **Under a cost cap it inverts: a model
that cannot emit tool calls burns the full round budget — and per §1.3 that is up to 24 requests, the
maximum possible spend — and produces nothing.** It is the single most expensive failure mode
available, and the measurement that names it is already in the source.

Therefore:

- **A budget-pressure downgrade may only select a model measured to emit real tool calls against this
  repo's actual tool sets.** The gate is the measurement, not the price. Adding a cheap slug to the
  chain without running it against `build_comps` and the AI console's tools is how you ship a cost
  control that increases cost. `RUNBOOK.md:617-620` already tells the operator to re-run that smoke
  test after changing the model; this is the same requirement applied to the degraded chain.
- **The constraint is per-surface, not global.** `_narrate` calls `run_tools(messages, [], {})`
  (`analysis.py:149`) — no tools at all, one round, JSON out. A model that cannot do tool calls is
  perfectly adequate there. So a no-tools surface may downgrade further than a tool-using one, and
  that is a real per-surface decision rather than a refinement. 1.4's `surface` column is what turns
  it from a guess into a sized one.

### 4.3 Concretely

Replace the primary/fallback pair with an ordered chain, plus an optional per-surface override.
`config.py` has `_env_str`/`_env_int`/`_env_bool` but no list or float helper, so this adds
`_env_list` (comma-separated) and `_env_float` in the same shape:

```python
# server/config.py
LLM_MODEL_CHAIN = _env_list("ZLCG_LLM_MODEL_CHAIN", [LLM_MODEL, LLM_MODEL_FALLBACK])

# Per-surface override; a surface absent from this dict uses LLM_MODEL_CHAIN. The analysis
# narration surface passes NO tools (routers/analysis.py:149), so it is the one place a model
# that cannot emit tool calls is a legitimate choice -- see the gpt-oss/nemotron note above.
LLM_MODEL_CHAIN_BY_SURFACE: dict[str, list[str]] = {}

# Chain consulted when spend passes this fraction of the daily cap. Every entry must have been
# measured against this repo's real tool sets -- see docs/plans/OPENROUTER-KEY-STRATEGY.md §4.2.
LLM_BUDGET_PRESSURE_AT = 0.80
LLM_MODEL_CHAIN_DEGRADED: list[str] = []
```

`_model_chain(primary)` becomes `_model_chain(surface, degraded: bool)` and returns the list directly.
Defaulting `LLM_MODEL_CHAIN` to `[LLM_MODEL, LLM_MODEL_FALLBACK]` means a deployment that sets nothing
behaves byte-identically — which is what makes this safe to land before the flip, and it is the same
default-preserving discipline the whole `_env_*` refactor followed.

An empty `LLM_MODEL_CHAIN_DEGRADED` means "no measured cheap model yet, so refuse rather than downgrade
to something unmeasured." That is the correct default and it should stay empty until someone has
actually run a candidate through the tool sets.

### 4.4 What changes in the docs

`RUNBOOK.md` §4.2a and §9 were substantially rewritten by #86 and are accurate **about requests**. The
edits below are the ones that become wrong, or misleading, the day the flip happens:

- **`RUNBOOK.md:624` and `.env.example`'s cutover block must be qualified.** Both currently state that
  the free-to-paid cutover needs no code change (§1.6). True of the request counter, false of the
  deployment: there is no dollar ceiling. Until §3.6 lands, both should carry one sentence saying so
  and pointing here. After it lands, both should name `ZLCG_LLM_DAILY_COST_CAP_USD` as a required
  variable of the cutover, not an optional one.
- **The `LLMRateLimitError` row (`RUNBOOK.md:246`)** says *"50 req/day free tier exhausted → Wait, or
  make the one-time $10 purchase."* After 0.1 that advice is spent; after the flip a 429 on a paid
  slug means something else entirely (provider-side throughput, or a per-key limit if one was set) and
  the first thing to check is the spend figure, not the calendar.
- **The `no usable model` row (`:248`)** says to re-pick slugs *"filter for ids ending `:free` with
  `tools` in `supported_parameters`."* The `:free` filter comes off for the primary. Add §4.2's
  constraint in its place: **`tools` in `supported_parameters` is necessary and not sufficient —
  nemotron advertises it and still fails on real tool sets.** Point at the measurement.
- **The 502 / `ResourceExhausted` row (`:249`)** advises *"add credit to route to paid capacity."*
  Obsolete once credit is there; replace with the escalation path for a paid provider outage.
- **§4.2a (`:254-278`) is entirely about request quotas** and is correct as far as it goes. It needs a
  sibling — **§4.2d `COPILOT STOPPED: daily spend cap reached`** — covering the breaker: what tripped
  it, how to read `spent_today()` and `unpriced_today()`, how to reset it, and the explicit warning
  that a trip caused by `unpriced_today()` means a slug changed and the right response is to fix
  `PRICES`, not to raise the cap.
- **The Open Gaps row (`:525`)** — "OpenRouter on 50 req/day free tier … $10" — closes when 0.1 is
  done. Replace it with the spend-accounting gap while that is still open, so the table keeps
  describing reality rather than a solved problem.

---

## 5. Monitoring and alerting on spend — 0.5 d

O3 (backlog 3.4, 1 w) and `DEPLOYABILITY.md` §4 are where the metrics platform gets built. This section
specifies only what this feature must **emit**, so that when either lands there is something to scrape,
and so that in the meantime an operator can read it by hand.

### 5.1 What to expose, and where — this changed

Five numbers, from `llm_spend` and `llm_budget`:

| Number | Why |
| --- | --- |
| `spent_today()` USD | The one the breaker acts on |
| `remaining` = cap − spent | What a human wants at a glance |
| `unpriced_today()` | A non-zero value means a slug changed under you; see §3.3 |
| `llm_budget.used()` / `remaining()` | The account request counter, still meaningful against a rate limit |
| Top subjects by spend today | The per-user question, and the only one that needs an authorisation decision |

**The previous version of this plan said to put this on a new unauthenticated `GET /api/health/llm`,
reasoning by analogy with `/api/stream/health`. That analogy is dead: `stream_health` now takes
`user=Depends(get_current_user)` (`stream.py:24-26`), and every router but three is behind
`AUTHENTICATED`.** Two consequences:

- **Put it on the admin router, behind `require_admin`.** `server/routers/admin.py` already exposes
  `GET /api/admin/audit` for exactly this class of question — "what has this deployment been doing" —
  and `RUNBOOK.md`'s pre-deploy checklist already tells the operator to check it. `GET
  /api/admin/llm-spend` inherits the authorisation decision instead of re-litigating it, and per-user
  detail is then unremarkable rather than a leak.
- **Do not attach spend to `DEPLOYABILITY.md` B5's planned `/api/healthz`.** That endpoint is being
  designed to be reachable by a load-balancer probe, and B5's whole finding is that a probe hitting
  the SPA fallback returns 200 unconditionally. An endpoint that must answer an unauthenticated prober
  is the last place to publish a dollar figure.

### 5.2 What to alert on

| Alert | Threshold | Why this one |
| --- | --- | --- |
| Spend approaching the cap | 80% of `ZLCG_LLM_DAILY_COST_CAP_USD` | The last point at which a human can act before the breaker acts for them |
| Breaker tripped | any trip | It is a user-visible outage of all four AI surfaces |
| Unpriced calls | `unpriced_today() > 0` | A slug changed. Every number on the dashboard is now an underestimate — this is the alert that keeps §3.3's honesty from being merely decorative |
| Day-over-day spend step change | >3× the trailing 7-day median | Catches a runaway loop faster than an absolute cap does, because the cap is sized for a month and a loop empties it in an hour |

Until a metrics platform exists, all four are log lines at WARNING with a distinctive prefix, plus a
line in `RUNBOOK.md` §3 (Health checks) telling the operator to grep for it. That is not good, and it
should be said plainly in the RUNBOOK rather than presented as monitoring. The `llm_usage` table's
90-day retention is what makes the seventh-day median computable at all.

### 5.3 The provider cross-check

The app's own accounting is an estimate. It can drift for at least three reasons: an unpriced slug, a
price change, and any call the provider bills that the app did not record (an HTTP-layer retry, a
partial stream).

> **Unverified.** I believe OpenRouter exposes information about a key's usage and the account's credit
> balance over its API, and that per-generation cost can be looked up after the fact. **Verify against
> OpenRouter's current API documentation before implementing, and do not code against any path or
> field named from memory.** If it exists, add a once-daily reconciliation that reads the provider's
> figure for the previous UTC day and logs a divergence from the stored total beyond a stated tolerance
> (say 5%). The app-side figure remains what the breaker acts on — it is the one available
> synchronously on the request path. The provider figure is the check on it, and a persistent
> divergence means the price table is wrong. The daily job belongs in `main.py`'s
> `refresh_housekeeping` loop rather than a new scheduler.

If no such endpoint exists, the fallback is a human reading the OpenRouter dashboard weekly, written
into `RUNBOOK.md` §3 as a routine check with a place to record the figure. Say which of the two you
ended up with in the RUNBOOK — an operator needs to know whether the reconciliation is automatic.

---

## 6. When to flip the switch, and how to flip it back

### 6.1 Trigger conditions — all four, not any

1. **1.1–1.5 landed and green.** The cap must exist before the money does. Not negotiable, and the only
   one of the four that is purely internal.
2. **A demand signal, stated measurably.** Not "it feels tight." 0.5's log plus `llm_budget.used()`
   gives a daily number; the trigger is **three consecutive days on which the account-wide branch of
   `decline_reason` fires before 18:00 UTC** on the 1,000/day tier. Specifically the account branch —
   the per-user ceiling firing means 12 is too low for a tester (§1.3), which is an env var, not a
   reason to pay a provider.
3. **A committed public launch date**, if one exists, is an independent sufficient trigger — the free
   tier's 1,000/day is one shared pool, and a launch means many accounts competing for it.
4. **Budget sign-off: a stated monthly ceiling in dollars.** Not ceremony — it is the input
   `ZLCG_LLM_DAILY_COST_CAP_USD` is computed from (ceiling ÷ 30). A cap chosen without a ceiling behind
   it is a guessed number in exactly the sense rule §3.2 forbids, and it is the number that decides
   whether the copilot stops working at 3pm.

### 6.2 Is the flip itself risky? Mostly no — and here is the part that is

**The reversible part is not risky, and single-process is *why*.** Flipping is: (i) credit on the
OpenRouter account, (ii) the environment variables in `RUNBOOK.md:601-624` changed, (iii) restart. No
schema change beyond 1.3's migration, which has landed by then. No data conversion. No dual write. And
crucially, **no partial rollout to get stuck in**: with one process — and `DEPLOYABILITY.md` B7 makes
that an enforced constraint rather than a habit — there is no window where half the fleet is on a paid
model and half is not, no sticky sessions, no version skew. The thing that makes O1 a blocker for scale
makes this particular change trivially atomic.

**The irreversible part is adding credit.** An env var flips back; money on an account does not come
off on demand.

> **Unverified, and it is the one thing to check first.** I do not know whether OpenRouter routes
> `:free` slugs differently once an account holds credit — whether a `:free` request can begin drawing
> on the balance, or whether credit only affects rate limits and routing preference. I believe credit
> affects the daily rate limit; I do **not** know that it never affects billing on a `:free` slug.
> **Verify this before adding credit, because 0.1's entire "no recurring exposure" argument rests on
> it.** If it turns out `:free` can bill against a balance, 0.1 stops being free headroom and becomes
> the first increment of the flip — which changes its sequencing, not its value.

Therefore the safe order is:

```
land the breaker  →  set the cap LOW (a few dollars/day)  →  add credit
   →  observe one full day against real traffic  →  reconcile app-side vs provider-side
   →  raise the cap to the sign-off figure
```

Not: add credit, then build the cap. The low-cap day is what validates the price table against a real
invoice line, and it is the only chance to find a factor-of-ten error in `PRICES` while the factor of
ten is worth three dollars.

### 6.3 Rollback

Three levers, in ascending order of decisiveness. Know which one you need before you need it.

| Lever | Effect | When |
| --- | --- | --- |
| `ZLCG_LLM_DAILY_COST_CAP_USD=0` + restart, **or** `llm_spend.reset_breaker()` inverted to force-trip | All four AI surfaces return the explicit spend-cap message; every other panel in the terminal is untouched | Spend running away, you want it stopped this minute, the model choice is not the problem |
| Revert `ZLCG_LLM_MODEL` / `ZLCG_LLM_MODEL_CHAIN` to the `:free` slugs + restart | Back to free-tier behaviour, the request-count guard governing again | Cost is structurally too high, or the paid model is worse; the account keeps its credit and its 1,000/day |
| **Delete the key at OpenRouter** | Spend stops regardless of what this app does | Suspected leak, billing dispute, or you cannot reach the host |

The first lever works precisely because of the no-unlimited-sentinel rule (`RUNBOOK.md:621-623`): `0`
means zero dollars, so the kill switch is the same variable as the cap and there is no second mechanism
to remember under pressure.

**State the hierarchy explicitly, because it is the part people get backwards:** the provider-side
control is the only real stop. An app-side cap bounds what *your code* spends; it is completely
irrelevant to a key someone else is holding. The app-side cap stops you spending by accident; key
deletion stops spending, full stop.

Rolling back to the free tier is otherwise cheap: `llm_budget.py` was never modified, the free slugs are
still in the price table at a known `(0.0, 0.0)`, and `llm_usage` keeps accumulating rows at zero cost —
so the accounting stays correct across a flip in either direction, which is a deliberate consequence of
pricing `:free` explicitly rather than treating it as unpriced.

### 6.4 What is *not* a trigger

- **"We should have proper secret management first."** §3.8 argues no, with the reasoning. Do not let
  2.12's 3 days gate a flip that a rehearsed rotation runbook and a provider-side key limit cover.
- **"We should wait for A1."** A1 is done (#86). This objection has expired.
- **"We should wait for O3 / the deployment work."** §5 emits log lines a human can read today, and
  `DEPLOYABILITY.md` is a separate track with its own sequencing. Waiting for a metrics platform to
  observe a spend you are not yet incurring is backwards.

---

## 7. Definition of done

### Phase 0 — done when

- The OpenRouter account is on 1,000 req/day, the policy was re-verified against the provider's current
  terms on the day of purchase rather than taken from `RUNBOOK.md`, and
  `ZLCG_LLM_DAILY_REQUEST_BUDGET_PER_USER` was raised in the same change so the per-user ceiling is not
  the new binding constraint.
- Every successful OpenRouter call logs its model, subject and token counts, a missing `usage` object
  logs as `None` rather than `0`, and no message content appears in the line.
- **At least one week of that data exists** before any Phase 1 threshold is chosen.
- The full suite is green, offline, with no new network dependency in any test.

### Phase 1 — done when

- `spent_today()` reads a figure derived from real token counts and a hand-entered price table; an
  unpriced slug produces a `NULL` cost and a counted `unpriced_today()`, never an assumed rate; and a
  test asserts an unpriced call does **not** silently read as zero.
- Spend survives a restart — verified by spending, restarting, and reading the same figure back — and
  `llm_usage` was appended as migration 4, never edited (rule §3.6), with `zlcg.db` backed up before its
  first run.
- **`llm_budget.py` is byte-identical to `c3d6f7d`**, and its tests pass unchanged. That is what proves
  the request guard was not disturbed by the spend guard.
- Every OpenRouter call is attributable to a subject and a surface, and the `analysis_report` surface's
  first-requester-pays basis (§1.8) is stated in the schema comment rather than left for a reader to
  discover.
- The hard breaker aborts a conversation **already in flight**, and the user sees an explicit spend-cap
  message rather than a truncated answer that reads as finished. Tested for both the cap-exceeded and
  unpriced-slug trip conditions, offline, with at least one test that trips it mid-loop rather than
  before the first round.
- Any model in `LLM_MODEL_CHAIN_DEGRADED` has been run against `build_comps` and the AI console's full
  tool set and observed to emit real tool calls. An empty list is an acceptable, documented answer; an
  unmeasured entry is not.
- `GET /api/admin/llm-spend` returns spend, remaining, unpriced count and request count behind
  `require_admin`, and nothing about spend was attached to a probe-reachable health endpoint.
- The rotation procedure in `RUNBOOK.md` §1 has been **executed once end-to-end against a throwaway
  key**, including verifying that revoking the old key actually fails a request.
- The logs have been grepped for `sk-or-` after a deliberate upstream-error path, and it does not appear.
- `RUNBOOK.md:624` and `.env.example` no longer claim the cutover needs no code change; §4.2's four stale
  rows are corrected; §4.2d exists.
- The whole thing has been driven against the real LLM over HTTP, on the paid key, at a low cap — not
  just through the test suite. Rule §3.8: green engine tests have sat on top of a broken agent here
  before, and a spend counter that never fires in tests is exactly the shape of thing that turns out to
  be wired to nothing.
