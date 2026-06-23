"""Tenant resolution.

Resolves the caller's `org_id` from a Supabase access token. GoTrue surfaces the
user's `auth.users.raw_app_meta_data` (which the signup trigger in
`0003_auth.sql` seeds with `org_id`) as the token's `app_metadata` claim. The
resolved `org_id` is what `database.org_connection` feeds the RLS GUC.

Two modes, by `settings.auth_required`:

- **true** (prod): the JWT is mandatory. A missing/invalid token, or one without
  `app_metadata.org_id`, is rejected with 401 — there is no dev-org fallback, so
  an unauthenticated request can never resolve to a tenant.
- **false** (local dev default): if a valid token is present we honour it,
  otherwise we fall back to `DEV_ORG_ID` so the stack runs login-free.

Verification supports both signing schemes Supabase uses:

- **Asymmetric (ES256/RS256)** — the default for user access tokens on current
  Supabase (local CLI and cloud). The public key is fetched from the project's
  JWKS endpoint (`/auth/v1/.well-known/jwks.json`) and cached by `PyJWKClient`.
- **HS256 shared secret** — legacy / self-hosted. Used only when the token header
  says so, verified against `supabase_jwt_secret`.

Branching on the (unverified) header `alg` is safe here because each branch pairs
the algorithm with the right key material — an HS-signed token is only ever
checked against the shared secret, never the public key — so the classic
RS↔HS confusion attack doesn't apply. The asymmetric branch is whitelisted to
known algorithms.
"""
from __future__ import annotations

from dataclasses import dataclass

import jwt
from fastapi import Depends, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from jwt import PyJWKClient

from app.core.config import settings
from app.db import queries
from app.db.database import set_current_user

_ASYMMETRIC_ALGS = {"ES256", "ES384", "ES512", "RS256", "RS384", "RS512"}

_jwks_client: PyJWKClient | None = None


def _jwks() -> PyJWKClient:
    """Lazily-built JWKS client (caches signing keys in-memory after first fetch)."""
    global _jwks_client
    if _jwks_client is None:
        url = f"{settings.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"
        _jwks_client = PyJWKClient(url)
    return _jwks_client


async def _decode(token: str) -> dict | None:
    """Verify the token and return its claims, or None if it can't be trusted."""
    try:
        alg = jwt.get_unverified_header(token).get("alg", "")
    except jwt.PyJWTError:
        return None
    try:
        if alg in _ASYMMETRIC_ALGS:
            # PyJWKClient does a blocking HTTP fetch on the first call (then
            # caches); keep it off the event loop.
            key = await run_in_threadpool(_jwks().get_signing_key_from_jwt, token)
            return jwt.decode(
                token, key.key, algorithms=[alg], audience="authenticated"
            )
        if alg.startswith("HS"):
            if not settings.supabase_jwt_secret:
                return None
            return jwt.decode(
                token,
                settings.supabase_jwt_secret,
                algorithms=[alg],
                audience="authenticated",
            )
    except jwt.PyJWTError:
        return None
    return None


@dataclass
class Principal:
    """The authenticated caller for a request: who they are, which org they're
    acting in, and their role there. `org_id` is the *active* org (the client may
    select one via `X-Org-Id`); it has been verified against `org_members` — it is
    NOT trusted straight from the JWT once multi-org membership exists."""

    user_id: str
    org_id: str
    role: str
    email: str | None = None


async def get_principal(
    authorization: str | None = Header(default=None),
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
) -> Principal:
    """Resolve and verify the caller.

    Flow: decode the JWT → take `sub` (user id) and `app_metadata.org_id`
    (default org) → the active org is `X-Org-Id` if given, else the default →
    **verify the user is a member of the active org** (the load-bearing check: the
    client picks the org, so the server must confirm membership before trusting
    it) → stash the user id in the request-scoped ContextVar so `org_connection`
    sets `app.user_id`.

    Dev (auth off, no token): a stable dev principal (owner of the dev org) so the
    login-free stack and private-collection ownership still work.
    """
    claims = None
    if authorization:
        claims = await _decode(authorization.removeprefix("Bearer ").strip())

    if claims:
        user_id = claims.get("sub")
        default_org = (claims.get("app_metadata") or {}).get("org_id")
        active_org = x_org_id or default_org
        if user_id and active_org:
            role = await queries.user_role(str(user_id), str(active_org))
            if role is None:
                raise HTTPException(
                    status_code=403, detail="Not a member of this organization"
                )
            set_current_user(str(user_id))
            return Principal(
                user_id=str(user_id),
                org_id=str(active_org),
                role=role,
                email=claims.get("email"),
            )

    if settings.auth_required:
        raise HTTPException(status_code=401, detail="Authentication required")

    set_current_user(settings.dev_user_id)
    return Principal(
        user_id=settings.dev_user_id, org_id=settings.dev_org_id, role="owner"
    )


async def get_org_id(principal: Principal = Depends(get_principal)) -> str:
    """Backwards-compatible shim: existing endpoints depend on just the org id.
    Routes through `get_principal`, so membership verification + the `app.user_id`
    ContextVar are applied uniformly."""
    return principal.org_id


def require_role(*allowed: str):
    """Dependency factory gating a route to the given roles (e.g. owner-only
    member/invite management). 403 when the caller's role isn't allowed."""

    async def _dep(principal: Principal = Depends(get_principal)) -> Principal:
        if principal.role not in allowed:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return principal

    return _dep
