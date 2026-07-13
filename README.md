# Z-Line Capital Group

ZLCG Portal is a lightweight market terminal demo with a Vite frontend and a FastAPI backend.

## Stack

- Frontend: Vite + static HTML/CSS/JS in `index.html`
- Backend: FastAPI in `server/`
- Data sources: `yfinance` and public FRED CSV endpoints
- Storage: SQLite (`zlcg.db`, created automatically on first run) for accounts and encrypted messages
- Messaging: end-to-end encrypted (Olm / Double Ratchet -- the same protocol lineage as Signal) via `@matrix-org/olm`, vendored into `static/vendor/`

## Data Model

The terminal ships with a curated equity universe in `server/config.py`:

- The first 100 names are the fixed headline universe used by the terminal UI.
- The remaining symbols extend coverage to the broader S&P 500-style universe.
- Quote, fundamentals, earnings, world markets, and macro data are merged at runtime from the backend cache.

## Refresh Cadence

- Quotes refresh continuously in the background.
- The quote loop waits 30 seconds between cycles, but the effective cadence is slower because the bulk download over the full universe takes time on top of the sleep interval.
- Fundamentals and earnings refresh on longer intervals so the app stays responsive without unnecessary upstream traffic.

## Run locally

1. Install Node.js dependencies (**required even to run the backend alone** -- `npm install` vendors the Olm encryption library's browser assets into `static/vendor/`, which the backend serves):

   ```bash
   npm install
   cp node_modules/@matrix-org/olm/olm.js node_modules/@matrix-org/olm/olm.wasm static/vendor/
   ```

2. Install Python dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Start the backend:

   ```bash
   uvicorn server.main:app --reload
   ```

4. Build or preview the frontend:

   ```bash
   npm run build
   npm run preview
   ```

The FastAPI app serves `index.html` at `/`, and API routes live under `/api/*`.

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