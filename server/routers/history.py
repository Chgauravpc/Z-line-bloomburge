import asyncio
from datetime import timezone
from typing import Optional

import pandas as pd
from fastapi import APIRouter, HTTPException, Query

from server import yf_client
from server.cache import cache
from server.config import HISTORY_CACHE_TTL_SEC, PERIOD_MAP
from server.models import HistoryPoint, HistoryResponse

router = APIRouter()


async def _load(ticker: str, period: str, fallback: Optional[str] = None) -> HistoryResponse:
    yf_period, yf_interval = PERIOD_MAP[period]
    df = await asyncio.to_thread(yf_client.fetch_history, ticker, yf_period, yf_interval)

    if df.empty and period == "1D" and fallback is None:
        # intraday bars unavailable (weekend/holiday/no data yet) -- fall back one tier
        return await _load(ticker, "5D", fallback="5D")

    points = []
    for idx, row in df.iterrows():
        try:
            vol = row["Volume"]
            points.append(HistoryPoint(
                t=idx.to_pydatetime().astimezone(timezone.utc).isoformat(),
                o=round(float(row["Open"]), 2), h=round(float(row["High"]), 2),
                l=round(float(row["Low"]), 2), c=round(float(row["Close"]), 2),
                v=0 if pd.isna(vol) else int(vol),
            ))
        except Exception:
            continue

    return HistoryResponse(ticker=ticker, period=period, fallback=fallback, points=points)


@router.get("/api/history/{ticker}", response_model=HistoryResponse)
async def get_history(ticker: str, period: str = Query("1D")):
    ticker = ticker.upper()
    period = period.upper()
    if period not in PERIOD_MAP:
        raise HTTPException(400, f"unknown period '{period}'")

    cache_key = f"hist:{ticker}:{period}"
    age = cache.age_seconds(cache_key)
    if age is not None and age < HISTORY_CACHE_TTL_SEC:
        return cache.get(cache_key)

    result = await _load(ticker, period)
    cache.set(cache_key, result)
    return result
