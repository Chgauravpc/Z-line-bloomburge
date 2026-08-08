# Configuration hardening — the plan

Five configuration defects, ordered by what they cost if left alone. Every claim below was
checked against the tree at `origin/main` @ `6e782c5` on 2026-08-08 with a grep or a run, not
carried over from an earlier audit — `INDUSTRY-READINESS.md`'s S-series and `DEPLOYABILITY.md`'s
B6 are both older than the O4 deployment work that landed `Dockerfile`, `docker-compose.yml`,
`deploy.yml` and the `ZLCG_*` environment layer, and several of their configuration findings are
now either fixed or inverted.

**Numbering.** These are **CD1–CD5**, not CFG1–CFG5. `Z-Line-Readiness-Register-v2.docx` already
owns `CFG1`–`CFG7` for the Configuration area, and two of its rows are directly relevant here.
The mapping is §2.

**Scope.** "Configuration" here means the layer that decides how a deployment behaves without a
code change: `server/config.py`'s environment reads, `.env.example`, and the repository's own
platform and tooling config files. It does not mean the CI workflows' *security* posture, which
is a separate, largely-finished piece of work (`tests.yml` now runs pytest × 2, ruff, pip-audit,
SAST, secret-scan, typecheck, lint, build and a container build; `dependabot.yml` covers pip, npm
and actions; actions are SHA-pinned; `permissions:` is least-privilege throughout).

---

## 1 · The findings

| # | Severity | Finding | Evidence |
| --- | --- | --- | --- |
| **CD1** | **High** | `_env_bool` silently reads any unrecognised value as **false**, including for four security flags and nine feature gates that default true. | `config.py:32-34` |
| **CD2** | **High** | 28 of the 44 environment variables the server reads are undocumented in `.env.example`, and three of that file's own statements are now false. | `.env.example` vs `server/**.py` |
| **CD3** | Medium | `vercel.json` describes a serverless split deployment this application cannot run, and contradicts an owner-confirmed platform decision. | `vercel.json`, register `PLAT1` |
| **CD4** | Medium | `bunfig.toml` outlived the `bun.lock` that was deleted to stop bun being used, and `README.md` + `RUNBOOK.md` still recommend `bun install`. | `README.md:50`, `docs/RUNBOOK.md:18` |
| **CD5** | Medium | The suite needs a local Postgres that no document tells you to start, and `CLAUDE.md` still advertises it as offline. | `tests/conftest.py:32-35`, `CLAUDE.md:38` |

**Sequencing.** CD1 → CD2 → CD5 → CD4 → CD3. CD1 first because it is the only one currently
producing wrong behaviour rather than wrong documentation. CD2 second because its regression test
is what keeps the rest from re-drifting. CD3 last because it ends in a deletion with one
unresolved external question — see §6.

CD1 and CD2 both touch `config.py` and `tests/test_config_env.py`; do them as two commits in that
order rather than in parallel.

---

## 2 · What the readiness register already says, and where it is wrong

`Z-Line-Readiness-Register-v2.docx` (170 tasks, 45 findings, audited at `88e6c1b` / PR #97,
re-verified 2026-08-06) is the authoritative status artefact — its own note says states were
derived by reading code, *not* taken from `INDUSTRY-READINESS-TRACKER.csv`, "which still records
all 37 of its own rows as not started." Its Configuration area reads **7 tasks — 6 shipped, 1
part done, 0 open**.

Read against the tree at `6e782c5`, that is not right. The mapping:

| This plan | Register row | Register state | Actually |
| --- | --- | --- | --- |
| **CD1** | *(absent)* | — | Not a row anywhere. Genuinely new. |
| **CD2** | `CFG6` — fix `.env.example` | **Shipped** | **Its own "Done when" fails.** See below. |
| CD2 (part) | `CFG4` — `SEC_USER_AGENT` to the environment | Part done | Correct, and understated — see §3. |
| **CD3** | *(absent)* | — | The register never mentions Vercel; `PLAT1` decides otherwise. |
| **CD4** | `IMG7` — delete `bun.lock` | **Open** | Half-done. `bun.lock` is gone; `bunfig.toml` is not. |
| **CD5** | *(absent)* | — | Post-dates the audit's framing of the test suite. |

