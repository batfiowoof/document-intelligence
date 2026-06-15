from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class CollectionCreate(BaseModel):
    name: str


class QueryRequest(BaseModel):
    question: str
    collection_id: str | None = None
    top_k: int | None = None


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
    bbox: list[dict[str, Any]] | None = None
