"""Ingestion pipeline: parse -> chunk -> embed -> store.

Phase 1 runs this via FastAPI BackgroundTasks. Phase 2 moves it behind an ARQ
worker (the function signature stays the same so the swap is mechanical).
"""
from __future__ import annotations

import logging

from app.core.config import settings
from app.core.ollama import ollama
from app.db import queries
from app.ingestion.chunker import chunk_document
from app.ingestion.parser import parse_document
from app.rag.summary import generate_summary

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
        # progress is a coarse 0-100 the UI shows as a bar: 5 (started) -> 15
        # (parsed/chunked) -> 15..90 (embedding) -> 95 (stored) -> 100 (ready).
        await queries.set_document_status(org_id, document_id, "processing", progress=5)

        parsed = parse_document(data, mime, filename)
        chunks = chunk_document(parsed)
        if not chunks:
            await queries.set_document_status(
                org_id, document_id, "failed", error="No extractable text found."
            )
            return
        await queries.update_progress(org_id, document_id, 15)

        # Embed in batches, advancing progress across the 15..90 band. When a
        # summary follows, the final batch passes keep_alive=0 so the embedder
        # unloads before the summary LLM call loads (mirrors retrieval.py; the 8GB
        # GPU runs models sequentially). Skip the unload when no summary is coming.
        embeddings: list[list[float]] = []
        total = len(chunks)
        for i in range(0, total, EMBED_BATCH):
            batch = [c["content"] for c in chunks[i : i + EMBED_BATCH]]
            free_embedder = settings.summary_enabled and i + EMBED_BATCH >= total
            embeddings.extend(
                await ollama.embed(batch, keep_alive=0 if free_embedder else None)
            )
            done = min(i + EMBED_BATCH, total)
            await queries.update_progress(
                org_id, document_id, 15 + int(75 * done / total)
            )

        await queries.update_progress(org_id, document_id, 95)
        # Clear any prior chunks first so a re-ingest (chunker change / retry)
        # replaces them instead of appending duplicates.
        await queries.delete_chunks(org_id, document_id)
        await queries.insert_chunks(org_id, document_id, chunks, embeddings)

        # Post-ingest: a short summary + starter questions for the viewer. Wholly
        # best-effort — any failure logs and leaves the doc summary-less; it must
        # never block reaching 'ready'.
        if settings.summary_enabled:
            await queries.update_progress(org_id, document_id, 97)
            try:
                summary, questions = await generate_summary(parsed.text)
                if summary or questions:
                    await queries.update_document_summary(
                        org_id, document_id, summary, questions
                    )
            except Exception:
                logger.warning(
                    "Summary step failed for %s", document_id, exc_info=True
                )

        await queries.set_document_status(
            org_id,
            document_id,
            "ready",
            page_count=parsed.page_count,
            extracted_text=parsed.text,
            page_dims=parsed.page_dims or None,
            progress=100,
        )
        logger.info("Ingested document %s (%d chunks)", document_id, len(chunks))
    except Exception as exc:  # noqa: BLE001
        logger.exception("Ingestion failed for %s", document_id)
        await queries.set_document_status(org_id, document_id, "failed", error=str(exc))
