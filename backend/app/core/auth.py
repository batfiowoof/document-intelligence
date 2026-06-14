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

import jwt
from fastapi import Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from jwt import PyJWKClient

from app.core.config import settings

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


async def get_org_id(authorization: str | None = Header(default=None)) -> str:
    if authorization:
        claims = await _decode(authorization.removeprefix("Bearer ").strip())
        if claims:
            org_id = (claims.get("app_metadata") or {}).get("org_id")
            if org_id:
                return str(org_id)
    if settings.auth_required:
        raise HTTPException(status_code=401, detail="Authentication required")
    return settings.dev_org_id
