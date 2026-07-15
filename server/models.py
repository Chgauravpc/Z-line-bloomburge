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
    rev: Optional[float] = None
    revE: Optional[float] = None
    eDate: Optional[str] = None
    eDatePast: bool = False
    # SEC as-filed inputs for the client-side live market-cap / P/E derivation
    # (market cap = shares x live price, P/E = live price / epsTTM). None where SEC lags.
    shares: Optional[float] = None
    epsTTM: Optional[float] = None


class FeedItem(BaseModel):
    sym: str
    p: float
    bid: float
    ask: float
    chg: float
    vol: int
    bidAskSynthetic: bool


class HistoryPoint(BaseModel):
    t: str
    o: float
    h: float
    l: float
    c: float
    v: int


class HistoryResponse(BaseModel):
    ticker: str
    period: str
    fallback: Optional[str] = None
    points: list[HistoryPoint]


class WorldRow(BaseModel):
    n: str
    v: float
    c: float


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
    l: str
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
