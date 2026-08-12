"""An in-process GoTrue, so the suite stays offline after AUTH12's cutover.

`conftest.py` installs this for every test. Without it, `POST /api/auth/register` -- how 21 test
files authenticate -- would need a live Supabase project and a secret, which is the offline
guarantee AUTH11 landed to protect and CI7 asserts. The seam it plugs into is
`supabase_client.set_transport`, and this file is the only reason the cutover was not a 21-file
change.

It is a fake, not a mock: it holds real state (users, rotated refresh tokens, revocations) and
mints real ES256 JWTs against a locally generated key pair, which
`supabase_auth.verify_supabase_jwt` then verifies for real, signature and all. What it does not
do is reproduce GoTrue's own rate limits, its email flows, or its reuse-detection interval --
tests that care about any of those would be testing Supabase rather than this application.
"""

import time
import uuid

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm

from server import supabase_client

ISSUER = "https://fake-project.supabase.co/auth/v1"
AUDIENCE = "authenticated"
KID = "fake-signing-key-1"


class FakeGoTrue:
    """One instance per test, installed by the `gotrue` fixture.

    Knobs a test can set directly, which is the point of holding state rather than asserting on
    calls: `access_token_ttl_sec` (the 4402 socket-expiry path needs a token that expires in
    seconds, not an hour) and `unavailable` (AUTH13's outage posture).
    """

    def __init__(self) -> None:
        self._key = ec.generate_private_key(ec.SECP256R1())
        # email -> {"id": str, "password": str}
        self.users: dict[str, dict] = {}
        # refresh token -> user id. Rotated on use, exactly as Supabase does.
        self.refresh_tokens: dict[str, str] = {}
        self.access_token_ttl_sec = 3600
        self.unavailable = False
        self.calls: list[tuple[str, str]] = []

    # --- what the verifier fetches ------------------------------------------------------
    def jwks(self) -> dict:
        jwk = ECAlgorithm.to_jwk(self._key.public_key(), as_dict=True)
        jwk.update({"kid": KID, "alg": "ES256", "use": "sig"})
        return {"keys": [jwk]}

    def mint_access_token(self, user_id: str, *, ttl_sec: int | None = None,
                          issued_at: int | None = None) -> str:
        """A signed token for `user_id`. `issued_at` is exposed so a test can mint one that
        predates a `tokens_valid_after` revocation without sleeping."""
        now = int(time.time()) if issued_at is None else issued_at
        ttl = self.access_token_ttl_sec if ttl_sec is None else ttl_sec
        claims = {
            "iss": ISSUER, "aud": AUDIENCE, "sub": user_id,
            "iat": now, "exp": now + ttl, "role": "authenticated",
        }
        return jwt.encode(claims, self._key, algorithm="ES256", headers={"kid": KID})

    def foreign_access_token(self, user_id: str) -> str:
        """A token signed by a DIFFERENT key with an otherwise perfect set of claims -- the
        forgery case. Signed here rather than in the test so the only difference from a real one
        is the signature."""
        other = ec.generate_private_key(ec.SECP256R1())
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": AUDIENCE, "sub": user_id,
                  "iat": now, "exp": now + 3600}
        return jwt.encode(claims, other, algorithm="ES256", headers={"kid": KID})

    # --- helpers for tests --------------------------------------------------------------
    def id_for(self, email: str) -> str:
        return self.users[email.lower()]["id"]

    def _issue(self, user_id: str) -> dict:
        refresh = f"refresh-{uuid.uuid4()}"
        self.refresh_tokens[refresh] = user_id
        return {
            "access_token": self.mint_access_token(user_id),
            "refresh_token": refresh,
            "expires_in": self.access_token_ttl_sec,
            "token_type": "bearer",
            "user": {"id": user_id},
        }

    def _user_for_bearer(self, headers: dict | None) -> str | None:
        auth = (headers or {}).get("Authorization", "")
        if not auth.startswith("Bearer "):
            return None
        try:
            claims = jwt.decode(auth[7:], options={"verify_signature": False})
        except jwt.InvalidTokenError:
            return None
        return claims.get("sub")

    # --- the transport ------------------------------------------------------------------
    def transport(self, method: str, path: str, *, json: dict | None = None,
                  params: dict | None = None, headers: dict | None = None) -> dict:
        self.calls.append((method, path))
        if self.unavailable:
            raise supabase_client.SupabaseUnavailable("fake GoTrue is configured as unreachable")

        body = json or {}
        if method == "POST" and path == "/token":
            grant = (params or {}).get("grant_type")
            if grant == "password":
                email = str(body.get("email", "")).lower()
                record = self.users.get(email)
                if record is None or record["password"] != body.get("password"):
                    raise supabase_client.SupabaseAuthError(
                        "Invalid login credentials", status=400)
                return self._issue(record["id"])
            if grant == "refresh_token":
                token = str(body.get("refresh_token", ""))
                user_id = self.refresh_tokens.pop(token, None)
                if user_id is None:
                    raise supabase_client.SupabaseAuthError(
                        "Invalid Refresh Token: Already Used", status=400)
                return self._issue(user_id)
            raise supabase_client.SupabaseAuthError(f"unsupported grant {grant!r}", status=400)

        if method == "POST" and path == "/logout":
            user_id = self._user_for_bearer(headers)
            if (params or {}).get("scope") == "global" and user_id is not None:
                self.refresh_tokens = {
                    t: u for t, u in self.refresh_tokens.items() if u != user_id}
            return {}

        if method == "POST" and path == "/admin/users":
            email = str(body.get("email", "")).lower()
            if email in self.users:
                # GoTrue's own status for a duplicate registration.
                raise supabase_client.SupabaseAuthError(
                    "A user with this email address has already been registered", status=422)
            user_id = str(uuid.uuid4())
            self.users[email] = {"id": user_id, "password": body.get("password")}
            return {"id": user_id, "email": email}

        if method == "GET" and path.startswith("/admin/users?"):
            # Paginated exactly as GoTrue is, so supabase_client.admin_list_users' own
            # page-walking is exercised rather than assumed -- a fake that returned everything
            # in one response would leave the loop untested and a truncation bug invisible.
            query = dict(
                pair.split("=", 1) for pair in path.split("?", 1)[1].split("&") if "=" in pair)
            page = int(query.get("page", "1"))
            per_page = int(query.get("per_page", "50"))
            ordered = [{"id": r["id"], "email": e} for e, r in sorted(self.users.items())]
            start = (page - 1) * per_page
            return {"users": ordered[start:start + per_page]}

        if method == "PUT" and path == "/user":
            user_id = self._user_for_bearer(headers)
            if user_id is None:
                raise supabase_client.SupabaseAuthError("no bearer token", status=401)
            for record in self.users.values():
                if record["id"] == user_id:
                    record["password"] = body.get("password")
                    return {"id": user_id}
            raise supabase_client.SupabaseAuthError("no such user", status=404)

        if method == "PUT" and path.startswith("/admin/users/"):
            user_id = path.rsplit("/", 1)[-1]
            for record in self.users.values():
                if record["id"] == user_id:
                    record["password"] = body.get("password")
                    return {"id": user_id}
            raise supabase_client.SupabaseAuthError("no such user", status=404)

        if method == "DELETE" and path.startswith("/admin/users/"):
            user_id = path.rsplit("/", 1)[-1]
            for email, record in list(self.users.items()):
                if record["id"] == user_id:
                    del self.users[email]
                    self.refresh_tokens = {
                        t: u for t, u in self.refresh_tokens.items() if u != user_id}
                    return {}
            raise supabase_client.SupabaseAuthError("no such user", status=404)

        raise AssertionError(
            f"the fake GoTrue was asked for {method} {path}, which it does not implement. "
            f"Add it here rather than reaching the network.")
