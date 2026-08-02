from __future__ import annotations

import uuid

from arq import ArqRedis
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from app.core.auth import Principal, get_org_id, get_principal
from app.core.storage import storage
from app.db import queries
from app.schemas.models import SectionNode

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
    # storage_path is an internal object key; the frontend reads bytes via
    # GET /documents/{id}/file, so don't expose it.
    doc.pop("storage_path", None)
    return doc


@router.get("/{document_id}/outline", response_model=list[SectionNode])
async def get_document_outline(
    document_id: str, org_id: str = Depends(get_org_id)
) -> list[SectionNode]:
    """The document's chapter tree (migration 0013), nested for direct rendering.

    Empty for documents ingested with the flat strategy or before sections
    existed — the viewer simply shows no outline then. The synthetic level-0 root
    is unwrapped: its children become the top level, since the UI already shows
    the filename in its own header.
    """
    rows = await queries.list_sections(org_id, document_id)
    if not rows:
        return []

    nodes: dict[str, SectionNode] = {}
    order: list[tuple[str | None, str]] = []  # (parent_id, id), document order
    for r in rows:
        sid = str(r["id"])
        nodes[sid] = SectionNode(
            id=sid,
            title=r["title"],
            path=r["path"],
            level=r["level"],
            page=r["page"],
            char_start=r["char_start"],
            char_end=r["char_end"],
            children=[],
        )
        order.append((str(r["parent_id"]) if r["parent_id"] else None, sid))

    roots: list[SectionNode] = []
    for parent_id, sid in order:
        parent = nodes.get(parent_id) if parent_id else None
        (parent.children if parent else roots).append(nodes[sid])

    # Drop the synthetic root wrapper (level 0, titled with the filename).
    if len(roots) == 1 and roots[0].level == 0:
        return roots[0].children
    return roots


@router.get("/{document_id}/file")
async def get_document_file(document_id: str, org_id: str = Depends(get_org_id)):
    """Stream the original uploaded bytes (used by the PDF viewer).

    RLS-scoped via get_document: a doc in another org is invisible -> 404.
    """
    doc = await queries.get_document(org_id, document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    data = await storage.download(doc["storage_path"])
    return Response(
        content=data,
        media_type=doc.get("mime") or "application/octet-stream",
    )


@router.delete("/{document_id}", status_code=204)
async def delete_document(document_id: str, org_id: str = Depends(get_org_id)):
    """Delete a document, its chunks (FK cascade), and its stored bytes.

    The DB row is the source of truth: we delete it first (RLS-scoped) and only
    then best-effort the stored object, so a storage hiccup never leaves a row
    pointing at missing bytes. Allowed in any status — clearing a stuck
    pending/processing/failed doc is a primary use. A concurrent worker is
    self-cleaning: a late insert_chunks aborts on the FK; status updates no-op.
    """
    storage_path = await queries.delete_document(org_id, document_id)
    if storage_path is None:
        raise HTTPException(status_code=404, detail="Document not found")
    try:
        await storage.delete(storage_path)
    except Exception:
        # Row + chunks are already gone; orphaned bytes are harmless.
        pass
    return Response(status_code=204)


@router.post("/{document_id}/retry")
async def retry_document(
    document_id: str,
    org_id: str = Depends(get_org_id),
    arq: ArqRedis = Depends(get_arq),
):
    """Re-ingest a failed document (the uploaded bytes are still in storage).

    Only `failed` documents are requeued; the original storage_path/mime/filename
    are reused, so the worker re-reads the same object.
    """
    doc = await queries.get_document(org_id, document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    if not await queries.requeue_document(org_id, document_id):
        raise HTTPException(
            status_code=409, detail="Only failed documents can be retried"
        )
    await arq.enqueue_job(
        "ingest",
        org_id,
        document_id,
        doc["storage_path"],
        doc.get("mime") or "",
        doc["filename"],
    )
    return {"status": "pending"}


@router.post("")
async def upload_document(
    file: UploadFile = File(...),
    collection_id: str | None = Form(default=None),
    principal: Principal = Depends(get_principal),
    arq: ArqRedis = Depends(get_arq),
):
    org_id = principal.org_id
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")

    # Object key is org-prefixed so tenants never share a path namespace. The
    # storage backend (local disk or Supabase Storage) is chosen by config; the
    # worker reads the bytes back from this same key.
    storage_path = f"{org_id}/{uuid.uuid4()}_{file.filename}"
    await storage.upload(
        storage_path, data, file.content_type or "application/octet-stream"
    )

    doc = await queries.create_document(
        org_id=org_id,
        collection_id=collection_id,
        filename=file.filename or "document",
        storage_path=storage_path,
        mime=file.content_type or "application/octet-stream",
        # The uploader owns the doc (matters when it lands in a private collection).
        owner_id=principal.user_id,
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
