"""server/audit.py's rotation tracking (D9, 2.12). record_rotation_if_changed detects a
value change by comparing hashes -- no operator step to forget -- check_for_rotations reads
a batch of tracked names from the environment, and stale_secrets reports which ones are
overdue or never recorded. Tested at the DB layer directly, same style as
test_message_retention.py.
"""

from datetime import datetime, timedelta, timezone

import pytest

from server import audit, db


@pytest.fixture(autouse=True)
def _db(zlcg_db):
    db.init_db()


def test_first_call_records_a_rotation():
    assert audit.record_rotation_if_changed("OPENROUTER_API_KEY", "sk-first-value") is True
    events = audit.recent(event="secret_rotated")
    assert len(events) == 1
    assert events[0]["detail"].startswith("OPENROUTER_API_KEY:")


def test_the_same_value_again_is_not_a_new_rotation():
    audit.record_rotation_if_changed("OPENROUTER_API_KEY", "sk-first-value")
    assert audit.record_rotation_if_changed("OPENROUTER_API_KEY", "sk-first-value") is False
    assert len(audit.recent(event="secret_rotated")) == 1


def test_a_changed_value_is_a_new_rotation():
    audit.record_rotation_if_changed("OPENROUTER_API_KEY", "sk-first-value")
    assert audit.record_rotation_if_changed("OPENROUTER_API_KEY", "sk-second-value") is True
    assert len(audit.recent(event="secret_rotated")) == 2


def test_a_missing_value_is_never_a_rotation():
    assert audit.record_rotation_if_changed("OPENROUTER_API_KEY", None) is False
    assert audit.record_rotation_if_changed("OPENROUTER_API_KEY", "") is False
    assert audit.recent(event="secret_rotated") == []


def test_the_hash_never_stores_the_raw_value():
    audit.record_rotation_if_changed("OPENROUTER_API_KEY", "sk-super-secret-value")
    events = audit.recent(event="secret_rotated")
    assert "sk-super-secret-value" not in events[0]["detail"]


def test_check_for_rotations_reads_from_the_environment(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-env-value")
    monkeypatch.setenv("FERC_API_KEY", "ferc-env-value")
    rotated = audit.check_for_rotations(("OPENROUTER_API_KEY", "FERC_API_KEY"))
    assert set(rotated) == {"OPENROUTER_API_KEY", "FERC_API_KEY"}

    # Calling again against the same environment finds nothing new to record.
    assert audit.check_for_rotations(("OPENROUTER_API_KEY", "FERC_API_KEY")) == []


def test_stale_secrets_flags_one_never_rotated():
    audit.record_rotation_if_changed("OPENROUTER_API_KEY", "sk-value")
    stale = audit.stale_secrets(("OPENROUTER_API_KEY", "FERC_API_KEY"), max_age_days=90)
    assert stale == ["FERC_API_KEY"]


def test_stale_secrets_flags_one_rotated_too_long_ago():
    audit.record_rotation_if_changed("OPENROUTER_API_KEY", "sk-value")
    old = (datetime.now(timezone.utc) - timedelta(days=200)).isoformat()
    with db.get_db() as conn:
        conn.execute("UPDATE auth_events SET at = %s WHERE event = 'secret_rotated'", (old,))

    assert audit.stale_secrets(("OPENROUTER_API_KEY",), max_age_days=90) == ["OPENROUTER_API_KEY"]


def test_stale_secrets_is_empty_when_everything_is_fresh():
    audit.record_rotation_if_changed("OPENROUTER_API_KEY", "sk-value")
    audit.record_rotation_if_changed("FERC_API_KEY", "ferc-value")
    assert audit.stale_secrets(("OPENROUTER_API_KEY", "FERC_API_KEY"), max_age_days=90) == []