"""All yfinance calls, isolated here so callers (background refresh loops) never touch
the yfinance/pandas API directly. Every function is defensive: partial/total failures
return empty/None rather than raising, since these run unattended in background loops.
"""

import logging

import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFRateLimitError

log = logging.getLogger("zlcg.yf")


def _extract(data: pd.DataFrame, symbol: str, symbols: list[str]) -> pd.DataFrame:
    if isinstance(data.columns, pd.MultiIndex):
        try:
            return data[symbol]
        except KeyError:
            return pd.DataFrame()
    if len(symbols) == 1:
        return data
    return pd.DataFrame()


def _bulk_daily(symbols: list[str], period: str = "5d") -> dict[str, dict]:
    """Latest close + previous close + day chg% for a batch of symbols, one HTTP round-trip."""
    try:
        data = yf.download(
            tickers=symbols, period=period, interval="1d",
            group_by="ticker", threads=True, progress=False, auto_adjust=False,
        )
    except Exception:
        log.exception("bulk daily download failed for %d symbols", len(symbols))
        return {}
    out: dict[str, dict] = {}
    for sym in symbols:
        try:
            df = _extract(data, sym, symbols).dropna(subset=["Close"])
            if df.empty:
                continue
            price = float(df.iloc[-1]["Close"])
            prev = float(df.iloc[-2]["Close"]) if len(df) > 1 else price
            chg = (price - prev) / prev * 100 if prev else 0.0
            vol = df.iloc[-1].get("Volume")
            out[sym] = {
                "v": round(price, 4),
                "prevClose": round(prev, 4),
                "c": round(chg, 2),
                "vol": int(vol) if vol is not None and not pd.isna(vol) else 0,
            }
        except Exception:
            continue
    return out


def fetch_bulk_quotes(tickers: list[str]) -> dict[str, dict]:
    """Live-ish price (latest intraday minute bar, falling back to latest daily close)
    plus previous-close-based day change %, for the whole universe in ~2 HTTP calls."""
    daily = _bulk_daily(tickers, period="5d")
    try:
        intraday = yf.download(
            tickers=tickers, period="1d", interval="1m",
            group_by="ticker", threads=True, progress=False, auto_adjust=False,
        )
    except Exception:
        log.exception("intraday download failed for %d tickers", len(tickers))
        intraday = None

    out: dict[str, dict] = {}
    for t in tickers:
        base = daily.get(t)
        if base is None:
            continue
        price, vol = base["v"], base["vol"]
        if intraday is not None:
            try:
                idf = _extract(intraday, t, tickers).dropna(subset=["Close"])
                if not idf.empty:
                    price = float(idf.iloc[-1]["Close"])
                    vol = int(idf["Volume"].sum(skipna=True))
            except Exception:
                pass
        prev_close = base["prevClose"]
        chg = (price - prev_close) / prev_close * 100 if prev_close else 0.0
        out[t] = {"p": round(price, 2), "prevClose": round(prev_close, 2), "chg": round(chg, 2), "vol": vol}
    return out


def _num(v):
    try:
        if v is None or pd.isna(v):
            return None
        return float(v)
    except Exception:
        return None


def fetch_fundamentals(ticker: str) -> dict:
    try:
        info = yf.Ticker(ticker).get_info()
    except YFRateLimitError:
        # Deliberately *not* swallowed. Being rate-limited is not the same as having no
        # fundamentals, but the blanket except below cached it as though it were: the
        # ticker got an all-None row that never got retried, and 'div' even defaulted to
        # 0.0, so a throttled fetch was indistinguishable from a real zero. The caller
        # backs off and retries instead.
        raise
    except Exception:
        log.warning("fundamentals fetch failed for %s", ticker, exc_info=True)
        info = {}

    def g(*keys):
        for k in keys:
            v = info.get(k)
            if v is not None:
                return v
        return None

    mc = g("marketCap")
    pe = g("trailingPE", "forwardPE")
    div = g("dividendRate")
    hi52 = g("fiftyTwoWeekHigh")
    lo52 = g("fiftyTwoWeekLow")
    beta = g("beta")
    return {
        "mc": round(mc / 1e9, 1) if mc else None,
        "pe": round(pe, 1) if pe else None,
        "div": round(div, 2) if div is not None else 0.0,
        "hi52": round(hi52, 2) if hi52 else None,
        "lo52": round(lo52, 2) if lo52 else None,
        "beta": round(beta, 2) if beta else None,
    }


