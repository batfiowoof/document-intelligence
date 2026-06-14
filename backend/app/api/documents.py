from __future__ import annotations

import os
import uuid

from arq import ArqRedis
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile

from app.core.auth import get_org_id
from app.core.config import settings
from app.db import queries

router = APIRouter(prefix="/documents", tags=["documents"])


def get_arq(request: Request) -> ArqRedis:
    """The ARQ pool created in the app lifespan (see app/main.py)."""
    return request.app.state.arq


@router.get("")
async def list_documents(org_id: str = Depends(get_org_id)):
    return await queries.list_documents(org_id)


@router.get("/{document_id}")
async def get_document(document_id: str, org_id: str = Depends(get_org_id)):
    doc = await queries.get_document(org_id, document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


@router.post("")
async def upload_document(
    file: UploadFile = File(...),
    collection_id: str | None = Form(default=None),
    org_id: str = Depends(get_org_id),
    arq: ArqRedis = Depends(get_arq),
):
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")

    # Phase 1 storage: local disk. Phase 2: Supabase Storage.
    os.makedirs(settings.storage_dir, exist_ok=True)
    storage_path = os.path.join(settings.storage_dir, f"{uuid.uuid4()}_{file.filename}")
    with open(storage_path, "wb") as f:
        f.write(data)

    doc = await queries.create_document(
        org_id=org_id,
        collection_id=collection_id,
        filename=file.filename or "document",
        storage_path=storage_path,
        mime=file.content_type or "application/octet-stream",
    )

    # Enqueue ingestion onto the ARQ worker. The worker reads the file back from
    # storage_path, so we pass the path rather than the bytes.
    await arq.enqueue_job(
        "ingest",
        org_id,
        str(doc["id"]),
        storage_path,
        file.content_type or "",
        file.filename or "document",
    )
    return doc
