"""server/routers/messages.py's prune_expired_messages -- D4 (2.7)'s retention decision,
enforced. Tested at the DB layer directly, the same way test_ratelimit.py tests
ratelimit.prune: "delete rows older than a cutoff" is not an HTTP concern.
"""

from datetime import datetime, timedelta, timezone

import pytest

from server import db
from server.routers.messages import prune_expired_messages


@pytest.fixture(autouse=True)
def _db(zlcg_db):
    db.init_db()


def _make_user(conn, username):
    row = conn.execute(
        "INSERT INTO users (username, password_hash, created_at) VALUES (%s, %s, %s) "
        "RETURNING id",
        (username, b"hash", datetime.now(timezone.utc).isoformat()),
    ).fetchone()
    return row["id"]


def _make_message(conn, sender_id, recipient_id, created_at):
    conn.execute(
        """INSERT INTO messages (sender_id, recipient_id, msg_type, ciphertext, created_at)
           VALUES (%s, %s, %s, %s, %s)""",
        (sender_id, recipient_id, 0, "ciphertext", created_at.isoformat()),
    )


def test_disabled_retention_prunes_nothing():
    """0 must mean indefinite retention -- the whole point of Step 3's design decision --
    so an old message must survive a prune call untouched."""
    with db.get_db() as conn:
        alice = _make_user(conn, "alice")
        bob = _make_user(conn, "bob")
        ancient = datetime.now(timezone.utc) - timedelta(days=400)
        _make_message(conn, alice, bob, ancient)

    removed = prune_expired_messages(0)
    assert removed == 0

    with db.get_db() as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM messages").fetchone()["n"]
    assert count == 1


def test_removes_messages_older_than_the_window_but_not_fresher_ones():
    with db.get_db() as conn:
        alice = _make_user(conn, "alice")
        bob = _make_user(conn, "bob")
        old = datetime.now(timezone.utc) - timedelta(days=40)
        fresh = datetime.now(timezone.utc) - timedelta(days=1)
        _make_message(conn, alice, bob, old)
        _make_message(conn, alice, bob, fresh)

    removed = prune_expired_messages(30)
    assert removed == 1

    with db.get_db() as conn:
        rows = conn.execute("SELECT created_at FROM messages").fetchall()
    assert len(rows) == 1