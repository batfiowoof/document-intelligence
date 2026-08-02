"""Data-access layer. Every query runs inside an `org_connection`, which sets
the transaction-local `app.org_id` GUC so Postgres RLS scopes the rows to the
caller's org (see supabase/migrations/0002_rls.sql). The explicit `org_id`
WHERE clauses below are kept as defense-in-depth, but RLS is the real boundary.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

import numpy as np

from app.db.database import org_connection, plain_connection

# A document is visible to the acting user when it has no collection (org-shared)
# or its collection is visible under the refined collections RLS policy (shared, or
# private-and-owned-by-the-user). The EXISTS reuses that policy as the single source
# of truth, so private-collection documents drop out of lists/retrieval/file reads
# for everyone but the owner. Requires the query to alias documents as `d`.
_DOC_VISIBLE = (
    "(d.collection_id IS NULL OR EXISTS "
    "(SELECT 1 FROM collections col WHERE col.id = d.collection_id))"
)

# Every chunk read returns the same shape, including its section (0013). The join
# is a LEFT join on purpose: chunks written by the flat strategy — and every chunk
# ingested before sections existed — have a NULL `section_id` and must still be
# retrievable. A missing section degrades to "no breadcrumb", never to "no result".
_CHUNK_COLS = (
    "c.id, c.document_id, c.page, c.char_start, c.char_end, "
    "c.content, c.bbox, d.filename, "
    "c.section_id, s.path AS section_path, s.title AS section_title, "
    "s.level AS section_level, "
    "s.char_start AS section_char_start, s.char_end AS section_char_end"
)
_CHUNK_FROM = (
    "FROM chunks c "
    "JOIN documents d ON d.id = c.document_id "
    "LEFT JOIN sections s ON s.id = c.section_id"
)


def _chunk_row(record: Any) -> dict[str, Any]:
    """Normalize a chunk row: jsonb bbox arrives from asyncpg as a JSON string."""
    d = dict(record)
    if isinstance(d.get("bbox"), str):
        d["bbox"] = json.loads(d["bbox"])
    return d


# ---------- Collections ----------
async def create_collection(
    org_id: str,
    name: str,
    visibility: str = "shared",
    owner_id: str | None = None,
) -> dict[str, Any]:
    async with org_connection(org_id) as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO collections (id, org_id, name, visibility, owner_id)
            VALUES ($1, $2, $3, $4, $5)
            RETURNING id, org_id, name, visibility, owner_id, created_at
            """,
            uuid.uuid4(),
            org_id,
            name,
            visibility,
            owner_id,
        )
    return dict(row)


async def list_collections(org_id: str) -> list[dict[str, Any]]:
    # RLS already hides private collections the caller doesn't own.
    async with org_connection(org_id) as conn:
        rows = await conn.fetch(
            """
            SELECT id, org_id, name, visibility, owner_id, created_at
            FROM collections WHERE org_id = $1 ORDER BY created_at DESC
            """,
            org_id,
        )
    return [dict(r) for r in rows]


# ---------- Members / orgs / invites ----------
async def user_role(user_id: str, org_id: str) -> str | None:
    """The caller's role in an org, or None if not a member. SECURITY DEFINER
    lookup (no org GUC needed) used by auth to verify a client-selected org."""
    async with plain_connection() as conn:
        return await conn.fetchval(
            "SELECT public.user_role($1, $2)", user_id, org_id
        )


async def list_user_orgs(user_id: str) -> list[dict[str, Any]]:
    """Every org the user belongs to (for the org switcher), via DEFINER fn."""
    async with plain_connection() as conn:
        rows = await conn.fetch("SELECT * FROM public.list_user_orgs($1)", user_id)
    return [dict(r) for r in rows]


async def accept_invite(token: str, user_id: str) -> dict[str, Any] | None:
    """Accept a pending invite (adds membership). Returns the joined org
    (id, name, role) or None for an unknown/revoked/already-accepted token."""
    async with plain_connection() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM public.accept_invite($1, $2)", token, user_id
        )
    return dict(row) if row else None


