"""Tests for server/backup_db.py (tracker D1).

Two things matter here: a backup taken while the database is live must be a correct snapshot,
and a backup with no key set must never fall back to writing plaintext.
"""

import sqlite3

import pytest
from cryptography.fernet import Fernet

from server import backup_db, db


@pytest.fixture
def seeded_db(tmp_path, monkeypatch):
    path = tmp_path / "zlcg.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db(path)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES (?,?,?)",
            ("ada", b"hash", "2026-01-01T00:00:00Z"),
        )
        conn.commit()
    return path


@pytest.fixture
def backup_key(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setenv(backup_db.BACKUP_KEY_ENV, key)
    return key


def test_backup_now_refuses_without_a_key(seeded_db, tmp_path, monkeypatch):
    monkeypatch.delenv(backup_db.BACKUP_KEY_ENV, raising=False)
    with pytest.raises(RuntimeError, match=backup_db.BACKUP_KEY_ENV):
        backup_db.backup_now(tmp_path / "backups", db_path=seeded_db)
    assert list((tmp_path / "backups").glob("*")) == [] if (tmp_path / "backups").exists() else True


def test_backup_and_restore_round_trips_the_data(seeded_db, tmp_path, backup_key):
    dest_dir = tmp_path / "backups"
    backup_path = backup_db.backup_now(dest_dir, db_path=seeded_db)
    assert backup_path.exists()

    # The file on disk must not be plain SQLite -- it should not even parse as one.
    raw = backup_path.read_bytes()
    assert not raw.startswith(b"SQLite format 3")

    restored_path = tmp_path / "restored.db"
    backup_db.restore(backup_path, restored_path)
    with sqlite3.connect(restored_path) as conn:
        rows = conn.execute("SELECT username FROM users").fetchall()
    assert rows == [("ada",)]


def test_restore_with_the_wrong_key_is_refused(seeded_db, tmp_path, backup_key):
    dest_dir = tmp_path / "backups"
    backup_path = backup_db.backup_now(dest_dir, db_path=seeded_db)

    wrong_key = Fernet.generate_key().decode()
    import os
    os.environ[backup_db.BACKUP_KEY_ENV] = wrong_key
    try:
        with pytest.raises(RuntimeError, match="Refusing to restore"):
            backup_db.restore(backup_path, tmp_path / "restored.db")
    finally:
        os.environ[backup_db.BACKUP_KEY_ENV] = backup_key


def test_rotate_keeps_only_the_most_recent_n(tmp_path):
    dest_dir = tmp_path / "backups"
    dest_dir.mkdir()
    names = [f"zlcg-2026010{i}T000000Z.db.enc" for i in range(1, 6)]
    for name in names:
        (dest_dir / name).write_bytes(b"x")

    deleted = backup_db.rotate(dest_dir, keep=2)

    remaining = sorted(p.name for p in dest_dir.glob("*"))
    assert remaining == names[-2:]
    assert {p.name for p in deleted} == set(names[:-2])
