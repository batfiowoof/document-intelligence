"""Tenant-isolation tests for the `sections` table (migration 0013).

INTEGRATION tests — they need the database running with 0001..0013 applied
(`npx supabase db reset`, or the docker `db` service on a fresh volume). Skipped
when no database is reachable.

Same shape and rationale as test_rls_isolation.py: connect as the limited
`app_user` role, because RLS is bypassed for superusers and table owners. A new
table is invisible to the app without BOTH a grant and a policy, and it is silently
*unprotected* if someone adds the grant and forgets the policy — these tests catch
the second mistake, which is the dangerous one.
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


@pytest.fixture
async def two_org_sections():
    """A document + section in org A and in a fresh org B, seeded as superuser."""
    org_b = uuid.uuid4()
    doc_a, doc_b = uuid.uuid4(), uuid.uuid4()
    sec_a, sec_b = uuid.uuid4(), uuid.uuid4()
    admin = await _connect(ADMIN_DSN)
    try:
        await admin.execute(
            "INSERT INTO orgs (id, name) VALUES ($1, 'Org B (test)') "
            "ON CONFLICT DO NOTHING",
            org_b,
        )
        await admin.executemany(
            "INSERT INTO documents (id, org_id, filename, storage_path) "
            "VALUES ($1, $2, $3, '/tmp/x')",
            [(doc_a, uuid.UUID(ORG_A), "a.md"), (doc_b, org_b, "b.md")],
        )
        await admin.executemany(
            "INSERT INTO sections "
            "(id, document_id, org_id, level, ordinal, title, path, page, "
            " char_start, char_end) "
            "VALUES ($1, $2, $3, 1, 0, $4, $4, 1, 0, 100)",
            [
                (sec_a, doc_a, uuid.UUID(ORG_A), "Org A chapter"),
                (sec_b, doc_b, org_b, "Org B chapter"),
            ],
        )
        yield {"org_b": org_b, "sec_a": sec_a, "sec_b": sec_b, "doc_a": doc_a}
    finally:
        await admin.execute(
            "DELETE FROM documents WHERE id = ANY($1::uuid[])", [doc_a, doc_b]
        )
        await admin.execute("DELETE FROM orgs WHERE id = $1", org_b)
        await admin.close()


async def _sections_for_org(org_id: str) -> list[uuid.UUID]:
    conn = await _connect(APP_DSN)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.org_id', $1, true)", str(org_id))
            rows = await conn.fetch("SELECT id FROM sections")
            return [r["id"] for r in rows]
    finally:
        await conn.close()


async def test_each_org_sees_only_its_own_sections(two_org_sections):
    a_visible = await _sections_for_org(ORG_A)
    b_visible = await _sections_for_org(str(two_org_sections["org_b"]))

    assert two_org_sections["sec_a"] in a_visible
    assert two_org_sections["sec_b"] not in a_visible
    assert two_org_sections["sec_b"] in b_visible
    assert two_org_sections["sec_a"] not in b_visible


async def test_cross_org_select_by_id_returns_nothing(two_org_sections):
    conn = await _connect(APP_DSN)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.org_id', $1, true)", ORG_A)
            row = await conn.fetchrow(
                "SELECT id FROM sections WHERE id = $1", two_org_sections["sec_b"]
            )
        assert row is None
    finally:
        await conn.close()


async def test_unset_org_guc_is_fail_closed(two_org_sections):
    conn = await _connect(APP_DSN)
    try:
        assert await conn.fetch("SELECT id FROM sections") == []
    finally:
        await conn.close()


async def test_insert_for_other_org_is_blocked(two_org_sections):
    conn = await _connect(APP_DSN)
    try:
        with pytest.raises(asyncpg.PostgresError):
            async with conn.transaction():
                await conn.execute("SELECT set_config('app.org_id', $1, true)", ORG_A)
                await conn.execute(
                    "INSERT INTO sections (id, document_id, org_id, level, ordinal, "
                    " title, path, page, char_start, char_end) "
                    "VALUES ($1, $2, $3, 1, 0, 'evil', 'evil', 1, 0, 1)",
                    uuid.uuid4(),
                    two_org_sections["doc_a"],
                    two_org_sections["org_b"],
                )
    finally:
        await conn.close()


async def test_deleting_a_section_orphans_no_chunks(two_org_sections):
    """`chunks.section_id` is ON DELETE SET NULL, not CASCADE: re-ingest deletes
    sections while the new chunks are already gone, and a stale chunk must never
    be removed by a section delete."""
    admin = await _connect(ADMIN_DSN)
    chunk_id = uuid.uuid4()
    try:
        await admin.execute(
            "INSERT INTO chunks (id, document_id, org_id, ordinal, page, char_start, "
            " char_end, content, embedding, section_id) "
            "VALUES ($1, $2, $3, 0, 1, 0, 5, 'hello', $4, $5)",
            chunk_id,
            two_org_sections["doc_a"],
            uuid.UUID(ORG_A),
            "[" + ",".join(["0"] * 1024) + "]",
            two_org_sections["sec_a"],
        )
        await admin.execute(
            "DELETE FROM sections WHERE id = $1", two_org_sections["sec_a"]
        )
        row = await admin.fetchrow(
            "SELECT section_id FROM chunks WHERE id = $1", chunk_id
        )
        assert row is not None, "the chunk must survive its section being deleted"
        assert row["section_id"] is None
    finally:
        await admin.execute("DELETE FROM chunks WHERE id = $1", chunk_id)
        await admin.close()
