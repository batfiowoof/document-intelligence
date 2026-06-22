"""Tenant-isolation + behaviour tests for answer feedback (0008_message_feedback.sql).

Same shape as test_conversations_rls.py: INTEGRATION tests that need the DB up
with the migrations applied, run as the limited `app_user` role (RLS is bypassed
for superusers/owners). Skipped when no database is reachable.

Feedback is org-scoped: one org must never see/insert another's votes. The
behaviour tests exercise queries.set_message_feedback (upsert replaces, None
clears) through the app role so RLS is in force.
"""
from __future__ import annotations

import os
import uuid

import asyncpg
import pytest

from app.db import queries

ORG_A = "00000000-0000-0000-0000-000000000001"

ADMIN_DSN = os.getenv(
    "ADMIN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
)
APP_DSN = os.getenv(
    "DATABASE_URL", "postgresql://app_user:app_user@127.0.0.1:54322/postgres"
)


@pytest.fixture(autouse=True)
async def _close_pool():
    """queries.* use a module-global asyncpg pool bound to the event loop that
    created it. pytest-asyncio gives each test its own (function-scoped) loop, so
    close the pool after every test or the next test reuses a pool tied to a dead
    loop ("got Future attached to a different loop")."""
    yield
    from app.db import database

    await database.close_pool()


async def _connect(dsn: str) -> asyncpg.Connection:
    try:
        return await asyncpg.connect(dsn, timeout=5)
    except (OSError, asyncpg.PostgresError) as exc:
        pytest.skip(f"database not reachable ({dsn.split('@')[-1]}): {exc}")


@pytest.fixture
async def two_org_convos():
    """Seed a conversation + one assistant message (ordinal 0) in org A and in a
    fresh org B (as superuser, bypassing RLS), and yield their ids. Cleans up."""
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
        await admin.executemany(
            """
            INSERT INTO conversation_messages
                (conversation_id, org_id, role, content, ordinal)
            VALUES ($1, $2, 'assistant', 'answer', 0)
            """,
            [(convo_a, uuid.UUID(ORG_A)), (convo_b, org_b)],
        )
        yield {"org_b": org_b, "convo_a": convo_a, "convo_b": convo_b}
    finally:
        await admin.execute(
            "DELETE FROM conversations WHERE id = ANY($1::uuid[])", [convo_a, convo_b]
        )
        await admin.execute("DELETE FROM orgs WHERE id = $1", org_b)
        await admin.close()


async def _feedback_rows(org_id: str) -> list[asyncpg.Record]:
    conn = await _connect(APP_DSN)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.org_id', $1, true)", str(org_id))
            return await conn.fetch(
                "SELECT conversation_id, message_ordinal, rating FROM message_feedback"
            )
    finally:
        await conn.close()


async def test_feedback_is_org_isolated(two_org_convos):
    """A vote written under org B is invisible to org A."""
    await queries.set_message_feedback(
        str(two_org_convos["org_b"]), str(two_org_convos["convo_b"]), 0, -1
    )
    a_visible = await _feedback_rows(ORG_A)
    assert all(r["conversation_id"] != two_org_convos["convo_b"] for r in a_visible)

    b_visible = await _feedback_rows(str(two_org_convos["org_b"]))
    assert any(r["conversation_id"] == two_org_convos["convo_b"] for r in b_visible)


async def test_unset_org_guc_is_fail_closed(two_org_convos):
    await queries.set_message_feedback(ORG_A, str(two_org_convos["convo_a"]), 0, 1)
    conn = await _connect(APP_DSN)
    try:
        rows = await conn.fetch("SELECT id FROM message_feedback")
        assert rows == []
    finally:
        await conn.close()


async def test_cross_org_insert_is_blocked(two_org_convos):
    """org A claiming org B's org_id on an INSERT is rejected by WITH CHECK."""
    conn = await _connect(APP_DSN)
    try:
        with pytest.raises(asyncpg.PostgresError):
            async with conn.transaction():
                await conn.execute("SELECT set_config('app.org_id', $1, true)", ORG_A)
                await conn.execute(
                    """
                    INSERT INTO message_feedback
                        (org_id, conversation_id, message_ordinal, rating)
                    VALUES ($1, $2, 0, 1)
                    """,
                    two_org_convos["org_b"],
                    two_org_convos["convo_b"],
                )
    finally:
        await conn.close()


async def test_upsert_replaces_and_none_clears(two_org_convos):
    """A second vote on the same answer replaces (no duplicate); rating=None deletes."""
    convo_a = str(two_org_convos["convo_a"])
    await queries.set_message_feedback(ORG_A, convo_a, 0, 1)
    await queries.set_message_feedback(ORG_A, convo_a, 0, -1)

    rows = [r for r in await _feedback_rows(ORG_A) if r["conversation_id"] == two_org_convos["convo_a"]]
    assert len(rows) == 1
    assert rows[0]["rating"] == -1

    await queries.set_message_feedback(ORG_A, convo_a, 0, None)
    rows = [r for r in await _feedback_rows(ORG_A) if r["conversation_id"] == two_org_convos["convo_a"]]
    assert rows == []
