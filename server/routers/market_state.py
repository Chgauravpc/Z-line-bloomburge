from fastapi import APIRouter

from server import market_calendar

router = APIRouter()


@router.get("/api/market-state")
def get_market_state():
    return market_calendar.market_state()
