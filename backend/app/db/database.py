"""Asyncpg connection pool with pgvector type registration.

All tenant data access goes through `org_connection`, which opens a transaction
and sets the transaction-local `app.org_id` GUC that the RLS policies key off
(see supabase/migrations/0002_rls.sql). The GUC is set with `is_local => true`
so it is scoped to the transaction and cannot leak across pooled connections.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

import asyncpg
from pgvector.asyncpg import register_vector

from app.core.config import settings

_pool: asyncpg.Pool | None = None


async def _init_connection(conn: asyncpg.Connection) -> None:
    await register_vector(conn)


async def get_pool() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(
            dsn=settings.database_url,
            min_size=1,
            max_size=10,
            init=_init_connection,
        )
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


@asynccontextmanager
async def org_connection(org_id: str) -> AsyncIterator[asyncpg.Connection]:
    """Yield a connection inside a transaction scoped to `org_id` via RLS.

    Sets the transaction-local `app.org_id` GUC before yielding; the RLS
    policies on collections/documents/chunks then restrict every read and write
    to that org. Using `is_local => true` ties the setting to this transaction,
    so it is reset automatically when the transaction ends and never bleeds into
    the next request that reuses the pooled connection.
    """
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "SELECT set_config('app.org_id', $1, true)", str(org_id)
            )
            yield conn
