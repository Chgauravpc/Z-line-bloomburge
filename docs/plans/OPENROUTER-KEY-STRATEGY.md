# OpenRouter key, budget and spend — the free→paid plan

Audited at `143c7c6` (2026-07-31, after #82 landed). Every claim below about the current code was
checked by reading it, and the file:line citations are from that commit. Where this document
asserts something about **OpenRouter's own API**, it says so explicitly and marks it unverified —
this repo's rule §3.2 ("a missing number is recoverable; a plausible wrong number is not") applies
to an external API surface exactly as it applies to a cell in a workbook.

**Scope.** The OpenRouter key: what it costs, who is allowed to spend it, how spend is measured,
and what has to be true before a paid key replaces the free one. Four things this document
deliberately does **not** redesign, because each is tracked in `docs/INDUSTRY-READINESS.md` with its
own effort line — they appear here only as dependencies:

| Not redesigned here | Where it lives | Why it appears below |
| --- | --- | --- |
| **A1** — router authentication | backlog 1.1, 1 d | Per-*user* caps are unenforceable until identity is mandatory. Per-user *recording* is not. |
| **A6** — general rate limiting | backlog 1.3, 2 d | Phase 0.4 is a deliberate narrow subset of it, not a replacement. |
| **O1** — single-process state | backlog 3.1, 2 w | Determines whether an in-process spend counter is acceptable. §1.3 answers: for requests yes, for money no. |
| **O3** — observability | backlog 3.4, 1 w | §5 specifies only what *this* feature needs to emit, not the platform to emit it into. |
| **D9's full secret manager** | backlog 2.12, 3 d | §3 argues it is **not** a prerequisite for going paid, and says what is. |

---

## 1. What is actually there today — checked, not assumed

### 1.1 There are four LLM-spending surfaces, not two

The commonly-repeated description of this system — "two AI surfaces, `/api/copilot` and
`/api/model/chat`" (`CLAUDE.md` §1) — is **stale**. `server/routers/analysis.py` was added since and
spends the same key from two more places:

| Surface | Entry point | Calls | Auth dependency today |
| --- | --- | --- | --- |
| AI console | `POST /api/copilot` (`copilot.py:694`) | `llm.run_tools` with 10+ tools (`copilot.py:726`) | `get_current_user_optional` |
| Modeling copilot | `POST /api/model/chat` (`model_copilot.py:1208`) | `run_tools` ×1, retried once on a blank turn (`:1246`, `:1254`) | `get_current_user_optional` |
| Stock Analyser report | **`GET /api/analysis/{ticker}`** (`analysis.py:242`) | `_narrate` → `run_tools(messages, [], {})` (`analysis.py:143`) | **none** |
| Stock Analyser follow-up | `POST /api/analysis/{ticker}/ask` (`analysis.py:266`) | `run_tools` with tools (`analysis.py:301`) | **none** |

`INDUSTRY-READINESS.md`'s A2 names only the two POSTs. **The third row is the sharpest of the four
and is not written down anywhere yet:** an unauthenticated `GET` spends money. It is universe-gated
(`analysis.py:248` rejects a ticker outside `_UNIVERSE_BY_TICKER`, which is the right gate and
prevents cache poisoning), but the universe is 1,513 tickers, the report store holds 300 entries
with a 15-minute TTL (`config.py:1750`, `1755`; `analysis_store.py:48`), and a cold hit calls the
model. A crawler walking `GET /api/analysis/{T}?capital=1&horizonMonths=1` across the universe
spends one request per uncached ticker, and the 300-entry cap guarantees eviction churn keeps most
of them cold. That is a spend path reachable with `curl` and no cookie, on a verb that caches,
prefetches and gets followed by link-checkers.

Add it to A2 in the same change as Phase 0.3. It does not need a new finding number; it needs A2 to
stop understating itself.

### 1.2 The budget counter, and what unit it is in

`server/llm_budget.py` is 54 lines: a `threading.Lock`, module globals `_day`/`_count`
(`:10-11`), a UTC-midnight rollover (`:18-26`), and `soft_limit_reached()` comparing
`remaining()` against `LLM_DAILY_SOFT_STOP_HEADROOM` (`:45-46`).

Four properties, each correct for what it was built for and each wrong for a paid key:

1. **The unit is requests, not tokens or dollars.** Against a `:free` slug that is exactly right —
   the constraint being defended is a flat 50/day account rate limit, where every request costs the
   same. Against a metered model it bounds nothing: a six-round modeling conversation carrying a
   4,000-token cap (`config.LLM_MAX_TOKENS`, `config.py:1701`) and a full tool-schema payload on
   every round costs many times a one-round `_narrate` call, and the counter records `1` for each.
2. **It counts attempts, not completions.** `note_request()` fires *before* the POST
   (`llm.py:42`) and again before the single connection retry (`llm.py:48`). A request that 404s on
   a withdrawn slug, or times out, or is refused, still increments. Correct for a rate limit — a
   rejected attempt still consumed rate — and wrong for spend, where a failed call costs nothing.
3. **It is per process, not per key.** Documented honestly at `RUNBOOK.md:235-237`, and the
   documented workaround is the tell: *"Each tester having their own key is what makes this
   workable."* That is a dev-only arrangement. There is no per-user key concept (D9,
   `INDUSTRY-READINESS.md:199-200`) and no plan for one.
4. **It does not survive a restart**, and `tests/test_llm_budget.py:65-72` asserts that on purpose,
   with the reasoning spelled out: under-counting is the safe direction because the 429 backstop
   catches it. **The reasoning holds for a rate limit and collapses for money.** There is no
   equivalent backstop on spend — OpenRouter does not 429 you for spending; it bills you. A
   crashloop resets the spend counter on every restart.

### 1.3 The guard is consulted once per question, never mid-loop

All four handlers check `soft_limit_reached()` at the top and never again
(`copilot.py:710`, `model_copilot.py:1216`, `analysis.py:128`, `analysis.py:272`). A question that
starts one request under the line proceeds to spend up to `LLM_MAX_TOOL_ROUNDS` = 6 more, which is
precisely why the headroom exists and why it is set equal to the round cap (`config.py:1709`) —
`test_llm_budget.py:40-53` encodes that invariant. The design is coherent: **the soft guard is a
courtesy to the next user, not a cap.** Nothing in `llm.py` can stop a conversation already in
flight. Under a flat-rate free slug the worst case is six wasted free requests. Under a metered
model the worst case is six expensive rounds past a cap that was supposed to hold.

### 1.4 Usage data arrives on every response and is thrown away