### Two rows marked Shipped whose "Done when" is not met

**`CFG6` — "Fix `.env.example`".** Its acceptance clause is *"Every variable the server reads
appears in the template."* Twenty-eight do not (§3). The row asks specifically for `EIA_API_KEY`
and for the stale `config.py:323` reference to be corrected; `EIA_API_KEY` is still absent and
`config.py:323` is still cited. The row's evidence line is *".env.example exists at the repo root
and lists the client keys"* — which establishes that the file exists, not that it is complete.
**This is the reason CD2 is in this plan at all:** without checking, anyone reading the register
concludes it is done.

**`PLAT1` — the platform decision.** Marked `Shipped`, `DECIDED and confirmed by the owner:
Hostinger VPS, one origin`, with the acceptance clause *"DEPLOYMENT-PLATFORM.md section 1 names
the platform and the reason."* **That document is not on `main`.** The only copy in the tree is
in an unmerged worktree, `.claude/worktrees/docs+deployment-readiness-sheet/docs/plans/DEPLOYMENT-PLATFORM.md`.
So the decision is real and owner-confirmed, but it is recorded in the register and in a branch
nobody merged — which is precisely how `vercel.json` (§6) can sit in the repo contradicting it
without anyone noticing.

Landing that document is not in this plan's scope, but whoever picks up CD3 should say so, because
CD3's argument rests on a decision the repository does not currently record.

### What the register settles that this plan should not re-litigate

The architecture is decided and owner-confirmed: **Supabase Auth for identity, PostgreSQL
self-hosted on a Hostinger VPS for application data, Hostinger for deployment.** Identity and
application data therefore live in two databases with no foreign key between them. Two
consequences for configuration work, both handled in §3 and §6:

- `.env.example`'s `DATABASE_URL` prose currently says to take the connection string from the
  Supabase dashboard. That is correct **today** (PR #96 put `zlcg.db` on Supabase-hosted
  Postgres), and the register's PG-series moves application data off it onto the VPS while
  handing identity to Supabase Auth. Write the entry so it survives that move rather than
  needing a second rewrite.
- Register `CFG1` and `CFG3` — the `_env_*` helpers, and making the nine feature flags
  environment-driven — are both `Shipped`. **CD1 is the defect they introduced together**: the
  helper landed without a strict parser, and the nine flags are exactly the settings a typo
  silently inverts. That is not an argument against either row; it is the missing half of them.

---

## 3 · CD1 — `_env_bool` turns a typo into a silently disabled subsystem

### What is there

```python
_TRUE = {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        # Loud, not silent. A typo'd quota that quietly reverts to the default is how a
        # deployment ends up with a limit nobody chose.
        raise RuntimeError(f"{name}={raw!r} is not an integer")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    return raw in _TRUE if raw else default
```

`config.py:20-34`. The two functions sit eleven lines apart and disagree about the same question.
`_env_int` was deliberately made loud, with a comment giving the reason. `_env_bool` does exactly
what that comment argues against: **any value outside `_TRUE` is read as false, silently.**

### Why it matters

The failure is asymmetric, and that is what makes it dangerous rather than merely untidy. Every
*false-intending* spelling an operator is likely to type — `false`, `no`, `off`, `0` — falls
through to `False` and happens to be right. Every *true-intending* spelling outside the set —
`y`, `t`, `enabled`, `Yes please` — also lands on `False`. So the function is correct whenever the
operator wanted false and wrong whenever they wanted true, with no signal in either direction.

Thirteen settings run through it. Four are security flags:

| Flag | Default | An unrecognised value means |
| --- | --- | --- |
| `ZLCG_SESSION_COOKIE_SECURE` | false | the session cookie ships without `Secure` behind TLS |
| `ZLCG_HSTS_ENABLED` | false | no HSTS header |
| `ZLCG_TRUST_PROXY_IP` | false | *fails safe* — the one case where false is the cautious answer |
| `ZLCG_DOCS_ENABLED` | false | `/docs` stays off — also fails safe |

