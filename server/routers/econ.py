from fastapi import APIRouter

from server.cache import cache
from server.config import ECON_REFRESH_SEC, YIELD_TENOR_ORDER
from server.models import EconResponse, MacroTile, YieldPoint

router = APIRouter()

STALE_AFTER_SEC = 2 * ECON_REFRESH_SEC


def _stale(key: str) -> bool:
    age = cache.age_seconds(key)
    return age is None or age > STALE_AFTER_SEC


def _tile(label: str, cache_key: str, fmt) -> MacroTile:
    val = cache.get(cache_key)
    stale = _stale(cache_key) or val is None
    return MacroTile(l=label, v=fmt(val) if val is not None else "N/A", stale=stale)


@router.get("/api/econ", response_model=EconResponse)
def get_econ():
    yields = []
    for tenor in YIELD_TENOR_ORDER:
        key = f"yield:{tenor}"
        val = cache.get(key)
        yields.append(YieldPoint(t=tenor, r=val, stale=_stale(key) or val is None))

    macros = [
        _tile("FED FUNDS", "macro:FED FUNDS", lambda v: f"{v:.2f}%"),
        _tile("10Y YIELD", "yield:10Y", lambda v: f"{v:.2f}%"),
        _tile("2/10 SPREAD", "macro:2/10 SPREAD", lambda v: f"{'+' if v >= 0 else ''}{v:.0f}bps"),
        _tile("VIX", "vix", lambda v: f"{v:.2f}"),
        _tile("DXY", "dxy", lambda v: f"{v:.2f}"),
        _tile("PCE INFL", "macro:PCE INFL", lambda v: f"{v:.1f}%"),
        _tile("UNEMPLOY", "macro:UNEMPLOY", lambda v: f"{v:.1f}%"),
        _tile("GDP Q/Q", "macro:GDP Q/Q", lambda v: f"{'+' if v >= 0 else ''}{v:.1f}%"),
    ]
    return EconResponse(yields=yields, macros=macros)
