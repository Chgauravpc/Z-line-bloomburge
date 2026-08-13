"""AUTH12: the only module in this repository that talks TO Supabase.

`supabase_auth.py` is the other half of the pair and does the opposite job: it verifies a token
somebody already has. This module is what obtains one -- the GoTrue calls behind
`POST /api/auth/login`, `/register`, `/refresh`, `/logout` and the password change.

**Why sign-in is server-side rather than a Supabase client in the browser.** AUTH3 and AUTH4
concluded that only `signInWithPassword` may ever be enabled, because the Olm pickle key is
PBKDF2 over the user's password: a magic-link or OAuth sign-in produces a session with no
password in the browser, and the account's entire message history becomes undecryptable.
Keeping GoTrue behind this module means there is no client library in the SPA bundle for
anyone to call `signInWithOAuth` from. That turns a documented rule into a structural one --
the same reasoning `supabase_auth.verify_supabase_jwt` uses for `alg=none`, which is refused by
being unrepresentable rather than by a check that could be removed.

**The seam, and why it is not optional.** Every request here goes through the module-level
`_transport`. `tests/conftest.py` replaces it with an in-process fake GoTrue that mints tokens
against a locally generated key pair. Without that seam, the 21 test files that authenticate by
POSTing `/api/auth/register` would each need a live Supabase project and a secret -- destroying
the offline guarantee AUTH11 exists to protect and CI7 asserts. This is the single decision
that keeps AUTH12's cutover from being a 21-file change.
"""

import logging
from dataclasses import dataclass
from typing import Callable

import requests

from server import config

log = logging.getLogger("zlcg.supabase")


class SupabaseAuthError(Exception):
    """A credential GoTrue refused, or a request it rejected.

    `status` is GoTrue's HTTP status. Callers map it: a 400/401/403 is the user's problem (a
    wrong password, a duplicate account) and becomes a 4xx; anything else is ours.
    """

    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


class SupabaseUnavailable(Exception):
    """GoTrue could not be reached at all -- DNS, TLS, timeout, a paused project (AUTH15).

    Deliberately a DIFFERENT exception from `SupabaseAuthError`, because AUTH13 requires the
    two to look different to the user: a refused password is "wrong password" and a provider
    outage is an explicit "sign-in unavailable" state. Collapsing them is how an outage comes
    to read as *everyone's password stopped working*.
    """


@dataclass(frozen=True)
class TokenSet:
    """What a successful password or refresh grant returns.

    `user_id` is GoTrue's `sub` -- a UUID, and since AUTH5 it is also `users.id` on this side
    of the boundary (docs/ARCHITECTURE.md Section 9). There is no foreign key between the two
    databases and there cannot be one; this field is the whole join, carried by hand.
    """

    access_token: str
    refresh_token: str
    expires_in: int
    user_id: str


def email_for_username(username: str) -> str:
    """The username -> email mapping GoTrue's password grant forces on us.

    See `config.IDENTITY_EMAIL_DOMAIN` for why the default domain is deliberately
    non-deliverable. Lowercased because GoTrue treats emails case-insensitively and
    `users.username` does not -- two accounts differing only in case would collide at the
    provider while looking distinct here, so the collision has to be visible at registration
    (a 409 from GoTrue) rather than discovered at the first login.
    """
    return f"{username.lower()}@{config.IDENTITY_EMAIL_DOMAIN}"


def _missing_config(headers: dict | None) -> str | None:
    """Which required setting is absent, if any. Returns a name or None.

    **Why this is checked here rather than trusted to the deployment checklist.** A request sent
    with an empty `apikey` comes back 401 from the API gateway, which lands in
    `SupabaseAuthError` -- and `routers/auth.login` answers a `SupabaseAuthError` with
    `_refusal()`: the indistinguishable 401, *plus an increment of the per-username failure
    counter*. So one unset environment variable told every user their password was wrong and then
    progressively locked their username out, inside the one code path that goes to real lengths to
    keep an outage from reading as a bad credential. `SupabaseUnavailable` is the honest class for
    "this deployment cannot authenticate anyone", and it is what the 503 and the frontend's
    explicit "sign-in unavailable" screen already key off.

    The keys are checked against the headers actually being sent rather than globally, because the
    service-role key is needed by exactly two calls and a deployment that never creates an account
    through the API should not be refused sign-in over it.
    """
    if not config.SUPABASE_URL:
        return "SUPABASE_URL"
    sent = headers or {}
    if sent.get("apikey") == "" or sent.get("apikey") is None:
        # Both header builders always set `apikey`; an empty one means the config value is empty.
        return "SUPABASE_ANON_KEY or SUPABASE_SERVICE_ROLE_KEY"
    return None


