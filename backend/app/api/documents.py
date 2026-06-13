from __future__ import annotations

import os
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile

from app.core.auth import get_org_id
from app.core.config import settings
from app.db import queries
from app.ingestion.pipeline import ingest_document

router = APIRouter(prefix="/documents", tags=["documents"])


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
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    collection_id: str | None = Form(default=None),
    org_id: str = Depends(get_org_id),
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

    background_tasks.add_task(
        ingest_document,
        org_id,
        str(doc["id"]),
        data,
        file.content_type or "",
        file.filename or "document",
    )
    return doc
