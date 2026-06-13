"""Tenant resolution.

Phase 1: if a Supabase JWT secret is configured and a Bearer token is present,
we decode it and read the org_id claim; otherwise we fall back to DEV_ORG_ID so
the pipeline is runnable without full auth wiring.

Phase 2: this same org_id is what Postgres RLS policies key off, and the JWT
becomes mandatory.
"""
from __future__ import annotations

import jwt
from fastapi import Header

from app.core.config import settings


async def get_org_id(authorization: str | None = Header(default=None)) -> str:
    if settings.supabase_jwt_secret and authorization:
        token = authorization.removeprefix("Bearer ").strip()
        try:
            claims = jwt.decode(
                token,
                settings.supabase_jwt_secret,
                algorithms=["HS256"],
                audience="authenticated",
            )
            org_id = (claims.get("app_metadata") or {}).get("org_id")
            if org_id:
                return str(org_id)
        except jwt.PyJWTError:
            pass
    return settings.dev_org_id
