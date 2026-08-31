import logging
from datetime import datetime, timezone

import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFRateLimitError

from server import config

log = logging.getLogger("zlcg.yf")

# yfinance calls used to be serialised behind a single process-wide lock, on the belief that
# the shared session was not thread-safe. That is no longer true: on yfinance 1.5.1 (curl_cffi
# backend) concurrent reads -- get_info, get_earnings_dates, history, and yf.download all
# overlapping -- were measured safe and correct (2026-07-24): 8 concurrent get_info calls ran
# 8x faster than serial with zero value discrepancies, and a mixed bulk+info+history workload
# at concurrency 12 returned clean. So there is no lock; per-ticker concurrency is bounded by
# the `FETCH_CONCURRENCY` semaphore in `main._sweep`, which is what makes the cold-start
# fundamentals/earnings sweeps fast. The remaining ceiling is Yahoo's per-IP rate limit, which
# `main._Throttle` + `FETCH_MAX_RETRIES` back off against.


def _extract(data: pd.DataFrame, symbol: str, symbols: list[str]) -> pd.DataFrame:
    if isinstance(data.columns, pd.MultiIndex):
        try:
            return data[symbol]
        except KeyError:
            return pd.DataFrame()
    if len(symbols) == 1:
        return data
    return pd.DataFrame()


def _chunk(seq: list[str], size: int):
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def _yf_download(symbols: list[str], period: str, interval: str, threads: bool):
    """One yf.download for a batch of symbols. No lock -- see the module note; this can run
    concurrently with the per-ticker fundamentals/earnings/history fetches."""
    return yf.download(
        tickers=symbols, period=period, interval=interval,
        group_by="ticker", threads=threads, progress=False, auto_adjust=False,
    )


def _bulk_daily(
    symbols: list[str], period: str = "5d", threads: bool = True,
    max_gap_days: int | None = None,
) -> dict[str, dict]:
    """Last-two-daily-closes change. Correct for anything with a well-defined session (equities,
    indices, FX) -- wrong for a 24/7 instrument (see `_bulk_rolling_24h`) and only best-effort for
    a continuous futures series, where the two most recent closes can straddle a contract roll.

    `max_gap_days`, when set, refuses to compute a change across a gap wider than that many
    calendar days between the two most recent non-NaN closes -- a gap that wide is exactly the
    shape `dropna(subset=["Close"])` produces around an illiquid stretch or a roll, and comparing
    across an unknown number of skipped sessions would be a plausible wrong number, not a missing
    one. `None` (the default, used for equities/indices/FX) never refuses."""
    out: dict[str, dict] = {}
    for chunk in _chunk(symbols, config.BULK_QUOTE_CHUNK):
        try:
            data = _yf_download(chunk, period, "1d", threads)
        except Exception:
            log.exception("bulk daily download failed for %d symbols", len(chunk))
            continue
        for sym in chunk:
            try:
                df = _extract(data, sym, chunk).dropna(subset=["Close"])
                if df.empty:
                    continue
                price = float(df.iloc[-1]["Close"])
                have_prev = len(df) > 1
                prev = float(df.iloc[-2]["Close"]) if have_prev else price
                gap_too_wide = (
                    max_gap_days is not None and have_prev
                    and (df.index[-1] - df.index[-2]).days > max_gap_days
                )
                chg = None if gap_too_wide else ((price - prev) / prev * 100 if prev else 0.0)
                vol = df.iloc[-1].get("Volume")
                out[sym] = {
                    "v": round(price, 4),
                    "prevClose": round(prev, 4) if not gap_too_wide else None,
                    "c": round(chg, 2) if chg is not None else None,
                    "vol": int(vol) if vol is not None and not pd.isna(vol) else 0,
                }
            except Exception:
                continue
    return out


def _bulk_rolling_24h(symbols: list[str], threads: bool = False) -> dict[str, dict]:
    """Change over a rolling 24h window, for a 24/7 instrument (crypto). `_bulk_daily`'s
    yesterday-vs-today daily bar is a UTC-midnight boundary for these, not a session close --
    there is no session -- so comparing to the price ~24h ago is the honest basis instead."""
    out: dict[str, dict] = {}
    for chunk in _chunk(symbols, config.BULK_QUOTE_CHUNK):
        try:
            data = _yf_download(chunk, "2d", "1h", threads)
        except Exception:
            log.exception("bulk rolling-24h download failed for %d symbols", len(chunk))
            continue
        for sym in chunk:
            try:
                df = _extract(data, sym, chunk).dropna(subset=["Close"])
                if df.empty:
                    continue
                price = float(df.iloc[-1]["Close"])
                prev = float(df.iloc[-25]["Close"]) if len(df) > 24 else float(df.iloc[0]["Close"])
                chg = (price - prev) / prev * 100 if prev else 0.0
                vol = df["Volume"].tail(24).sum(skipna=True)
                out[sym] = {
                    "v": round(price, 4),
                    "prevClose": round(prev, 4),
                    "c": round(chg, 2),
                    "vol": int(vol) if vol is not None and not pd.isna(vol) else 0,
                }
            except Exception:
                continue
    return out


