# Secrets remediation plan — closing what D9 actually left open

Audited at `main` @ `6e782c5`, 2026-08-09. Every claim below was checked against the code or
against git history with a command, not taken from a register row. Where this contradicts
`docs/Z-Line-Readiness-Register-v2.docx`, the register is stale and §1 says so explicitly —
three of its six `Secrets` rows no longer describe the repository.

The starting point was the register's secret issue: finding **D9**, *"No secret management:
call-time env reads are right, but there is no store, no rotation, no expiry tracking, and an
unencrypted `.env` on the host is the documented mechanism"*, and the six tasks `SEC1`–`SEC6`
that close it. The scan that followed looked for the same class of problem everywhere else in
the repository: credentials in source, credentials in history, credentials in logs, credentials
in the image, and credentials the tracking machinery cannot see.

**The headline is not what the register expects.** The dangerous version of D9 — a real key
committed to the repository — does not exist here, and §3 records the sweep that proves it. What
does exist is smaller and more specific: **a personal email address that is still the shipped
default of a live outbound header, and a set of documents that tell a deployer it cannot be
changed.** Those two are one finding, because the second is the reason the first survived
`CFG4`.

---

## 1. What the register gets wrong, and why it matters here

The register is the document this work is planned from, so its errors are load-bearing. Three of
its six `Secrets` rows misstate the code at `6e782c5`:

| Row | Register says | The code says |
| --- | --- | --- |
| `SEC2` | *Part done.* "Done when: Confirm it has never been committed" | **The confirmation is now done** — §3's sweep covers all 400 commits and finds no `DATABASE_URL` with a populated password in any added line. The remaining half of `SEC2` is a written handling rule, not a verification. |
| `SEC3` | *Open.* "A rotation procedure per secret, with a named owner and a rotation date" | **The mechanism is built**, and the register never noticed. `audit.record_rotation_if_changed` (`server/audit.py:89`) detects a rotation by hashing the current value and comparing it to the last recorded hash; `audit.stale_secrets` (`audit.py:130`) reports anything never recorded or older than `SECRET_ROTATION_MAX_AGE_DAYS` (90); `main.py:264-271` runs both every housekeeping pass; `routers/admin.py:135` surfaces the stale list. What is genuinely missing is the human half — the *named owner* per secret — and one coverage gap (§2, S4). |
| `SEC5` | *Open.* "Remove the hardcoded personal email from source. Four sites: `config.py:1651`, `docs/DATA-CONTRACTS.md:416-417`, `docs/RUNBOOK.md:36` and `.env.example:8-9`" | **Half-done and mis-cited.** `CFG4` landed: the constant is no longer hardcoded, it is `_env_str("ZLCG_SEC_USER_AGENT", …)` at `config.py:1731`. But the *default* is still the personal address, so it still ships in source and still goes out on every SEC request. Three of the four cited line numbers have drifted, and the fourth (`.env.example`) now says something actively false — see S2. |

`CFG6` is marked **Shipped** and names one variable to add to `.env.example`: `EIA_API_KEY`. It
is not there (§2, S3). A shipped row whose single deliverable is absent is worse than an open
one, because nobody re-reads it.

**Do not treat this section as a licence to distrust the register generally.** Its architecture
and severity reasoning held up everywhere the scan touched it. What drifted is line numbers and
states, which is exactly what drifts in a document audited at one commit and read at another.

---

## 2. Findings

Ordered by what a fix costs against what it prevents. S1–S3 are one knot and should land
together.

### S1 · A personal email address is the shipped default of a live outbound header

**Evidence.** `server/config.py:1731`:

```python
SEC_USER_AGENT = _env_str("ZLCG_SEC_USER_AGENT", "ZLCG Terminal zlinecapital@gmail.com")
```

`server/sec_client.py:22` sends it as the `User-Agent` on every request to SEC EDGAR. Nothing
sets `ZLCG_SEC_USER_AGENT` anywhere in the repository — not `.env.example`, not
`docker-compose.yml`, not `.github/workflows/deploy.yml`. So the default is what every
deployment actually sends today.