def _default_transport(method: str, path: str, *, json: dict | None = None,
                       params: dict | None = None, headers: dict | None = None) -> dict:
    missing = _missing_config(headers)
    if missing is not None:
        raise SupabaseUnavailable(f"{missing} is not configured")
    url = f"{config.SUPABASE_URL}/auth/v1{path}"
    try:
        resp = requests.request(
            method, url, json=json, params=params, headers=headers,
            timeout=config.SUPABASE_HTTP_TIMEOUT_SEC,
        )
    except requests.RequestException as exc:
        # No status: nothing answered. AUTH13's outage state keys off exactly this branch.
        raise SupabaseUnavailable(f"could not reach Supabase Auth: {exc}") from exc

    if resp.status_code >= 500:
        # A 5xx from the provider is an outage from where we stand, not a bad credential.
        raise SupabaseUnavailable(f"Supabase Auth returned {resp.status_code}")

    try:
        body = resp.json() if resp.content else {}
    except ValueError:
        body = {}

    if resp.status_code >= 400:
        # GoTrue puts the human-readable reason in one of these three, depending on the
        # endpoint and version. Never log or re-raise the request body: it holds the password.
        detail = (body.get("error_description") or body.get("msg")
                  or body.get("message") or f"HTTP {resp.status_code}")
        raise SupabaseAuthError(str(detail), status=resp.status_code)

    return body if isinstance(body, dict) else {}


# Replaced wholesale by tests. Production never touches this name.
_transport: Callable[..., dict] = _default_transport


def set_transport(transport: Callable[..., dict]) -> None:
    """Install a different transport -- the fake GoTrue in `tests/conftest.py`, and nothing
    else. Not a production seam: there is no supported deployment that swaps this out."""
    global _transport
    _transport = transport


def _anon_headers() -> dict:
    return {"apikey": config.SUPABASE_ANON_KEY, "Content-Type": "application/json"}


def _service_headers() -> dict:
    """The service-role key, used by exactly one call. Sent as both `apikey` and a bearer
    because GoTrue's admin endpoints check the Authorization header, while the API gateway in
    front of a hosted project checks `apikey`."""
    return {
        "apikey": config.SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {config.SUPABASE_SERVICE_ROLE_KEY}",
        "Content-Type": "application/json",
    }


def _token_set_from(body: dict) -> TokenSet:
    access = body.get("access_token")
    refresh = body.get("refresh_token")
    user = body.get("user") or {}
    user_id = user.get("id")
    if not access or not refresh or not user_id:
        # A 200 that is missing any of the three is not something to paper over with a default:
        # it means GoTrue's contract changed, and guessing would mint a session keyed on
        # nothing. Same rule as the modeling engine's -- a missing value is recoverable, a
        # plausible wrong one is not.
        raise SupabaseAuthError("Supabase Auth returned a token response missing required fields")
    return TokenSet(
        access_token=str(access),
        refresh_token=str(refresh),
        expires_in=int(body.get("expires_in") or 3600),
        user_id=str(user_id),
    )


def sign_in_with_password(email: str, password: str) -> TokenSet:
    """The password grant. The ONLY sign-in method this deployment uses -- see the module
    docstring and AUTH3."""
    body = _transport(
        "POST", "/token", params={"grant_type": "password"},
        json={"email": email, "password": password}, headers=_anon_headers(),
    )
    return _token_set_from(body)


def refresh(refresh_token: str) -> TokenSet:
    """Exchange a refresh token for a new access token. Supabase rotates the refresh token on
    every use, so the caller MUST write back the new one -- see `routers/auth.refresh_session`.

    A note for whoever debugs a burst of 400s here: GoTrue reuse-detects a refresh token, with
    a short grace interval (`SECURITY_REFRESH_TOKEN_REUSE_INTERVAL`, 10 seconds on a hosted
    project at the time of writing -- **verify it against the project's own settings before
    relying on the number**). Two browser tabs refreshing at once land inside that interval and
    both get the same new token; further apart, one of them is refused and gets signed out.
    """
    body = _transport(
        "POST", "/token", params={"grant_type": "refresh_token"},
        json={"refresh_token": refresh_token}, headers=_anon_headers(),
    )
    return _token_set_from(body)


