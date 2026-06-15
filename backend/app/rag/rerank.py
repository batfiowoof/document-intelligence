"""Optional Cohere Rerank step between retrieval and synthesis.

Off by default (`settings.rerank_enabled`) so the stack runs fully locally. When
enabled, `app.rag.retrieval` fetches a wider candidate set from pgvector and hands
it here to be reordered by Cohere's cross-encoder; the best `top_n` are kept.

Load-bearing constraint: this must **degrade gracefully**. The project's value is
"runs fully locally," so a cloud rerank can never fail a query. Any error (no key,
timeout, non-2xx, malformed response) logs a warning and returns the input chunks
in their original vector-similarity order, sliced to `top_n`.

Uses httpx directly rather than the cohere SDK, matching the "httpx for external
calls" convention (cf. app/core/ollama.py, app/core/storage.py).
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

_RERANK_URL = "https://api.cohere.com/v2/rerank"


async def rerank(
    question: str,
    chunks: list[dict[str, Any]],
    top_n: int,
) -> list[dict[str, Any]]:
    """Reorder `chunks` by Cohere relevance to `question`, keep the best `top_n`.

    Falls back to the input order (vector similarity) on any failure.
    """
    if not chunks:
        return chunks
    if not settings.cohere_api_key:
        logger.warning("Rerank enabled but COHERE_API_KEY is empty; using vector order.")
        return chunks[:top_n]

    payload = {
        "model": settings.cohere_rerank_model,
        "query": question,
        "documents": [c["content"] for c in chunks],
        "top_n": min(top_n, len(chunks)),
    }
    headers = {
        "Authorization": f"Bearer {settings.cohere_api_key}",
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(_RERANK_URL, json=payload, headers=headers)
            resp.raise_for_status()
            results = resp.json()["results"]
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        logger.warning("Cohere rerank failed (%s); falling back to vector order.", exc)
        return chunks[:top_n]

    # results[].index points back into the input `documents` order; reorder the
    # original chunk dicts and overwrite score with the cross-encoder relevance.
    reranked: list[dict[str, Any]] = []
    for r in results:
        chunk = chunks[r["index"]]
        chunk["score"] = r["relevance_score"]
        reranked.append(chunk)
    return reranked[:top_n]