The other nine are the feature gates register `CFG3` made environment-driven
(`ZLCG_STREAM_ENABLED`, `SEC`, `FERC`, `EIA`, `PUC`, `LLM`, `EMBEDDINGS`, `ANALYSIS`,
`MODELING_ENABLED`), and these default **true**. An operator who sets `ZLCG_FERC_ENABLED=y`
intending to be explicit about turning FERC on has just turned it off. The symptom is a single
`log.warning` in a startup log nobody is reading and a permanently empty FERC panel that looks
exactly like the upstream being down.

That is the shape of failure this repository already has a rule about — `CLAUDE.md` §3.2, a
missing number is recoverable and a plausible wrong one is not. A subsystem silently off is the
same defect one level up. It also directly undercuts register `CFG5`, which defines
`ZLCG_ENV=production` as "one switch rather than a matrix": a switch that can be set to a value it
does not recognise, and report nothing, is not one switch.

### The fix

Mirror `_env_int`. Add an explicit false set and raise on anything in neither:

```python
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    # Loud, not silent -- the same reasoning _env_int gives above, and the same reason. Before
    # this, ANY unrecognised value fell through to False: `ZLCG_FERC_ENABLED=y` silently
    # disabled FERC, and `ZLCG_SESSION_COOKIE_SECURE=enabled` silently shipped a session
    # cookie without Secure over TLS. Both look identical to a working deployment.
    raise RuntimeError(f"{name}={raw!r} is not a boolean -- use one of {sorted(_TRUE | _FALSE)}")
```

`config.py` is imported at startup, so a bad value now fails the process rather than the feature.
That is the intended trade and it matches `_env_int`'s precedent exactly; do not soften it to a
warning.

### The trap — check before you flip it

A strict parser turns every non-canonical value in the repository into a crash. **This was checked
and the answer is clean**, which is why the change is safe to land as one commit:

- `deploy.yml:76-77` and `tests.yml:421-422` pass `false`
- `load-test.yml:48-52` pass `"false"`
- `.env.example:62,65,74,78` pass `false`
- `tests/test_config_env.py` passes `"false"`, `"true"` and `"yes"`

Every one is canonical. Re-run the check anyway before committing, because `origin/main` moves:

```bash
grep -rnoE 'ZLCG_[A-Z_]+ ?[:=] ?"?[A-Za-z0-9_]*' Dockerfile docker-compose.yml \
    .github/workflows/*.yml .env.example
grep -rhoE 'setenv\("ZLCG_[A-Z_]+", ?"[a-zA-Z0-9]+"' tests/
```

### Tests

`tests/test_config_env.py` already covers the integer case
(`test_a_bad_integer_quota_raises_rather_than_silently_reverting`). Add its boolean twin, and make
it assert the *specific* thing that was broken rather than just that something raises:

- `ZLCG_FERC_ENABLED=y` raises, rather than leaving `config.FERC_ENABLED is False`
- `ZLCG_SESSION_COOKIE_SECURE=enabled` raises, rather than leaving it `False`
- every value in `_TRUE` and `_FALSE` still parses, in both cases and with surrounding whitespace
- an unset variable still returns the default

Copy that file's existing `monkeypatch.delenv` teardown discipline — the autouse `_restore_config`
fixture reloads `config`, and a bad value still set when it runs makes the *fixture* raise, which
reports as an error in an unrelated test.

**Done when:** an unrecognised boolean names itself and stops the process, the nine feature gates
and four security flags cannot be silently inverted by a typo, and `pytest -q` is green with no
value anywhere in the repository needing to change.

---

## 4 · CD2 — `.env.example` documents 16 of 44 variables, and three of its claims are false

Register `CFG6`, marked `Shipped`. Its acceptance clause — *"Every variable the server reads
appears in the template"* — is the exact thing that fails.

### The measurement