`_post` returns the parsed body (`llm.py:83`). The body's `usage` object is read in exactly one
place — a warning log on the blank-turn path (`llm.py:167-172`, reading `completion_tokens`) — and
discarded everywhere else. **So the system already receives, on every single call, the numbers a
token budget needs, and keeps none of them.** That is the cheapest thing on this whole plan to fix
and it is the prerequisite for sizing anything (Phase 0.5).

### 1.5 The key itself

`llm.py:24-25` reads `os.environ["OPENROUTER_API_KEY"]` at call time and `_headers()`
(`llm.py:32-38`) calls it per request. Nothing caches it, nothing writes it to disk, and
`.env.example` documents the call-time read as deliberate. D9 agrees this is the right pattern. §3
below explains why it nonetheless buys almost nothing for rotation.

### 1.6 Nothing about the LLM is configurable without a code change

`grep -c "os.environ\|os.getenv" server/config.py` returns **0**. Every LLM tunable is a Python
literal: `LLM_MODEL` (`config.py:1699`), `LLM_MODEL_FALLBACK` (`:1700`),
`LLM_DAILY_REQUEST_BUDGET = 50` (`:1708`). So the entire free→paid transition — new model slugs, a
different daily budget — is currently a source edit, a commit and a deploy. That is fine while the
only operator is the author; it is the wrong shape for an operational knob you may need to turn at
02:00 because spend is running away.

The convention is deliberate and should be preserved where it applies: the comment at
`config.py:1747-1748` states that feature gates are *"a Python constant, not an env var, checked at
router-registration time."* Phase 0.2 keeps the gates as constants and moves only the tunables.

### 1.7 There is no middleware, and no rate limiting of any kind

`server/main.py:374-392` registers nineteen routers and nothing else — no `add_middleware`, no
`@app.middleware`. A6 says so (`INDUSTRY-READINESS.md:93-97`) and it is still true. Every
`*RATE_LIMIT*` constant in `config.py` governs *outbound* calls to Yahoo, FERC and EIA.

### 1.8 Embeddings are not on this key

`server/embeddings.py:21-24` reads `EMBEDDINGS_API_KEY` (or `OPENAI_API_KEY`) and posts to
`config.EMBEDDINGS_API_URL` = Voyage AI (`config.py:1732`). It is a separate provider, a separate
key, and a separate free grant. **Nothing in this document applies to it** — worth stating, because
"the LLM key" is ambiguous in conversation and the two are metered on completely different terms.

---

## 2. Phase 0 — cheap wins on the free key, before launch

Everything here is safe to do today, needs no auth work, and none of it is wasted if the paid
switch never happens.

### 0.1 Make the $10 purchase now — 15 minutes, $10

`RUNBOOK.md:213`, `:231` and `.env.example` all already record the policy: a one-time $10 purchase
raises a `:free` account from 50 to 1,000 requests/day, permanently, regardless of whether the $10
is ever spent. `RUNBOOK.md:437` lists it in Open Gaps with an effort column of literally "$10".

**Do it now rather than at launch, for three reasons that are not "we might need it":**

- It is a fixed, bounded, one-time cost with **no recurring spend exposure while every configured
  slug ends in `:free`** — the code requests `LLM_MODEL` and `LLM_MODEL_FALLBACK` and nothing else
  (`llm.py:86-91`), both `:free` today. Credit sitting unspent on the account is not a risk surface;
  it is prepaid headroom.
- **It unblocks Phase 1's own testing.** You cannot exercise a cost-accounting module against a
  flat-rate free slug — there is no cost to account for. Having credit on the account is what lets
  you make a handful of deliberate paid-slug calls and check the accounting against the provider's
  own figure before any real traffic depends on it.
- 20× headroom converts the free tier from "exhausts during a normal test afternoon" into something
  a small beta can actually run on, which changes the *when* in §6's decision framework.

**Verify before paying:** that OpenRouter still applies the 50→1,000 policy at the same price. This
is a provider policy, not an API, and it can change without notice. Read their limits page; do not
take this document's word for a number it inherited from `RUNBOOK.md`.

**Note the consequence:** the moment the account is at 1,000/day, `LLM_DAILY_REQUEST_BUDGET = 50`
becomes the binding constraint rather than OpenRouter, and it is a source literal. Which is 0.2.

### 0.2 Move the LLM tunables to the environment, defaults unchanged — 3 h

`server/config.py`. Introduce the first `os.environ` reads in the file, narrowly:

```python
# server/config.py -- near the top, above the LLM block
def _env_str(name: str, default: str) -> str:
    v = os.environ.get(name)
    return v.strip() if v and v.strip() else default

def _env_int(name: str, default: int) -> int:
    """A malformed value is a misconfiguration, not a reason to run on a silent default --
    raise at import so uvicorn refuses to start rather than quietly billing at 50/day."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return int(raw)          # deliberately unguarded: ValueError at import is the point
```

Three settings move, and only three:

| Constant | New env var | Default |
| --- | --- | --- |
| `LLM_MODEL` (`config.py:1699`) | `LLM_MODEL` | `"openai/gpt-oss-20b:free"` |
| `LLM_MODEL_FALLBACK` (`:1700`) | `LLM_MODEL_FALLBACK` | `"nvidia/nemotron-3-super-120b-a12b:free"` |
| `LLM_DAILY_REQUEST_BUDGET` (`:1708`) | `LLM_DAILY_REQUEST_BUDGET` | `50` |

Four things that are easy to get wrong here:

- **`LLM_ENABLED` and `ANALYSIS_ENABLED` stay constants.** They are router-registration-time feature
  gates and `config.py:1747-1748` says so explicitly. A gate that can be flipped from the
  environment is a gate whose state nobody can read off the source.
- **`LLM_DAILY_SOFT_STOP_HEADROOM` stays derived.** It is `= LLM_MAX_TOOL_ROUNDS` today
  (`config.py:1709`) and that identity is the whole content of
  `test_llm_budget.py:test_soft_limit_leaves_headroom_for_one_full_tool_loop`. Give it its own env
  var and the two drift, the test still passes, and the copilot starts loops it cannot finish.
- **`.env` is not auto-loaded** (`RUNBOOK.md:41-42`, and it has its own memory entry). An
  env-configurable budget that nobody sourced is a budget silently at its default, and the failure
  is invisible. So: **log the effective LLM configuration once at startup** — model chain, daily
  budget, and whether each came from the environment or the default. One INFO line in
  `server/main.py`'s startup. This is the only thing that makes an env-driven config debuggable.
