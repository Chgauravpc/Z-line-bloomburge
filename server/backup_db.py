"""Encrypted, rotated backups for zlcg.db (tracker D1).

`zlcg.db` is the one file in this system that cannot be rebuilt (docs/RUNBOOK.md section 5) --
losing it loses every account, session and E2EE identity key. Before this file there was no
backup, no offsite copy and no encryption at rest for that data: a stolen or leaked backup was
as good as the live database.

Why not SQLCipher (whole-database transparent encryption)? It was the first option considered,
but `sqlcipher3-binary` ships no Windows wheel for any supported Python (checked against 3.9 and
the project's 3.13 .venv), and this team develops on Windows (docs/RUNBOOK.md section 1). A
dependency half the team cannot `pip install` is worse than the gap it closes. Full-disk /
volume-level encryption (BitLocker, LUKS, or the cloud provider's disk encryption) is the
portable way to get "encryption at rest" for the *live* `zlcg.db` file -- see the deployment
note in docs/RUNBOOK.md section 9. What this module owns is the piece code can actually still
fix: encrypting the *backup* copies (the ones meant to leave the machine) and giving them a
rotation policy, so an offsite copy is never a plaintext copy.

Replication and point-in-time recovery are out of scope here on purpose -- they need a managed
database (streaming WAL replication, continuous archiving), not a script. That is a follow-up
infrastructure decision (a managed Postgres such as Supabase is the natural path if the team
wants it), not something to bolt onto SQLite under time pressure.
"""

import argparse
import contextlib
import logging
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from server.db import DB_PATH

log = logging.getLogger("zlcg.backup")

BACKUP_KEY_ENV = "ZLCG_BACKUP_KEY"
DEFAULT_BACKUP_DIR = Path(__file__).resolve().parent.parent / "backups"
FILENAME_PREFIX = "zlcg-"
FILENAME_SUFFIX = ".db.enc"


def _load_key() -> bytes:
    """Read the backup encryption key from the environment.

    Read at call time, never written to disk -- the same rule the rest of this codebase
    applies to `FERC_API_KEY` / `OPENROUTER_API_KEY` (docs/RUNBOOK.md section 1). There is no
    fallback to an unencrypted backup: a backup script that silently degrades to plaintext when
    the key is missing defeats the point and would fail exactly when nobody is watching.
    """
    import os

    raw = os.environ.get(BACKUP_KEY_ENV)
    if not raw:
        raise RuntimeError(
            f"{BACKUP_KEY_ENV} is not set -- refusing to write an unencrypted backup. "
            f"Generate one with: python -c \"from cryptography.fernet import Fernet; "
            f"print(Fernet.generate_key().decode())\""
        )
    return raw.encode("utf-8")


def _hot_copy(db_path: Path, dest: Path) -> None:
    """Copy a live SQLite database without stopping the server.

    `sqlite3.Connection.backup()` is the stdlib's own online-backup API: it takes SQLite's
    backup-API locks page by page rather than requiring exclusive access, so a backup can run
    against a database `get_db()` is actively writing to (server/db.py) without corrupting
    either side or blocking requests for the whole copy.
    """
    with contextlib.closing(sqlite3.connect(db_path)) as source, \
         contextlib.closing(sqlite3.connect(dest)) as target:
        source.backup(target)


def backup_now(dest_dir: Path = DEFAULT_BACKUP_DIR, db_path: Path = DB_PATH) -> Path:
    """Take one encrypted backup of `db_path` into `dest_dir`. Returns the backup's path."""
    key = _load_key()
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = dest_dir / f"{FILENAME_PREFIX}{stamp}{FILENAME_SUFFIX}"

    with tempfile.TemporaryDirectory() as tmp:
        plain_copy = Path(tmp) / "zlcg-snapshot.db"
        _hot_copy(db_path, plain_copy)
        plaintext = plain_copy.read_bytes()
        # Fernet is authenticated (AES-128-CBC + HMAC-SHA256): a corrupted or tampered backup
        # fails decryption loudly at restore time rather than loading silently-wrong data into
        # the one table set here that cannot be re-fetched.
        ciphertext = Fernet(key).encrypt(plaintext)

    out_path.write_bytes(ciphertext)
    log.info("zlcg.db backed up to %s (%d bytes encrypted)", out_path, len(ciphertext))
    return out_path


def restore(backup_path: Path, dest_path: Path) -> None:
    """Decrypt `backup_path` back into a plain SQLite file at `dest_path`.

    `dest_path` should not be the live `zlcg.db` while the server is running -- stop the
    process first (docs/RUNBOOK.md section 5).
    """
    key = _load_key()
    ciphertext = backup_path.read_bytes()
    try:
        plaintext = Fernet(key).decrypt(ciphertext)
    except InvalidToken:
        raise RuntimeError(
            f"{backup_path} did not decrypt with {BACKUP_KEY_ENV} -- wrong key, or the file is "
            f"corrupted/tampered. Refusing to restore."
        )
    dest_path.write_bytes(plaintext)
    log.info("restored %s -> %s", backup_path, dest_path)


def rotate(dest_dir: Path = DEFAULT_BACKUP_DIR, keep: int = 14) -> list:
    """Delete all but the `keep` most recent backups in `dest_dir`. Returns the deleted paths.

    A flat keep-last-N policy rather than a daily/weekly bucketing scheme -- simpler to get
    right, and correct for how this is actually run (see the cron/Task Scheduler line in
    docs/RUNBOOK.md section 5): one call to `backup_now` then `rotate` per scheduled run, so
    "last N runs" and "last N days" are the same thing in practice.
    """
    backups = sorted(dest_dir.glob(f"{FILENAME_PREFIX}*{FILENAME_SUFFIX}"))
    to_delete = backups[:-keep] if keep > 0 else backups
    for path in to_delete:
        path.unlink()
        log.info("rotated out old backup %s", path)
    return to_delete


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=DEFAULT_BACKUP_DIR)
    parser.add_argument("--keep", type=int, default=14)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)
    backup_now(args.dest)
    rotate(args.dest, keep=args.keep)


if __name__ == "__main__":
    main()
