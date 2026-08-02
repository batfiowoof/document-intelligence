"""Seed the multi-department demo corpus.

Creates one collection per department (HR / Finance / Engineering / Legal) and
uploads a chapter-structured markdown document into each, then enqueues
ingestion. Collections *are* the department boundary in this app — they are
org-scoped, RLS-protected, and already wired into `search_chunks(collection_id=)`
— so the "single point of information for different departments" demo needs no
new concept, just content.

Usage (from backend/, with the stack up — DB + Redis + worker + Ollama):

    .venv\\Scripts\\python.exe -m scripts.seed_demo
    .venv\\Scripts\\python.exe -m scripts.seed_demo --org <uuid>   # non-default org
    .venv\\Scripts\\python.exe -m scripts.seed_demo --force        # re-seed duplicates

Idempotent by default: a document with the same filename in the same collection
is skipped, so re-running after a chunker change is safe. Use `--force` to add a
second copy, or delete the documents in the UI first.

Writes through the same path as a real upload (storage -> documents row -> ARQ
job), so the seeded documents exercise the production ingestion pipeline rather
than a shortcut.
"""
from __future__ import annotations

import argparse
import asyncio
import uuid

import asyncpg
from arq import create_pool

from app.core.config import settings
from app.core.storage import storage
from app.db import queries
from app.worker import redis_settings
from scripts.demo_corpus import DEMO_DOCUMENTS, DEMO_QUESTIONS


async def _existing(org_id: str) -> set[tuple[str, str]]:
    """(collection name, filename) pairs already present, via the admin DSN.

    Read with the RLS-bypassing role because this script runs outside a request
    and has no `app.org_id` GUC set for a plain connection.
    """
    conn = await asyncpg.connect(settings.admin_database_url)
    try:
        rows = await conn.fetch(
            """
            SELECT col.name AS collection, d.filename
            FROM documents d
            JOIN collections col ON col.id = d.collection_id
            WHERE d.org_id = $1
            """,
            uuid.UUID(org_id),
        )
        return {(r["collection"], r["filename"]) for r in rows}
    finally:
        await conn.close()


async def _collection_ids(org_id: str, names: list[str]) -> dict[str, str]:
    """Reuse a department collection if it exists, else create it."""
    existing = {c["name"]: str(c["id"]) for c in await queries.list_collections(org_id)}
    out: dict[str, str] = {}
    for name in names:
        if name in existing:
            out[name] = existing[name]
            print(f"  collection '{name}' (existing)")
        else:
            created = await queries.create_collection(org_id, name)
            out[name] = str(created["id"])
            print(f"  collection '{name}' (created)")
    return out


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--org",
        default=settings.dev_org_id,
        help="org to seed into (default: DEV_ORG_ID)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="upload even if a document with the same name is already there",
    )
    args = parser.parse_args()
    org_id = args.org

    print(f"Seeding demo corpus into org {org_id}")
    departments = sorted({c for c, _f, _b in DEMO_DOCUMENTS})
    collections = await _collection_ids(org_id, departments)
    present = set() if args.force else await _existing(org_id)

    arq = await create_pool(redis_settings())
    queued = 0
    try:
        for collection, filename, body in DEMO_DOCUMENTS:
            if (collection, filename) in present:
                print(f"  skip {collection}/{filename} (already seeded)")
                continue
            data = body.encode("utf-8")
            # Same org-prefixed key shape as a real upload, so the worker reads it
            # back identically under either storage backend.
            storage_path = f"{org_id}/{uuid.uuid4()}_{filename}"
            await storage.upload(storage_path, data, "text/markdown")
            doc = await queries.create_document(
                org_id=org_id,
                collection_id=collections[collection],
                filename=filename,
                storage_path=storage_path,
                mime="text/markdown",
                owner_id=settings.dev_user_id,
            )
            await arq.enqueue_job(
                "ingest",
                org_id,
                str(doc["id"]),
                storage_path,
                "text/markdown",
                filename,
            )
            queued += 1
            print(f"  queued {collection}/{filename}")
    finally:
        await arq.close()

    if not queued:
        print("\nNothing to do — the corpus is already seeded (use --force to re-add).")
        return

    print(f"\nEnqueued {queued} ingest job(s). The worker must be running.")
    print("Once the documents are 'ready', try these — each spans a chapter boundary")
    print("or repeats wording across departments, so the breadcrumb does real work:\n")
    for q in DEMO_QUESTIONS:
        print(f"  - {q}")


if __name__ == "__main__":
    asyncio.run(main())
