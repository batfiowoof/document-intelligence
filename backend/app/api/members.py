from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from app.core.auth import Principal, get_principal, require_role
from app.db import queries
from app.schemas.models import RoleUpdate

router = APIRouter(prefix="/members", tags=["members"])


@router.get("")
async def list_members(principal: Principal = Depends(get_principal)):
    """Members of the active org (any member may view the roster)."""
    return await queries.list_members(principal.org_id)


@router.patch("/{user_id}")
async def change_role(
    user_id: str,
    body: RoleUpdate,
    principal: Principal = Depends(require_role("owner")),
):
    """Change a member's role (owner-only). Blocks demoting the last owner so an
    org can never be left with no one who can manage it."""
    if (
        user_id == principal.user_id
        and body.role != "owner"
        and await queries.count_owners(principal.org_id) <= 1
    ):
        raise HTTPException(status_code=409, detail="Cannot demote the last owner")
    if not await queries.set_member_role(principal.org_id, user_id, body.role):
        raise HTTPException(status_code=404, detail="Member not found")
    return {"user_id": user_id, "role": body.role}


@router.delete("/{user_id}", status_code=204)
async def remove_member(
    user_id: str, principal: Principal = Depends(require_role("owner"))
):
    """Remove a member (owner-only). Blocks removing the last owner."""
    if (
        user_id == principal.user_id
        and await queries.count_owners(principal.org_id) <= 1
    ):
        raise HTTPException(status_code=409, detail="Cannot remove the last owner")
    if not await queries.remove_member(principal.org_id, user_id):
        raise HTTPException(status_code=404, detail="Member not found")
    return Response(status_code=204)
