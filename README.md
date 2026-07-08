# Z-Line Capital Group

ZLCG Portal is a lightweight market terminal demo with a Vite frontend and a FastAPI backend.

## Stack

- Frontend: Vite + static HTML/CSS/JS in `index.html`
- Backend: FastAPI in `server/`
- Data sources: `yfinance` and public FRED CSV endpoints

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