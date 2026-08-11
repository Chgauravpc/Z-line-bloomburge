"""Read and write the caller's own profile.

Sub-plan 6.3 of the adaptive terminal: the store. `prompt_lines_for` below is the seam 6.4
consumes, so both copilots resolve a profile the same way rather than each growing its own
query and its own notion of what a profile means. Re-arranging surfaces is still 6.5 and has
not started.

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
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from server import config
from server import profile as vocab
from server.auth import get_current_user
from server.db import get_db

log = logging.getLogger("zlcg.profile")

router = APIRouter()


class ProfileBody(BaseModel):
    role: str | None = None
    intent: str | None = None
    industries: list[str] | None = None


def _read(user_id: int) -> dict:
    with get_db() as conn:
        row = conn.execute(
            "SELECT role, intent, industries FROM user_profiles WHERE user_id = %s",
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


_EMPTY: dict = {"role": None, "intent": None, "industries": []}


def profile_for(user) -> dict:
    """This user's profile, or the empty one. **Never raises.**

    The single safe accessor every personalised surface goes through, so there is one answer to
    "what is this user's profile" rather than one per caller.

    Not raising is the requirement, not a nicety. A quote alert or a copilot answer must not fail
    because a preferences table would not open; the honest degradation is what this user would
    have got yesterday. The empty profile covers all of: nobody logged in, nothing saved, and the
    database being unavailable, because to every caller those mean the same thing -- personalise
    nothing.
    """
    # Subscript, not `.get`: wrapped in a try/except rather than relying on `.get` existing,
    # because this is called with whatever a caller happens to have -- None for an anonymous
    # request, and an unresolved `Depends` sentinel when a handler is invoked directly rather
    # than over HTTP, as some tests do.
    try:
        user_id = user["id"] if user is not None else None
    except (TypeError, KeyError, IndexError):
        return dict(_EMPTY)
    if user_id is None:
        return dict(_EMPTY)

    try:
        return _read(user_id)
    except Exception:                                    # noqa: BLE001 -- see the docstring
        log.warning("could not read the profile for user %s; treating it as unset",
                    user_id, exc_info=True)
        return dict(_EMPTY)


def prompt_lines_for(user) -> list[str]:
    """Profile context for a resolved user, ready to append to a system prompt.

    The seam sub-plan 6.4 consumes, so both copilots read a profile the same way rather than
    each growing its own query.
    """
    return vocab.prompt_lines(profile_for(user))


@router.get("/api/profile")
def read_profile(user=Depends(get_current_user)):
    """The caller's own profile, plus the vocabularies a client needs to render a form.

    The options ship with the profile so the frontend never hardcodes them -- the same reason
    the sector filter builds itself from live rows. `industries` in particular is derived from
    the universe, so a list typed into the frontend would be a copy free to drift from what the
    backend actually tags.
    """
    stored = _read(user["id"])
    return {
        "profile": stored,
        # How to arrange the terminal for this user, and what to say about it. A reorder the
        # interface cannot disclose is one nobody can report as wrong, so `personalised` and
        # `because` ship with the order rather than being inferred from it.
        "layout": vocab.surface_order(stored),
        # The suggested order of work for this profile's stated intent (sequential workflows,
        # docs/plans/SEQUENTIAL-WORKFLOWS-PLAN.md). Additive key -- see profile-repository.ts's
        # `workflow?` for why it must stay optional on the client rather than required.
        "workflow": vocab.workflow_for(stored),
        # Starting points for the surfaces that filter. Shipped rather than derived client-side
        # so there is one definition of what a profile means, and so the alert threshold the UI
        # displays is the same number the endpoint actually applied.
        "defaults": {
            "universe": vocab.universe_defaults(stored),
            "alertThresholdPct": vocab.alert_threshold_pct(stored, config.ALERT_THRESHOLD_PCT),
        },
        "options": {
            "roles": vocab.ROLES,
            "intents": vocab.INTENTS,
            "industries": vocab.industries(),
        },
    }


class SuggestBody(BaseModel):
    """How many watchlist names fall in each GICS sector. Counts only -- never the tickers.

    The watchlist is browser-local by design, so the aggregate is the most that should ever
    leave it, and it leaves only when the user opens the page that shows the suggestion.
    """
    sectorCounts: dict[str, int] = {}


@router.post("/api/profile/suggestions")
def suggest(body: SuggestBody, user=Depends(get_current_user)):
    """What the terminal would propose, and nothing more.

    Sub-plan 6.6. This endpoint is deliberately incapable of changing anything: it takes counts,
    returns a suggestion or null, and writes nothing. Accepting is the user submitting
    `PUT /api/profile` like any other edit -- there is no "apply" path to audit, because there
    is no apply path at all.
    """
    return {"suggestion": vocab.suggest_industries(body.sectorCounts, profile_for(user))}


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
                    VALUES (%s,%s,%s,%s,%s)
               ON CONFLICT(user_id) DO UPDATE SET
                    role = excluded.role,
                    intent = excluded.intent,
                    industries = excluded.industries,
                    updated_at = excluded.updated_at""",
            (user["id"], body.role, body.intent,
             json.dumps(body.industries or []),
             datetime.now(timezone.utc).isoformat()))

    return {"profile": _read(user["id"])}
