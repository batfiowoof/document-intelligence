"""Members, roles, and token-based invites — Team management (0010/0011).

INTEGRATION (DB-backed) for the query/DEFINER layer, plus pure unit tests for the
`require_role` dependency. Seeds rows as the superuser and exercises the real
queries.py path as `app_user`. Skipped (DB part) if no DB is reachable.
"""
from __future__ import annotations

import os
import uuid

import asyncpg
import pytest
from fastapi import HTTPException

from app.core.auth import Principal, require_role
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
async def org():
    ids = {"org": uuid.uuid4(), "user_a": uuid.uuid4(), "user_b": uuid.uuid4()}
    admin = await _admin()
    try:
        await admin.execute("INSERT INTO orgs (id, name) VALUES ($1, 'Invite Org')", ids["org"])
        await admin.executemany(
            "INSERT INTO org_members (user_id, org_id, role) VALUES ($1, $2, $3)",
            [(ids["user_a"], ids["org"], "owner"), (ids["user_b"], ids["org"], "member")],
        )
        yield ids
    finally:
        await admin.execute("DELETE FROM orgs WHERE id = $1", ids["org"])
        await admin.close()
        set_current_user(None)
        await close_pool()


# ---------- require_role (pure, no DB) ----------
async def test_require_role_blocks_disallowed_role():
    dep = require_role("owner")
    with pytest.raises(HTTPException) as exc:
        await dep(principal=Principal(user_id="u", org_id="o", role="member"))
    assert exc.value.status_code == 403


async def test_require_role_allows_permitted_role():
    dep = require_role("owner")
    p = Principal(user_id="u", org_id="o", role="owner")
    assert await dep(principal=p) is p


# ---------- membership / roles ----------
async def test_user_role_resolves_membership(org):
    assert await queries.user_role(str(org["user_a"]), str(org["org"])) == "owner"
    assert await queries.user_role(str(org["user_b"]), str(org["org"])) == "member"
    # A non-member resolves to None — the auth dependency turns that into a 403.
    assert await queries.user_role(str(uuid.uuid4()), str(org["org"])) is None


async def test_list_user_orgs_includes_role(org):
    rows = await queries.list_user_orgs(str(org["user_b"]))
    match = [r for r in rows if r["org_id"] == org["org"]]
    assert match and match[0]["role"] == "member"


# ---------- invites ----------
async def test_invite_create_accept_adds_membership(org):
    set_current_user(str(org["user_a"]))
    token = "tok_" + uuid.uuid4().hex
    inv = await queries.create_invite(
        str(org["org"]), "c@example.com", "member", str(org["user_a"]), token
    )
    assert inv["token"] == token and inv["status"] == "pending"

    user_c = uuid.uuid4()
    result = await queries.accept_invite(token, str(user_c))
    assert result is not None
    assert result["org_id"] == org["org"]
    assert result["role"] == "member"
    assert await queries.user_role(str(user_c), str(org["org"])) == "member"

    # The token is single-use: a second accept finds no pending invite → None.
    assert await queries.accept_invite(token, str(user_c)) is None


async def test_revoked_invite_cannot_be_accepted(org):
    set_current_user(str(org["user_a"]))
    token = "tok_" + uuid.uuid4().hex
    inv = await queries.create_invite(
        str(org["org"]), "d@example.com", "viewer", str(org["user_a"]), token
    )
    assert await queries.revoke_invite(str(org["org"]), str(inv["id"])) is True
    assert await queries.accept_invite(token, str(uuid.uuid4())) is None


async def test_unknown_token_is_rejected(org):
    assert await queries.accept_invite("nope-" + uuid.uuid4().hex, str(uuid.uuid4())) is None
