"""Retrieval: embed the query and fetch the top-k chunks for the org.

Hybrid by default: a dense vector search (bge-m3 cosine) and a lexical full-text
search run in parallel and are merged with Reciprocal Rank Fusion. The lexical
half surfaces exact-token facts (phone numbers, emails, names, dates) that embed
poorly, and keyword hits bypass the cosine relevance floor — so a fact that's in
the document but ranks low for the dense query is still retrieved.
"""
from __future__ import annotations

import re
from typing import Any

from app.core.config import settings
from app.core.ollama import ollama
from app.db import queries
from app.rag.expand import expand_to_sections
from app.rag.highlight import _STOPWORDS, narrow_to_sentence
from app.rag.rerank import rerank

# RRF damping constant (standard default). Larger = flatter weighting across ranks.
_RRF_K = 60

# Unicode-aware: \w matches Cyrillic too, so Bulgarian queries tokenize (the
# ASCII-only _WORD_RE in highlight.py would drop them).
_TERM_RE = re.compile(r"\w+", re.UNICODE)


def _query_terms(question: str) -> list[str]:
    """The question's significant words for the lexical query — lowercased, English
    stopwords stripped, deduped, single chars dropped, capped. ORed into a tsquery
    by `search_chunks_keyword`."""
    out: list[str] = []
    for w in _TERM_RE.findall(question.lower()):
        if len(w) >= 2 and w not in _STOPWORDS and w not in out:
            out.append(w)
        if len(out) >= 16:
            break
    return out


def _fuse(
    vec_hits: list[dict[str, Any]],
    kw_hits: list[dict[str, Any]],
    min_score: float,
    limit: int,
) -> list[dict[str, Any]]:
    """Merge the vector and keyword result lists by Reciprocal Rank Fusion.

    Each chunk's fused score is the sum of 1/(K + rank) over the lists it appears
    in. The relevance floor still drops weak *vector-only* chunks (off-topic junk),
    but keyword hits bypass it — that's the recall fix for facts the dense query
    ranks low. The vector row (which carries the cosine `score`) is preferred when
    a chunk is in both lists. Returns the top `limit` chunks by fused score."""
    merged: dict[Any, dict[str, Any]] = {}
    for rank, c in enumerate(vec_hits, start=1):
        e = merged.setdefault(c["id"], {"chunk": c, "rrf": 0.0, "vec": False, "kw": False})
        e["rrf"] += 1.0 / (_RRF_K + rank)
        e["vec"] = True
        e["chunk"] = c  # vector row carries the cosine score
    for rank, c in enumerate(kw_hits, start=1):
        e = merged.setdefault(c["id"], {"chunk": c, "rrf": 0.0, "vec": False, "kw": False})
        e["rrf"] += 1.0 / (_RRF_K + rank)
        e["kw"] = True
        if not e["vec"]:
            e["chunk"] = c

    kept = [
        e
        for e in merged.values()
        if e["kw"] or e["chunk"]["score"] >= min_score
    ]
    kept.sort(key=lambda e: e["rrf"], reverse=True)
    return [e["chunk"] for e in kept[:limit]]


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
    # The local backend needs no key; the cohere backend still does (an empty key
    # would just fall back to vector order, so skip the wider fetch in that case).
    use_rerank = settings.rerank_enabled and (
        settings.rerank_backend == "local" or settings.cohere_api_key
    )
    # Recall at this stage is cheap and unrecoverable later — a chunk not fetched
    # here can never be cited — so each arm fetches `retrieval_candidates` even
    # without a reranker, and fusion/the floor narrow it back down.
    fetch_k = max(settings.retrieval_candidates, final_k)
    if use_rerank:
        fetch_k = max(fetch_k, settings.rerank_candidates)

    vec_hits = await queries.search_chunks(
        org_id=org_id,
        query_embedding=query_embedding,
        top_k=fetch_k,
        collection_id=collection_id,
        document_ids=document_ids,
    )

    # Lexical half of hybrid retrieval — runs only when there are real query terms.
    kw_hits: list[dict[str, Any]] = []
    if settings.hybrid_search:
        terms = _query_terms(question)
        if terms:
            kw_hits = await queries.search_chunks_keyword(
                org_id=org_id,
                terms=terms,
                top_k=fetch_k,
                collection_id=collection_id,
                document_ids=document_ids,
            )

    # Fuse (RRF) and apply the relevance floor (vector-only chunks must clear it;
    # keyword hits bypass it). When hybrid is off, kw_hits is empty and this is a
    # plain floor-filter over the vector results.
    chunks = _fuse(vec_hits, kw_hits, settings.retrieval_min_score, fetch_k)

    if use_rerank and chunks:
        chunks = await rerank(question, chunks, top_n=final_k)
    else:
        chunks = chunks[:final_k]

    # Tighten each citation's highlight to its most relevant sentence. Done after
    # fuse/rerank so it only runs on the chunks we actually cite; highlight-only, so
    # the chunk content fed to the LLM is unchanged.
    for chunk in chunks:
        narrow_to_sentence(question, chunk)

    # Small-to-big: attach the section-level `passage_text` the LLM will read.
    # Deliberately after narrowing — expansion adds a *separate* field and leaves
    # the (now tightened) citation range alone, so the highlight stays precise
    # while the model sees the surrounding argument.
    return await expand_to_sections(org_id, chunks)
