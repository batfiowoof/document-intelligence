"""Tenant-isolation tests for the Postgres RLS layer (Phase 2, step 2).

These are INTEGRATION tests: they need the database running with
supabase/migrations/0001_init.sql + 0002_rls.sql applied (e.g. `npx supabase
db reset`, or the docker `db` service on a fresh volume). They are skipped if no
database is reachable.

The assertions deliberately connect as the limited `app_user` role — the same
role the app uses — because RLS is bypassed for superusers and table owners.
Running them as `postgres` would pass for reasons unrelated to the policies and
prove nothing. `test_app_role_is_not_superuser` guards exactly that mistake.
"""
from __future__ import annotations

import os
import uuid

import asyncpg
import pytest

# org A is the seeded Dev Org; org B is created per-run by the fixture.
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


async def _docs_for_org(org_id: str) -> list[uuid.UUID]:
    """Read all document ids visible to `org_id` as the app_user role."""
    conn = await _connect(APP_DSN)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.org_id', $1, true)", str(org_id))
            rows = await conn.fetch("SELECT id FROM documents")
            return [r["id"] for r in rows]
    finally:
        await conn.close()


@pytest.fixture
async def two_org_docs():
    """Seed one document in org A and one in a fresh org B, bypassing RLS as the
    superuser, and yield their ids. Cleans up afterwards."""
    org_b = uuid.uuid4()
    doc_a = uuid.uuid4()
    doc_b = uuid.uuid4()
    admin = await _connect(ADMIN_DSN)
    try:
        await admin.execute(
            "INSERT INTO orgs (id, name) VALUES ($1, 'Org B (test)') ON CONFLICT DO NOTHING",
            org_b,
        )
        await admin.executemany(
            "INSERT INTO documents (id, org_id, filename, storage_path) VALUES ($1, $2, $3, '/tmp/x')",
            [(doc_a, uuid.UUID(ORG_A), "a.txt"), (doc_b, org_b, "b.txt")],
        )
        yield {"org_b": org_b, "doc_a": doc_a, "doc_b": doc_b}
    finally:
        await admin.execute(
            "DELETE FROM documents WHERE id = ANY($1::uuid[])", [doc_a, doc_b]
        )
        await admin.execute("DELETE FROM orgs WHERE id = $1", org_b)
        await admin.close()


async def test_app_role_is_not_superuser():
    """If the app role were a superuser/owner, RLS would be bypassed and every
    other test here would be meaningless. Assert the boundary actually applies."""
    conn = await _connect(APP_DSN)
    try:
        current_user = await conn.fetchval("SELECT current_user")
        is_super = await conn.fetchval(
            "SELECT rolsuper FROM pg_roles WHERE rolname = current_user"
        )
        assert current_user == "app_user"
        assert is_super is False
    finally:
        await conn.close()


async def test_each_org_sees_only_its_own_documents(two_org_docs):
    a_visible = await _docs_for_org(ORG_A)
    b_visible = await _docs_for_org(str(two_org_docs["org_b"]))

    assert two_org_docs["doc_a"] in a_visible
    assert two_org_docs["doc_b"] not in a_visible

    assert two_org_docs["doc_b"] in b_visible
    assert two_org_docs["doc_a"] not in b_visible


async def test_cross_org_select_by_id_returns_nothing(two_org_docs):
    """Even a crafted query targeting org B's row id, run while scoped to org A,
    must come back empty — the WHERE clause is not the boundary, RLS is."""
    conn = await _connect(APP_DSN)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.org_id', $1, true)", ORG_A)
            row = await conn.fetchrow(
                "SELECT id FROM documents WHERE id = $1", two_org_docs["doc_b"]
            )
        assert row is None
    finally:
        await conn.close()


async def test_unset_org_guc_is_fail_closed(two_org_docs):
    """With no app.org_id set, the policies match no rows."""
    conn = await _connect(APP_DSN)
    try:
        rows = await conn.fetch("SELECT id FROM documents")
        assert rows == []
    finally:
        await conn.close()


async def test_insert_for_other_org_is_blocked(two_org_docs):
    """WITH CHECK must reject writing a row for an org other than the scoped one."""
    conn = await _connect(APP_DSN)
    try:
        with pytest.raises(asyncpg.PostgresError):
            async with conn.transaction():
                await conn.execute("SELECT set_config('app.org_id', $1, true)", ORG_A)
                # org_id = org B while scoped to org A -> RLS check violation.
                await conn.execute(
                    "INSERT INTO documents (id, org_id, filename, storage_path) "
                    "VALUES ($1, $2, 'evil.txt', '/tmp/x')",
                    uuid.uuid4(),
                    two_org_docs["org_b"],
                )
    finally:
        await conn.close()
