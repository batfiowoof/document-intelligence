"""Per-collection visibility (private vs shared) — Team management (0012).

INTEGRATION tests: need the DB up with 0001..0012 applied. They exercise the real
queries.py path (the app pool connects as `app_user`, so RLS + the `_DOC_VISIBLE`
predicate actually apply) with the acting user set via the request ContextVar, and
seed cross-user rows as the superuser (bypassing RLS) the way test_rls_isolation
does. Skipped if no DB is reachable.

The boundary under test: a private collection — and the documents inside it — is
visible only to its owner, even to other members of the same org.
"""
from __future__ import annotations

import os
import uuid

import asyncpg
import pytest

from app.db import queries
from app.db.database import close_pool, set_current_user

ADMIN_DSN = os.getenv(
    "ADMIN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
)


async def _admin() -> asyncpg.Connection:
    try:
        return await asyncpg.connect(ADMIN_DSN, timeout=5)
    except (OSError, asyncpg.PostgresError) as exc:
        pytest.skip(f"database not reachable: {exc}")


@pytest.fixture
async def team():
    """One org with an owner (A) and a member (B); a shared collection + doc, a
    private collection owned by A + doc, and an ungrouped doc. Cleaned up by
    deleting the org (FK cascade removes everything below it)."""
    ids = {
        "org": uuid.uuid4(),
        "user_a": uuid.uuid4(),
        "user_b": uuid.uuid4(),
        "shared_col": uuid.uuid4(),
        "private_col": uuid.uuid4(),
        "doc_shared": uuid.uuid4(),
        "doc_private": uuid.uuid4(),
        "doc_ungrouped": uuid.uuid4(),
    }
    admin = await _admin()
    try:
        await admin.execute("INSERT INTO orgs (id, name) VALUES ($1, 'Team Org')", ids["org"])
        await admin.executemany(
            "INSERT INTO org_members (user_id, org_id, role) VALUES ($1, $2, $3)",
            [(ids["user_a"], ids["org"], "owner"), (ids["user_b"], ids["org"], "member")],
        )
        await admin.executemany(
            "INSERT INTO collections (id, org_id, name, visibility, owner_id) VALUES ($1, $2, $3, $4, $5)",
            [
                (ids["shared_col"], ids["org"], "Shared", "shared", ids["user_a"]),
                (ids["private_col"], ids["org"], "Private", "private", ids["user_a"]),
            ],
        )
        await admin.executemany(
            "INSERT INTO documents (id, org_id, collection_id, filename, storage_path, owner_id) "
            "VALUES ($1, $2, $3, $4, '/tmp/x', $5)",
            [
                (ids["doc_shared"], ids["org"], ids["shared_col"], "shared.txt", ids["user_a"]),
                (ids["doc_private"], ids["org"], ids["private_col"], "private.txt", ids["user_a"]),
                (ids["doc_ungrouped"], ids["org"], None, "ungrouped.txt", ids["user_a"]),
            ],
        )
        yield ids
    finally:
        await admin.execute("DELETE FROM orgs WHERE id = $1", ids["org"])
        await admin.close()
        # Reset the contextvar so it never bleeds into another test.
        set_current_user(None)
        await close_pool()


async def test_owner_sees_private_collection(team):
    set_current_user(str(team["user_a"]))
    ids = {c["id"] for c in await queries.list_collections(str(team["org"]))}
    assert team["shared_col"] in ids
    assert team["private_col"] in ids


async def test_member_cannot_see_private_collection(team):
    set_current_user(str(team["user_b"]))
    ids = {c["id"] for c in await queries.list_collections(str(team["org"]))}
    assert team["shared_col"] in ids
    assert team["private_col"] not in ids


async def test_member_cannot_see_documents_in_private_collection(team):
    set_current_user(str(team["user_b"]))
    ids = {d["id"] for d in await queries.list_documents(str(team["org"]))}
    assert team["doc_shared"] in ids
    assert team["doc_ungrouped"] in ids
    assert team["doc_private"] not in ids
    # Direct fetch by id is hidden too (the file/highlight endpoints 404 off this).
    assert await queries.get_document(str(team["org"]), str(team["doc_private"])) is None


async def test_owner_sees_documents_in_private_collection(team):
    set_current_user(str(team["user_a"]))
    ids = {d["id"] for d in await queries.list_documents(str(team["org"]))}
    assert team["doc_private"] in ids
    assert await queries.get_document(str(team["org"]), str(team["doc_private"])) is not None
