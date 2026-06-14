"""Ingestion pipeline: parse -> chunk -> embed -> store.

Phase 1 runs this via FastAPI BackgroundTasks. Phase 2 moves it behind an ARQ
worker (the function signature stays the same so the swap is mechanical).
"""
from __future__ import annotations

import logging

from app.core.ollama import ollama
from app.db import queries
from app.ingestion.chunker import chunk_document
from app.ingestion.parser import parse_document

logger = logging.getLogger(__name__)

EMBED_BATCH = 32


async def ingest_document(
    org_id: str,
    document_id: str,
    data: bytes,
    mime: str,
    filename: str,
) -> None:
    try:
        await queries.set_document_status(org_id, document_id, "processing")

        parsed = parse_document(data, mime, filename)
        chunks = chunk_document(parsed)
        if not chunks:
            await queries.set_document_status(
                org_id, document_id, "failed", error="No extractable text found."
            )
            return

        # Embed in batches.
        embeddings: list[list[float]] = []
        for i in range(0, len(chunks), EMBED_BATCH):
            batch = [c["content"] for c in chunks[i : i + EMBED_BATCH]]
            embeddings.extend(await ollama.embed(batch))

        await queries.insert_chunks(org_id, document_id, chunks, embeddings)
        await queries.set_document_status(
            org_id,
            document_id,
            "ready",
            page_count=parsed.page_count,
            extracted_text=parsed.text,
        )
        logger.info("Ingested document %s (%d chunks)", document_id, len(chunks))
    except Exception as exc:  # noqa: BLE001
        logger.exception("Ingestion failed for %s", document_id)
        await queries.set_document_status(org_id, document_id, "failed", error=str(exc))
