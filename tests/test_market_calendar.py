"""D4: market_state() reads NYSE's real published schedule -- holidays and early closes
included -- rather than inferring the session from tick silence or a day-of-week/time-of-day
guess. Every case below is pinned to a real calendar date so the assertions check the actual NYSE
schedule, not a stub standing in for one.

Dates verified directly against `pandas_market_calendars.get_calendar("NYSE").schedule(...)`
before being written into this file:
  - 2026-03-11 (Wed) -- an ordinary trading day, regular 9:30-16:00 ET session, no holiday nearby.
  - 2026-03-14 (Sat) -- a weekend; NYSE publishes no session at all.
  - 2026-01-01 (Thu) -- New Year's Day, a full holiday that would otherwise be an ordinary weekday.
  - 2026-11-27 (Fri) -- the day after Thanksgiving, NYSE's real early-close day: open 9:30 ET,
    close 13:00 ET. This is the case a tick-silence inference could never get right, and it's
    D4's whole reason to exist.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from server.market_calendar import market_state

_ET = ZoneInfo("America/New_York")


def _at(y, m, d, h, mi):
    return datetime(y, m, d, h, mi, tzinfo=_ET)


def test_a_regular_trading_day_at_midday_is_open():
    assert market_state(_at(2026, 3, 11, 11, 0))["state"] == "open"


def test_a_regular_trading_day_before_the_open_is_pre_market():
    assert market_state(_at(2026, 3, 11, 7, 0))["state"] == "pre-market"


def test_a_regular_trading_day_after_the_close_is_after_hours():
    assert market_state(_at(2026, 3, 11, 18, 0))["state"] == "after-hours"


def test_a_regular_trading_day_overnight_is_closed():
    assert market_state(_at(2026, 3, 11, 2, 0))["state"] == "closed"


def test_a_weekend_is_closed_even_at_midday():
    assert market_state(_at(2026, 3, 14, 11, 0))["state"] == "closed"


def test_a_full_holiday_is_closed_even_though_it_is_a_weekday():
    # New Year's Day 2026 is a Thursday -- a day-of-week guess would call this open.
    assert market_state(_at(2026, 1, 1, 11, 0))["state"] == "closed"


def test_a_half_day_reads_open_at_its_own_early_close_time():
    # The day after Thanksgiving 2026: NYSE's real schedule closes at 13:00 ET, not 16:00.
    assert market_state(_at(2026, 11, 27, 12, 45))["state"] == "open"


def test_a_half_day_is_after_hours_past_its_early_close_not_still_open():
    # A day-of-week/time-of-day guess assuming a 16:00 close would call this still open; the
    # market has actually been closed for half an hour.
    assert market_state(_at(2026, 11, 27, 13, 30))["state"] == "after-hours"


def test_a_half_day_is_pre_market_before_its_own_open():
    assert market_state(_at(2026, 11, 27, 7, 0))["state"] == "pre-market"


def test_as_of_reflects_the_instant_passed_in():
    out = market_state(_at(2026, 3, 11, 11, 0))
    assert out["asOf"].startswith("2026-03-11T11:00:00")


def test_defaults_to_the_real_current_time_when_nothing_is_passed():
    out = market_state()
    assert out["state"] in {"open", "pre-market", "after-hours", "closed"}
    assert out["asOf"]