def _stamp(rows: dict[str, dict], basis: str) -> dict[str, dict]:
    for row in rows.values():
        row["basis"] = basis
    return rows


def fetch_bulk_quotes(tickers: list[str], sink: dict[str, dict] | None = None) -> dict[str, dict]:
    """Price every ticker, writing results into `sink` **progressively, one chunk at a time**.

    `sink` is the live cache dict (`cache["quotes"]`). Each 100-ticker batch is published the
    instant it parses, so the grid fills batch-by-batch during the first sweep instead of
    staying empty until the whole ~1,500-name sweep finishes -- that wholesale-at-the-end
    behaviour was why Last/Chg% was blank for most names on a cold start. Writing in place
    also means a sweep cancelled at QUOTES_TIMEOUT_SEC keeps whatever it already filled.

    The daily pass publishes a usable quote (last close + change vs prior close) for each
    name first; the intraday pass then refines the last price and volume. Chunking also keeps
    peak memory and per-request payload bounded."""
    out = sink if sink is not None else {}

    # Daily pass -- gives every name a Last and Chg% from the last two closes, published per
    # batch. This is the pass that makes the grid usable quickly.
    for chunk in _chunk(tickers, config.BULK_QUOTE_CHUNK):
        try:
            data = _yf_download(chunk, "5d", "1d", threads=True)
        except Exception:
            log.exception("bulk daily download failed for %d symbols", len(chunk))
            continue
        for t in chunk:
            try:
                df = _extract(data, t, chunk).dropna(subset=["Close"])
                if df.empty:
                    continue
                price = float(df.iloc[-1]["Close"])
                prev = float(df.iloc[-2]["Close"]) if len(df) > 1 else price
                vol = df.iloc[-1].get("Volume")
                chg = (price - prev) / prev * 100 if prev else 0.0
                out[t] = {
                    "p": round(price, 2),
                    "prevClose": round(prev, 2),
                    "chg": round(chg, 2),
                    "vol": int(vol) if vol is not None and not pd.isna(vol) else 0,
                }
            except Exception:
                continue

    # Intraday pass -- refine the last price/volume with today's 1-minute bars, again per
    # batch so refinements land progressively over the already-visible daily quotes.
    for chunk in _chunk(tickers, config.BULK_QUOTE_CHUNK):
        try:
            data = _yf_download(chunk, "1d", "1m", threads=True)
        except Exception:
            log.exception("intraday download failed for %d tickers", len(chunk))
            continue
        for t in chunk:
            base = out.get(t)
            if base is None:
                continue
            try:
                idf = _extract(data, t, chunk).dropna(subset=["Close"])
                if idf.empty:
                    continue
                price = float(idf.iloc[-1]["Close"])
                vol = int(idf["Volume"].sum(skipna=True))
                prev = base["prevClose"]
                chg = (price - prev) / prev * 100 if prev else 0.0
                out[t] = {"p": round(price, 2), "prevClose": prev, "chg": round(chg, 2), "vol": vol}
            except Exception:
                continue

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
        raise
    except Exception:
        # Do not synthesize a shape here. Swallowing this into an empty `info` used to make
        # every caught failure return a fully-formed dict of nulls, which _sweep (main.py)
        # then recorded as a covered ticker -- permanently blank MCAP/P/E/DIV/52W, counted as
        # full coverage in the log, and never retried since the ticker was never "missing".
        # Re-raising lets _sweep's own exception handling do what it already does correctly:
        # leave the ticker out of the cache so it stays in `missing` with retry priority. Not
        # logged here -- _sweep.one logs every fetch failure (with the traceback) once, for
        # every sweep type; a second log here would just be the same failure twice.
        raise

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
        # None, not 0.0 -- a company that pays no dividend and a fetch that found nothing are
        # not the same claim. The frontend already renders a null dividend as a dash.
        "div": round(div, 2) if div is not None else None,
        "hi52": round(hi52, 2) if hi52 else None,
        "lo52": round(lo52, 2) if lo52 else None,
        "beta": round(beta, 2) if beta else None,
    }


def _est_cell(df, period: str, column: str):
    """One cell out of a yfinance estimate frame, or None if it is absent or not a number."""
    if df is None or getattr(df, "empty", True):
        return None
    try:
        v = df.loc[period, column]
    except (KeyError, TypeError, AttributeError):
        return None
    # Coerced through float() rather than isinstance-checked: pandas hands back numpy scalars,
    # which are not Python ints or floats, and an isinstance guard silently dropped every
    # revenue estimate and every analyst count on the first live run.
    if v is None or isinstance(v, bool):
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if v != v else v   # NaN


