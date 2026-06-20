"""Retrieval: embed the query and fetch the top-k chunks for the org."""
from __future__ import annotations

from typing import Any

from app.core.config import settings
from app.core.ollama import ollama
from app.db import queries
from app.rag.highlight import narrow_to_sentence
from app.rag.rerank import rerank


async def retrieve(
    org_id: str,
    question: str,
    collection_id: str | None = None,
    top_k: int | None = None,
    document_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    final_k = top_k or settings.top_k

    # keep_alive=0: free the embedder's VRAM immediately so the LLM can load
    # right after on memory-constrained GPUs.
    query_embedding = await ollama.embed_one(question, keep_alive=0)

    # With reranking on, fetch a wider candidate set so the cross-encoder has more
    # to choose from, then keep the best `final_k`. Off (the default) is unchanged.
    use_rerank = settings.rerank_enabled and settings.cohere_api_key
    fetch_k = max(settings.rerank_candidates, final_k) if use_rerank else final_k

    chunks = await queries.search_chunks(
        org_id=org_id,
        query_embedding=query_embedding,
        top_k=fetch_k,
        collection_id=collection_id,
        document_ids=document_ids,
    )
    if use_rerank:
        chunks = await rerank(question, chunks, top_n=final_k)

    # Tighten each citation's highlight to its most relevant sentence. Done after
    # rerank so it only runs on the chunks we actually cite; highlight-only, so
    # the chunk content fed to the LLM is unchanged.
    for chunk in chunks:
        narrow_to_sentence(question, chunk)
    return chunks
