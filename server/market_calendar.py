"""D4: is the market open right now, read from NYSE's own published schedule.

Never inferred from tick silence -- a silent websocket cannot tell a holiday from an outage,
which is the distinction this whole module exists to make. `America/New_York` is the first
timezone convention in this codebase (see routers/options.py's day-count comment for why it
wasn't introduced casually); `tzdata` is pinned directly in requirements.txt rather than relied
on transitively, since a fresh install elsewhere is not guaranteed to pull it in as a side effect
of some other dependency's needs.
"""

from datetime import datetime, time as _time
from zoneinfo import ZoneInfo

import pandas_market_calendars as mcal

_ET = ZoneInfo("America/New_York")
_NYSE = mcal.get_calendar("NYSE")

# Pre-market and after-hours are a terminal convention, not something the exchange publishes --
# NYSE's own schedule states only the regular session (correctly shifted on an early-close day;
# no special-casing needed for a half day beyond reading market_close). These windows match the
# convention most US terminals use.
_PRE_MARKET_START = _time(4, 0)
_AFTER_HOURS_END = _time(20, 0)


def market_state(now: datetime | None = None) -> dict:
    """{"state": "open" | "pre-market" | "after-hours" | "closed", "asOf": <ISO ET timestamp>}.

    `now` is accepted explicitly so a test can pin an exact instant instead of monkeypatching the
    clock; defaults to the real current time.
    """
    now = (now or datetime.now(_ET)).astimezone(_ET)
    sched = _NYSE.schedule(start_date=now.date(), end_date=now.date())
    if sched.empty:
        # A holiday or a weekend -- NYSE publishes no session at all, so there is no open/close
        # to compare `now` against.
        state = "closed"
    else:
        row = sched.iloc[0]
        session_open = row["market_open"].tz_convert(_ET).to_pydatetime()
        session_close = row["market_close"].tz_convert(_ET).to_pydatetime()
        pre_start = now.replace(hour=_PRE_MARKET_START.hour, minute=_PRE_MARKET_START.minute,
                                 second=0, microsecond=0)
        after_end = now.replace(hour=_AFTER_HOURS_END.hour, minute=_AFTER_HOURS_END.minute,
                                 second=0, microsecond=0)
        if session_open <= now <= session_close:
            state = "open"
        elif pre_start <= now < session_open:
            state = "pre-market"
        elif session_close < now <= after_end:
            state = "after-hours"
        else:
            state = "closed"
    return {"state": state, "asOf": now.isoformat()}
