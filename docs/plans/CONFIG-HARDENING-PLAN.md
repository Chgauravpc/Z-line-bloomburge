# Configuration hardening — the plan

Five configuration defects, ordered by what they cost if left alone. Every claim below was
checked against the tree at `origin/main` @ `6e782c5` on 2026-08-08 with a grep or a run, not
carried over from an earlier audit — `INDUSTRY-READINESS.md`'s S-series and `DEPLOYABILITY.md`'s
B6 are both older than the O4 deployment work that landed `Dockerfile`, `docker-compose.yml`,
`deploy.yml` and the `ZLCG_*` environment layer, and several of their configuration findings are
now either fixed or inverted. Re-check before acting: `origin/main` here moves fast enough that a
plan written a week ago sends someone to fix something that already works.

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
| **CFG1** | **High** | `_env_bool` silently reads any unrecognised value as **false**, including for four security flags and nine feature gates that default true. | `config.py:32-34` |
| **CFG2** | **High** | 28 of the 44 environment variables the server reads are undocumented in `.env.example`, and three of that file's own statements are now false. | `.env.example` vs `server/**.py` |
| **CFG3** | Medium | `vercel.json` describes a serverless split deployment this application cannot run, and contradicts every other deploy artefact in the tree. | `vercel.json`, `Dockerfile`, `deploy.yml` |
| **CFG4** | Medium | `bunfig.toml` outlived the `bun.lock` that was deleted to stop bun being used, and `README.md` + `RUNBOOK.md` still recommend `bun install`. | `README.md:50`, `docs/RUNBOOK.md:18` |
| **CFG5** | Medium | The suite needs a local Postgres that no document tells you to start, and `CLAUDE.md` still advertises the suite as offline. | `tests/conftest.py:32-35`, `CLAUDE.md:38` |

**Sequencing.** CFG1 → CFG2 → CFG5 → CFG4 → CFG3. CFG1 first because it is the only one that is
currently producing wrong behaviour rather than wrong documentation. CFG2 second because its
regression test is what keeps the rest from re-drifting. CFG3 last because it ends in a deletion
that is the repository owner's call, not the implementer's — see §5.

CFG1 and CFG2 both touch `config.py` and `tests/test_config_env.py`; do them as two commits in
that order rather than in parallel, or the second rebases onto the first anyway.

---

## 2 · CFG1 — `_env_bool` turns a typo into a silently disabled subsystem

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
`y`, `t`, `enabled`, `True ` with a stray character, `Yes please` — also lands on `False`. So the
function is correct whenever the operator wanted false and wrong whenever they wanted true, with
no signal in either direction.

Thirteen settings run through it. Four are security flags, where an unrecognised value leaves the
protection off:

| Flag | Default | An unrecognised value means |
| --- | --- | --- |
| `ZLCG_SESSION_COOKIE_SECURE` | false | the session cookie ships without `Secure` behind TLS |
| `ZLCG_HSTS_ENABLED` | false | no HSTS header |
| `ZLCG_TRUST_PROXY_IP` | false | *fails safe* — the one case where false is the cautious answer |
| `ZLCG_DOCS_ENABLED` | false | `/docs` stays off — also fails safe |

The other nine are the feature gates (`ZLCG_STREAM_ENABLED`, `SEC`, `FERC`, `EIA`, `PUC`, `LLM`,
`EMBEDDINGS`, `ANALYSIS`, `MODELING_ENABLED`), and these default **true**. An operator who sets
`ZLCG_FERC_ENABLED=y` intending to be explicit about turning FERC on has just turned it off. The
symptom is a single `log.warning` in a startup log nobody is reading, and a permanently empty
FERC panel that looks exactly like the upstream being down. That is the shape of failure this
repository already has a rule about: `CLAUDE.md` §3.2, a missing number is recoverable and a
plausible wrong one is not. A subsystem silently off is the same defect one level up.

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