def fetch_earnings(ticker: str) -> dict:
    empty = {"eps": None, "epsE": None, "eDate": None, "eDatePast": False}
    try:
        df = yf.Ticker(ticker).get_earnings_dates(limit=8)
    except YFRateLimitError:
        raise  # see fetch_fundamentals -- the caller backs off rather than caching a miss
    except KeyError as exc:
        # Unlike the quote and info endpoints, this one has no API behind it: yfinance
        # scrapes the earnings page, builds a frame out of whatever HTML came back, and only
        # then selects the column. So a throttled response does not raise YFRateLimitError
        # here -- it parses into a frame with no 'Earnings Date' column and dies selecting
        # it, several layers inside the library. Verified: on a connection Yahoo is limiting,
        # .calendar raises YFRateLimitError for the same ticker this raises KeyError for.
        #
        # The blanket except below then cached that as an empty row, and since _sweep treats
        # a present row as answered, the ticker was never retried -- which is what left 291
        # of 515 stuck at N/A while coverage cheerfully reported 515/515. Re-raise as the
        # rate limit it actually is so the sweep backs off and picks the ticker up next
        # pass. Bounded by FETCH_MAX_RETRIES, so a genuine parse failure here costs a few
        # retries and is then left absent -- which is honest, and gets retried later,
        # rather than a fabricated empty that sticks forever.
        if "Earnings Date" in str(exc):
            log.info("earnings scrape throttled for %s -- leaving it for the next sweep", ticker)
            raise YFRateLimitError from exc  # takes no message; _sweep only reads the type
        log.warning("earnings fetch failed for %s", ticker, exc_info=True)
        return empty
    except Exception:
        log.warning("earnings fetch failed for %s", ticker, exc_info=True)
        return empty
    if df is None or df.empty:
        return empty
    try:
        df = df.sort_index()
        now = pd.Timestamp.now(tz=df.index.tz) if df.index.tz is not None else pd.Timestamp.now()
        future = df[df.index > now]
        past = df[df.index <= now]
        if not future.empty:
            row = future.iloc[0]
            return {
                "eps": None,
                "epsE": _num(row.get("EPS Estimate")),
                "eDate": future.index[0].date().isoformat(),
                "eDatePast": False,
            }
        if not past.empty:
            row = past.iloc[-1]
            return {
                "eps": _num(row.get("Reported EPS")),
                "epsE": _num(row.get("EPS Estimate")),
                "eDate": past.index[-1].date().isoformat(),
                "eDatePast": True,
            }
    except Exception:
        log.warning("earnings parse failed for %s", ticker, exc_info=True)
    return empty


def fetch_world_quotes(symbols: list[str]) -> dict[str, dict]:
    return _bulk_daily(symbols, period="5d")


def fetch_yield_quotes(yield_tickers: dict[str, str]) -> dict[str, float]:
    """^IRX/^FVX/^TNX/^TYX quote the actual percentage yield directly (e.g. 4.57 = 4.57%)."""
    symbols = list(yield_tickers.values())
    raw = _bulk_daily(symbols, period="5d")
    out: dict[str, float] = {}
    for tenor, sym in yield_tickers.items():
        row = raw.get(sym)
        if row is None:
            continue
        out[tenor] = round(row["v"], 2)
    return out


def fetch_history(ticker: str, yf_period: str, yf_interval: str) -> pd.DataFrame:
    try:
        return yf.Ticker(ticker).history(period=yf_period, interval=yf_interval, auto_adjust=False)
    except Exception:
        log.warning("history fetch failed for %s period=%s interval=%s", ticker, yf_period, yf_interval, exc_info=True)
        return pd.DataFrame()


def history_summary(ticker: str, period: str) -> dict | None:
    """Aggregate price performance over a period, for the copilot.

    Returns a summary -- first close, last close, percent change, high, low, average
    volume, bar count -- NOT the bars themselves. That is the whole point: a 1Y daily
    series is ~252 points and a 1D intraday series ~78, and a tool result re-enters the
    model's context on every subsequent round of the agent loop. Nobody asks a copilot to
    list bars; they ask how something has done. The chart endpoint still serves the points.

    Reads the warm hist:{ticker}:{period} cache first, so a ticker whose chart is already
    open costs nothing. Returns None when there is no data for the period.
    """
    from server.cache import cache
    from server.config import PERIOD_MAP

    if period not in PERIOD_MAP:
        return None

    cached = cache.get(f"hist:{ticker}:{period}")
    if cached is not None and getattr(cached, "points", None):
        pts = cached.points
        closes = [p.c for p in pts]
        highs = [p.h for p in pts]
        lows = [p.l for p in pts]
        vols = [p.v for p in pts]
    else:
        yf_period, yf_interval = PERIOD_MAP[period]
        df = fetch_history(ticker, yf_period, yf_interval)
        if df.empty:
            return None
        closes = [float(v) for v in df["Close"].dropna()]
        highs = [float(v) for v in df["High"].dropna()]
        lows = [float(v) for v in df["Low"].dropna()]
        vols = [int(v) for v in df["Volume"].fillna(0)]

    if not closes:
        return None

    start, end = closes[0], closes[-1]
    return {
        "ticker": ticker,
        "period": period,
        "startPrice": round(start, 2),
        "endPrice": round(end, 2),
        # Guard the divide: a zero first close is not a real price, but it is a real way
        # to turn a summary into a ZeroDivisionError inside the tool loop.
        "pctChange": round((end - start) / start * 100, 2) if start else None,
        "periodHigh": round(max(highs), 2) if highs else None,
        "periodLow": round(min(lows), 2) if lows else None,
        "avgVolume": int(sum(vols) / len(vols)) if vols else None,
        "barCount": len(closes),
    }