**Why it is still open after `CFG4`.** `CFG4` was scoped as *"move `SEC_USER_AGENT` to the
environment"*, and it did exactly that. Making a value overridable is not the same as removing
it from source, and the register's own `SEC5` row — *"No occurrences remain outside
configuration"* — is the half that did not land. The address is in the repository, in the
published image, and in the outbound traffic of every install.

**It is also pinned by a test**, which is the part that makes this more than a one-line edit.
`tests/test_config_env.py:43`:

```python
assert config.SEC_USER_AGENT == "ZLCG Terminal zlinecapital@gmail.com"
```

That assertion is the reason a casual fix fails CI, and it is a fair test — it pins the
deployment default deliberately. It has to change with the default, not be deleted around it.

**Severity: Medium, not High.** A `User-Agent` contact is a public descriptive string by SEC's
own requirement, not a credential; `config.py:1961` already says so, correctly, in its note on
why `SEC_USER_AGENT` is excluded from `TRACKED_SECRETS`. The exposure is personal data in a
public repository and in third-party request logs, which is `D4`'s territory rather than `D9`'s
— and that is precisely how the register files `SEC5`.

### S2 · `.env.example` tells the deployer this variable does not exist

**Evidence.** `.env.example:10-12`, in the header block a reader hits before any variable:

```
# NOT here: SEC_USER_AGENT. It is a hardcoded constant (config.py:323), not an environment
# variable -- change it in the file if you need a different contact address.
```

Wrong three ways at `6e782c5`: it **is** an environment variable; the variable is
`ZLCG_SEC_USER_AGENT`, not `SEC_USER_AGENT`; and the constant is at line 1731, not 323 — a
citation that was already stale when the register copied it forward as `config.py:1651`.

**This is the finding, not a footnote on S1.** `.env.example` is the one file a deployer reads
to learn what they are allowed to configure. It currently instructs them to fork the source to
change a contact address that a single environment variable already controls. S1 survives
because S2 tells everyone S1 is unfixable.

`docker-compose.yml:33` repeats the wrong name in its list of what an operator should have in
their shell environment, and `docs/RUNBOOK.md:38` documents the variable as `SEC_USER_AGENT`
with the personal address as its current value.

**Severity: Medium.** No credential is exposed. A false instruction in the deployment template
is what keeps a fixable thing unfixed.

### S3 · `EIA_API_KEY` is missing from `.env.example`, and housekeeping already complains about it

**Evidence.** `grep -c EIA_API_KEY .env.example` → `0`. The variable is read at
`server/eia_client.py:23`, `EIA_ENABLED` defaults to `True` (`config.py:1742`), and it is in
`TRACKED_SECRETS` (`config.py:1963`).

**The live consequence is a warning nobody can act on.** Because it is tracked but never set,
`audit.stale_secrets` reports it on every housekeeping pass and `main.py:270` logs *"secrets
overdue for rotation (or never recorded)"* naming a variable that appears in no template. An
operator who greps `.env.example` for it finds nothing and reasonably concludes the log is
broken. A rotation warning that is routinely wrong is a rotation warning that gets ignored, which
costs the whole of `SEC3`'s mechanism its value.

The same file is missing `ZLCG_SEC_USER_AGENT` (S1/S2) and the Socrata app token (S7) — the two
`CFG6` also named.

**Severity: Medium.** No exposure; it degrades the one alerting mechanism D9's remediation built.

### S4 · The rotation tracker cannot see the embeddings key

**Evidence.** `config.py:1963`:

```python
TRACKED_SECRETS = ("OPENROUTER_API_KEY", "FERC_API_KEY", "EIA_API_KEY", "DATABASE_URL")
```

`EMBEDDINGS_API_KEY` (falling back to `OPENAI_API_KEY`, `server/embeddings.py:22-23`) is absent.
It is unambiguously a bearer credential — `embeddings.py:32` sends it as
`Authorization: Bearer {key()}` — and it is documented in `.env.example:47`, so it is a secret
the project expects deployments to hold.

