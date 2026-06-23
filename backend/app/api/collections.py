from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.auth import Principal, get_org_id, get_principal
from app.db import queries
from app.schemas.models import CollectionCreate

router = APIRouter(prefix="/collections", tags=["collections"])


@router.get("")
async def list_collections(org_id: str = Depends(get_org_id)):
    # RLS hides private collections the caller doesn't own.
    return await queries.list_collections(org_id)


@router.post("")
async def create_collection(
    body: CollectionCreate, principal: Principal = Depends(get_principal)
):
    # Stamp the creator as owner so a private collection stays visible only to them.
    return await queries.create_collection(
        principal.org_id, body.name, body.visibility, principal.user_id
    )
