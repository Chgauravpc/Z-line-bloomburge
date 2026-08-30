from fastapi import APIRouter

from server.cache import cache
from server.config import WORLD_COMMODITIES, WORLD_CRYPTO, WORLD_FX, WORLD_INDICES
from server.models import WorldResponse, WorldRow

router = APIRouter()


def _rows(pairs: list[tuple[str, str]], quotes: dict) -> list[WorldRow]:
    out = []
    for name, sym in pairs:
        q = quotes.get(sym)
        if not q:
            continue
        out.append(WorldRow(n=name, sym=sym, v=q["v"], c=q.get("c"), basis=q["basis"]))
    return out


@router.get("/api/world", response_model=WorldResponse)
def get_world():
    quotes = cache.get("world") or {}
    as_of = cache.updated_at("world")
    return WorldResponse(
        asOf=as_of.isoformat() if as_of else None,
        idx=_rows(WORLD_INDICES, quotes),
        fx=_rows(WORLD_FX, quotes),
        cmd=_rows(WORLD_COMMODITIES, quotes),
        cry=_rows(WORLD_CRYPTO, quotes),
    )