The comment above `TRACKED_SECRETS` states the inclusion rule precisely — *"Deliberately NOT
every env var this app reads -- only actual bearer credentials"* — and the embeddings key meets
that rule. This is an omission against the file's own stated criterion, not a judgement call.

**Consequence.** It is invisible to `record_rotation_if_changed`, so a rotation is never
detected; invisible to `stale_secrets`, so it never ages out; and absent from the admin secrets
panel (`routers/admin.py:135`). It is the one deployment credential with no expiry tracking at
all — the exact gap D9 names.

**Severity: Medium.**

### S5 · `docker-compose.yml` forwards four of the six credentials

**Evidence.** The `environment:` block (`docker-compose.yml:29-40`) passes `DATABASE_URL`,
`OPENROUTER_API_KEY`, `FERC_API_KEY` and `EIA_API_KEY`. It does not pass `EMBEDDINGS_API_KEY`
or `ZLCG_SEC_USER_AGENT`.

**Consequence, and it is silent both ways.** A compose deployment loses semantic retrieval —
`search_docs` degrades to keyword search and `search_filings` stops being advertised, which is a
documented *degraded* mode returning HTTP 200, so nothing surfaces it — and simultaneously sends
the personal address of S1 to SEC on every request, because the one variable that would override
it is not plumbed through. Both failures look like a healthy deployment.

**Severity: Medium.**

### S6 · The git-history secret sweep was deferred to a human and never recorded as run

**Evidence.** `.github/workflows/tests.yml:274-279`, in the `secret-scan` job's own comment:

> `--no-git` scans the WORKING TREE only, and that stays a deliberate limit rather than an
> oversight. History is where a committed-then-rotated key would show, and this repo has had
> live OpenRouter and FERC keys -- a hit there is a rotation decision for a human watching the
> output, not something to discover incidentally in a retained CI log on every PR. The history
> sweep is a one-off someone should run and act on, not a per-PR gate.

The reasoning is sound and should stand. The gap is that "a one-off someone should run" names no
one, has no completion record, and the repository's own comment says it has held live keys. A
deferred action with no owner is an open finding regardless of how good the reason for deferring
it was.

**This one is now closed by execution, not by plan** — §3 has the sweep and its result. What
remains is recording it.

**Severity: was High while unknown; Informational now that the answer is "clean".**

### S7 · The Socrata app token is a latent untracked credential

**Evidence.** `server/puc/socrata_adapter.py:30-32` reads an environment variable whose *name*
is supplied by configuration (`app_token_env`) and sends it as `X-App-Token`. The configuration
that would name one, `config.PUC_STATE_SOCRATA_CONFIGS`, is `{}` at `config.py:1769`, and
`puc_client.init_adapters_from_config` iterates an empty dict.

So there is no token today. The moment a state is configured — which is a config-dict edit, not a
code change — that token is a bearer credential with no `.env.example` entry, no
`TRACKED_SECRETS` membership and no compose forwarding, and none of those omissions will
announce themselves.

**Severity: Low (latent).** Worth fixing while the surrounding files are open, not on its own.

### S8 · The personal address is duplicated across the documentation set

**Evidence.** Beyond `config.py:1731`: `docs/RUNBOOK.md:38`, `docs/DATA-CONTRACTS.md:416-417`,
and four plan documents (`DEPLOYABILITY.md:94`, `RELIABILITY-OPS-PLAN.md:291`,
`DATA-PROTECTION-SUPABASE.md:473`, `DEPLOYMENT-READINESS-SHEET.csv:46`).

The plan documents are a deliberate exception: each is a dated record of what was true when it
was written, and rewriting history in them is how a plan stops being evidence. **Fix the two
live reference documents; leave the plan documents alone.** `RUNBOOK.md:38` additionally
documents the wrong variable name (S2).

**Severity: Low.**

---

## 3. The history sweep, and its result

Run at `6e782c5` over all 400 commits on all refs. Recorded here because the finding it closes
(S6) is otherwise permanently deferred, and because a negative result is only worth anything if
the commands that produced it are written down.

