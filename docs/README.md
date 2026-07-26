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
| [MODELING.md](MODELING.md) | The Excel model builder — why the LLM cannot write a number into a cell |
| [OPTIONS.md](OPTIONS.md) | The options calculator — why it sits beside the live quote and not in the model builder |
| [RUNBOOK.md](RUNBOOK.md) | Running it, diagnosing it, recovering it, deploying it (§9) |

## Quick facts

| | |
|---|---|
| Language / runtime | Python 3.13 (3.10+ required — union syntax `X \| None` is used) |
| Web framework | FastAPI + uvicorn |
| Frontend | `zentinel-ai/` — TanStack Start (React 19 + Vite + Tailwind), file-based routing. Vite serves it in dev and proxies the API; `npm run build` lets FastAPI serve it instead (`server/spa.py`). Same origin either way |
| Databases | SQLite — `zlcg.db` (auth/messaging), `ferc.db`, `rag.db`, plus the EIA/PUC stores |
| Tests | `pytest -q`, fully offline |
| Runtime dependencies | see `requirements.txt` |
| Node / npm | **Required for the frontend** since it replaced `index.html` in mid-2026. The backend still runs on Python alone; older text here claiming Node is unused predates that change. |

## Conventions used in these docs

- **VERIFIED** marks a fact observed against the live source, with the date. Trust these.
- **ASSUMED** marks something inferred but not exercised. Treat these as bugs in waiting.
- Code references are `file.py:line` and were accurate at the last revision date below.

Last verified against a running system: **2026-07-19**.
