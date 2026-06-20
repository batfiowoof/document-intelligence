from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class CollectionCreate(BaseModel):
    name: str


class QueryRequest(BaseModel):
    question: str
    collection_id: str | None = None
    # Per-chat document scope: restrict retrieval to these documents. None = all
    # the org's documents (legacy/unscoped chats). Takes precedence over
    # collection_id when present.
    document_ids: list[str] | None = None
    top_k: int | None = None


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