| Check | Command | Result |
| --- | --- | --- |
| Was `.env` ever tracked? | `git log --all --oneline -- .env .env.local .env.production` | **No commits.** The only env-shaped path in `git rev-list --all --objects` is `.env.example`. |
| Any credential-shaped value in any added line, ever? | `git log --all -p` filtered to `^\+` lines matching `FERC_API_KEY=`/`EIA_API_KEY=`/`EMBEDDINGS_API_KEY=` with ≥16 key chars, `OPENROUTER_API_KEY=sk-or-v1-` with ≥16, a two-segment `eyJ…` JWT, or a `postgres(ql)://user:password@` URL with a ≥8-char password | **No hits.** |
| Targeted pickaxe on provider prefixes | `git log --all -S` for `sk-or-v1-`, `sk_live`, `sb_secret`, `SUPABASE_SERVICE`, `service_role`, `pa-`, `voyage` | Hits only in documentation. Every `sk-or-v1-` occurrence across the four commits that introduce one is the literal placeholder `sk-or-v1-...` or `sk-or-v1-…` in a template or a prose example. |

**Conclusion: no live credential has ever been committed to this repository.** That closes S6's
open question and completes `SEC2`'s *"Done when: Confirm it has never been committed"*.

Two limits, stated so the record is honest. This covers commits reachable from refs in this
clone — a branch deleted from the remote without ever being fetched here is outside it. And it
is pattern-based, not entropy-based: a credential in a format none of the patterns above
describe would not be found. Neither limit is worth closing given the result and given that
`--no-git` gitleaks guards every PR going forward.

---

## 4. The one decision this needs

**What should `SEC_USER_AGENT` default to once the personal address comes out?** Everything in
S1/S2/S5 turns on it, so it is worth settling before any edit rather than discovering it in
review. Two coherent answers:

**Option A — empty default, and SEC follows the credential pattern.** `SEC_USER_AGENT` defaults
to `""`, and `sec_client` gains an `available()` that requires it, mirroring the identical
helper in `ferc_client` (`return bool(config.FERC_ENABLED and api_key())`, line 22), `eia_client`
(line 26) and `embeddings` (line 27). `sec_client` is the one client of the four with no such
function today, so this is new code rather than an edited condition. A deployment that sets
nothing gets no SEC overlay and a clear log line; the rest of the terminal is unaffected. This is the repository's established shape for "a subsystem needs a value nobody
supplied", and it is the only option under which shipping a personal address is *structurally*
impossible rather than merely corrected once.

The cost is real and should not be glossed: SEC EDGAR needs no API key, only a descriptive
contact, so this adds a configuration step to a source that currently works with zero setup, and
a local developer who does nothing loses the SEC overlay they have today.

**Option B — a project-owned role address as the default,** e.g. a monitored `…@` alias on a
domain the project controls. SEC keeps working out of the box, and the address in source is no
longer anyone's personal one. The cost is that it only works if such an address exists and is
actually monitored — SEC returns 403 for a contact it considers non-genuine (`sec_client.py:43`
already logs exactly this), so a made-up address swaps a privacy problem for an outage.

**Recommendation: Option A**, on the repository's own precedent — a missing value that disables
one subsystem loudly is the pattern `FERC_API_KEY`, `EIA_API_KEY` and `OPENROUTER_API_KEY` all
follow, and it is the same instinct as rule §3.2, *a missing input is recoverable, a plausible
wrong one is not*. A personal address that keeps working is the plausible-wrong-value case: it
functions perfectly and is quietly incorrect for every deployment that is not the author's.

**Option B is the better answer if a monitored project address already exists** — it is strictly
friendlier and costs nothing extra — and that is a fact only the owner has. **The plan below is
written so the choice changes one line and one test parameter, and nothing else.** Every other
task is identical under either option, so none of them need to wait for the decision.

---

## 5. The plan

### T1 · Correct `.env.example`, and make it complete *(S2, S3, S7 — 1 h, no code)*

Do this first regardless of §4, because it is the document that currently forbids the fix.

