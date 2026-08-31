from typing import Optional

from pydantic import BaseModel


class UniverseItem(BaseModel):
    r: int
    t: str
    n: str
    s: str
    p: Optional[float] = None
    chg: Optional[float] = None
    mc: Optional[float] = None
    pe: Optional[float] = None
    div: Optional[float] = None
    hi52: Optional[float] = None
    lo52: Optional[float] = None
    beta: Optional[float] = None
    eps: Optional[float] = None
    epsE: Optional[float] = None
    # SEC as-filed quarterly EPS -- independent of the earnings-calendar date, and never used
    # to fill `eps` above. Conflating the two used to let a filed figure from an unrelated
    # period pose as this quarter's reported print; see routers/universe.py.
    epsFiled: Optional[float] = None
    rev: Optional[float] = None
    revE: Optional[float] = None
    eDate: Optional[str] = None
    eDatePast: bool = False
    shares: Optional[float] = None
    epsTTM: Optional[float] = None


class HistoryPoint(BaseModel):
    t: str
    o: float
    h: float
    # E741 reads `l` as ambiguous, which is right for a local and wrong here: these are OHLCV
    # wire keys, single-character on purpose because a history response is thousands of points.
    # The frontend consumes them as `c.l` in chart-panel.tsx and mirrors the shape in
    # lib/repositories/types.ts, so renaming this is an API break, not a lint fix.
    l: float  # noqa: E741
    c: float
    v: int


class HistoryResponse(BaseModel):
    ticker: str
    period: str
    fallback: Optional[str] = None
    points: list[HistoryPoint]


class WorldRow(BaseModel):
    n: str
    sym: str
    v: float
    c: Optional[float] = None
    basis: str


class WorldResponse(BaseModel):
    asOf: Optional[str] = None
    idx: list[WorldRow]
    fx: list[WorldRow]
    cmd: list[WorldRow]
    cry: list[WorldRow]


class YieldPoint(BaseModel):
    t: str
    r: Optional[float]
    stale: bool


class MacroTile(BaseModel):
    # Same as HistoryPoint.l above -- a wire key, not a local. Read as `m.l` in routes/econ.tsx.
    l: str  # noqa: E741
    v: str
    stale: bool


class EconResponse(BaseModel):
    asOf: Optional[str] = None
    yields: list[YieldPoint]
    macros: list[MacroTile]


class NewsItem(BaseModel):
    id: str
    title: str
    summary: str | None = None
    link: str | None = None
    source: str
    pubDate: str | None = None
    tickers: list[str] = []
    tagTicker: str | None = None
    tagName: str | None = None
    tagChg: float | None = None


class AlertItem(BaseModel):
    t: str
    n: str
    s: str
    p: float | None = None
    chg: float
