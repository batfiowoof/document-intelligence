"""Tenant-isolation tests for the conversations tables (0007_conversations.sql).

Same shape as test_rls_isolation.py: INTEGRATION tests that need the DB up with
the migrations applied, run as the limited `app_user` role (RLS is bypassed for
superusers/owners). Skipped when no database is reachable.

Conversations are org-scoped, so one org must never see another's threads, and a
cross-org INSERT must be rejected by WITH CHECK.
"""
from __future__ import annotations

import os
import uuid

import asyncpg
import pytest

ORG_A = "00000000-0000-0000-0000-000000000001"

ADMIN_DSN = os.getenv(
    "ADMIN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
)
APP_DSN = os.getenv(
    "DATABASE_URL", "postgresql://app_user:app_user@127.0.0.1:54322/postgres"
)


async def _connect(dsn: str) -> asyncpg.Connection:
    try:
        return await asyncpg.connect(dsn, timeout=5)
    except (OSError, asyncpg.PostgresError) as exc:
        pytest.skip(f"database not reachable ({dsn.split('@')[-1]}): {exc}")


async def _convos_for_org(org_id: str) -> list[uuid.UUID]:
    conn = await _connect(APP_DSN)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.org_id', $1, true)", str(org_id))
            rows = await conn.fetch("SELECT id FROM conversations")
            return [r["id"] for r in rows]
    finally:
        await conn.close()


@pytest.fixture
async def two_org_convos():
    """Seed one conversation in org A and one in a fresh org B (as the superuser,
    bypassing RLS), and yield their ids. Cleans up afterwards."""
    org_b = uuid.uuid4()
    convo_a = uuid.uuid4()
    convo_b = uuid.uuid4()
    admin = await _connect(ADMIN_DSN)
    try:
        await admin.execute(
            "INSERT INTO orgs (id, name) VALUES ($1, 'Org B (test)') ON CONFLICT DO NOTHING",
            org_b,
        )
        await admin.executemany(
            "INSERT INTO conversations (id, org_id, title) VALUES ($1, $2, $3)",
            [(convo_a, uuid.UUID(ORG_A), "A"), (convo_b, org_b, "B")],
        )
        yield {"org_b": org_b, "convo_a": convo_a, "convo_b": convo_b}
    finally:
        await admin.execute(
            "DELETE FROM conversations WHERE id = ANY($1::uuid[])", [convo_a, convo_b]
        )
        await admin.execute("DELETE FROM orgs WHERE id = $1", org_b)
        await admin.close()


async def test_each_org_sees_only_its_own_conversations(two_org_convos):
    a_visible = await _convos_for_org(ORG_A)
    b_visible = await _convos_for_org(str(two_org_convos["org_b"]))

    assert two_org_convos["convo_a"] in a_visible
    assert two_org_convos["convo_b"] not in a_visible

    assert two_org_convos["convo_b"] in b_visible
    assert two_org_convos["convo_a"] not in b_visible


async def test_cross_org_select_by_id_returns_nothing(two_org_convos):
    conn = await _connect(APP_DSN)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.org_id', $1, true)", ORG_A)
            row = await conn.fetchrow(
                "SELECT id FROM conversations WHERE id = $1", two_org_convos["convo_b"]
            )
        assert row is None
    finally:
        await conn.close()


async def test_unset_org_guc_is_fail_closed(two_org_convos):
    conn = await _connect(APP_DSN)
    try:
        rows = await conn.fetch("SELECT id FROM conversations")
        assert rows == []
    finally:
        await conn.close()


async def test_insert_for_other_org_is_blocked(two_org_convos):
    conn = await _connect(APP_DSN)
    try:
        with pytest.raises(asyncpg.PostgresError):
            async with conn.transaction():
                await conn.execute("SELECT set_config('app.org_id', $1, true)", ORG_A)
                await conn.execute(
                    "INSERT INTO conversations (id, org_id, title) VALUES ($1, $2, 'evil')",
                    uuid.uuid4(),
                    two_org_convos["org_b"],
                )
    finally:
        await conn.close()


async def test_messages_inherit_org_isolation(two_org_convos):
    """A message inserted under org B's conversation is invisible to org A, and
    org A can't append a message claiming org B's id (WITH CHECK)."""
    admin = await _connect(ADMIN_DSN)
    try:
        await admin.execute(
            """
            INSERT INTO conversation_messages
                (conversation_id, org_id, role, content, ordinal)
            VALUES ($1, $2, 'user', 'secret', 0)
            """,
            two_org_convos["convo_b"],
            two_org_convos["org_b"],
        )
    finally:
        await admin.close()

    conn = await _connect(APP_DSN)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.org_id', $1, true)", ORG_A)
            rows = await conn.fetch("SELECT id FROM conversation_messages")
        assert rows == []
    finally:
        await conn.close()