Enumerated from the `_env_str` / `_env_int` / `_env_bool` / `os.environ.get` call sites under
`server/`, then diffed against the assignment lines in `.env.example`:

- **44** environment variables are read (43 as string literals, plus `DATABASE_URL` through
  `db.py:24`'s `DATABASE_URL_ENV` indirection)
- **16** appear in `.env.example`
- **28** do not

The undocumented 28: `EIA_API_KEY`, `OPENAI_API_KEY`, `ZLCG_ANALYSIS_ENABLED`,
`ZLCG_AUTH_EVENT_RETENTION_DAYS`, `ZLCG_DATA_DIR`, `ZLCG_EIA_ENABLED`, `ZLCG_EMBEDDINGS_ENABLED`,
`ZLCG_ENV`, `ZLCG_FERC_ENABLED`, `ZLCG_GIT_SHA`, `ZLCG_LLM_ENABLED`, `ZLCG_LOG_LEVEL`,
`ZLCG_MESSAGE_RETENTION_DAYS`, `ZLCG_MODELING_ENABLED`, `ZLCG_PUC_ENABLED`,
`ZLCG_RAG_SHUTDOWN_GRACE_SEC`, `ZLCG_REDIS_URL`, `ZLCG_RL_LOGIN_FAILS_PER_USERNAME`,
`ZLCG_RL_LOGIN_LOCKOUT_SEC`, `ZLCG_RL_LOGIN_PER_IP`, `ZLCG_RL_REGISTER_PER_IP`,
`ZLCG_SEC_ENABLED`, `ZLCG_SEC_USER_AGENT`, `ZLCG_SESSION_IDLE_TIMEOUT_DAYS`,
`ZLCG_SPA_CLIENT_DIR`, `ZLCG_STATE_BACKEND`, `ZLCG_STREAM_ENABLED`, `ZLCG_STREAM_MAX_CLIENTS`.

`EIA_API_KEY` is the one register `CFG6` names by name, and it is the failure the template exists
to prevent: copy it, fill in every line, and the EIA subsystem is still dark because
`EIA_ENABLED` defaults true and the key is unset, with `main.py:153` and `:356` logging the reason
into a stream nobody reads. `docker-compose.yml:34` passes `EIA_API_KEY` through; the template
never asks for it.

Register `CFG6` also asks for **the Socrata app token**, and it is worth reading its reasoning
before you write that entry: the variable's *name* is instance data, supplied per state through
`PUC_STATE_SOCRATA_CONFIGS`' `app_token_env` key (`socrata_adapter.py:32`). That dict is empty on
`main`, so there is no name to document today — document the mechanism, not a guessed variable.

Add `ZLCG_FORWARDED_ALLOW_IPS` too. It is read by the shell in `Dockerfile`'s `CMD`, never by
Python, so it is in neither the 44 nor the template — yet the Dockerfile's own comment calls it
the thing "an operator sets to the REAL reverse-proxy address for a given deployment."

### The three false statements

`.env.example`'s header block says:

> NOT here: SEC_USER_AGENT. It is a hardcoded constant (config.py:323), not an environment
> variable -- change it in the file if you need a different contact address. The same is
> true of the FERC_ENABLED and SEC_ENABLED feature gates […]

All three clauses are wrong at `6e782c5`, and each was made wrong by a register row that shipped
without this file being updated with it:

1. `SEC_USER_AGENT` **is** an environment variable — `config.py:1731` is
   `_env_str("ZLCG_SEC_USER_AGENT", "ZLCG Terminal zlinecapital@gmail.com")`. That is register
   `CFG4`, `Part done`.
2. `FERC_ENABLED` and `SEC_ENABLED` are likewise env-readable — register `CFG3`, `Shipped` — and
   `deploy.yml:76` sets `ZLCG_SEC_ENABLED=false -e ZLCG_FERC_ENABLED=false` to boot the image
   without upstreams.
3. `config.py:323` is a row in the `UNIVERSE` ticker list. The other two references in the same
   file are stale the same way: `ferc_client.py:60` is a log line, the key read is
   `ferc_client.py:21`; `llm.py:50` is a `session.post`, the key read is `llm.py:25`.

**Cite symbols, not line numbers, when you rewrite.** Every line reference in this file has gone
stale once already, and the register's own references are stale too — it cites `config.py:1651`
for `SEC_USER_AGENT`, which is at `1731` at `6e782c5`. `config.py` is 2,000+ lines and every
insert moves everything below it.

### While you are here: the personal address is in more places than the register says

Register `CFG4`'s note says the address is "duplicated across three docs" and the
`DEPLOYMENT-READINESS-SHEET.csv` row lists four sites. At `6e782c5` it is seven, and
`.env.example` — one of the four originally listed — is no longer among them:

`server/config.py:1731` · `tests/test_config_env.py:43` · `docs/DATA-CONTRACTS.md:417` ·
`docs/RUNBOOK.md:38` · `docs/plans/DATA-PROTECTION-SUPABASE.md:473` ·
`docs/plans/DEPLOYABILITY.md:94` · `docs/plans/RELIABILITY-OPS-PLAN.md:291`
(plus `docs/plans/DEPLOYMENT-READINESS-SHEET.csv:46`, which also still records `CFG4` as
"Not started" where the register says "Part done").

Choosing the real monitored contact is `CFG4`'s decision and is **not** part of CD2 — it needs an
owner. Recording the true site list is, because the next person to do `CFG4` will work from the
count in the register and stop three files early.

### The `DATABASE_URL` entry has a short shelf life

Today it correctly points at Supabase. The register's PG-series moves application data onto the
Hostinger VPS while identity goes to Supabase Auth, at which point "get it from the Supabase
dashboard" becomes wrong for this variable specifically. Write the entry so it names *what the
variable addresses* — the application database — and let the location be an example rather than
the definition. That costs nothing now and saves the rewrite.

### The fix

1. Rewrite the header block to state what is true now: everything is environment-readable; the
   `ZLCG_*` settings are read at **import**, so they need a restart, while the four API keys are
   read at **call time**; nothing loads `.env` for you.
2. Add the missing variables, grouped as the file already groups them, each with the one-line
   "what happens without it" the existing entries carry. Do not dump 28 bare `NAME=` lines — the
   file's value is its prose, and a template that lists everything and explains nothing is how it
   drifted in the first place.
3. Fix the three false statements and drop the line numbers in favour of symbols.
4. Add `ZLCG_FORWARDED_ALLOW_IPS` with a note that it is consumed by the container's `CMD`.

### The regression test — this is the durable half

Without it, this section is a one-time cleanup that drifts again the next time someone adds a
knob, which is exactly what happened to register `CFG6` between it being marked Shipped and now.
Add to `tests/test_config_env.py`: scan `server/**/*.py` for the env-name literals, parse the
`^#?\s*([A-Z_0-9]+)=` lines out of `.env.example`, and assert the code set is a subset of the
documented set. Same shape as the modeling suite's roster pins and
`test_the_audit_covers_every_model_type` — a test whose job is to fail when someone adds something
and forgets the paperwork.

Three traps in writing it:

- **`DATABASE_URL` is read through a constant**, `db.py:24`'s `DATABASE_URL_ENV`, so a regex over
  call sites misses it and the test would demand you *remove* it from the template. Scan for the
  constant too, or seed the expected set with it and say why in a comment.
- **`OPENAI_API_KEY` is documented in prose only**, as a fallback name inside
  `EMBEDDINGS_API_KEY`'s paragraph, and giving it its own assignment line would imply the wrong
  thing. Take a narrow named exemption with a comment — the precedent is
  `test_modeling_no_fabrication.py`'s `_COUNTER_SEED`, matched on an exact tuple precisely so it
  cannot quietly widen.
- **Scan `server/` only.** `tests/conftest.py` reads `TEST_DATABASE_URL`, a test-harness variable
  that must not be pushed into an operator-facing template.

**Done when:** register `CFG6`'s own clause is true — every variable `server/` reads appears in
`.env.example` — no statement in that file contradicts `config.py`, and adding a new `_env_*` call
without documenting it turns the suite red.

---

## 5 · CD5 — the suite needs a database nothing tells you to start

`tests/conftest.py:32-35`:

```python
TEST_DATABASE_URL = (
    os.environ.get("TEST_DATABASE_URL")
    or os.environ.get("DATABASE_URL")
    or "postgresql://postgres:postgres@localhost:5433/zlcg_test")
```

Since the D1 Postgres cutover, roughly 25 test files reset a shared test schema through the
`zlcg_db` fixture instead of spinning up a per-test SQLite file. CI covers this — the `pytest`,
`redis-backend-tests` and `docker-build` jobs each run a `postgres:16-alpine` service container
and set `DATABASE_URL` to port **5432**. A developer's machine gets neither and falls back to the
literal above, on port **5433**.

The string `5433` appears nowhere in `docs/`, `README.md` or `CLAUDE.md`. `conftest.py:64`'s own
docstring says "`docs/RUNBOOK.md` section 1 documents how to stand one up locally" — RUNBOOK §1
documents `DATABASE_URL` for pointing the *application* at Supabase and says nothing about a local
test instance, `TEST_DATABASE_URL`, or the port. The pointer names a document that does not
contain the thing.

And `CLAUDE.md:38` still reads:

> Tests — 1085 passing on this branch, fully offline, no secrets needed. Run before every commit.

Both halves are now wrong, and it is the first instruction every contributor and every Claude
session reads.

**The fix.** Add the local test-database recipe to RUNBOOK §1 — the `docker run` one-liner with
`-p 5433:5432` and `POSTGRES_DB=zlcg_test`, the `TEST_DATABASE_URL` override, and why the port
differs from CI's. Correct `CLAUDE.md:38`. `docker-compose.yml` already carries a comment with the
equivalent one-liner for the application; keep the two consistent rather than inventing a second
recipe.

Keep the safety behaviour while you are in there: `reset_zlcg_schema` refuses to run against a
database whose name lacks `test`, which is what stops an exported production `DATABASE_URL` from
being dropped by a test run. Point at that guard, not around it.

**Done when:** a fresh clone can reach a green `pytest -q` from written instructions alone, and no
document claims the suite is offline.

---

## 6 · CD4 — `bunfig.toml` outlived the lockfile that was deleted to stop bun being used

Register `IMG7`, state **`Open`**, acceptance clause *"Only package-lock.json remains and npm ci is
the only install path."* Half of it has happened and the row was never updated.

Four places forbid bun, with a measured reason: `run-dev.sh:1-16` refuses to start without Node
because "Bun's `net.Socket` shim has no `destroySoon()`. The dev proxy calls it, which crashes the
whole process — and the visible symptom is not a crash but the frontend quietly falling back to
demo data." `tests.yml:323` and `Dockerfile:20` both say node, not bun.

`bun.lock` **was** deleted, in `5384545`. Two things it left behind:

- **`zentinel-ai/bunfig.toml` is still committed**, still configuring bun installs —
  `saveTextLockfile`, a 24-hour `minimumReleaseAge` supply-chain guard and a six-package exclusion
  list. It governs a package manager no supported path uses, and its supply-chain guard protects
  nothing, because the `npm ci` that CI and the Dockerfile actually run does not read it.
- **`README.md:50` and `docs/RUNBOOK.md:18` both still say `npm install # or `bun install``** —
  the two documents a new contributor reads first, recommending the one action every other file in
  the repository is written to prevent. With `bun.lock` now gone, following that advice no longer
  even produces a *tracked* divergence; it generates a fresh unpinned tree silently.

`IMG7`'s own note is right that this is not a deploy blocker while the Dockerfile uses `npm ci`.
It is cheap, though, and it closes a row that currently reads as untouched when it is one file
from done.

**The fix.** Delete `zentinel-ai/bunfig.toml`. Strike "or `bun install`" from both documents. Mark
`IMG7` closed. If bun is genuinely wanted as a supported install path, that needs the
`destroySoon()` problem solved first and is not this task.

**Done when:** `IMG7`'s clause holds — only `package-lock.json` remains and `npm ci` is the only
install path — and no document recommends bun.

---

## 7 · CD3 — `vercel.json` describes a deployment this application cannot run

```json
{
  "builds": [
    { "src": "zentinel-ai/package.json", "use": "@vercel/static-build", ... },
    { "src": "server/main.py", "use": "@vercel/python" }
  ],
  "routes": [ { "src": "/api/(.*)", "dest": "server/main.py" }, ... ]
}
```

`@vercel/python` is a serverless function runtime. This application is single-process **by
construction** — the quote cache, the modeling stores, both WebSocket registries and the LLM
budget are process dicts (`INDUSTRY-READINESS.md` O1), the Dockerfile runs `--workers 1` with a
comment saying that is "not a placeholder," and the terminal depends on background refresh loops
started in `main.py`'s lifespan plus two long-lived WebSocket endpoints. None of that survives a
serverless function. The routing block also splits the frontend away from the backend, the exact
arrangement `server/spa.py` exists to avoid — one process, one origin, and therefore no
CORS-with-credentials surface.

**The register settles the question the earlier draft of this plan left open.** `PLAT1` is
`DECIDED and confirmed by the owner: Hostinger VPS, one origin` — "Hostinger KVM 2 VPS, one Docker
container, SPA served from the same origin by `spa.py`," recorded specifically because "the
ability to pin to exactly ONE instance was the hard requirement." `PLAT2` goes further: no
`WORKERS` environment variable is to be exposed at all. Vercel is not mentioned anywhere in the
register's 170 rows.

It also contradicts the tree. `DEPLOYABILITY.md:215-218` lists `vercel.json` by name among the
platform files "**Verified absent from the entire tree**." It is not absent: `21a4f3b`, *"feat:
added vercel.json"*, 2026-07-28, by a different contributor, one file, referenced by nothing.

**Recommendation: delete it,** and fix `DEPLOYABILITY.md`'s "verified absent" line in the same
change so the tree and the audit agree either way.

**One question to settle first, and it is not the platform decision.** That is made. The question
is whether a Vercel *project* is already pointed at this repository — if one is, deleting the file
changes what that project builds, and that is a live external service, not a repo cleanup. Ask,
get an answer, then act. Do not delete it unilaterally, and do not leave it silently either.

**Worth doing alongside:** `PLAT1`'s acceptance clause names `DEPLOYMENT-PLATFORM.md`, which is
not on `main` (§2). Landing that document is what makes the decision discoverable to the next
person who finds `vercel.json` and reasonably assumes it means something.

**Done when:** the repository contains exactly one described deployment shape, and
`DEPLOYABILITY.md`'s "verified absent" line matches the tree.

---

## 8 · Explicitly out of scope

Each of these looks like a configuration issue and is not, or is not this task:

- **`deploy.yml`'s deploy job ends in `exit 1`.** Deliberate — filling in a guessed target "would
  look like a working deploy path and silently do nothing real." It unblocks when the PLAT-series
  platform work lands, which `PLAT1` has now decided but not yet wired.
- **`codeql.yml` is `workflow_dispatch`-only.** Blocked by repository ownership, not config — the
  repo is private under a personal account and Code Security needs an organization on Team or
  Enterprise. Its own header documents this correctly.
- **`environment: production` does not gate on approval.** Needs repository admin; this
  collaborator has push, not admin. Already stated plainly in `deploy.yml`'s header.
- **Choosing the real SEC contact address.** Register `CFG4`, `Part done`, "needs a decision" —
  an owner's call. CD2 records where the address lives; it does not pick a new one.
- **No `pyproject.toml`; `pytest.ini` and `ruff.toml` are separate.** Both explicit and commented;
  consolidating is churn with no behaviour change.
- **`package.json` carries no `version`.** Real (`INDUSTRY-READINESS.md` S5) but release
  engineering, and `deploy.yml` already tags images by commit SHA, which is the part that makes
  rollback possible.
- **The ruff gate is still non-blocking.** A code-quality decision with a stated flip condition.
  Worth knowing the count it names has moved: `ruff.toml` and `tests.yml` both say 7 pre-existing
  violations; `ruff check --statistics server/` reports **9** today (3 `F841`, 2 `E702`, 2 `E741`,
  2 `F401`). If you touch nothing else here, correct that number — a gate whose flip condition is
  measured against a stale figure never flips.

---

## 9 · Working protocol

- **Isolate first.** Parallel sessions run in this checkout; use a worktree branched from
  `origin/main`, never push to `main`. `origin/main` moved 151 commits under the checkout this
  plan was first drafted against — re-fetch and re-verify immediately before committing, not just
  at the start.
- **One commit per finding**, in the §1 sequencing order. CD1 and CD2 both edit `config.py` and
  `test_config_env.py`; landing them separately keeps the boolean change reviewable on its own.
- **Verify before committing:**
  ```bash
  .venv/Scripts/python.exe -m pytest -q          # needs the local test Postgres -- see CD5
  .venv/Scripts/python.exe -m ruff check server/
  ```
- **Update the register, not just the code.** Three of its rows are wrong in a way this plan
  fixes: `CFG6` and `PLAT1` are marked Shipped without their clauses being met, and `IMG7` is
  marked Open when it is one file from done. A plan that fixes the code and leaves the status
  artefact wrong has moved the problem rather than closed it.
- **Say what you could not check.** If the test Postgres is not up, the suite does not merely
  fail — a large part of it cannot run at all, and reporting "tests pass" from a partial
  collection is the failure mode `CLAUDE.md` §7 names.

## 10 · Ledger — update when each lands

| # | Item | Register row | State | Notes |
| --- | --- | --- | --- | --- |
| CD1 | `_env_bool` raises on an unrecognised value | *(none)* | ✅ Done | Verified safe to land: every value in the repo today was canonical. PR #103 |
| CD2 | `.env.example` completeness + the drift test | `CFG6` (evidence corrected in the register) | ✅ Done | All 44 documented; 3 false statements fixed; regression test added. A follow-up review found the test's own detector too narrow (single-quoted calls, `os.getenv`, `os.environ["…"]` all slipped past it) — broadened, with a direct unit test on the detector. PR #103 |
| CD5 | Local test Postgres documented; `CLAUDE.md:38` corrected | *(none)* | ✅ Done | Port 5433 recipe added. A follow-up review found the recipe's own explanation was backwards — an already-exported `DATABASE_URL` overrides the 5433 default rather than avoiding it — and that RUNBOOK undercounted the CI postgres-service jobs (four, not three). Both fixed. PR #103 |
| CD4 | `bunfig.toml` deleted; `bun install` struck from both docs | `IMG7` (now `Done` in the register) | ✅ Done | `bun.lock` already went in `5384545`. Stale "delete bun.lock" directives in DEPLOYABILITY.md and RELIABILITY-OPS-PLAN.md marked done in the same follow-up. PR #103 |
| CD3 | `vercel.json` resolved | *(none)*; `PLAT1` decides Hostinger | ✅ Done | Asked the user first per this plan's own caveat; confirmed no live Vercel project points here, then deleted. DEPLOYABILITY.md's stale "verified absent" line fixed alongside it. PR #103 |
| — | `DEPLOYMENT-PLATFORM.md` landed on `main` | `PLAT1` (register downgraded `Shipped` → `Part` to reflect this) | ⬜ Open | Still exists only in an unmerged worktree; still not this plan's scope, but `PLAT1` cannot honestly read `Done` until it lands — see the register entry |

**A follow-up review, 2026-08-08, also caught this ledger itself** — every row above read
`⬜ Open` after all five commits had already landed, which is the exact defect §9 warns against
("a plan that fixes the code and leaves the status artefact wrong has moved the problem rather
than closed it"). Corrected here in the same pass as `DEPLOYMENT-READINESS-SHEET.csv`'s `CFG6`
and `IMG7` rows, which still read `Not started`.