1. Delete the `NOT here: SEC_USER_AGENT` block at lines 10-12. Replace it with a real
   `ZLCG_SEC_USER_AGENT=` entry carrying what the other entries carry: what it is for, that SEC
   mandates a descriptive contact and 403s without one, and — under Option A — that leaving it
   empty disables the SEC overlay and nothing else.
2. Add `EIA_API_KEY=`, with the note that `ZLCG_EIA_ENABLED` defaults to `True` so an unset key
   is a silently empty panel, and that it is tracked for rotation.
3. Add a commented Socrata block explaining that the variable *name* is instance data supplied by
   `PUC_STATE_SOCRATA_CONFIGS`, so there is nothing to fill in until a state is configured — the
   honest version of `CFG6`'s "whose variable NAME is instance data".
4. Fix the stale `config.py:323` citations in the same pass. Prefer citing the symbol
   (`config.SEC_USER_AGENT`) over the line, since this file has now been wrong about that number
   twice.

**Done when:** every variable `server/` reads at runtime appears in `.env.example`, and no line
in it describes a mechanism the code does not have.

### T2 · Take the personal address out of source *(S1, S8 — 1 h + the §4 decision)*

1. Apply §4's decision to `config.py:1731`.
2. Under Option A, add an `available()` to `sec_client` and route the existing callers through
   it, matching `ferc_client.available()`'s shape exactly. Note that `sec_client` has no such
   function at all today, so this is the one task here that adds behaviour rather than changing
   a value — scope it accordingly, and check every call site rather than assuming the refresh
   loops in `main.py` are the only ones. Under Option B, no code beyond the default changes.
3. Update `tests/test_config_env.py:43` to assert the new default. The parametrised override case
   at line 57 already proves `ZLCG_SEC_USER_AGENT` reaches `config.SEC_USER_AGENT` and needs no
   change — which is worth noting, because that test passing today is what shows `CFG4` genuinely
   landed and only the default was left behind.
4. Fix `docs/RUNBOOK.md:38` (both the value and the variable name) and
   `docs/DATA-CONTRACTS.md:416-417`. **Leave the four plan documents alone** — see S8.

**Done when:** `git grep -i zlinecapital@gmail.com` returns hits only under `docs/plans/`.

### T3 · Pin it so it cannot come back *(30 min)*

A test that fails if a personal-looking contact address appears in `server/`, `.env.example`,
`docker-compose.yml` or the live documents — the same instinct as the roster pins added for
`C item 3`, and the reason those worked: a rule nothing enforces is a rule that gets re-broken by
someone who never read this document.

Scope it narrowly and honestly. Assert the *specific* address is absent rather than attempting to
detect "a personal email" in general, which is not decidable and produces a test that fails on
`someone@example.com` in a fixture. Allow `docs/plans/`. A test whose failure message says *"this
address was removed by the secrets remediation, see docs/plans/SECRETS-REMEDIATION-PLAN.md"* is
worth more than a clever matcher.

**Done when:** reverting T2's `config.py` line turns the suite red with a message that explains
itself.

### T4 · Close the tracking gaps *(S4, S5, S7 — 1 h)*

1. Add `EMBEDDINGS_API_KEY` to `TRACKED_SECRETS` (`config.py:1963`). Decide `OPENAI_API_KEY`
   deliberately: it is a documented fallback *name* for the same credential, so tracking both
   would double-count one secret and report the unused name as perpetually stale. Track
   `EMBEDDINGS_API_KEY` only, and say so in the comment — the note already there explains the
   inclusion rule, so this belongs beside it.
2. Forward `EMBEDDINGS_API_KEY` and `ZLCG_SEC_USER_AGENT` in `docker-compose.yml`'s `environment:`
   block, and fix the comment at line 33 that names `SEC_USER_AGENT`.
3. Where the Socrata block is added to `.env.example` (T1), note that a configured token also
   needs adding to `TRACKED_SECRETS` — a pointer at the place someone will actually be standing.

**Done when:** every credential in `.env.example` is either in `TRACKED_SECRETS` or has a written
reason not to be, and compose forwards all of them.

### T5 · Record the history sweep *(S6 — 30 min, documentation)*

