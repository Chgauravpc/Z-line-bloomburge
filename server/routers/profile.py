"""Read and write the caller's own profile.

Sub-plan 6.3 of the adaptive terminal, and it ends where it says: the data is stored and
readable. **Nothing consumes it yet** -- feeding it to the copilots is 6.4 and re-arranging
surfaces is 6.5. Keeping those apart means the change that could alter what every user sees
lands on its own.

P1-d, decided here: the profile lives **server-side**, keyed on `users.id`. It follows a user
to a new browser, which is the point of asking them for it, and the three `localStorage` stores
(watchlist, positions, orders) are left exactly as they are -- they are a different thing and
migrating them is not part of this.

The consequence, stated rather than discovered: **personalisation requires an account.** An
anonymous visitor keeps the terminal they have today. That is consistent with P1-c, where the
copilots resolve `None` and answer normally, and it is why these two endpoints use the STRICT
dependency while the copilots use the optional one. The difference is principled rather than
inconsistent: a copilot serves anybody who asks, and a profile belongs to somebody.
"""

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from server import profile as vocab
from server.auth import get_current_user
from server.db import get_db

router = APIRouter()


class ProfileBody(BaseModel):
    role: str | None = None
    intent: str | None = None
    industries: list[str] | None = None


def _read(user_id: int) -> dict:
    with get_db() as conn:
        row = conn.execute(
            "SELECT role, intent, industries FROM user_profiles WHERE user_id = ?",
            (user_id,)).fetchone()
    if row is None:
        return {"role": None, "intent": None, "industries": []}

    # Read defensively. `industries` is JSON in a TEXT column, and a value that is not a list of
    # strings is treated as absent rather than trusted -- the row could predate a vocabulary
    # change, or have been edited by hand in a database nobody can rebuild.
    try:
        sectors = json.loads(row["industries"]) if row["industries"] else []
    except (TypeError, ValueError):
        sectors = []
    if not isinstance(sectors, list):
        sectors = []

    return {
        "role": row["role"],
        "intent": row["intent"],
        "industries": [s for s in sectors if isinstance(s, str)],
    }


@router.get("/api/profile")
def read_profile(user=Depends(get_current_user)):
    """The caller's own profile, plus the vocabularies a client needs to render a form.

    The options ship with the profile so the frontend never hardcodes them -- the same reason
    the sector filter builds itself from live rows. `industries` in particular is derived from
    the universe, so a list typed into the frontend would be a copy free to drift from what the
    backend actually tags.
    """
    return {
        "profile": _read(user["id"]),
        "options": {
            "roles": vocab.ROLES,
            "intents": vocab.INTENTS,
            "industries": vocab.industries(),
        },
    }


@router.put("/api/profile")
def write_profile(body: ProfileBody, user=Depends(get_current_user)):
    """Replace the caller's profile. Every field optional; an empty body clears it.

    Refuses with the whole list of problems rather than the first, the way `schema.validate`
    does in the modelling engine: the caller is submitting a form and wants every correction at
    once, not one per round trip.
    """
    incoming = body.model_dump(exclude_none=True)
    problems = vocab.validate(incoming)
    if problems:
        raise HTTPException(400, {"problems": problems})

    with get_db() as conn:
        conn.execute(
            """INSERT INTO user_profiles (user_id, role, intent, industries, updated_at)
                    VALUES (?,?,?,?,?)
               ON CONFLICT(user_id) DO UPDATE SET
                    role = excluded.role,
                    intent = excluded.intent,
                    industries = excluded.industries,
                    updated_at = excluded.updated_at""",
            (user["id"], body.role, body.intent,
             json.dumps(body.industries or []),
             datetime.now(timezone.utc).isoformat()))

    return {"profile": _read(user["id"])}
