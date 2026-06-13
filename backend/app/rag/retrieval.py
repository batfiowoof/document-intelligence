"""Retrieval: embed the query and fetch the top-k chunks for the org."""
from __future__ import annotations

from typing import Any

from app.core.config import settings
from app.core.ollama import ollama
from app.db import queries


async def retrieve(
    org_id: str,
    question: str,
    collection_id: str | None = None,
    top_k: int | None = None,
) -> list[dict[str, Any]]:
    # keep_alive=0: free the embedder's VRAM immediately so the LLM can load
    # right after on memory-constrained GPUs.
    query_embedding = await ollama.embed_one(question, keep_alive=0)
    return await queries.search_chunks(
        org_id=org_id,
        query_embedding=query_embedding,
        top_k=top_k or settings.top_k,
        collection_id=collection_id,
    )