Amend the `secret-scan` comment in `.github/workflows/tests.yml` to state that the history sweep
was run at `6e782c5` on 2026-08-09 and was clean, and point at §3 here for the commands and the
two stated limits. Keep `--no-git` and keep the reasoning — it was right. The only defect was
that the deferral had no owner and no end.

**Done when:** the workflow comment no longer describes an outstanding one-off.

**Optional, and genuinely optional.** A monthly scheduled full-history gitleaks job, alongside
the existing `cron` trigger. It removes the deferral permanently, at the cost of the exact
property the original comment argued against — history hits landing in a retained CI log — and
its marginal value over the per-PR working-tree scan is narrow: it catches a key added and
removed *within* one PR's own history. Now that §3 has established a clean baseline, the job
would stay silent unless someone commits a key, which is a defensible tripwire. Rank it last and
decide it on its own merits, not as part of closing S6.

### T6 · Name an owner per secret *(`SEC3`'s remaining half — 1 h, no code)*

The mechanism exists (§1). What is missing is the human column: for each of `OPENROUTER_API_KEY`,
`FERC_API_KEY`, `EIA_API_KEY`, `EMBEDDINGS_API_KEY` and `DATABASE_URL` — who holds it, where it
is re-issued, and what breaks during the gap. `.env.example:26-29` already records this for the
FERC key, which is tied to a named individual and throttled per key; extend that shape to the
rest, in `docs/RUNBOOK.md` beside the environment table rather than in `.env.example`, since it
is operational rather than configuration.

Then rehearse one rotation end to end and confirm the housekeeping pass logs the detection —
which is the only way to find out whether `record_rotation_if_changed` behaves as designed
against a real provider re-issue rather than against `tests/test_secret_rotation.py`'s fixtures.

**Done when:** every tracked secret has a named holder and a re-issue procedure, and one rotation
has been performed and observed in the audit trail.

---

## 6. Sequencing

```
T1 .env.example ──┬─► T2 remove the address ──► T3 pin it
   (unblocks T2)  │
                  └─► T4 tracking gaps

§4 decision ─────────► T2 only

T5 record the sweep ── independent, any time
T6 owners ──────────── independent, needs no code
```

T1 first and on its own: it is the document that currently tells the next person the fix is
impossible, and it is the only task here with no dependency on §4. T2 and T3 land together — a
removal without the pin is a removal that comes back. T4, T5 and T6 are independent of everything
and of each other.

**Total: ~5 hours, one of which is a decision.** The register budgets `SEC1`–`SEC6` at ~3.2
engineer-days, but most of that is `SEC1`'s secret manager and `SEC6`'s transactional email —
both platform provisioning, both untouched here and both correctly scoped there.

---

## 7. Explicitly out of scope

- **`SEC1` (a real secret manager) and `SEC4` (no long-lived `.env` on a deployed host).** Both
  are deployment-platform work that depends on `PLAT1`–`PLAT4`, and `deploy.yml`'s deploy job is
  still a documented placeholder. Nothing above depends on them, and doing them now would mean
  choosing a platform in a secrets ticket.
- **`SEC6` (transactional email).** Four rows depend on it and none of them are these.
- **Rewriting git history.** Nothing found (§3), so there is nothing to excise, and a rewrite of
  400 commits to remove nothing would invalidate every SHA cited across `docs/` — including every
  "audited at" line that makes those documents checkable.
- **Rotating the currently-held keys.** No exposure was found, so a rotation now would be
  ceremony. T6's *rehearsal* is different and is in scope: the point there is to prove the
  detection works, not to respond to a leak.
- **Entropy-based scanning of history.** §3's pattern sweep plus per-PR gitleaks is proportionate
  to a repository where nothing has ever been committed.
- **Treating `SEC_USER_AGENT` as a secret.** It is a public descriptive string SEC requires; the
  note at `config.py:1961` is right to keep it out of `TRACKED_SECRETS`. This is a personal-data
  finding (`D4`), not a credential one, and filing it as `D9` would put a rotation date on a
  header that has no issuer.