A strict parser turns every non-canonical value in the repository into a crash. **This was
checked and the answer is clean**, which is why the change is safe to land as one commit:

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
(`test_a_bad_integer_quota_raises_rather_than_silently_reverting`). Add its boolean twin, and
make it assert the *specific* thing that was broken rather than just that something raises:

- `ZLCG_FERC_ENABLED=y` raises, rather than leaving `config.FERC_ENABLED is False`
- `ZLCG_SESSION_COOKIE_SECURE=enabled` raises, rather than leaving it `False`
- every value in `_TRUE` and `_FALSE` still parses, both cases and with surrounding whitespace
- an unset variable still returns the default

Copy that file's existing `monkeypatch.delenv` teardown discipline — the autouse `_restore_config`
fixture reloads `config`, and a bad value still set when it runs makes the *fixture* raise, which
reports as an error in an unrelated test.

**Done when:** an unrecognised boolean names itself and stops the process, the nine feature gates
and four security flags cannot be silently inverted by a typo, and `pytest -q` is green with no
value anywhere in the repository needing to change.

---

## 3 · CFG2 — `.env.example` documents 16 of 44 variables, and three of its claims are false

### The measurement

Enumerated from the `_env_str` / `_env_int` / `_env_bool` / `os.environ.get` call sites under
`server/`, then diffed against the assignment lines in `.env.example`:

