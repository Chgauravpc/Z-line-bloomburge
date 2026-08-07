"""python -m server.admin_cli -- bootstrap and break-glass admin operations.

The door for an EXISTING deployment, where `users` is not empty and the virgin-database
"first registration becomes admin" rule (server/routers/auth.py) can no longer fire. Direct
`db.get_db()` writes, no HTTP round trip, no session -- this runs on the box, by whoever can
already reach the database file.

Every action is written to auth_events with event='admin_cli' so it shows up in
`GET /api/admin/audit` next to everything a signed-in admin does.
"""

import argparse
import getpass
import sys
from datetime import datetime, timedelta, timezone

import psycopg

from server import audit
from server.auth import hash_password
from server.db import get_db, init_db


def grant_admin(username: str) -> None:
    with get_db() as db:
        cur = db.execute("UPDATE users SET app_role = 'admin' WHERE username = %s", (username,))
        if cur.rowcount == 0:
            raise SystemExit(f"no such user: {username}")
    audit.record("admin_cli", username=username, detail=f"grant-admin {username}")
    print(f"{username} is now an admin")


def revoke_admin(username: str) -> None:
    with get_db() as db:
        cur = db.execute("UPDATE users SET app_role = 'user' WHERE username = %s", (username,))
        if cur.rowcount == 0:
            raise SystemExit(f"no such user: {username}")
    audit.record("admin_cli", username=username, detail=f"revoke-admin {username}")
    print(f"{username} is no longer an admin")


def mint_invite(uses: int, days: int | None, note: str | None) -> None:
    import secrets
    code = secrets.token_urlsafe(12)
    now = datetime.now(timezone.utc)
    expires = (now + timedelta(days=days)).isoformat() if days else None
    with get_db() as db:
        db.execute(
            """INSERT INTO invite_codes (code, created_at, created_by, expires_at, max_uses, note)
               VALUES (%s, %s, NULL, %s, %s, %s)""",
            (code, now.isoformat(), expires, uses, note),
        )
    audit.record("admin_cli", detail=f"mint-invite uses={uses} days={days}")
    print(code)


def reset_password(username: str) -> None:
    password = getpass.getpass("New password: ")
    # Never argv -- a password in a shell history is a password on disk.
    if len(password) < 8:
        raise SystemExit("password must be at least 8 characters")
    if len(password.encode("utf-8")) > 72:
        raise SystemExit("password must be at most 72 bytes")
    confirm = getpass.getpass("Confirm: ")
    if password != confirm:
        raise SystemExit("passwords did not match")

    with get_db() as db:
        cur = db.execute(
            "UPDATE users SET password_hash = %s WHERE username = %s",
            (hash_password(password), username),
        )
        if cur.rowcount == 0:
            raise SystemExit(f"no such user: {username}")
        user = db.execute("SELECT id FROM users WHERE username = %s", (username,)).fetchone()
        db.execute("DELETE FROM sessions WHERE user_id = %s", (user["id"],))
    audit.record("admin_cli", username=username, detail=f"reset-password {username}")
    print(f"password reset for {username}; all sessions for that account were signed out")


def deactivate(username: str) -> None:
    with get_db() as db:
        cur = db.execute("UPDATE users SET is_active = 0 WHERE username = %s", (username,))
        if cur.rowcount == 0:
            raise SystemExit(f"no such user: {username}")
        user = db.execute("SELECT id FROM users WHERE username = %s", (username,)).fetchone()
        db.execute("DELETE FROM sessions WHERE user_id = %s", (user["id"],))
    audit.record("admin_cli", username=username, detail=f"deactivate {username}")
    print(f"{username} deactivated and signed out everywhere")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m server.admin_cli", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("grant-admin")
    p.add_argument("username")

    p = sub.add_parser("revoke-admin")
    p.add_argument("username")

    p = sub.add_parser("mint-invite")
    p.add_argument("--uses", type=int, default=1)
    p.add_argument("--days", type=int, default=None)
    p.add_argument("--note", default=None)

    p = sub.add_parser("reset-password")
    p.add_argument("username")

    p = sub.add_parser("deactivate")
    p.add_argument("username")
    p = sub.add_parser("rotate-secret")
    p.add_argument("name")

    args = parser.parse_args(argv)

    try:
        init_db()
        if args.command == "grant-admin":
            grant_admin(args.username)
        elif args.command == "revoke-admin":
            revoke_admin(args.username)
        elif args.command == "mint-invite":
            mint_invite(args.uses, args.days, args.note)
        elif args.command == "reset-password":
            reset_password(args.username)
        elif args.command == "deactivate":
            deactivate(args.username)
        elif args.command == "rotate-secret":
            rotate_secret(args.name)
    except psycopg.Error as exc:
        print(f"database error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
