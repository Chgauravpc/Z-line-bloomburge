from fastapi import APIRouter

from server import stream_client

router = APIRouter()


@router.get("/api/stream/health")
def stream_health():
    """Is the tick stream actually alive? Public, like the other quote surfaces.

    last_tick_age_sec is null before the first tick and grows out of hours -- the market
    being closed is not a fault, so this reports facts rather than a health verdict.
    """
    return stream_client.stats()
