from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.auth import Principal, get_principal
from app.db import queries

router = APIRouter(prefix="/orgs", tags=["orgs"])


@router.get("")
async def list_orgs(principal: Principal = Depends(get_principal)):
    """The orgs the caller belongs to (for the org switcher), each with the
    caller's role. The active org is echoed so the client can mark it."""
    orgs = await queries.list_user_orgs(principal.user_id)
    return {"active_org_id": principal.org_id, "orgs": orgs}