- **44** environment variables are read (43 as string literals, plus `DATABASE_URL` through
  `db.py:24`'s `DATABASE_URL_ENV` indirection)
- **16** appear in `.env.example`
- **28** do not

The undocumented 28: `EIA_API_KEY`, `OPENAI_API_KEY`, `ZLCG_ANALYSIS_ENABLED`,
`ZLCG_AUTH_EVENT_RETENTION_DAYS`, `ZLCG_DATA_DIR`, `ZLCG_EIA_ENABLED`,
`ZLCG_EMBEDDINGS_ENABLED`, `ZLCG_ENV`, `ZLCG_FERC_ENABLED`, `ZLCG_GIT_SHA`, `ZLCG_LLM_ENABLED`,
`ZLCG_LOG_LEVEL`, `ZLCG_MESSAGE_RETENTION_DAYS`, `ZLCG_MODELING_ENABLED`, `ZLCG_PUC_ENABLED`,
`ZLCG_RAG_SHUTDOWN_GRACE_SEC`, `ZLCG_REDIS_URL`, `ZLCG_RL_LOGIN_FAILS_PER_USERNAME`,
`ZLCG_RL_LOGIN_LOCKOUT_SEC`, `ZLCG_RL_LOGIN_PER_IP`, `ZLCG_RL_REGISTER_PER_IP`,
`ZLCG_SEC_ENABLED`, `ZLCG_SEC_USER_AGENT`, `ZLCG_SESSION_IDLE_TIMEOUT_DAYS`,
`ZLCG_SPA_CLIENT_DIR`, `ZLCG_STATE_BACKEND`, `ZLCG_STREAM_ENABLED`, `ZLCG_STREAM_MAX_CLIENTS`.

Add `ZLCG_FORWARDED_ALLOW_IPS` to the list of things an operator must set and cannot discover:
it is read by the shell in `Dockerfile`'s `CMD`, never by Python, so it appears in neither the
44 nor `.env.example` — yet the Dockerfile's own comment says it "is what an operator sets to the
REAL reverse-proxy address for a given deployment."

### The three false statements

`.env.example`'s header block says:

> NOT here: SEC_USER_AGENT. It is a hardcoded constant (config.py:323), not an environment
> variable -- change it in the file if you need a different contact address. The same is
> true of the FERC_ENABLED and SEC_ENABLED feature gates […]

All three clauses are wrong at `6e782c5`:

1. `SEC_USER_AGENT` **is** an environment variable — `config.py:1731` is
   `_env_str("ZLCG_SEC_USER_AGENT", "ZLCG Terminal zlinecapital@gmail.com")`, and
   `test_config_env.py` already pins that it takes effect.
2. `FERC_ENABLED` and `SEC_ENABLED` are likewise env-readable, and `deploy.yml:76`'s smoke test
   literally sets `ZLCG_SEC_ENABLED=false -e ZLCG_FERC_ENABLED=false` to boot the image without
   upstreams.
3. `config.py:323` is a row in the `UNIVERSE` ticker list. The other two line references in the
   same file are stale in the same way: `ferc_client.py:60` is a log line, the key read is
   `ferc_client.py:21`; `llm.py:50` is a `session.post`, the key read is `llm.py:25`.

This matters more than ordinary doc rot because of what the file *instructs*. It tells an
operator to edit source to change the SEC contact address — which is a code change, a rebuild and
an image push for something that is one environment variable. And `EIA_API_KEY`'s absence is the
failure `.env.example` exists to prevent: copy the template, fill in every line, and the EIA
subsystem is still dark, with `main.py:153` and `:356` logging the reason into a stream nobody
reads. `docker-compose.yml:34` passes `EIA_API_KEY` through; the template never asks for it.

### The fix

1. Rewrite the header block to state what is true now: everything is environment-readable; the
   `ZLCG_*` settings are read at **import**, so they need a restart, while the four API keys are
   read at **call time**; nothing loads `.env` for you.
2. Add the missing variables, grouped as the file already groups them, each with the one-line
   "what happens without it" the existing entries carry. Do not dump 28 bare `NAME=` lines —
   the file's value is its prose, and a template that lists everything and explains nothing is
   how it drifted in the first place.
3. Fix the three line references, or drop the line numbers and cite symbols instead. Symbols are
   the better choice here: `config.py` is 2,000+ lines and every prior line reference in this
   file has already gone stale once.
4. Add `ZLCG_FORWARDED_ALLOW_IPS` with a note that it is consumed by the container's `CMD`, not
   by `server/`.

### The regression test — this is the durable half

Without it, this section is a one-time cleanup that drifts again the next time someone adds a
knob. Add to `tests/test_config_env.py`: scan `server/**/*.py` for the env-name literals, parse
the `^#?\s*([A-Z_0-9]+)=` lines out of `.env.example`, and assert the code set is a subset of
the documented set. This is the same shape as the modeling suite's roster pins and
`test_the_audit_covers_every_model_type` — a test whose job is to fail when someone adds
something and forgets the paperwork.

Three traps in writing it:

- **`DATABASE_URL` is read through a constant**, `db.py:24`'s `DATABASE_URL_ENV`, so a regex over
  call sites misses it and the test would demand you *remove* it from the template. Scan for the
  constant too, or seed the expected set with it and say why in a comment.
- **`OPENAI_API_KEY` is documented in prose only**, as a fallback name inside
  `EMBEDDINGS_API_KEY`'s paragraph, and giving it its own assignment line would imply the wrong
  thing. Take a narrow named exemption with a comment — the precedent is
  `test_modeling_no_fabrication.py`'s `_COUNTER_SEED`, which is matched on an exact tuple
  precisely so it cannot quietly widen.
- **Scan `server/` only.** `tests/conftest.py` reads `TEST_DATABASE_URL`, which is a test-harness
  variable and must not be pushed into an operator-facing template.

**Done when:** every variable `server/` reads appears in `.env.example`, no statement in that file
contradicts `config.py`, and adding a new `_env_*` call without documenting it turns the suite
red.

---

## 4 · CFG5 — the suite needs a database nothing tells you to start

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
and set `DATABASE_URL` to port **5432**. A developer's machine gets neither, and falls back to the
literal above on port **5433**.

The string `5433` appears nowhere in `docs/`, `README.md` or `CLAUDE.md`. `conftest.py:64`'s own
docstring says "`docs/RUNBOOK.md` section 1 documents how to stand one up locally" — RUNBOOK §1
documents `DATABASE_URL` for pointing the *application* at Supabase and says nothing about a local
test instance, `TEST_DATABASE_URL`, or the port. So the pointer names a document that does not
contain the thing.

And `CLAUDE.md:38` still reads:

> Tests — 1085 passing on this branch, fully offline, no secrets needed. Run before every commit.

Both halves are now wrong, and it is the first instruction every contributor and every Claude
session reads.

**The fix.** Add the local test-database recipe to RUNBOOK §1 — the `docker run` one-liner with
`-p 5433:5432` and `POSTGRES_DB=zlcg_test`, the `TEST_DATABASE_URL` override, and why the port
differs from CI's. Correct `CLAUDE.md:38` to say the suite needs a local Postgres and point at
that section. `docker-compose.yml` already carries a comment with the equivalent one-liner for the
application; keep the two consistent rather than inventing a second recipe.

Note the deliberate safety behaviour while you are in there, and keep it: `reset_zlcg_schema`
refuses to run against a database whose name lacks `test`, which is what stops an exported
production `DATABASE_URL` from being dropped by a test run. Documentation should point at that
guard, not around it.

**Done when:** a fresh clone can get to a green `pytest -q` by following written instructions
only, and no document claims the suite is offline.

---

## 5 · CFG4 — `bunfig.toml` outlived the lockfile that was deleted to stop bun being used

Four separate places forbid bun, with a measured reason: `run-dev.sh:1-16` refuses to start
without Node because "Bun's `net.Socket` shim has no `destroySoon()`. The dev proxy calls it,
which crashes the whole process — and the visible symptom is not a crash but the frontend quietly
falling back to demo data." `tests.yml:323` and `Dockerfile:20` both say node, not bun.
`DEPLOYABILITY.md:256-258` recommended deleting `bun.lock` "or the image build is one careless
`bun install` away from a different dependency tree," and `RELIABILITY-OPS-PLAN.md:349` repeats it.

`bun.lock` **was** deleted, in `5384545`. Two things it left behind:

- **`zentinel-ai/bunfig.toml` is still committed**, still configuring bun installs —
  `saveTextLockfile`, a 24-hour `minimumReleaseAge` supply-chain guard and a six-package
  exclusion list. It governs a package manager no supported path uses, and its supply-chain
  guard protects nothing, because the `npm ci` that CI and the Dockerfile actually run does not
  read it.
- **`README.md:50` and `docs/RUNBOOK.md:18` both still say `npm install # or `bun install``** —
  the two documents a new contributor reads first, recommending the one action every other file
  in the repository is written to prevent. With `bun.lock` now gone, following that advice no
  longer even produces a *tracked* divergence; it generates a fresh unpinned tree silently.

**The fix.** Delete `zentinel-ai/bunfig.toml`. Strike "or `bun install`" from both documents. If
bun is genuinely wanted as a supported install path, that is a decision that needs the
`destroySoon()` problem solved first, and it is not this task.

**Done when:** no committed file configures bun, and no document recommends it.

---

## 6 · CFG3 — `vercel.json` describes a deployment this application cannot run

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
construction** and documented as such — the quote cache (`cache.py`), the modeling stores, both
WebSocket registries and the LLM budget are process dicts (`INDUSTRY-READINESS.md` O1), the
Dockerfile runs `--workers 1` with a comment saying that is "not a placeholder," and the terminal
depends on background refresh loops started in `main.py`'s lifespan plus two long-lived WebSocket
endpoints. None of that survives a serverless function. The routing block also splits the
frontend away from the backend, which is the exact arrangement `server/spa.py` exists to avoid —
one process, one origin, and therefore no CORS-with-credentials surface at all.

It also contradicts the tree around it. `DEPLOYABILITY.md:215-218` lists `vercel.json` by name
among the platform files "**Verified absent from the entire tree**." It is not absent: `21a4f3b`,
*"feat: added vercel.json"*, 2026-07-28, by a different contributor, touching only that file, and
nothing in the repository references it. The deployment work that landed afterwards went a
different way entirely — a container image, `docker-compose.yml`, and `deploy.yml` pushing to
GHCR with the deploy step deliberately left as a placeholder because, in its own words, the
target "is a platform decision nobody has made yet."

**Recommendation: delete it.** Its only current function is to mislead — it is the sort of file
someone finds while looking for the deploy path, and it points at a target that would produce a
terminal with no live data and no WebSockets. If the file is instead meant to be kept as a
record of an option someone is considering, it needs a header saying so, and the argument in
this section belongs next to it.

**This one needs the owner's sign-off before the deletion lands.** It was added by a different
contributor in a deliberate commit, and there may be a reason not visible in the tree — a Vercel
project already pointed at this repository, for instance, in which case removing the file changes
what that project builds. Raise it, get an answer, then act. Do not delete it unilaterally, and
do not leave it in place silently either.

**Done when:** the repository contains exactly one described deployment shape, and whichever way
`vercel.json` is resolved, `DEPLOYABILITY.md`'s "verified absent" line matches the tree.

---

## 7 · Explicitly out of scope

Each of these looks like a configuration issue and is not, or is not this task:

- **`deploy.yml`'s deploy job ends in `exit 1`.** Deliberate, and its comment gives the argument:
  filling in a guessed SSH host or cloud API call "would look like a working deploy path and
  silently do nothing real." It unblocks when the platform decision (PLAT1–PLAT4) is made, not
  before.
- **`codeql.yml` is `workflow_dispatch`-only.** Blocked by repository ownership, not by config —
  the repo is private under a personal account, and Code Security needs an organization on Team
  or Enterprise. The workflow's own header documents this correctly.
- **`environment: production` does not actually gate on approval.** Needs repository admin to add
  a required-reviewer rule; this collaborator has push, not admin. Already stated plainly in
  `deploy.yml`'s header — that is the right handling for something outside your control.
- **No `pyproject.toml`; `pytest.ini` and `ruff.toml` are separate files.** Works, both are
  explicit and commented, and consolidating is churn with no behaviour change.
- **`package.json` carries no `version`.** Real (`INDUSTRY-READINESS.md` S5) but it is release
  engineering, and `deploy.yml` already tags images by commit SHA, which is the part that makes
  rollback possible.
- **The ruff gate is still non-blocking.** A code-quality decision with a stated flip condition,
  not a configuration defect. Worth knowing that the count it names has moved: `ruff.toml` and
  `tests.yml` both say 7 pre-existing violations; `ruff check --statistics server/` reports **9**
  today (3 `F841`, 2 `E702`, 2 `E741`, 2 `F401`). If you touch nothing else here, correct that
  number — a gate whose flip condition is measured against a stale figure never flips.

---

## 8 · Working protocol

- **Isolate first.** Parallel sessions run in this checkout; use a worktree branched from
  `origin/main`, never push to `main`. `origin/main` moved 151 commits under the checkout this
  plan was written against — re-fetch and re-verify immediately before committing, not just at
  the start.
- **One commit per finding**, in the §1 sequencing order. CFG1 and CFG2 both edit `config.py` and
  `test_config_env.py`; landing them separately is what makes the boolean change reviewable on
  its own.
- **Verify before committing:**
  ```bash
  .venv/Scripts/python.exe -m pytest -q          # needs the local test Postgres -- see CFG5
  .venv/Scripts/python.exe -m ruff check server/
  ```
- **Say what you could not check.** If the test Postgres is not up, the suite does not merely
  fail — a large part of it cannot run at all, and reporting "tests pass" from a partial
  collection is the failure mode `CLAUDE.md` §7 names.

## 9 · Ledger — update when each lands

| # | Item | State | Notes |
| --- | --- | --- | --- |
| CFG1 | `_env_bool` raises on an unrecognised value | ⬜ Open | Verified safe to land: every value in the repo today is canonical |
| CFG2 | `.env.example` completeness + the drift test | ⬜ Open | 28 undocumented; 3 false statements; 3 stale line refs |
| CFG5 | Local test Postgres documented; `CLAUDE.md:38` corrected | ⬜ Open | Port 5433 appears in no document |
| CFG4 | `bunfig.toml` deleted; `bun install` struck from both docs | ⬜ Open | `bun.lock` already went in `5384545` |
| CFG3 | `vercel.json` resolved | ⬜ Open | **Needs the owner's decision first** — added by another contributor |