async def list_members(org_id: str) -> list[dict[str, Any]]:
    async with org_connection(org_id) as conn:
        rows = await conn.fetch(
            "SELECT user_id, role FROM org_members WHERE org_id = $1 ORDER BY role",
            org_id,
        )
    return [dict(r) for r in rows]


async def count_owners(org_id: str) -> int:
    async with org_connection(org_id) as conn:
        return await conn.fetchval(
            "SELECT count(*) FROM org_members WHERE org_id = $1 AND role = 'owner'",
            org_id,
        )


async def set_member_role(org_id: str, user_id: str, role: str) -> bool:
    async with org_connection(org_id) as conn:
        row = await conn.fetchrow(
            "UPDATE org_members SET role = $3 WHERE org_id = $1 AND user_id = $2 RETURNING user_id",
            org_id,
            user_id,
            role,
        )
    return row is not None


async def remove_member(org_id: str, user_id: str) -> bool:
    async with org_connection(org_id) as conn:
        row = await conn.fetchrow(
            "DELETE FROM org_members WHERE org_id = $1 AND user_id = $2 RETURNING user_id",
            org_id,
            user_id,
        )
    return row is not None


async def list_invites(org_id: str) -> list[dict[str, Any]]:
    async with org_connection(org_id) as conn:
        rows = await conn.fetch(
            """
            SELECT id, email, role, token, status, created_at
            FROM invitations WHERE org_id = $1 AND status = 'pending'
            ORDER BY created_at DESC
            """,
            org_id,
        )
    return [dict(r) for r in rows]


async def create_invite(
    org_id: str, email: str, role: str, invited_by: str, token: str
) -> dict[str, Any]:
    async with org_connection(org_id) as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO invitations (org_id, email, role, token, invited_by)
            VALUES ($1, $2, $3, $4, $5)
            RETURNING id, email, role, token, status, created_at
            """,
            org_id,
            email,
            role,
            token,
            invited_by,
        )
    return dict(row)


async def revoke_invite(org_id: str, invite_id: str) -> bool:
    async with org_connection(org_id) as conn:
        row = await conn.fetchrow(
            """
            UPDATE invitations SET status = 'revoked'
            WHERE org_id = $1 AND id = $2 AND status = 'pending'
            RETURNING id
            """,
            org_id,
            invite_id,
        )
    return row is not None


# ---------- Conversations ----------
async def list_conversations(org_id: str) -> list[dict[str, Any]]:
    """Conversation summaries (no messages) for the sidebar, newest activity first."""
    async with org_connection(org_id) as conn:
        rows = await conn.fetch(
            """
            SELECT id, title, document_ids, created_at, updated_at
            FROM conversations WHERE org_id = $1 ORDER BY updated_at DESC
            """,
            org_id,
        )
    return [dict(r) for r in rows]


async def get_conversation(
    org_id: str, conversation_id: str
) -> dict[str, Any] | None:
    """A conversation plus its messages (oldest→newest). None when not found / RLS-hidden.

    `citations` is stored as jsonb; asyncpg returns it as a JSON string, so each
    message's citations is parsed back into the raw array the client re-renders."""
    async with org_connection(org_id) as conn:
        convo = await conn.fetchrow(
            """
            SELECT id, title, document_ids, created_at, updated_at
            FROM conversations WHERE org_id = $1 AND id = $2
            """,
            org_id,
            conversation_id,
        )
        if not convo:
            return None
        msg_rows = await conn.fetch(
            """
            SELECT m.role, m.content, m.citations, m.ordinal, f.rating AS feedback
            FROM conversation_messages m
            LEFT JOIN message_feedback f
                ON f.conversation_id = m.conversation_id
               AND f.message_ordinal = m.ordinal
            WHERE m.conversation_id = $1
            ORDER BY m.ordinal
            """,
            conversation_id,
        )
    out = dict(convo)
    messages = []
    for r in msg_rows:
        m = dict(r)
        if isinstance(m.get("citations"), str):
            m["citations"] = json.loads(m["citations"])
        messages.append(m)
    out["messages"] = messages
    return out


