"""D6: the demo order blotter, moved from browser localStorage to the server.

Reintroduces a feature removed twice (git 924d2a3 and its recovery-undo) for being "shaped
like a broker" -- kept explicitly a DEMO log here too: this terminal executes nothing, there
is no order endpoint anywhere else in this API, and a ticket recorded here is never routed
to any market. See order-ticket.tsx's UI copy, which says exactly that.
"""

import logging
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from server.auth import get_current_user
from server.db import get_db

log = logging.getLogger("zlcg.demo_orders")

router = APIRouter()

# Matches the removed orders.ts's MAX exactly -- a blotter is a recent-activity view, not an
# archive, and an ever-growing table is the same unbounded-growth bug cache.py's TTLCache
# warns against one level down.
MAX_DEMO_ORDERS_PER_USER = 100


class DemoOrderCreate(BaseModel):
    symbol: str
    side: Literal["BUY", "SELL"]
    qty: float
    orderType: Literal["MKT", "LMT"]
    limitPrice: float | None = None
    price: float


class DemoOrderOut(BaseModel):
    id: int
    symbol: str
    side: str
    qty: float
    orderType: str
    limitPrice: float | None
    price: float
    createdAt: str


@router.get("/api/demo-orders", response_model=list[DemoOrderOut])
def list_demo_orders(user=Depends(get_current_user)):
    with get_db() as db:
        rows = db.execute(
            """SELECT id, symbol, side, qty, order_type AS "orderType",
                      limit_price AS "limitPrice", price, created_at AS "createdAt"
               FROM demo_orders WHERE user_id = %s
               ORDER BY created_at DESC, id DESC""",
            (user["id"],),
        ).fetchall()
    return rows


@router.post("/api/demo-orders", response_model=DemoOrderOut)
def record_demo_order(body: DemoOrderCreate, user=Depends(get_current_user)):
    symbol = body.symbol.strip().upper()
    if not symbol:
        raise HTTPException(400, "symbol is required")
    if not (body.qty > 0):
        raise HTTPException(400, "qty must be positive")

    now = datetime.now(timezone.utc).isoformat()
    with get_db() as db:
        row = db.execute(
            """INSERT INTO demo_orders
                    (user_id, symbol, side, qty, order_type, limit_price, price, created_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               RETURNING id, symbol, side, qty, order_type AS "orderType",
                         limit_price AS "limitPrice", price, created_at AS "createdAt\"""",
            (user["id"], symbol, body.side, body.qty, body.orderType, body.limitPrice,
             body.price, now),
        ).fetchone()

        # Keep only the MAX_DEMO_ORDERS_PER_USER most recent -- matches the old local
        # store's `.slice(0, MAX)`, which actually discarded anything past the cap rather
        # than merely hiding it.
        db.execute(
            """DELETE FROM demo_orders WHERE user_id = %s AND id NOT IN (
                   SELECT id FROM demo_orders WHERE user_id = %s
                   ORDER BY created_at DESC, id DESC LIMIT %s
               )""",
            (user["id"], user["id"], MAX_DEMO_ORDERS_PER_USER),
        )
    return row


@router.delete("/api/demo-orders", status_code=204)
def clear_demo_orders(user=Depends(get_current_user)):
    with get_db() as db:
        db.execute("DELETE FROM demo_orders WHERE user_id = %s", (user["id"],))
