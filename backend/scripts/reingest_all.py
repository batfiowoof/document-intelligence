"""Re-enqueue ingestion for every existing document.

Run after a chunker/parser change that needs a re-embed (e.g. the boundary-aware
chunker). The pipeline now deletes a document's old chunks before inserting new
ones (`queries.delete_chunks`), so re-ingesting replaces rather than appends.

Usage (from the backend/ directory, stack up — DB + Redis + worker + Ollama):

    .venv\\Scripts\\python.exe -m scripts.reingest_all          # all 'ready' docs
    .venv\\Scripts\\python.exe -m scripts.reingest_all --all     # every doc, any status

It lists documents directly via the admin DSN (RLS-bypassing, so it sees every
org) and enqueues one `ingest` job per doc with the same args as the retry path
(`app/api/documents.py`). The worker reads the stored bytes back and re-runs the
parse -> chunk -> embed -> store pipeline, scoped to each doc's org.
"""
from __future__ import annotations

import argparse
import asyncio

import asyncpg
from arq import create_pool

from app.core.config import settings
from app.worker import redis_settings


async def _fetch_documents(only_ready: bool) -> list[asyncpg.Record]:
    conn = await asyncpg.connect(settings.admin_database_url)
    try:
        where = "WHERE status = 'ready'" if only_ready else ""
        return await conn.fetch(
            f"""
            SELECT id, org_id, storage_path, mime, filename, status
            FROM documents
            {where}
            ORDER BY created_at
            """
        )
    finally:
        await conn.close()


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--all",
        action="store_true",
        help="re-ingest every document (default: only status='ready')",
    )
    args = parser.parse_args()

    docs = await _fetch_documents(only_ready=not args.all)
    if not docs:
        print("No documents to re-ingest.")
        return

    arq = await create_pool(redis_settings())
    try:
        for d in docs:
            if not d["storage_path"]:
                print(f"  skip {d['id']} ({d['filename']}): no storage_path")
                continue
            await arq.enqueue_job(
                "ingest",
                str(d["org_id"]),
                str(d["id"]),
                d["storage_path"],
                d["mime"] or "",
                d["filename"],
            )
            print(f"  queued {d['id']}  {d['filename']}  [{d['status']}]")
    finally:
        await arq.close()

    print(f"Enqueued {len(docs)} ingest job(s). Watch the worker to follow progress.")


if __name__ == "__main__":
    asyncio.run(main())
