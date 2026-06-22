"""Optional rerank step between retrieval and synthesis.

Off by default (`settings.rerank_enabled`). When enabled, `app.rag.retrieval`
fetches a wider candidate set from pgvector and hands it here to be reordered by a
cross-encoder; the best `top_n` are kept. Two backends (`settings.rerank_backend`):

- `cohere`: Cohere Rerank over httpx — cloud, needs `cohere_api_key`. Uses httpx
  directly rather than the cohere SDK, matching the "httpx for external calls"
  convention (cf. app/core/ollama.py, app/core/storage.py).
- `local`: a local multilingual cross-encoder via sentence-transformers — fully
  local, no key. Its deps (torch) are opt-in (`requirements-rerank.txt`); a missing
  import degrades to vector order like any other failure.

Load-bearing constraint: this must **degrade gracefully**. The project's value is
"runs fully locally," so a rerank can never fail a query. Any error (no key, missing
dep, timeout, non-2xx, malformed response) logs a warning and returns the input
chunks in their original vector-similarity order, sliced to `top_n`.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

_RERANK_URL = "https://api.cohere.com/v2/rerank"

# Lazily-loaded local cross-encoder, cached so the model loads once per process.
_local_model: Any = None


async def rerank(
    question: str,
    chunks: list[dict[str, Any]],
    top_n: int,
) -> list[dict[str, Any]]:
    """Reorder `chunks` by cross-encoder relevance to `question`, keep best `top_n`.

    Dispatches on `settings.rerank_backend`. Falls back to the input order (vector
    similarity) on any failure.
    """
    if not chunks:
        return chunks
    if settings.rerank_backend == "local":
        return await _rerank_local(question, chunks, top_n)
    return await _rerank_cohere(question, chunks, top_n)


async def _rerank_cohere(
    question: str,
    chunks: list[dict[str, Any]],
    top_n: int,
) -> list[dict[str, Any]]:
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


def _load_local_model() -> Any:
    """Load (and cache) the sentence-transformers CrossEncoder. Raises on missing
    dep or load failure — the caller turns that into the vector-order fallback."""
    global _local_model
    if _local_model is None:
        from sentence_transformers import CrossEncoder  # lazy: torch is opt-in

        _local_model = CrossEncoder(
            settings.rerank_local_model, device=settings.rerank_device
        )
    return _local_model


def _score_local(model: Any, question: str, chunks: list[dict[str, Any]]) -> list[float]:
    """Cross-encoder relevance scores for each (question, chunk) pair. Sync/CPU-bound;
    called via a worker thread so it doesn't block the event loop."""
    pairs = [(question, c["content"]) for c in chunks]
    return [float(s) for s in model.predict(pairs)]


async def _rerank_local(
    question: str,
    chunks: list[dict[str, Any]],
    top_n: int,
) -> list[dict[str, Any]]:
    """Reorder with a local cross-encoder. Any failure (missing torch/model, runtime
    error) logs a warning and falls back to vector order — the graceful contract."""
    try:
        model = _load_local_model()
        # The cross-encoder is synchronous and CPU-bound; run it off the event loop.
        scores = await asyncio.to_thread(_score_local, model, question, chunks)
    except Exception as exc:  # ImportError, model load, or inference failure
        logger.warning("Local rerank failed (%s); falling back to vector order.", exc)
        return chunks[:top_n]

    for chunk, score in zip(chunks, scores):
        chunk["score"] = score
    ranked = sorted(chunks, key=lambda c: c["score"], reverse=True)
    return ranked[:top_n]