def sign_out(access_token: str, *, scope: str = "global", strict: bool = False) -> None:
    """Revoke refresh tokens. `scope="global"` revokes every one for the account.

    **What this does NOT do, and it matters:** an access token already issued stays
    cryptographically valid until its own `exp`. Revocation here is revocation of the ability
    to get a NEW one. Immediate refusal of existing tokens is `users.tokens_valid_after` --
    see `auth.user_for_access_token`.

    **`strict` exists because "never raises" was right for one caller and wrong for the others.**
    For `POST /api/auth/logout` -- sign this browser out -- swallowing a provider failure is
    correct: the cookies are cleared either way, and refusing to clear them because a remote call
    failed would leave the user looking at a logged-in shell they asked to leave. But
    `logout-all` and `change_password` exist to REVOKE, and this call is the only thing that can
    kill a refresh token. Swallowing there meant they reported success while the session they were
    asked to end stayed alive -- a held refresh cookie re-minted a valid access token, and
    `tokens_valid_after` could not refuse it because the new `iat` is newer than the cutoff. Those
    callers pass `strict=True` and act on the failure (see `auth.mark_signout_pending`).
    """
    try:
        _transport(
            "POST", "/logout", params={"scope": scope},
            headers={**_anon_headers(), "Authorization": f"Bearer {access_token}"},
        )
    except (SupabaseAuthError, SupabaseUnavailable):
        if strict:
            raise
        log.warning("Supabase sign-out (scope=%s) failed; cookies cleared anyway", scope)


def admin_create_user(email: str, password: str) -> str:
    """Create the identity and return its `sub`. The one call needing the service-role key.

    `email_confirm=True` because there is no mailbox behind
    `config.IDENTITY_EMAIL_DOMAIN` to confirm from, and confirmation is not what gates
    registration here -- AC5's invite codes are, checked before this is ever called.
    """
    body = _transport(
        "POST", "/admin/users",
        json={"email": email, "password": password, "email_confirm": True},
        headers=_service_headers(),
    )
    user_id = body.get("id")
    if not user_id:
        raise SupabaseAuthError("Supabase Auth created a user but returned no id")
    return str(user_id)


def update_password(access_token: str, new_password: str) -> None:
    """Change the credential, authorised by the caller's own access token.

    The CURRENT password is verified separately, by `sign_in_with_password`, before this is
    called -- see `routers/auth.change_password`. Relying on the access token alone would make
    a stolen session sufficient to take an account over permanently, and would also skip the
    one thing AUTH4 requires: both passwords in hand at the same moment, in the browser, so the
    Olm pickle key can be re-wrapped.
    """
    _transport(
        "PUT", "/user", json={"password": new_password},
        headers={**_anon_headers(), "Authorization": f"Bearer {access_token}"},
    )


def admin_set_password(user_id: str, new_password: str) -> None:
    """Set an account's password without knowing the old one. Service-role.

    The operator's door (`admin_cli.py reset-password`), distinct from `update_password`, which is
    the user's own and requires proving the current password first.

    **This destroys that account's Olm message history on every device, and the CLI says so before
    running it.** The pickle key is PBKDF2 over the password (AUTH3): change the password without
    the browser holding both the old and the new one, and nothing can re-wrap it. That is the
    whole reason AUTH4 built `rewrapPickleKey` for the user-facing flow -- an operator reset
    cannot use it, because the operator does not have the old password either.
    """
    _transport(
        "PUT", f"/admin/users/{user_id}", json={"password": new_password},
        headers=_service_headers(),
    )


def admin_list_users(*, page_size: int = 200, max_pages: int = 500) -> list[dict]:
    """Every identity in the project, paginated. Service-role. Added for AUTH9's reconciliation.

    **Completeness is the whole contract here, which is why this raises rather than returning
    what it managed to get.** The caller compares this list against the local `users` table to
    find orphans, and a silently truncated page turns every identity it failed to fetch into a
    false "this local row has no identity" -- which, acted on, deletes a live user's data.
    `reconcile_identities` refuses to act on a partial listing for exactly that reason; this
    function's job is to make partial and complete distinguishable at all.

    `max_pages` is a runaway guard, not a limit anyone should hit: at the default page size it
    caps out at 100,000 identities. Reaching it raises rather than quietly stopping, on the same
    reasoning -- an under-count that looks complete is the dangerous failure.
    """
    users: list[dict] = []
    for page in range(1, max_pages + 1):
        body = _transport(
            "GET", f"/admin/users?page={page}&per_page={page_size}",
            headers=_service_headers(),
        )
        batch = body.get("users", [])
        users.extend(batch)
        if len(batch) < page_size:
            return users
    raise SupabaseAuthError(
        f"identity listing exceeded {max_pages} pages -- refusing to return a list that may be "
        f"incomplete, because a caller cannot tell the difference")


def delete_user(user_id: str) -> None:
    """Delete the identity. Service-role, and the second phase of AUTH9's erasure.

    Application data goes first, then this -- see `routers/account.py`. Raises, unlike
    `sign_out`: an erasure that reports success while the identity survives is the failure
    AUTH9 exists to prevent, so the caller has to see it.
    """
    _transport("DELETE", f"/admin/users/{user_id}", headers=_service_headers())
