# ZLCG Portal — Engineering Documentation

Reference documentation for the Z-Line Capital Group market terminal.

## Read this first

**These documents exist because the code is the cheap part.**

Any competent engineer can rewrite `ferc_client.py` in a day. What cannot be rewritten in
a day is the knowledge of *what the upstream data actually looks like* — that
`data.ferc.gov` nests its catalog under hyphenated `data-assets`/`data-sets`, that PUDL
models Form 1 as long tagged tables, that FERC's "Entities to Entities" is a disclosure
list and not an ownership hierarchy. Every one of those facts cost a live API key, a real
request, and in several cases a wrong answer that looked right.

If this repository were deleted tomorrow, [DATA-CONTRACTS.md](DATA-CONTRACTS.md) is the
document that would save the most time. Guard it accordingly, and update it whenever an
upstream shape is observed to change.

## Contents

| Document | Answers |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | How the system is put together and why it is shaped this way |
| [DATA-CONTRACTS.md](DATA-CONTRACTS.md) | What each upstream source actually returns, verified on the wire |
| [SCHEMA.md](SCHEMA.md) | Both databases, every table, and what one row means |
| [RUNBOOK.md](RUNBOOK.md) | Running it, diagnosing it, recovering it |

## Quick facts

| | |
|---|---|
| Language / runtime | Python 3.13 (3.10+ required — union syntax `X \| None` is used) |
| Web framework | FastAPI + uvicorn |
| Frontend | One file, `index.html`, ~2,330 lines, vanilla JS, no build step |
| Databases | SQLite ×2 — `zlcg.db` (auth/messaging), `ferc.db` (regulatory data) |
| Backend size | ~4,300 lines across 28 modules |
| Tests | 70, `pytest -q`, fully offline |
| Runtime dependencies | 8 (see `requirements.txt`) |
| Node / npm | **Not used.** Ignore any README text claiming otherwise. |

## Conventions used in these docs

- **VERIFIED** marks a fact observed against the live source, with the date. Trust these.
- **ASSUMED** marks something inferred but not exercised. Treat these as bugs in waiting.
- Code references are `file.py:line` and were accurate at the last revision date below.

Last verified against a running system: **2026-07-19**.
