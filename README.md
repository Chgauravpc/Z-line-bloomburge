# Z-Line Capital Group

ZLCG Portal is a market terminal with a React frontend and a FastAPI backend.

## Stack

- Frontend: `zentinel-ai/` — TanStack Start (React 19 + Vite + Tailwind), file-based routing
- Backend: FastAPI in `server/`
- Data sources: `yfinance` and public FRED CSV endpoints
- Storage: SQLite (`zlcg.db`, created automatically on first run) for accounts and encrypted messages
- Messaging: end-to-end encrypted (Olm / Double Ratchet -- the same protocol lineage as Signal) via `@matrix-org/olm`, vendored into `static/vendor/`

## Data Model

The terminal ships with a curated equity universe in `server/config.py`:

- The first 100 names are the fixed headline universe used by the terminal UI.
- The remaining symbols extend coverage to the S&P Composite 1500 (large-, mid- and
  small-cap), for **1,513 tickers** in total.
- Every name is tagged with its **GICS sector** (the 11 standard sectors: Information
  Technology, Financials, Health Care, Consumer Discretionary, Consumer Staples,
  Communication Services, Energy, Industrials, Materials, Real Estate, Utilities). The
  Universe, Screener, Earnings, Heatmap, Feed, and News tabs all filter by sector (Feed and
  News map their rows to a sector through the universe), and the filter options are derived
  live from the data — no hardcoded sector list.
- Quote, fundamentals, earnings, world markets, and macro data are merged at runtime from the backend cache.

## Refresh Cadence

- Quotes refresh continuously in the background.
- The quote loop waits `QUOTES_REFRESH_SEC` (120s) *between* cycles, so the effective cadence is that sleep plus the sweep itself -- a full 1,513-ticker sweep measures ~216s when healthy (measured 2026-07-24), so `QUOTES_TIMEOUT_SEC` is 420s.
- Fundamentals and earnings refresh on longer intervals so the app stays responsive without unnecessary upstream traffic.

## Run locally

**Python, Git, and Node are the prerequisites.** Node became one when the React app
replaced the old single-file `index.html` terminal; the *backend alone* still needs only
Python. `static/vendor/olm.js` and `olm.wasm` are committed, so there is nothing to vendor.

1. Install Python dependencies (3.10+; 3.13 in use):

   ```bash
   python -m venv .venv
   .venv/bin/pip install -r requirements.txt      # .venv/Scripts/pip on Windows
   ```

2. Install frontend dependencies:

   ```bash
   cd zentinel-ai && npm install                  # or `bun install`
   ```

Then pick one of two ways to run it. Both put the API and the UI on **one origin**, which
is what lets the session cookie and the `/ws` quote stream work without CORS.

**Working on the frontend** — Vite serves the UI with hot reload and proxies the API:

```bash
uvicorn server.main:app --reload                  # terminal 1, port 8000
cd zentinel-ai && npm run dev                     # terminal 2, port 8080
```

Open <http://127.0.0.1:8080>. Point the proxy elsewhere with `ZLCG_BACKEND_URL`.

**Running it for real** — build once, and uvicorn serves everything itself:

```bash
cd zentinel-ai && npm run build
uvicorn server.main:app
```

Open <http://127.0.0.1:8000>. Without that build the API still runs and `/` says so.

**Expect an empty grid for the first ~3-4 minutes** while the first 1,513-ticker sweep lands -- see
`docs/RUNBOOK.md`. API keys are read from the environment at call time and are not loaded
from `.env` automatically; `docs/RUNBOOK.md` §1 shows how to source them.

## Documentation

Engineering documentation lives in [`docs/`](docs/): architecture, verified upstream data
contracts, database schema, and an operational runbook.

API routes live under `/api/*`. Everything else is a client route: after
`npm run build`, FastAPI serves the built React app for those paths (`server/spa.py`)
and reserves `/api`, `/ws` and `/vendor` for itself, so an unknown endpoint still returns a
JSON 404 rather than a page.

## Messaging (MSG tab)

Real accounts, real end-to-end encryption -- the server never sees plaintext message
content or private keys, only ciphertext and public key material (`server/db.py`,
`server/routers/{auth,keys,messages}.py`). Each browser generates its own Olm identity
on first login, encrypted at rest in IndexedDB with a key derived from your password
(PBKDF2); messages use a Double Ratchet, so every message gets a fresh key (forward
secrecy). Known limitations, by design:

- **Single-device**: logging in from a new browser creates a new identity -- there's no
  cross-device key sync/linking (that's a substantial separate protocol Signal itself
  implements on top of the base Double Ratchet).
- **No safety-number verification UI**: identity keys aren't manually verified
  out-of-band, so a malicious server could in principle swap keys during the initial
  handshake with a new contact. The Double Ratchet's confidentiality and forward secrecy
  guarantees hold regardless; this only affects protection against that specific
  active-MITM scenario.
- This has not been through an independent security audit.

## Z-Line Copilot — AI analyst in the terminal
Adds an AI assistant to the ZLCG terminal, accessible from the `bbg>` command bar.

### What it does
- New terminal command: `AI <question>` (e.g. `AI what is the 10 year yield right now?`)
- Answers appear in a new amber Copilot panel above the command bar
  (close with the `[x]` button or `Esc`)
- The backend calls Claude (Anthropic API) in an **agent loop with tools**:
  the model can look up live data from our existing cache (`get_quote`,
  `get_macro`) instead of guessing numbers, then answers in terminal style

### Changes
- **`server/routers/copilot.py`** (new) — `POST /api/copilot` endpoint, Claude
  tool-runner loop, and cache-backed tools
- **`server/main.py`** — register the copilot router
- **`index.html`** — `AI` command branch in the command handler, copilot panel
  (HTML/CSS), and `askCopilot` / panel show-hide functions
- **`requirements.txt`** — add `anthropic`

### Setup
The endpoint reads the API key from the `ANTHROPIC_API_KEY` environment
variable — **no key is stored in code or in this repo.**

Without a key set, the feature degrades gracefully: `AI <question>` returns
`COPILOT OFFLINE: no API key configured yet` — the full pipeline is testable
with no account and no cost. Once a key is set (`setx ANTHROPIC_API_KEY ...`
on Windows, then restart the server), live answers work with zero code changes.

### How to test
1. `pip install -r requirements.txt`
2. `uvicorn server.main:app --reload`
3. Open the terminal, type `AI hello` in the `bbg>` bar
4. Expect the Copilot panel with the OFFLINE message (or a live answer if you
   have a key configured)
