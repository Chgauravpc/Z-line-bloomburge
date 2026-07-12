from pydantic import BaseModel


class UniverseItem(BaseModel):
    r: int
    t: str
    n: str
    s: str
    p: float | None = None
    chg: float | None = None
    mc: float | None = None
    pe: float | None = None
    div: float | None = None
    hi52: float | None = None
    lo52: float | None = None
    beta: float | None = None
    eps: float | None = None
    epsE: float | None = None
    rev: float | None = None
    revE: float | None = None
    eDate: str | None = None
    eDatePast: bool = False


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
    fallback: str | None = None
    points: list[HistoryPoint]


class WorldRow(BaseModel):
    n: str
    v: float
    c: float


class WorldResponse(BaseModel):
    asOf: str | None = None
    idx: list[WorldRow]
    fx: list[WorldRow]
    cmd: list[WorldRow]
    cry: list[WorldRow]


class YieldPoint(BaseModel):
    t: str
    r: float | None
    stale: bool


class MacroTile(BaseModel):
    l: str
    v: str
    stale: bool


class EconResponse(BaseModel):
    asOf: str | None = None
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
