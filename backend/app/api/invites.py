from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from app.core.auth import Principal, get_principal, require_role
from app.db import queries
from app.schemas.models import InviteAccept, InviteCreate

router = APIRouter(prefix="/invites", tags=["invites"])


@router.get("")
async def list_invites(principal: Principal = Depends(require_role("owner"))):
    """Pending invites for the active org (owner-only)."""
    return await queries.list_invites(principal.org_id)


@router.post("")
async def create_invite(
    body: InviteCreate, principal: Principal = Depends(require_role("owner"))
):
    """Create a token-based invite for the active org (owner-only). The caller
    shares the returned token as a link (`/invite/{token}`); no email is sent."""
    token = secrets.token_urlsafe(24)
    return await queries.create_invite(
        principal.org_id, body.email, body.role, principal.user_id, token
    )


@router.delete("/{invite_id}", status_code=204)
async def revoke_invite(
    invite_id: str, principal: Principal = Depends(require_role("owner"))
):
    if not await queries.revoke_invite(principal.org_id, invite_id):
        raise HTTPException(status_code=404, detail="Invite not found")
    return Response(status_code=204)


@router.post("/accept")
async def accept_invite(
    body: InviteAccept, principal: Principal = Depends(get_principal)
):
    """Accept an invite as the authenticated caller. Returns the joined org so the
    client can switch to it. 410 for an unknown/revoked/already-accepted token."""
    result = await queries.accept_invite(body.token, principal.user_id)
    if not result:
        raise HTTPException(status_code=410, detail="Invite is invalid or expired")
    return result
