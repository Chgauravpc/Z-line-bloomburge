# Z-Line Capital Group

ZLCG Portal is a lightweight market terminal demo with a Vite frontend and a FastAPI backend.

## Stack

- Frontend: Vite + static HTML/CSS/JS in `index.html`
- Backend: FastAPI in `server/`
- Data sources: `yfinance` and public FRED CSV endpoints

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

1. Install Node.js dependencies:

   ```bash
   npm install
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