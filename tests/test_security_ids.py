"""D7 -- the guarantee server/security_ids.py exists to keep: every ticker the terminal covers
has exactly one stable ID, and a ticker added to config.UNIVERSE without one is refused rather
than silently left unresolvable. A missing ID here is the identifier equivalent of a fabricated
number -- CLAUDE.md's rule that a missing figure must be surfaced, never guessed, applies just
as much to an identity as to a dollar amount.
"""

import uuid

from server import config
from server.security_ids import SECURITY_ID, security_id_for


def test_every_universe_ticker_has_a_security_id():
    missing = [t for t in config.TICKERS if t not in SECURITY_ID]
    assert missing == [], (
        f"{len(missing)} ticker(s) in config.UNIVERSE have no entry in SECURITY_ID: "
        f"{missing[:10]}{'...' if len(missing) > 10 else ''} -- mint one for each "
        f"(see the module docstring) rather than leaving it unresolvable"
    )


def test_every_security_id_is_unique():
    ids = list(SECURITY_ID.values())
    assert len(ids) == len(set(ids)), "two tickers must never share one security ID"


def test_every_security_id_is_a_well_formed_uuid():
    for ticker, sid in SECURITY_ID.items():
        # Raises ValueError on anything malformed -- a plain assert would still fail the test,
        # but the ticker in the message is what makes a failure here actionable.
        try:
            uuid.UUID(sid)
        except ValueError:
            raise AssertionError(f"{ticker}'s security ID {sid!r} is not a valid UUID") from None


def test_security_id_for_known_ticker_matches_the_map():
    assert security_id_for("AAPL") == SECURITY_ID["AAPL"]


def test_security_id_for_unknown_ticker_is_none_not_guessed():
    assert security_id_for("NOT-A-REAL-TICKER") is None