async def upsert_conversation(
    org_id: str,
    conversation_id: str,
    title: str,
    document_ids: list[str] | None,
) -> None:
    """Ensure a conversation row exists for a client-chosen id, then keep its scope
    fresh. Called by the query endpoint on every turn: the first turn inserts (with
    the derived title); later turns leave the title alone but re-sync `document_ids`
    and bump `updated_at` so the sidebar's recency sort tracks real activity.

    Client-chosen ids are safe under RLS — the PK guarantees uniqueness and WITH
    CHECK ties the row to this org, so one tenant can't collide with another's."""
    async with org_connection(org_id) as conn:
        await conn.execute(
            """
            INSERT INTO conversations (id, org_id, title, document_ids)
            VALUES ($1, $2, $3, $4::uuid[])
            ON CONFLICT (id) DO UPDATE
               SET document_ids = EXCLUDED.document_ids,
                   updated_at = now()
            """,
            conversation_id,
            org_id,
            title,
            document_ids,
        )


_NEXT_ORDINAL = (
    "(SELECT COALESCE(MAX(ordinal) + 1, 0) "
    "FROM conversation_messages WHERE conversation_id = $1)"
)


async def append_message(
    org_id: str,
    conversation_id: str,
    role: str,
    content: str,
    citations: list[dict[str, Any]] | None = None,
) -> int:
    """Append one message, assigning the next per-conversation ordinal in the same
    statement so concurrent same-request user→assistant inserts stay ordered.

    Returns the assigned ordinal so the caller (the query endpoint) can hand the
    assistant turn's ordinal to the client, which keys answer feedback off it."""
    async with org_connection(org_id) as conn:
        return await conn.fetchval(
            f"""
            INSERT INTO conversation_messages
                (conversation_id, org_id, role, content, citations, ordinal)
            VALUES ($1, $2, $3, $4, $5::jsonb, {_NEXT_ORDINAL})
            RETURNING ordinal
            """,
            conversation_id,
            org_id,
            role,
            content,
            json.dumps(citations) if citations else None,
        )


async def append_user_message(
    org_id: str, conversation_id: str, content: str
) -> None:
    """Append a user turn, skipping it if it exactly repeats the last message.

    The retry path re-POSTs the same question with the same conversation_id, so a
    plain append would duplicate the question (N retries → N+1 copies on reload).
    Retry uniquely creates user→user adjacency — normal flow always separates user
    turns with an assistant — so deduping on "last message is an identical user
    turn" catches retry without affecting the happy path. The read + insert share
    one transaction (via org_connection); the client's `busy` gate serializes
    sends, so this isn't racy."""
    async with org_connection(org_id) as conn:
        last = await conn.fetchrow(
            """
            SELECT role, content FROM conversation_messages
            WHERE conversation_id = $1 ORDER BY ordinal DESC LIMIT 1
            """,
            conversation_id,
        )
        if last and last["role"] == "user" and last["content"] == content:
            return
        await conn.execute(
            f"""
            INSERT INTO conversation_messages
                (conversation_id, org_id, role, content, citations, ordinal)
            VALUES ($1, $2, 'user', $3, NULL, {_NEXT_ORDINAL})
            """,
            conversation_id,
            org_id,
            content,
        )


async def rename_conversation(
    org_id: str, conversation_id: str, title: str
) -> bool:
    """Rename a conversation. Returns False when no row matched (not found / hidden)."""
    async with org_connection(org_id) as conn:
        row = await conn.fetchrow(
            """
            UPDATE conversations SET title = $3, updated_at = now()
            WHERE org_id = $1 AND id = $2
            RETURNING id
            """,
            org_id,
            conversation_id,
            title,
        )
    return row is not None


async def delete_conversation(org_id: str, conversation_id: str) -> bool:
    """Delete a conversation (its messages cascade). Returns False when nothing matched."""
    async with org_connection(org_id) as conn:
        row = await conn.fetchrow(
            "DELETE FROM conversations WHERE org_id = $1 AND id = $2 RETURNING id",
            org_id,
            conversation_id,
        )
    return row is not None


