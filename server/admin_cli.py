"""python -m server.admin_cli -- bootstrap and break-glass admin operations.

The door for an EXISTING deployment, where `users` is not empty and the virgin-database
"first registration becomes admin" rule (server/routers/auth.py) can no longer fire. Direct
`db.get_db()` writes, no HTTP round trip, no session -- this runs on the box, by whoever can
already reach the database file.

Every action is written to auth_events with event='admin_cli' so it shows up in
`GET /api/admin/audit` next to everything a signed-in admin does.

**AUTH12 note:** `reset-password` is the one command here that is no longer a pure database
write. The password lives at the identity provider, so that command needs `SUPABASE_URL` and
`SUPABASE_SERVICE_ROLE_KEY` in the environment and a route out to the network -- unlike every
other command in this file, which still touches only the local database.
"""

import argparse
import getpass
import sys
from datetime import datetime, timedelta, timezone

import psycopg

from server import audit, supabase_client
from server.auth import revoke_tokens_for_user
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

    # AUTH12: the password lives at the identity provider now, so this has to go there. Writing
    # `users.password_hash` -- what this did until the cutover -- would print success and change
    # nothing, because no code path reads that column any more. A reset tool that silently does
    # nothing is worse than one that fails.
    with get_db() as db:
        user = db.execute(
            "SELECT id FROM users WHERE username = %s", (username,)).fetchone()
        if user is None:
            raise SystemExit(f"no such user: {username}")

    # AUTH3/AUTH4, and it is stated before the irreversible part rather than after: an OPERATOR
    # reset cannot re-wrap the Olm pickle key, because that needs the old password in the user's
    # own browser and nobody here has it. The account's encrypted message history on every device
    # becomes permanently unreadable. The user-facing change-password flow does not have this
    # problem (it holds both passwords); this door does.
    print(f"WARNING: resetting {username}'s password destroys their encrypted message history")
    print("         on every device -- the message key is derived from the password itself and")
    print("         cannot be re-wrapped without the old one. Their account and everything else")
    print("         is unaffected. Ask them to change it themselves from the terminal if they can.")
    if input("Type the username again to confirm: ").strip() != username:
        raise SystemExit("aborted")

    try:
        supabase_client.admin_set_password(str(user["id"]), password)
    except supabase_client.SupabaseUnavailable as exc:
        raise SystemExit(f"could not reach the identity provider: {exc}")
    except supabase_client.SupabaseAuthError as exc:
        raise SystemExit(f"the identity provider refused the reset: {exc}")

    # Refuse every access token this account already holds. The same mechanism the HTTP routes
    # use (auth.revoke_tokens_for_user) -- `DELETE FROM sessions`, which is what this did before,
    # no longer signs anybody out of anything.
    revoke_tokens_for_user(user["id"])
    audit.record("admin_cli", username=username, detail=f"reset-password {username}")
    print(f"password reset for {username}; all sessions for that account were signed out")


def deactivate(username: str) -> None:
    with get_db() as db:
        cur = db.execute("UPDATE users SET is_active = 0 WHERE username = %s", (username,))
        if cur.rowcount == 0:
            raise SystemExit(f"no such user: {username}")
        user = db.execute("SELECT id FROM users WHERE username = %s", (username,)).fetchone()
    # `is_active = 0` alone already refuses this account on its very next HTTP request -- that
    # check is inside auth.user_and_claims_for_access_token. What it does NOT reach is a socket
    # that is already open, which was accepted before the suspension and re-checks nothing until
    # its token expires. AUTH12 replaced the `DELETE FROM sessions` that used to sit here (now a
    # no-op) with the same revocation the admin HTTP route uses, which the socket's next reconnect
    # will hit. Outside the transaction above on purpose: revoke_tokens_for_user opens its own
    # connection, and calling it from inside an open one would have this thread wait on itself.
    revoke_tokens_for_user(user["id"])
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
    except psycopg.Error as exc:
        print(f"database error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
