"""D6: the user's own watchlist, moved from browser localStorage to the server so it
survives clearing site data and follows the user across devices -- server/profile.py's
GET/PUT precedent, applied to a plain set of symbols. No custody implications here (unlike
positions/demo_orders): a watchlist is a filter preference, nothing more.
"""

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from server.auth import get_current_user
from server.db import get_db

log = logging.getLogger("zlcg.watchlist")

router = APIRouter()


class WatchlistAddRequest(BaseModel):
    symbol: str


@router.get("/api/watchlist", response_model=list[str])
def list_watchlist(user=Depends(get_current_user)):
    with get_db() as db:
        rows = db.execute(
            "SELECT symbol FROM watchlist_items WHERE user_id = %s ORDER BY symbol",
            (user["id"],),
        ).fetchall()
    return [r["symbol"] for r in rows]


@router.post("/api/watchlist", status_code=204)
def add_to_watchlist(body: WatchlistAddRequest, user=Depends(get_current_user)):
    symbol = body.symbol.strip().upper()
    if not symbol:
        raise HTTPException(400, "symbol is required")
    now = datetime.now(timezone.utc).isoformat()
    with get_db() as db:
        db.execute(
            """INSERT INTO watchlist_items (user_id, symbol, added_at) VALUES (%s, %s, %s)
               ON CONFLICT (user_id, symbol) DO NOTHING""",
            (user["id"], symbol, now),
        )


@router.delete("/api/watchlist/{symbol}", status_code=204)
def remove_from_watchlist(symbol: str, user=Depends(get_current_user)):
    with get_db() as db:
        db.execute(
            "DELETE FROM watchlist_items WHERE user_id = %s AND symbol = %s",
            (user["id"], symbol.strip().upper()),
        )