# ---------- Answer feedback ----------
async def set_message_feedback(
    org_id: str,
    conversation_id: str,
    message_ordinal: int,
    rating: int | None,
) -> None:
    """Set (or clear) a 👍/👎 vote on one assistant answer.

    rating 1 / -1 upserts the row (one vote per (conversation_id, message_ordinal));
    rating None clears it (un-vote). RLS scopes the write to this org; the
    conversation_id FK + WITH CHECK keep a vote tied to a conversation in the org."""
    async with org_connection(org_id) as conn:
        if rating is None:
            await conn.execute(
                """
                DELETE FROM message_feedback
                WHERE conversation_id = $1 AND message_ordinal = $2
                """,
                conversation_id,
                message_ordinal,
            )
            return
        await conn.execute(
            """
            INSERT INTO message_feedback
                (org_id, conversation_id, message_ordinal, rating)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (conversation_id, message_ordinal) DO UPDATE
               SET rating = EXCLUDED.rating, updated_at = now()
            """,
            org_id,
            conversation_id,
            message_ordinal,
            rating,
        )


# ---------- Documents ----------
async def create_document(
    org_id: str,
    collection_id: str | None,
    filename: str,
    storage_path: str,
    mime: str,
    owner_id: str | None = None,
) -> dict[str, Any]:
    async with org_connection(org_id) as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO documents (id, org_id, collection_id, filename, storage_path, mime, status, owner_id)
            VALUES ($1, $2, $3, $4, $5, $6, 'pending', $7)
            RETURNING id, org_id, collection_id, filename, status, page_count, created_at
            """,
            uuid.uuid4(),
            org_id,
            collection_id,
            filename,
            storage_path,
            mime,
            owner_id,
        )
    return dict(row)


async def list_documents(org_id: str) -> list[dict[str, Any]]:
    # Hide documents in private collections the caller can't see (see _DOC_VISIBLE).
    async with org_connection(org_id) as conn:
        rows = await conn.fetch(
            f"""
            SELECT d.id, d.collection_id, d.filename, d.status, d.page_count,
                   d.progress, d.error, d.created_at
            FROM documents d WHERE d.org_id = $1 AND {_DOC_VISIBLE}
            ORDER BY d.created_at DESC
            """,
            org_id,
        )
    return [dict(r) for r in rows]


async def get_document(org_id: str, document_id: str) -> dict[str, Any] | None:
    async with org_connection(org_id) as conn:
        row = await conn.fetchrow(
            f"""
            SELECT d.id, d.collection_id, d.filename, d.mime, d.status, d.page_count,
                   d.progress, d.error, d.extracted_text, d.page_dims, d.summary,
                   d.suggested_questions, d.storage_path, d.created_at
            FROM documents d WHERE d.org_id = $1 AND d.id = $2 AND {_DOC_VISIBLE}
            """,
            org_id,
            document_id,
        )
    if not row:
        return None
    doc = dict(row)
    # page_dims / suggested_questions are jsonb; asyncpg returns them as JSON strings.
    if isinstance(doc.get("page_dims"), str):
        doc["page_dims"] = json.loads(doc["page_dims"])
    if isinstance(doc.get("suggested_questions"), str):
        doc["suggested_questions"] = json.loads(doc["suggested_questions"])
    return doc


async def set_document_status(
    org_id: str,
    document_id: str,
    status: str,
    *,
    error: str | None = None,
    page_count: int | None = None,
    extracted_text: str | None = None,
    page_dims: dict[int, Any] | None = None,
    progress: int | None = None,
) -> None:
    # org_id is required so the UPDATE is visible under RLS: without the matching
    # app.org_id GUC the row is invisible and the UPDATE would silently no-op.
    async with org_connection(org_id) as conn:
        await conn.execute(
            """
            UPDATE documents
            SET status = $2,
                error = COALESCE($3, error),
                page_count = COALESCE($4, page_count),
                extracted_text = COALESCE($5, extracted_text),
                page_dims = COALESCE($6::jsonb, page_dims),
                progress = COALESCE($7, progress)
            WHERE id = $1
            """,
            document_id,
            status,
            error,
            page_count,
            extracted_text,
            json.dumps(page_dims) if page_dims is not None else None,
            progress,
        )


async def update_progress(org_id: str, document_id: str, progress: int) -> None:
    """Lightweight progress-only update used during the embed loop."""
    async with org_connection(org_id) as conn:
        await conn.execute(
            "UPDATE documents SET progress = $2 WHERE id = $1",
            document_id,
            progress,
        )


async def update_document_summary(
    org_id: str,
    document_id: str,
    summary: str | None,
    suggested_questions: list[str],
) -> None:
    """Store the post-ingest LLM summary + starter questions. Best-effort caller
    (pipeline) — never blocks reaching 'ready'. questions stored as a jsonb array."""
    async with org_connection(org_id) as conn:
        await conn.execute(
            """
            UPDATE documents
            SET summary = $2, suggested_questions = $3::jsonb
            WHERE id = $1
            """,
            document_id,
            summary,
            json.dumps(suggested_questions) if suggested_questions else None,
        )


async def delete_document(org_id: str, document_id: str) -> str | None:
    """Delete a document and return its storage_path (for the caller to delete the
    stored bytes). Returns None when no row was deleted (RLS hid it / not found).

    The `chunks.document_id` FK is ON DELETE CASCADE, so the document's chunks and
    embeddings go with it in the same transaction. RETURNING the storage_path in
    the delete avoids a separate fetch.
    """
    async with org_connection(org_id) as conn:
        row = await conn.fetchrow(
            "DELETE FROM documents WHERE id = $1 RETURNING storage_path",
            document_id,
        )
    return row["storage_path"] if row else None


async def requeue_document(org_id: str, document_id: str) -> bool:
    """Reset a *failed* document so it can be re-ingested. Returns True if reset.

    Guarded to status='failed' so an in-flight (processing) doc is never disturbed.
    The caller re-enqueues the ingest job after this returns True.
    """
    async with org_connection(org_id) as conn:
        row = await conn.fetchrow(
            """
            UPDATE documents
            SET status = 'pending', error = NULL, progress = 0
            WHERE id = $1 AND status = 'failed'
            RETURNING id
            """,
            document_id,
        )
    return row is not None


# ---------- Sections ----------
async def insert_sections(
    org_id: str,
    document_id: str,
    sections: list[dict[str, Any]],
) -> list[str]:
    """Insert a document's section tree; return the new ids, ordinal-aligned.

    Two passes: rows first with `parent_id` NULL, then a single UPDATE wiring the
    parents. `build_sections` guarantees a parent precedes its children, so a
    one-pass insert would also work — but the two-pass form makes the FK
    independent of that ordering, which is cheap insurance for a tree derived from
    heuristics.

    The returned list is indexed by the same positions `chunk_hierarchical` stores
    in `section_index`, which is how a chunk gets its `section_id`.
    """
    if not sections:
        return []
    ids = [uuid.uuid4() for _ in sections]
    records = [
        (
            ids[i],
            document_id,
            org_id,
            s["level"],
            s["ordinal"],
            s["title"],
            s["path"],
            s["page"],
            s["char_start"],
            s["char_end"],
        )
        for i, s in enumerate(sections)
    ]
    links = [
        (ids[i], ids[s["parent_index"]])
        for i, s in enumerate(sections)
        if s.get("parent_index") is not None
    ]
    async with org_connection(org_id) as conn:
        await conn.executemany(
            """
            INSERT INTO sections
                (id, document_id, org_id, level, ordinal, title, path, page,
                 char_start, char_end)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            """,
            records,
        )
        if links:
            await conn.executemany(
                "UPDATE sections SET parent_id = $2 WHERE id = $1",
                links,
            )
    return [str(i) for i in ids]


async def delete_sections(org_id: str, document_id: str) -> None:
    """Remove a document's sections so a re-ingest replaces rather than appends.

    Must run *after* `delete_chunks`: `chunks.section_id` is ON DELETE SET NULL, so
    deleting sections first would leave the old chunks orphaned rather than gone.
    """
    async with org_connection(org_id) as conn:
        await conn.execute(
            "DELETE FROM sections WHERE document_id = $1",
            document_id,
        )


async def list_sections(org_id: str, document_id: str) -> list[dict[str, Any]]:
    """A document's sections in document order (parents before children).

    Backs the outline API; the nesting is rebuilt client-side from `parent_id`.
    """
    async with org_connection(org_id) as conn:
        rows = await conn.fetch(
            """
            SELECT s.id, s.parent_id, s.level, s.ordinal, s.title, s.path,
                   s.page, s.char_start, s.char_end
            FROM sections s
            JOIN documents d ON d.id = s.document_id
            WHERE s.org_id = $1 AND s.document_id = $2 AND """
            + _DOC_VISIBLE
            + """
            ORDER BY s.ordinal
            """,
            org_id,
            document_id,
        )
    return [dict(r) for r in rows]


async def get_extracted_texts(
    org_id: str, document_ids: list[str]
) -> dict[str, str]:
    """`documents.extracted_text` for the given documents, keyed by id.

    Used by the query-time section expansion: the "parent" passage handed to the
    LLM is a *slice of this text*, so there is no parent table and no duplicate
    embeddings — the full document already lives in Postgres next to the vectors.
    """
    if not document_ids:
        return {}
    async with org_connection(org_id) as conn:
        rows = await conn.fetch(
            f"""
            SELECT d.id, d.extracted_text
            FROM documents d
            WHERE d.org_id = $1 AND d.id = ANY($2::uuid[]) AND {_DOC_VISIBLE}
            """,
            org_id,
            document_ids,
        )
    return {str(r["id"]): r["extracted_text"] or "" for r in rows}


# ---------- Chunks ----------
async def insert_chunks(
    org_id: str,
    document_id: str,
    chunks: list[dict[str, Any]],
    embeddings: list[list[float]],
    section_ids: list[str] | None = None,
) -> None:
    """Bulk insert chunks with their embeddings.

    `section_ids` maps a chunk's `section_index` (positional, produced by
    `chunk_hierarchical`) to the id of the row `insert_sections` created. Omitted
    for the flat strategy, where `section_id` stays NULL.
    """

    def section_for(c: dict[str, Any]) -> str | None:
        idx = c.get("section_index")
        if section_ids is None or idx is None or idx >= len(section_ids):
            return None
        return section_ids[idx]

    records = [
        (
            uuid.uuid4(),
            document_id,
            org_id,
            c["ordinal"],
            c["page"],
            c["char_start"],
            c["char_end"],
            c["content"],
            np.array(emb, dtype=np.float32),
            # bbox highlight rects (PDFs); NULL for docx/txt / no geometry.
            json.dumps(c["bbox"]) if c.get("bbox") else None,
            section_for(c),
        )
        for c, emb in zip(chunks, embeddings)
    ]
    async with org_connection(org_id) as conn:
        await conn.executemany(
            """
            INSERT INTO chunks
                (id, document_id, org_id, ordinal, page, char_start, char_end,
                 content, embedding, bbox, section_id)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11)
            """,
            records,
        )


async def delete_chunks(org_id: str, document_id: str) -> None:
    """Remove a document's existing chunks so a re-ingest replaces rather than
    appends. There is no unique constraint on (document_id, ordinal), so without
    this a re-run would silently duplicate every chunk."""
    async with org_connection(org_id) as conn:
        await conn.execute(
            "DELETE FROM chunks WHERE document_id = $1",
            document_id,
        )


async def search_chunks(
    org_id: str,
    query_embedding: list[float],
    top_k: int,
    collection_id: str | None = None,
    document_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Vector similarity search (cosine) scoped to the org.

    When `document_ids` is given the search is restricted to those documents (the
    per-chat scope); it takes precedence over `collection_id`. An empty list
    matches no rows (fail-closed)."""
    vec = np.array(query_embedding, dtype=np.float32)
    async with org_connection(org_id) as conn:
        if document_ids is not None:
            rows = await conn.fetch(
                f"""
                SELECT {_CHUNK_COLS}, 1 - (c.embedding <=> $2) AS score
                {_CHUNK_FROM}
                WHERE c.org_id = $1 AND c.document_id = ANY($4::uuid[]) AND {_DOC_VISIBLE}
                ORDER BY c.embedding <=> $2
                LIMIT $3
                """,
                org_id,
                vec,
                top_k,
                document_ids,
            )
        elif collection_id:
            rows = await conn.fetch(
                f"""
                SELECT {_CHUNK_COLS}, 1 - (c.embedding <=> $2) AS score
                {_CHUNK_FROM}
                WHERE c.org_id = $1 AND d.collection_id = $4 AND {_DOC_VISIBLE}
                ORDER BY c.embedding <=> $2
                LIMIT $3
                """,
                org_id,
                vec,
                top_k,
                collection_id,
            )
        else:
            rows = await conn.fetch(
                f"""
                SELECT {_CHUNK_COLS}, 1 - (c.embedding <=> $2) AS score
                {_CHUNK_FROM}
                WHERE c.org_id = $1 AND {_DOC_VISIBLE}
                ORDER BY c.embedding <=> $2
                LIMIT $3
                """,
                org_id,
                vec,
                top_k,
            )
    return [_chunk_row(r) for r in rows]


