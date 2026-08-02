from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel


class CollectionCreate(BaseModel):
    name: str
    # A private collection (and its documents) is visible only to its creator;
    # shared collections are visible to the whole org.
    visibility: Literal["private", "shared"] = "shared"


Role = Literal["owner", "member", "viewer"]


class RoleUpdate(BaseModel):
    role: Role


class InviteCreate(BaseModel):
    email: str
    role: Role = "member"


class InviteAccept(BaseModel):
    token: str


class ConversationRename(BaseModel):
    title: str


class MessageFeedback(BaseModel):
    """A 👍/👎 vote on one assistant answer, addressed by its per-conversation
    ordinal. `rating=None` clears an existing vote (un-vote)."""

    message_ordinal: int
    rating: Literal["up", "down"] | None = None


class ChatTurn(BaseModel):
    """One prior turn of the conversation, sent so retrieval + answering can be
    history-aware. The assistant's `[n]` markers (stale numbering) are stripped
    server-side before the turn reaches the LLM (see app/rag/prompt.py)."""

    role: Literal["user", "assistant"]
    content: str


class QueryRequest(BaseModel):
    question: str
    collection_id: str | None = None
    # Per-chat document scope: restrict retrieval to these documents. None = all
    # the org's documents (legacy/unscoped chats). Takes precedence over
    # collection_id when present.
    document_ids: list[str] | None = None
    top_k: int | None = None
    # Prior conversation turns, oldest→newest. Empty/None = a fresh question
    # (behaviour identical to the original stateless flow).
    history: list[ChatTurn] | None = None
    # Which saved conversation to persist this turn into. None = stateless (no
    # server-side persistence — legacy clients / the eval harness). The server
    # lazily creates the row on the first turn (client-chosen id).
    conversation_id: str | None = None


class RefineHighlightRequest(BaseModel):
    chunk_id: str
    # The answer sentence ending at the clicked [n] marker — a far better signal
    # than the original question for pinpointing the cited text.
    text: str


class RefinedHighlight(BaseModel):
    char_start: int
    char_end: int
    page: int
    bbox: list[dict[str, Any]] | None = None
    # False when narrowing was a no-op (no lexical overlap) — the range is still
    # the whole chunk, so the client should keep its tighter coarse highlight
    # rather than widen back to the block.
    narrowed: bool


class Citation(BaseModel):
    marker: int
    chunk_id: str
    document_id: str
    filename: str
    page: int
    char_start: int
    char_end: int
    score: float
    snippet: str
    content: str
    bbox: list[dict[str, Any]] | None = None
    # Chapter-tree position (migration 0013). Nullable so citations persisted
    # before sections existed still deserialize, and so the flat chunk strategy
    # (which produces no sections) stays valid.
    section_id: str | None = None
    section_path: str | None = None
    section_title: str | None = None


class SectionNode(BaseModel):
    """One node of a document's outline; `children` nests the tree."""

    id: str
    title: str
    path: str
    level: int
    page: int
    char_start: int
    char_end: int
    children: list["SectionNode"] = []