- Update `.env.example` and `RUNBOOK.md` §1's Environment table in the same commit. The table
  currently lists four variables; it becomes seven.

### 0.3 Close the GET-spends-money path — 4 h

`GET /api/analysis/{ticker}` (`analysis.py:242`) reaches `_narrate` on a cache miss. Three options
were considered; take the third.

- *Require a session on the analysis router.* Wrong shape — it is a data surface that works
  logged-out today, and A1 (backlog 1.1) is where that decision belongs, not here.
- *Gate `_narrate` on a resolved user.* Silently degrades the report for every anonymous visitor,
  which is `withFallback` in a new costume (rule §3.3) — a report with `narrative: null` and a
  reduced `ai_confidence` looks like thin data rather than a policy refusal.
- **Take the throttle in 0.4 and apply it to this route too**, and separately make the refusal
  visible. When the throttle declines, `_build_report` should still return the full
  server-computed report — every quant figure, every ratio — with `narrative: null` and the
  existing `_ai_confidence` degradation path (`analysis.py:155-178`), which *already* has a
  "AI narrative unavailable this request" reason string for exactly this case. That machinery
  exists; it just needs to be reachable from a throttle decision rather than only from an LLM
  failure.

Also in this change: add `user=Depends(get_current_user_optional)` to both analysis routes. It reads
nothing yet — the same shape P1-c used for the two copilots (`CLAUDE.md` §8), where the dependency
landed one PR before the consumer. Without it, Phase 1.4 cannot attribute half the surfaces.

### 0.4 A per-IP throttle in front of the four LLM routes only — 1 d

**Explicitly a subset of backlog 1.3** (per-IP and per-account rate limiting, 2 d, A6/D8). Do not
build the general middleware here. Build the narrowest thing that stops one runaway loop from
draining a shared quota, and delete it when 1.3 lands — or, better, shape it so 1.3 absorbs it.

Placement: a dependency on the four routes, not app-wide middleware. App-wide is 1.3's job and
touching every route is how a small change becomes a two-day change.

**Rule §3.7 applies directly.** A client IP is user-controlled input, so the tracking structure must
be bounded or it is `cache.py`'s unbounded-key leak by another name. Do not write a new dict —
`server/analysis_store.py:20-46` already contains `KeyedTTLStore`, bounded, TTL'd, oldest-first
eviction, with a docstring that argues this exact point about user-supplied keys. Reuse it:

```python
# server/llm_throttle.py
from server.analysis_store import KeyedTTLStore

_hits = KeyedTTLStore(ttl=config.LLM_THROTTLE_WINDOW_SEC,
                      max_entries=config.LLM_THROTTLE_MAX_TRACKED_IPS)

def check(client_ip: str) -> bool:
    """True if this caller may spend a request. Eviction under pressure FORGETS a caller,
    which lets a few extra requests through -- the same safe direction llm_budget already
    takes (test_llm_budget.py:65-72). Erring the other way would throttle a legitimate user
    because an unrelated flood filled the table."""
```

Sizing: pick the window and cap from the measurement 0.5 produces, not from a guess — rule §3.4 is
about timeouts but the discipline is identical. A defensible starting point pending that data:
6 requests per 60 s per IP, which is one full tool loop, with the honest note that a user asking two
questions in a minute will hit it. State the number's basis in the config comment.

**Two caveats that must be written down, not discovered:**

- Behind any reverse proxy, `request.client.host` is the proxy and every caller shares one bucket.
  That needs `uvicorn --proxy-headers` plus `--forwarded-allow-ips` set to the proxy's address.
  Trusting `X-Forwarded-For` unconditionally makes the throttle bypassable with a header — which is
  worse than no throttle, because it reads as protection. `RUNBOOK.md` §9's recipe must gain the
  flags in the same change.
- A throttle keyed on IP is not a per-user cap and must not be described as one anywhere. It stops
  a loop; it does not allocate a share. Per-user allocation is 1.4 and depends on A1.

### 0.5 Record what a question actually costs — 4 h

`_post` already has the response body containing `usage`. Log it on every call, at INFO, one line:

```python
# server/llm.py, in _post, after the body parses clean
usage = (body.get("usage") or {}) if isinstance(body, dict) else {}
log.info("openrouter ok: model=%s prompt_tokens=%s completion_tokens=%s",
         payload.get("model"), usage.get("prompt_tokens"), usage.get("completion_tokens"))
```

Trivial to write and it is the input to every number in Phase 1: the per-question token
distribution by surface, the ratio between a `_narrate` call and a six-round modeling conversation,
and therefore the only non-guessed basis for `LLM_DAILY_COST_CAP_USD` and 0.4's throttle window.
**Run it for at least a week of representative use before sizing anything in Phase 1.** Setting a
spend cap from an assumed token count is the same mistake as the 45s timeout over a 60–70s sweep
(`CLAUDE.md` §3.4) — a number above a guess instead of above a measurement.

### Phase 0 effort and sequencing

| # | Item | Addresses | Effort |
|---|---|---|---|
| 0.1 | **One-time $10 OpenRouter purchase.** 50 → 1,000 req/day, permanent, no recurring exposure while every slug is `:free`. Verify the policy still stands before paying. | RUNBOOK §8 gap | 15 m + $10 |
| 0.2 | **`LLM_MODEL`, `LLM_MODEL_FALLBACK`, `LLM_DAILY_REQUEST_BUDGET` from the environment**, defaults identical to today's literals; gates stay constants; effective config logged at startup. | — | 3 h |
| 0.3 | **Close the unauthenticated GET spend path** on `/api/analysis/{ticker}`; add the optional user dependency to both analysis routes; extend A2 to name them. | A2 | 4 h |
| 0.4 | **Per-IP throttle on the four LLM routes**, on a bounded store, with the proxy-header caveat documented. Narrow subset of 1.3. | A2, A6 | 1 d |
| 0.5 | **Log token usage on every call.** The measurement everything in Phase 1 is sized from. | O3 (feeds) | 4 h |

