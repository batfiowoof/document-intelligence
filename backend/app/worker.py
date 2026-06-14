"""Standalone ARQ ingestion worker (Phase 2).

Run with:  arq app.worker.WorkerSettings   (from the backend/ directory)

The upload endpoint enqueues an `ingest` job instead of running ingestion in the
API process. The job carries the on-disk `storage_path` (the file is already saved
there at upload time) rather than the file bytes, so we don't pickle megabytes
through Redis. This task reads the bytes back and hands them to the unchanged
`app.ingestion.pipeline.ingest_document`.
"""
from __future__ import annotations

import logging

from arq.connections import RedisSettings

from app.core.config import settings
from app.db.database import close_pool, get_pool
from app.ingestion.pipeline import ingest_document

logger = logging.getLogger(__name__)


def redis_settings() -> RedisSettings:
    """ARQ connection settings derived from `REDIS_URL` (shared with the API)."""
    return RedisSettings.from_dsn(settings.redis_url)


async def ingest(
    ctx: dict,
    org_id: str,
    document_id: str,
    storage_path: str,
    mime: str,
    filename: str,
) -> None:
    """Read the uploaded file from disk and run the ingestion pipeline."""
    with open(storage_path, "rb") as f:
        data = f.read()
    await ingest_document(org_id, document_id, data, mime, filename)


async def on_startup(ctx: dict) -> None:
    # Initialise the asyncpg pool (incl. pgvector type registration) before the
    # first job runs.
    await get_pool()


async def on_shutdown(ctx: dict) -> None:
    await close_pool()


class WorkerSettings:
    functions = [ingest]
    redis_settings = redis_settings()
    on_startup = on_startup
    on_shutdown = on_shutdown