async def search_chunks_keyword(
    org_id: str,
    terms: list[str],
    top_k: int,
    collection_id: str | None = None,
    document_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Full-text (keyword) search scoped to the org — the lexical half of hybrid
    retrieval. Complements `search_chunks` for exact-token facts that embed poorly.

    `terms` are the question's significant words (stopwords stripped upstream);
    they're ORed into a `to_tsquery('simple', ...)` so any term matching is a hit
    (recall over precision — the RRF fuse and floor handle ranking). Same row shape
    as `search_chunks`, but `score` is the `ts_rank`. Empty `terms`, or an empty
    `document_ids` scope, match nothing (fail-closed)."""
    if not terms:
        return []
    tsquery = " | ".join(terms)
    # Scope precedence mirrors search_chunks: document_ids > collection_id > org.
    # Built dynamically (params $1=org, $2=tsquery, then scope, then LIMIT last) to
    # avoid a 3-way SQL fork.
    params: list[Any] = [org_id, tsquery]
    scope = ""
    if document_ids is not None:
        params.append(document_ids)
        scope = f"AND c.document_id = ANY(${len(params)}::uuid[])"
    elif collection_id:
        params.append(collection_id)
        scope = f"AND d.collection_id = ${len(params)}"
    params.append(top_k)
    sql = f"""
        SELECT {_CHUNK_COLS}, ts_rank(c.content_tsv, q) AS score
        {_CHUNK_FROM},
             to_tsquery('simple', $2) AS q
        WHERE c.org_id = $1 {scope} AND {_DOC_VISIBLE} AND c.content_tsv @@ q
        ORDER BY score DESC
        LIMIT ${len(params)}
    """
    async with org_connection(org_id) as conn:
        rows = await conn.fetch(sql, *params)
    return [_chunk_row(r) for r in rows]


async def get_chunk(org_id: str, chunk_id: str) -> dict[str, Any] | None:
    """Fetch a single chunk by id, org-scoped (RLS). Used by the click-time
    highlight refine to re-narrow against the answer sentence."""
    async with org_connection(org_id) as conn:
        row = await conn.fetchrow(
            f"""
            SELECT {_CHUNK_COLS}
            {_CHUNK_FROM}
            WHERE c.org_id = $1 AND c.id = $2 AND {_DOC_VISIBLE}
            """,
            org_id,
            chunk_id,
        )
    return _chunk_row(row) if row else None
