"""Asyncpg connection pool with pgvector type registration.

All tenant data access goes through `org_connection`, which opens a transaction
and sets the transaction-local `app.org_id` GUC that the RLS policies key off
(see supabase/migrations/0002_rls.sql). The GUC is set with `is_local => true`
so it is scoped to the transaction and cannot leak across pooled connections.

It also sets `app.user_id` — the acting user — which the refined collections
policy (0012) uses to gate private collections to their owner. The user id rides
in a ContextVar set per request by `app.core.auth.get_principal`, so the ~20
queries.py call sites don't each need a new parameter; the worker can set it
explicitly via `set_current_user`.
"""
from __future__ import annotations

import contextvars
from contextlib import asynccontextmanager
from typing import AsyncIterator

import asyncpg
from pgvector.asyncpg import register_vector

from app.core.config import settings

_pool: asyncpg.Pool | None = None

# The acting user for the current request/task. Set by the auth dependency (and by
# the worker); read by `org_connection` to populate the `app.user_id` GUC. Default
# None → the GUC is set empty, so private collections are hidden (fail-closed).
current_user_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "current_user_id", default=None
)


def set_current_user(user_id: str | None) -> None:
    """Set the acting user for the current task (auth dependency / worker)."""
    current_user_id.set(user_id)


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
async def org_connection(
    org_id: str, user_id: str | None = None
) -> AsyncIterator[asyncpg.Connection]:
    """Yield a connection inside a transaction scoped to `org_id` via RLS.

    Sets the transaction-local `app.org_id` GUC before yielding; the RLS
    policies on collections/documents/chunks then restrict every read and write
    to that org. Using `is_local => true` ties the setting to this transaction,
    so it is reset automatically when the transaction ends and never bleeds into
    the next request that reuses the pooled connection.

    Also sets `app.user_id` (the acting user) so the refined collections policy
    can gate private collections to their owner. `user_id` defaults to the
    request-scoped ContextVar; pass it explicitly to override.
    """
    uid = user_id if user_id is not None else current_user_id.get()
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "SELECT set_config('app.org_id', $1, true)", str(org_id)
            )
            await conn.execute(
                "SELECT set_config('app.user_id', $1, true)", str(uid) if uid else ""
            )
            yield conn


@asynccontextmanager
async def plain_connection() -> AsyncIterator[asyncpg.Connection]:
    """Yield a pooled connection with no org GUC set — for SECURITY DEFINER calls
    that must run before org context exists (membership verification, invite
    acceptance, the org switcher). The functions bypass RLS internally, so no GUC
    is needed; a plain connection avoids implying an org scope that isn't set."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        yield conn