def fetch_estimates(ticker: str) -> dict:
    """Sell-side consensus for the CURRENT fiscal year: EPS, revenue, and how many analysts.

    A forward multiple is the multiple people actually quote, and the engine had only trailing
    ones. But consensus is a different KIND of figure from everything else the comps table
    carries: not as-filed, not derivable from a filing, and revised weekly. So it comes back
    with the fiscal year it applies to and the number of contributors attached, and the
    workbook labels it an estimate at every point of use. A "forward P/E" over an unnamed period
    from an unstated number of analysts is a number a reader cannot check, which is the one
    thing this engine does not ship.

    The CURRENT fiscal year ('0y'), not the next one. Yahoo's own `forwardPE` uses '+1y', which
    for a December filer in July is an estimate seventeen months out -- further than "forward"
    means to anyone reading a comps table. FY1 is the year in progress, and it is named on the
    sheet rather than implied.

    Everything is None when the ticker has no coverage, which is the honest answer for a small
    cap and renders as n/m rather than as a multiple over a guess.
    """
    empty = {"fwdEps": None, "fwdRevenue": None, "fwdPeriodEnd": None,
             "fwdEpsAnalysts": None, "fwdRevenueAnalysts": None}
    try:
        t = yf.Ticker(ticker)
        eps_df, rev_df = t.earnings_estimate, t.revenue_estimate
        info = t.get_info()
    except YFRateLimitError:
        raise
    except Exception:
        log.warning("estimates fetch failed for %s", ticker, exc_info=True)
        return empty

    # Consensus in a currency other than the filings is not comparable and must not be silently
    # divided into a USD price. Dropped rather than converted: an FX rate is another figure
    # nobody supplied.
    for df in (eps_df, rev_df):
        cur = None if df is None or getattr(df, "empty", True) else df.get("currency")
        if cur is not None and "0y" in getattr(cur, "index", []) and cur.get("0y") not in (
                None, "USD"):
            log.info("%s: consensus is in %s, not USD -- dropping the estimates",
                     ticker, cur.get("0y"))
            return empty

    end = info.get("nextFiscalYearEnd")
    period_end = None
    if isinstance(end, (int, float)) and not isinstance(end, bool):
        period_end = datetime.fromtimestamp(end, tz=timezone.utc).date().isoformat()
        # A fiscal year end already in the past means the info payload has not rolled, and
        # labelling FY1 with a date that has been and gone would be worse than no label.
        if period_end <= datetime.now(tz=timezone.utc).date().isoformat():
            log.info("%s: nextFiscalYearEnd %s is in the past -- estimates left unlabelled",
                     ticker, period_end)
            period_end = None

    rev = _est_cell(rev_df, "0y", "avg")
    return {
        "fwdEps": _est_cell(eps_df, "0y", "avg"),
        "fwdRevenue": rev,
        "fwdPeriodEnd": period_end,
        "fwdEpsAnalysts": _est_cell(eps_df, "0y", "numberOfAnalysts"),
        "fwdRevenueAnalysts": _est_cell(rev_df, "0y", "numberOfAnalysts"),
    }


def fetch_earnings(ticker: str) -> dict:
    empty = {"eps": None, "epsE": None, "eDate": None, "eDatePast": False}
    try:
        df = yf.Ticker(ticker).get_earnings_dates(limit=8)
    except YFRateLimitError:
        raise
    except KeyError as exc:
        if "Earnings Date" in str(exc):
            log.info("earnings scrape throttled for %s -- leaving it for the next sweep", ticker)
            raise YFRateLimitError from exc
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


def fetch_world_quotes(
    indices: list[tuple[str, str]] | None = None,
    fx: list[tuple[str, str]] | None = None,
    commodities: list[tuple[str, str]] | None = None,
    crypto: list[tuple[str, str]] | None = None,
) -> dict[str, dict]:
    """One quote per symbol across the four World Markets groups, each computed on the basis
    appropriate to it and labelled with that basis (D5) -- never the same "last two daily closes"
    formula applied to a 24/7 instrument or a spliced continuous futures series as if it had a
    session close like an index or an FX pair does."""
    indices = indices or []
    fx = fx or []
    commodities = commodities or []
    crypto = crypto or []
    out: dict[str, dict] = {}
    out.update(_stamp(_bulk_daily([s for _, s in indices + fx], period="5d", threads=False),
                       "session-close"))
    out.update(_stamp(
        _bulk_daily([s for _, s in commodities], period="5d", threads=False, max_gap_days=3),
        "futures-continuation"))
    out.update(_stamp(_bulk_rolling_24h([s for _, s in crypto]), "rolling-24h"))
    return out


def fetch_yield_quotes(yield_tickers: dict[str, str]) -> dict[str, float]:
    symbols = list(yield_tickers.values())
    raw = _bulk_daily(symbols, period="5d", threads=False)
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
        "pctChange": round((end - start) / start * 100, 2) if start else None,
        "periodHigh": round(max(highs), 2) if highs else None,
        "periodLow": round(min(lows), 2) if lows else None,
        "avgVolume": int(sum(vols) / len(vols)) if vols else None,
        "barCount": len(closes),
    }
