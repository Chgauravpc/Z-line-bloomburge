"""D6: the user's own position notes, moved from browser localStorage to the server.

Still "notes to self," not a real holding or execution record -- only the storage location
changed. See positions.ts's own (now-updated) docstring and CLAUDE.md's ledger for the
record of that decision being revisited deliberately.
"""

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from server.auth import get_current_user
from server.db import get_db

log = logging.getLogger("zlcg.positions")

router = APIRouter()


class PositionAddRequest(BaseModel):
    symbol: str
    shares: float
    avgCost: float


class PositionOut(BaseModel):
    id: int
    symbol: str
    shares: float
    avgCost: float


@router.get("/api/positions", response_model=list[PositionOut])
def list_positions(user=Depends(get_current_user)):
    with get_db() as db:
        rows = db.execute(
            'SELECT id, symbol, shares, avg_cost AS "avgCost" FROM positions '
            "WHERE user_id = %s ORDER BY symbol",
            (user["id"],),
        ).fetchall()
    return rows


@router.post("/api/positions", response_model=PositionOut)
def add_position(body: PositionAddRequest, user=Depends(get_current_user)):
    """Averages into an existing lot by symbol rather than ever holding two rows for the
    same symbol -- the exact rule positions.ts's own add() already followed client-side.
    Done as one atomic upsert rather than a read-then-write, so two submissions racing each
    other can never average one of them away."""
    symbol = body.symbol.strip().upper()
    if not symbol:
        raise HTTPException(400, "symbol is required")
    if not (body.shares > 0):
        raise HTTPException(400, "shares must be positive")
    if not (body.avgCost > 0):
        raise HTTPException(400, "avgCost must be positive")

    now = datetime.now(timezone.utc).isoformat()
    with get_db() as db:
        row = db.execute(
            """INSERT INTO positions (user_id, symbol, shares, avg_cost, updated_at)
                    VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (user_id, symbol) DO UPDATE SET
                    avg_cost = (positions.avg_cost * positions.shares
                                + excluded.avg_cost * excluded.shares)
                               / (positions.shares + excluded.shares),
                    shares = positions.shares + excluded.shares,
                    updated_at = excluded.updated_at
               RETURNING id, symbol, shares, avg_cost AS "avgCost\"""",
            (user["id"], symbol, body.shares, body.avgCost, now),
        ).fetchone()
    return row


@router.delete("/api/positions/{position_id}", status_code=204)
def remove_position(position_id: int, user=Depends(get_current_user)):
    with get_db() as db:
        db.execute(
            "DELETE FROM positions WHERE id = %s AND user_id = %s",
            (position_id, user["id"]),
        )