Order: **0.5 first** (it is the measurement, and a week of data has to accumulate while the rest is
built), then 0.2, then 0.4, then 0.3 (which consumes 0.4's throttle). 0.1 is independent — do it the
day this plan is accepted.

---

## 3. Phase 1 — the budget model that must exist before a paid key does

### 3.1 The shape of the problem

A request-count cap does not bound spend. Everything else follows from that sentence. The counter in
`llm_budget.py` is not extended — it is **kept**, unchanged, because a rate limit is still a real
constraint on a paid account and requests-per-day is the correct unit for it. A second module
accounts for money in the unit money comes in.

Two units, two hooks, two thresholds, in one place each:

| | Rate guard (exists) | Spend guard (new) |
| --- | --- | --- |
| Unit | requests | tokens → USD |
| Hook | `note_request()` **before** the POST (`llm.py:42,48`) | `note_usage()` **after** a 200 with a parsed body |
| Counts | attempts, including failures | completed calls only |
| Threshold | `soft_limit_reached()`, checked once per question | soft (decline new) **and** hard (abort mid-loop) |
| Persistence | process memory, resets on restart, deliberately | SQLite, survives restart, necessarily |

### 3.2 Capture usage at the right hook point — 3 h

Leave `note_request()` exactly where it is. Add, in `_post`, after the body parses clean and before
the return (`llm.py:70-83`):

```python
llm_spend.note_usage(model=payload.get("model"), usage=body.get("usage"))
```

The 404 / 429 / non-200 paths return before this, which is correct: a withdrawn slug and a rate
rejection cost nothing. The recursive transient-502 retry (`llm.py:79-81`) reaches it through the
inner call, so both attempts are accounted separately — also correct, because both were billed if
both reached a provider.

**Surface attribution.** `_post` does not know which router called it. Rather than thread a
parameter through `run_tools` (which four call sites and every test would have to change), pass it
as an optional keyword defaulting to `None` and set it from `run_tools`' own new `surface=` argument.
A `NULL` surface is a legitimate, readable state — it means "an older call site" — not a value to
invent.

### 3.3 `server/llm_spend.py` — the accounting module — 1.5 d

A new module, not an extension of `llm_budget`. The rate guard is small, correct and covered by
seven tests; leaving it untouched is what keeps the free-tier behaviour provably unchanged.

```python
# server/llm_spend.py
"""Cost accounting for OpenRouter calls, in dollars rather than requests.

Separate from llm_budget on purpose: that module guards a REQUEST-RATE limit and counts
attempts before they are made. This one guards SPEND and counts only calls that completed,
because a 404 on a withdrawn slug is billed at nothing. Merging them would force one of the
two to use the wrong hook point.
"""

# Model slug -> (USD per 1M prompt tokens, USD per 1M completion tokens).
# Hand-entered from the model's pricing page, one line per slug this deployment can reach.
# A `:free` slug is priced at (0.0, 0.0) EXPLICITLY -- that is a known price of zero, which
# is a different fact from "no price on file", and the two must not collapse.
PRICES: dict[str, tuple[float, float]] = { ... }   # config.LLM_MODEL_PRICES

def note_usage(model: str, usage: dict | None, *, surface: str | None = None,
               user_id: int | None = None, reported_cost: float | None = None) -> None: ...

def spent_today() -> float:
    """USD across calls we could price. NOT a total -- read it with unpriced_today()."""

def unpriced_today() -> int:
    """Completed calls today whose slug had no entry in PRICES. An unknown cost is not a
    zero cost; this is the number that keeps spent_today() from reading as a full total."""

def soft_limit_reached() -> bool: ...   # decline NEW questions
def hard_limit_reached() -> bool: ...   # abort a question already in flight
def trip_reason() -> str | None: ...
```

**The no-fabrication rule, transposed to money.** If a slug has no entry in `PRICES`, do **not**
apply a default rate, an average, or the price of a similar model. Record the tokens, increment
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
fetch, and a price change is a deploy-time event, not a runtime one.

> **Unverified, and must be checked against OpenRouter's current API documentation before any code
> depends on it.** I believe, but have not verified in this environment, that (a) OpenRouter's models
> listing returns per-model pricing, (b) a chat-completions request can opt into having cost
> returned alongside token usage in the response, and (c) there is a per-generation lookup that
> returns a completed call's cost. **Do not code against any endpoint path, query parameter or
> response field named from memory — mine or anyone's.** Read the current docs, confirm the shape,
> then wire it. The design above deliberately does not depend on any of the three: if
> provider-reported cost turns out to be available, pass it as `reported_cost=`, prefer it over the
> table, and store `cost_source='provider'`. A divergence between the two beyond a tolerance is a
> WARNING log line and a monitoring signal — never a silent overwrite of one by the other.

### 3.4 Persistence: SQLite, not a process global — 1 d

**Cross-reference to O1.** `INDUSTRY-READINESS.md:204-210` lists `llm_budget.py:11` among the
process-local state that makes this app single-process by construction, and backlog 3.1 (2 w) is
where that gets moved. So: is an in-process spend counter *consistent* with the current
architecture? For the request counter, yes — and `test_llm_budget.py:65-72` argues the restart-reset
is affirmatively safe, because under-counting a rate limit is caught by the 429 backstop.

**That argument does not transfer, and the reason is specific: there is no backstop on money.**
OpenRouter does not refuse a request because you have spent a lot today; it bills you. A deploy
loop, a crash, or an operator restarting to pick up a config change zeroes the spend counter every
time — and the failure is silent and unbounded, which is the exact opposite of the request
counter's failure, which is bounded by the provider.

So spend persists, in `zlcg.db`, behind the `PRAGMA user_version` ladder that P1-a already built
(`CLAUDE.md` §8). This is a **narrower** change than O1's — it does not move shared state out of
process, it just makes one counter durable — and it stays entirely compatible with 3.1 landing
later, because a table is easier to move to Postgres than a module global.

```sql
-- server/db.py, migration N. Rule §3.6: append, never edit a shipped migration.
CREATE TABLE llm_usage (
    id                INTEGER PRIMARY KEY,
    ts                TEXT    NOT NULL,   -- ISO8601 UTC, full timestamp
    day               TEXT    NOT NULL,   -- YYYY-MM-DD UTC; the budget key
    user_id           INTEGER,            -- NULL = anonymous. No FK: a deleted user must not
                                          -- delete the spend record of what they spent.
    surface           TEXT,               -- 'copilot'|'model'|'analysis_report'|'analysis_ask'|NULL
    model             TEXT    NOT NULL,
    prompt_tokens     INTEGER,
    completion_tokens INTEGER,
    cost_usd          REAL,               -- NULL = unpriced. NEVER 0.0 as a stand-in for unknown;
                                          -- 0.0 is the real, known price of a :free slug.
    cost_source       TEXT                -- 'provider' | 'table' | NULL
);
CREATE INDEX llm_usage_day      ON llm_usage(day);
CREATE INDEX llm_usage_day_user ON llm_usage(day, user_id);
```

Append-only, so the same table is the spend audit trail §5 needs and the attribution source 3.5
needs — one write path, three consumers. Volume is at most 7 rows per question (6 rounds plus a
retry); a busy day is thousands of rows, which SQLite does not notice.

**Keep a hot in-process running total** so the breaker check on the request path is not a `SELECT`
per call, and **recompute it from the table at startup** for the current UTC day. That one line is
what makes restart-forgetting go away; the table is what makes it recoverable.

Retention: state one. Ninety days of `llm_usage` is a few hundred thousand rows and answers every
question anyone will ask of it; a `DELETE WHERE day < ?` on startup is sufficient and needs no
scheduler.

### 3.5 Per-user attribution and caps — 1 d recording, +0.5 d caps after A1

Split deliberately, because the two halves have different dependencies:

**Recording lands now.** `get_current_user_optional` is already wired into `copilot.py:694` and
`model_copilot.py:1208`; Phase 0.3 adds it to the two analysis routes. Thread the resolved user id
into `run_tools` alongside `surface=`, and `user_id` populates for anyone signed in. A `NULL` is an
honest anonymous, not a gap.

**Caps land after A1** (backlog 1.1, 1 d). Until every router requires a session, a per-user cap is
evaded by logging out — the user becomes anonymous and joins the shared pool. Building the cap
before A1 produces a control that reads as enforcement and is not, which is worse than an absent
control. So the cap is written but its per-user branch is dead until A1 lands; say so in the config
comment, and do not claim A2 is closed until it is.

Three caps, checked in this order, from `config`:

| Constant | Meaning | Sized from |
| --- | --- | --- |
| `LLM_USER_DAILY_COST_CAP_USD` | Per signed-in account | Monthly ceiling ÷ 30 ÷ expected daily actives |
| `LLM_ANON_DAILY_COST_CAP_USD` | **One shared bucket for all anonymous traffic** | A small fraction of the global cap |
| `LLM_DAILY_COST_CAP_USD` | Global, the backstop | Monthly budget sign-off ÷ 30 |

The middle row is the actual answer to A2. Today, "one anonymous script drains every user's quota"
is true because there is one pool. Giving anonymous traffic its own bounded allowance means the
script exhausts the anonymous allowance and signed-in users are untouched — which is a product
decision as much as a security one, and it should be stated in the UI copy when the anonymous
bucket is empty ("sign in to continue asking"), not disguised as an outage.

### 3.6 The hard circuit breaker — 1 d

Independent of `soft_limit_reached()`, in a different place, with different semantics.

The soft guard stays where it is: top of the four handlers, declines a **new** question, returns the
existing in-band `BUSY` message. The hard breaker goes in `llm.py:_post`, before the POST, and
raises:

```python
# server/llm.py, first line of _post
if llm_spend.hard_limit_reached():
    raise LLMBudgetExhaustedError(llm_spend.trip_reason())
```

Four properties it must have:

1. **It aborts a conversation already in flight.** That is the whole reason it is not the soft
   guard. Six rounds past a cap is the failure being prevented.
2. **The abort is visible.** Each of the four handlers catches `LLMBudgetExhaustedError` exactly the
   way it already catches `LLMRateLimitError` (`copilot.py:727`, `model_copilot.py:1255`,
   `analysis.py:144`, `:302`) and returns an explicit message naming the cause. A partial answer
   returned as if complete is rule §3.3's failure — the interface asserting a state that is not
   true — and in a copilot that means a half-finished analysis read as a finished one.
3. **It trips once and stays tripped for the UTC day**, with a documented manual reset (a function
   `llm_spend.reset_breaker()` plus a RUNBOOK line), rather than re-evaluating per call. A cost
   estimate that oscillates around the threshold otherwise lets traffic through in bursts, which is
   both confusing and expensive.
4. **It is testable offline**, like every other guard here — a fake usage payload through
   `note_usage`, no network. Model on `tests/test_llm_budget.py`, including a test that a
   mid-conversation trip surfaces as a message rather than a truncated answer.

### 3.7 Phase 1 effort and sequencing

| # | Item | Addresses | Effort |
|---|---|---|---|
| 1.1 | **Capture usage after a completed call.** `note_usage()` in `_post`; `surface=` threaded from `run_tools`; `note_request()` untouched. | A2 | 3 h |
| 1.2 | **`server/llm_spend.py`.** Price table in config, unpriced calls recorded not guessed, soft and hard thresholds. | A2 | 1.5 d |
| 1.3 | **`llm_usage` table** behind the existing migration ladder, hot total recomputed at startup, 90-day retention. | A2, O1 (consistent with) | 1 d |
| 1.4 | **Per-user recording** on all four surfaces. | A2 | 1 d |
| 1.5 | **Hard circuit breaker** in `_post` + `LLMBudgetExhaustedError` handled in all four routers. | A2 | 1 d |
| 1.6 | **Per-user and anonymous-pool caps.** *Blocked on A1 / backlog 1.1.* | A2, A1 | 0.5 d |
| 1.7 | **Model chain and per-surface model selection** (§4). | — | 1 d |
| 1.8 | **Spend metrics, alert thresholds and the provider cross-check** (§5). | O3 (consumes) | 1 d |
| 1.9 | **Rotation runbook** written and rehearsed once (§3.8). | D9 | 4 h |

**Total: ~8 days**, one developer, excluding the A1 dependency.

Sequencing, and what genuinely blocks what:

```
0.5 (measure) ──── a week of data ────┐
                                      ▼
1.1 (capture) ─► 1.2 (accounting) ─► 1.3 (persist) ─► 1.5 (breaker) ─► FLIP TO PAID
                       │                   │
                       │                   └─► 1.4 (attribution) ─► [A1] ─► 1.6 (caps)
                       └─► 1.8 (metrics)
1.7 (model chain) ── independent, any time after 0.2
1.9 (rotation)   ── independent, must be DONE before the flip
```

**1.5 is a hard gate on the flip.** A paid key without a breaker is an unbounded liability with a
courtesy message in front of it. 1.6 is *not* a gate — the global cap in 1.2/1.5 bounds total spend
whether or not it can be attributed, and waiting for A1 to go paid inverts the priority.

### 3.8 Secret management for the key itself

**The call-time read buys less than it looks like it does.** `llm.py:24-25` reads `os.environ` fresh
on every call, which is genuinely the right pattern for keeping the key off disk and out of import
state. But `os.environ` in a running process cannot be changed from outside that process. Editing
`.env` does nothing to a running uvicorn — `RUNBOOK.md:41-42` already says nothing loads `.env` for
you. **So there is no hot rotation today, and the fresh read is not what would provide one.**

Two ways to get one, and the recommendation is the first:

**(a) Restart-based rotation. Recommended.** Create the new key at OpenRouter → put it in `.env` →
restart uvicorn → verify → revoke the old key at OpenRouter. The cost is one process restart.

That cost is already the platform's floor: O1 means one uvicorn process, `--workers 1` is not a
placeholder (`RUNBOOK.md:480`), every restart drops all in-flight state, and the quote cache takes
3–4 minutes to repopulate (`CLAUDE.md` §2). Zero-downtime deploy is backlog 3.7 and follows from
3.1. **So a rotation that needs a restart is exactly as expensive as a deploy, and this app cannot
do a zero-downtime deploy of anything. Do not build key hot-reload to solve a problem the platform
has anyway** — you would ship a bespoke mechanism whose only benefit is unavailable until 3.1 makes
it moot.

**(b) In-process reload — a SIGHUP handler or admin endpoint that re-reads a file into
`os.environ`.** Recommended against for Phase 1. It adds a code path that *writes* a credential into
process state, which is precisely the thing the current design correctly avoids and D9 credits it
for. Revisit only alongside 3.1, when zero-downtime is actually achievable and the mechanism buys
something.

**Is backlog 2.12 (full secret manager, 3 d) a hard prerequisite for going paid? No — and the
argument matters, because "there is money on it now" is the intuitive answer.**

What a secret manager prevents is a leaked long-lived credential. Going paid changes the
*consequence* of a leak (money instead of quota) but not its *probability* — the key sits in the
same `.env`, on the same host, read the same way. What bounds the consequence is a cap, and there
are two, at different levels:

- **Provider-side.** *Unverified: I believe OpenRouter supports a per-key credit limit, so that a
  single key can be issued with a hard spend ceiling regardless of the account balance. Check their
  key-management documentation before relying on it.* If it exists, use it — it is the only control
  that bounds a *leaked* key, because a thief is not running your code and your app-side cap is
  irrelevant to them.
- **App-side.** §3.6's breaker, which bounds what *your own code* can spend by accident. That is the
  runaway-loop case, which is the likelier one.

A secret manager bounds neither. So: **paid can go live on a documented manual rotation runbook plus
a provider-side key limit, with 2.12 deferred to its existing Phase 2 slot.** What is *not*
deferrable, and is 1.9's 4 hours:

- A written rotation procedure in `RUNBOOK.md` §1, **rehearsed once against a throwaway key** before
  the flip. An untested rotation procedure is a document, not a capability.
- A revocation step that is verified to actually stop traffic — create key B, deploy it, revoke key
  A, and confirm a request made with A now fails. Revocation is the only control that works after a
  leak, and the only way to know it works is to have done it.
- A written statement of where the key is and is not: `.env` on the host (mode 0600), the operator's
  password manager, and nowhere else. Explicitly: not in shell history (`set -a && source .env` puts
  no key in history; `OPENROUTER_API_KEY=sk-... uvicorn ...` does), not in a log — `llm.py` logs
  `resp.text[:300]` on several paths (`:62`, `:68`) and an upstream error echoing an
  `Authorization` header would land in the log, so **grep the logs once after the flip** and confirm
  no `sk-or-` prefix appears.
- A stated rotation cadence, and a rotation on any suspicion. Quarterly is defensible; the number
  matters less than that one is written.

---

## 4. Model tier and fallback once paid — 1 d

### 4.1 The existing chain is an *availability* fallback, not a cost or quality one

`_model_chain()` (`llm.py:86-91`) returns `[primary, fallback]` and `run_tools` walks it in exactly
one situation: `LLMModelUnavailableError`, raised on a 404 (`llm.py:60-63`), meaning the slug was
withdrawn. It is not consulted on a 429, on a budget condition, or on a bad answer. Free slugs
disappearing without notice is a real and frequent event, and this handles it — keep it.

Going paid introduces a **second, different** trigger, and conflating them is the mistake to avoid:

| Trigger | Condition | Desired behaviour |
| --- | --- | --- |
| Availability | 404, slug withdrawn | Next model in the chain. **Exists today; unchanged.** |
| Budget pressure | Approaching `LLM_DAILY_COST_CAP_USD` | Downgrade to a cheaper model rather than refuse — a cheaper answer beats no answer. **New.** |

### 4.2 Should a paid deployment still fall back to a `:free` slug?

**Yes for availability, but the choice of slug is constrained by a measurement already in the repo,
not by price** — and that constraint is sharp enough to be the main finding of this section.

`config.py:1692-1698` records it: nemotron *"does so for a single trivial tool, but with this
codebase's real tool sets it writes an imitation of a call — `{"tool": "get_financial_data", ...}`
as message TEXT, naming a tool that does not exist — and loops until the round limit."* Measured on
the modeling copilot's own `build_comps` prompt: gpt-oss-20b returned a workbook; nemotron produced
no tool call and no file.

Under a flat-rate free tier that is a bad answer at zero marginal cost, and the comment concludes
correctly that *"a wrong-shaped answer still beats no answer."* **Under a cost cap it inverts: a
model that cannot emit tool calls burns the full six rounds — the maximum possible spend — and
produces nothing.** It is the single most expensive failure mode available.

Therefore:

- **A budget-pressure downgrade may only select a model measured to emit real tool calls against
  this repo's actual tool sets.** The gate is the measurement, not the price. Adding a cheap slug to
  the chain without running it against `build_comps` and the AI console's ten tools is how you ship
  a cost control that increases cost.
- **The constraint is per-surface, not global.** `_narrate` calls `run_tools(messages, [], {})`
  (`analysis.py:143`) — no tools at all, one round, JSON out. A model that cannot do tool calls is
  perfectly adequate there. So a no-tools surface may downgrade further than a tool-using one, and
  that is a real per-surface decision rather than a refinement.

### 4.3 Concretely

Replace the primary/fallback pair with an ordered chain, plus an optional per-surface override:

```python
# server/config.py
LLM_MODEL_CHAIN = _env_list("LLM_MODEL_CHAIN", [LLM_MODEL, LLM_MODEL_FALLBACK])

# Per-surface override; a surface absent from this dict uses LLM_MODEL_CHAIN. The analysis
# narration surface passes NO tools (routers/analysis.py:143), so it is the one place a model
# that cannot emit tool calls is a legitimate choice -- see config.py's gpt-oss/nemotron note.
LLM_MODEL_CHAIN_BY_SURFACE: dict[str, list[str]] = {}

# Chain consulted when spend passes this fraction of the daily cap. Every entry must have been
# measured against this repo's real tool sets -- see docs/plans/OPENROUTER-KEY-STRATEGY.md §4.2.
LLM_BUDGET_PRESSURE_AT = 0.80
LLM_MODEL_CHAIN_DEGRADED: list[str] = []
```

`_model_chain(primary)` becomes `_model_chain(surface, degraded: bool)` and returns the list
directly. Defaulting `LLM_MODEL_CHAIN` to `[LLM_MODEL, LLM_MODEL_FALLBACK]` means a deployment that
sets nothing behaves byte-identically — which is what makes this safe to land before the flip.

An empty `LLM_MODEL_CHAIN_DEGRADED` means "no measured cheap model yet, so refuse rather than
downgrade to something unmeasured." That is the correct default and it should stay empty until
someone has actually run a candidate through the tool sets.

### 4.4 What changes in `RUNBOOK.md` §4.2

Four edits, all of which become wrong the day the flip happens:

- The `LLMRateLimitError` row (`:213`) says *"50 req/day free tier exhausted → Wait, or make the
  one-time $10 purchase."* After 0.1 that advice is spent; after the flip a 429 on a paid slug means
  something else entirely (provider-side throughput, or a per-key limit if one was set) and the
  first thing to check is the spend dashboard, not the calendar.
- The `no usable model` row (`:215`) says to re-pick slugs *"filter for ids ending `:free` with
  `tools` in `supported_parameters`."* The `:free` filter comes off for the primary. Add the §4.2
  constraint in its place: **`tools` in `supported_parameters` is necessary and not sufficient —
  nemotron advertises it and still fails on real tool sets.** Point at the measurement.
- The 502 / `ResourceExhausted` row (`:216`) advises *"add credit to route to paid capacity."*
  Obsolete once credit is there; replace with the escalation path for a paid provider outage.
- §4.2a's whole framing (`:221-237`) is about a request count. It needs a sibling — **§4.2d
  `COPILOT STOPPED: daily spend cap reached`** — covering the breaker: what tripped it, how to read
  `spent_today()` and `unpriced_today()`, how to reset it, and the explicit warning that a trip
  caused by `unpriced_today()` means a slug changed and the right response is to fix `PRICES`, not
  to raise the cap.

---

## 5. Monitoring and alerting on spend — 1 d

O3 (backlog 3.4, 1 w) is where the metrics platform gets built. This section specifies only what
this feature must **emit**, so that when 3.4 lands there is something to scrape, and so that in the
meantime an operator can read it by hand.

### 5.1 What to expose

Four numbers, from `llm_spend`, aggregate only:

| Number | Why |
| --- | --- |
| `spent_today()` USD | The one the breaker acts on |
| `remaining` = cap − spent | What a human wants at a glance |
| `unpriced_today()` | A non-zero value means a slug changed under you; see §3.3 |
| `llm_budget.used()` / `remaining()` | The existing request counter, still meaningful against a rate limit |

Cheapest home today: a new `GET /api/health/llm`. Do **not** bolt it onto
`/api/stream/health` (`stream.py:23-25`) — that route is quote-feed health, it is polled by the
frontend, and mixing spend into it makes an unauthenticated endpoint that reports money.

**Return aggregates only, never per-user detail, and never anything derived from the key.** If the
endpoint is left unauthenticated (consistent with `/api/stream/health` today), aggregate daily spend
is a mild information leak and an acceptable one; a per-user breakdown is not. Per-user figures go
behind `get_current_user` and show only the caller's own.

### 5.2 What to alert on

| Alert | Threshold | Why this one |
| --- | --- | --- |
| Spend approaching the cap | 80% of `LLM_DAILY_COST_CAP_USD` | The last point at which a human can act before the breaker acts for them |
| Breaker tripped | any trip | It is a user-visible outage of all four AI surfaces |
| Unpriced calls | `unpriced_today() > 0` | A slug changed. Every number on the dashboard is now an underestimate — this is the alert that keeps §3.3's honesty from being merely decorative |
| Day-over-day spend step change | >3× the trailing 7-day median | Catches a runaway loop faster than an absolute cap does, because the cap is sized for a month and a loop empties it in an hour |

Until 3.4 exists, all four are log lines at WARNING with a distinctive prefix, plus a line in
`RUNBOOK.md` §3 (Health checks) telling the operator to grep for it. That is not good, and it should
be said plainly in the RUNBOOK rather than presented as monitoring.

### 5.3 The provider cross-check

The app's own accounting is an estimate. It can drift for at least three reasons: an unpriced slug,
a price change, and any call the provider bills that the app did not record (a retry at the HTTP
layer, a partial stream).

> **Unverified.** I believe OpenRouter exposes information about a key's usage and the account's
> credit balance over its API, and that per-generation cost can be looked up after the fact.
> **Verify against OpenRouter's current API documentation before implementing, and do not code
> against any path or field named from memory.** If it exists, add a once-daily reconciliation that
> reads the provider's figure for the previous UTC day and logs a divergence from `spent_today()`'s
> stored total beyond a stated tolerance (say 5%). The app-side figure remains what the breaker
> acts on — it is the one available synchronously on the request path. The provider figure is the
> check on it, and a persistent divergence means the price table is wrong.

If no such endpoint exists, the fallback is a human reading the OpenRouter dashboard weekly, written
into `RUNBOOK.md` §3 as a routine check with a place to record the figure. Say which of the two you
ended up with in the RUNBOOK — an operator needs to know whether the reconciliation is automatic.

---

## 6. When to flip the switch, and how to flip it back

### 6.1 Trigger conditions — all four, not any

1. **1.1–1.5 landed and green.** The cap must exist before the money does. This is not negotiable
   and it is the only one of the four that is purely internal.
2. **A demand signal, stated measurably.** Not "it feels tight." Phase 0.5's log plus
   `llm_budget.used()` gives a daily number; the trigger is **three consecutive days on which
   `soft_limit_reached()` fires before 18:00 UTC** on the 1,000/day tier. Below that, the free tier
   is adequate and paying buys nothing.
3. **A committed public launch date**, if one exists, is an independent sufficient trigger — because
   the free tier's 1,000/day is a shared pool and a public launch means unattributable anonymous
   traffic competing for it.
4. **Budget sign-off: a stated monthly ceiling in dollars.** This is not ceremony — it is the input
   `LLM_DAILY_COST_CAP_USD` is computed from (ceiling ÷ 30). A cap chosen without a ceiling behind
   it is a guessed number in exactly the sense rule §3.2 forbids, and it is the number that decides
   whether the copilot stops working at 3pm.

### 6.2 Is the flip itself risky? Mostly no — and here is the part that is

**The reversible part is not risky, and single-process is *why*.** Flipping is: (i) credit on the
OpenRouter account, (ii) `LLM_MODEL` / `LLM_MODEL_CHAIN` env values changed, (iii) restart. No
schema change beyond 1.3's migration, which has already landed by then. No data conversion. No dual
write. And crucially, **no partial rollout to get stuck in**: with one process there is no window
where half the fleet is on a paid model and half is not, no sticky sessions, no version skew. The
thing that makes O1 a blocker for scale makes this particular change trivially atomic — the process
is running the old environment or the new one.

**The irreversible part is adding credit.** An env var flips back; money on an account does not come
off on demand.

> **Unverified, and it is the one thing to check first.** I do not know whether OpenRouter routes
> `:free` slugs differently once an account holds credit — whether a `:free` request can begin
> drawing on the balance, or whether credit only affects rate limits and routing preference. I
> believe credit affects the daily rate limit; I do **not** know that it never affects billing on a
> `:free` slug. **Verify this before adding credit, because 0.1's entire "no recurring exposure"
> argument rests on it.** If it turns out `:free` can bill against a balance, 0.1 stops being free
> headroom and becomes the first increment of the flip — which changes its sequencing, not its
> value.

Therefore the safe order is:

```
land the breaker  →  set the cap LOW (a few dollars/day)  →  add credit
   →  observe one full day against real traffic  →  reconcile app-side vs provider-side
   →  raise the cap to the sign-off figure
```

Not: add credit, then build the cap. The low-cap day is what validates the price table against a
real invoice line, and it is the only chance to find a factor-of-ten error in `PRICES` while the
factor of ten is worth three dollars.

### 6.3 Rollback

Three levers, in ascending order of decisiveness. Know which one you need before you need it.

| Lever | Effect | When |
| --- | --- | --- |
| `LLM_DAILY_COST_CAP_USD=0` + restart, **or** `llm_spend.reset_breaker()` inverted to force-trip | All four AI surfaces return the explicit spend-cap message; every other panel in the terminal is untouched | Spend running away, you want it stopped this minute, the model choice is not the problem |
| Revert `LLM_MODEL_CHAIN` to the `:free` slugs + restart | Back to free-tier behaviour, request-count guard governing again | Cost is structurally too high, or the paid model is worse; the account keeps its credit and its 1,000/day |
| **Delete the key at OpenRouter** | Spend stops regardless of what this app does | Suspected leak, billing dispute, or you cannot reach the host |

**State the hierarchy explicitly, because it is the part people get backwards:** the provider-side
control is the only real stop. An app-side cap bounds what *your code* spends; it is completely
irrelevant to a key someone else is holding. The app-side cap is the one that stops you spending by
accident; key deletion is the one that stops spending, full stop.

Rolling back to the free tier is otherwise cheap: the request-count guard was never removed, the
free slugs are still in the price table at a known `(0.0, 0.0)`, and `llm_usage` keeps accumulating
rows at zero cost — so the accounting stays correct across a flip in either direction, which is a
deliberate consequence of pricing `:free` explicitly rather than treating it as unpriced.

### 6.4 What is *not* a trigger

- **"We should have proper secret management first."** §3.8 argues no, with the reasoning. Do not
  let 2.12's 3 days gate a flip that a rehearsed rotation runbook and a provider-side key limit
  cover.
- **"We should wait for A1."** §3.5 splits this: the global cap bounds spend without identity, and
  per-user allocation is a fairness improvement, not a spend control. Waiting for A1 inverts the
  priority.
- **"We should wait for O3."** §5 emits log lines that a human can read today. Waiting a week for a
  metrics platform to observe a spend you are not yet incurring is backwards.

---

## 7. Definition of done

### Phase 0 — done when

- The OpenRouter account is on 1,000 req/day, and the policy was re-verified against the provider's
  current terms on the day of purchase rather than taken from `RUNBOOK.md`.
- `LLM_MODEL`, `LLM_MODEL_FALLBACK` and `LLM_DAILY_REQUEST_BUDGET` are settable from the
  environment; a deployment that sets none of them produces byte-identical behaviour; and the
  effective values (with their source, env or default) appear in one startup log line.
- `GET /api/analysis/{ticker}` can no longer be walked to spend the quota by an unauthenticated
  caller, and when the throttle declines, the report still returns every server-computed figure with
  `narrative: null` and the existing degraded-confidence reason — never a silently thinner report.
- A per-IP throttle covers all four LLM routes, its store is bounded (rule §3.7) and its sizing is
  justified in a config comment against a measurement, not a guess.
- Every OpenRouter call logs its token usage, and **at least one week of that data exists** before
  any Phase 1 threshold is chosen.
- A2 in `INDUSTRY-READINESS.md` names all four surfaces, not two.
- The full suite is green, offline, with no new network dependency in any test.

### Phase 1 — done when

- `spent_today()` reads a figure derived from real token counts and a hand-entered price table; an
  unpriced slug produces a `NULL` cost and a counted `unpriced_today()`, never an assumed rate; and
  a test asserts that an unpriced call does **not** silently read as zero.
- Spend survives a restart — verified by spending, restarting, and reading the same figure back —
  and the `llm_usage` migration was appended, never edited (rule §3.6), with `zlcg.db` backed up
  before its first run.
- Every OpenRouter call is attributable to a surface, and to a user when one is signed in.
- The hard breaker aborts a conversation **already in flight**, and the user sees an explicit
  spend-cap message rather than a truncated answer that reads as finished. Tested for both the
  cap-exceeded and unpriced-slug trip conditions, offline.
- Any model in `LLM_MODEL_CHAIN_DEGRADED` has been run against `build_comps` and the AI console's
  full tool set and observed to emit real tool calls. An empty list is an acceptable, documented
  answer; an unmeasured entry is not.
- `GET /api/health/llm` returns spend, remaining, unpriced count and request count, with no per-user
  detail to an anonymous caller.
- The rotation procedure in `RUNBOOK.md` §1 has been **executed once end-to-end against a throwaway
  key**, including verifying that revoking the old key actually fails a request.
- The logs have been grepped for `sk-or-` after a deliberate upstream-error path, and it does not
  appear.
- `RUNBOOK.md` §4.2's four stale rows are corrected and §4.2d exists.
- The whole thing has been driven against the real LLM over HTTP, on the paid key, at a low cap —
  not just through the test suite. Rule §3.8: green engine tests have sat on top of a broken agent
  here before, and a spend counter that never fires in tests is exactly the shape of thing that
  turns out to be wired to nothing.
