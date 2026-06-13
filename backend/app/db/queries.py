"""Data-access layer. All queries are scoped by org_id (multi-tenancy)."""
from __future__ import annotations

import uuid
from typing import Any

import numpy as np

from app.db.database import get_pool


# ---------- Collections ----------
async def create_collection(org_id: str, name: str) -> dict[str, Any]:
    pool = await get_pool()
    row = await pool.fetchrow(
        """
        INSERT INTO collections (id, org_id, name)
        VALUES ($1, $2, $3)
        RETURNING id, org_id, name, created_at
        """,
        uuid.uuid4(),
        org_id,
        name,
    )
    return dict(row)


async def list_collections(org_id: str) -> list[dict[str, Any]]:
    pool = await get_pool()
    rows = await pool.fetch(
        "SELECT id, org_id, name, created_at FROM collections WHERE org_id = $1 ORDER BY created_at DESC",
        org_id,
    )
    return [dict(r) for r in rows]


# ---------- Documents ----------
async def create_document(
    org_id: str,
    collection_id: str | None,
    filename: str,
    storage_path: str,
    mime: str,
) -> dict[str, Any]:
    pool = await get_pool()
    row = await pool.fetchrow(
        """
        INSERT INTO documents (id, org_id, collection_id, filename, storage_path, mime, status)
        VALUES ($1, $2, $3, $4, $5, $6, 'pending')
        RETURNING id, org_id, collection_id, filename, status, page_count, created_at
        """,
        uuid.uuid4(),
        org_id,
        collection_id,
        filename,
        storage_path,
        mime,
    )
    return dict(row)


async def list_documents(org_id: str) -> list[dict[str, Any]]:
    pool = await get_pool()
    rows = await pool.fetch(
        """
        SELECT id, collection_id, filename, status, page_count, error, created_at
        FROM documents WHERE org_id = $1 ORDER BY created_at DESC
        """,
        org_id,
    )
    return [dict(r) for r in rows]


async def get_document(org_id: str, document_id: str) -> dict[str, Any] | None:
    pool = await get_pool()
    row = await pool.fetchrow(
        """
        SELECT id, collection_id, filename, status, page_count, error,
               extracted_text, created_at
        FROM documents WHERE org_id = $1 AND id = $2
        """,
        org_id,
        document_id,
    )
    return dict(row) if row else None


async def set_document_status(
    document_id: str,
    status: str,
    *,
    error: str | None = None,
    page_count: int | None = None,
    extracted_text: str | None = None,
) -> None:
    pool = await get_pool()
    await pool.execute(
        """
        UPDATE documents
        SET status = $2,
            error = COALESCE($3, error),
            page_count = COALESCE($4, page_count),
            extracted_text = COALESCE($5, extracted_text)
        WHERE id = $1
        """,
        document_id,
        status,
        error,
        page_count,
        extracted_text,
    )


# ---------- Chunks ----------
async def insert_chunks(
    org_id: str,
    document_id: str,
    chunks: list[dict[str, Any]],
    embeddings: list[list[float]],
) -> None:
    """Bulk insert chunks with their embeddings."""
    pool = await get_pool()
    records = [
        (
            uuid.uuid4(),
            document_id,
            org_id,
            c["ordinal"],
            c["page"],
            c["char_start"],
            c["char_end"],
            c["content"],
            np.array(emb, dtype=np.float32),
        )
        for c, emb in zip(chunks, embeddings)
    ]
    await pool.executemany(
        """
        INSERT INTO chunks
            (id, document_id, org_id, ordinal, page, char_start, char_end, content, embedding)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
        """,
        records,
    )


async def search_chunks(
    org_id: str,
    query_embedding: list[float],
    top_k: int,
    collection_id: str | None = None,
) -> list[dict[str, Any]]:
    """Vector similarity search (cosine) scoped to the org."""
    pool = await get_pool()
    vec = np.array(query_embedding, dtype=np.float32)
    if collection_id:
        rows = await pool.fetch(
            """
            SELECT c.id, c.document_id, c.page, c.char_start, c.char_end,
                   c.content, d.filename,
                   1 - (c.embedding <=> $2) AS score
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE c.org_id = $1 AND d.collection_id = $4
            ORDER BY c.embedding <=> $2
            LIMIT $3
            """,
            org_id,
            vec,
            top_k,
            collection_id,
        )
    else:
        rows = await pool.fetch(
            """
            SELECT c.id, c.document_id, c.page, c.char_start, c.char_end,
                   c.content, d.filename,
                   1 - (c.embedding <=> $2) AS score
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE c.org_id = $1
            ORDER BY c.embedding <=> $2
            LIMIT $3
            """,
            org_id,
            vec,
            top_k,
        )
    return [dict(r) for r in rows]
