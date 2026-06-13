from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.auth import get_org_id
from app.db import queries
from app.schemas.models import CollectionCreate

router = APIRouter(prefix="/collections", tags=["collections"])


@router.get("")
async def list_collections(org_id: str = Depends(get_org_id)):
    return await queries.list_collections(org_id)


@router.post("")
async def create_collection(
    body: CollectionCreate, org_id: str = Depends(get_org_id)
):
    return await queries.create_collection(org_id, body.name)
