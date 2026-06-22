"""Unit tests for the local cross-encoder rerank backend.

Pure — no torch, no network, no DB. The local backend lazy-imports
sentence-transformers (an opt-in dep), so these tests monkeypatch the model loader
to (a) a fake cross-encoder to verify reorder-by-score, and (b) a raising loader to
verify the graceful fall-back to vector order. That keeps the base suite runnable
without `requirements-rerank.txt` installed.
"""
from __future__ import annotations

import app.rag.rerank as rerank_mod
from app.core.config import settings
from app.rag.rerank import rerank


class _FakeCrossEncoder:
    """Returns a preset score per (question, document) pair, by document text."""

    def __init__(self, scores_by_text: dict[str, float]):
        self._scores = scores_by_text

    def predict(self, pairs):
        return [self._scores[doc] for _q, doc in pairs]


def _chunks() -> list[dict]:
    # Vector order is a, b, c; the reranker should pull c to the front.
    return [
        {"id": "a", "content": "alpha", "score": 0.9},
        {"id": "b", "content": "beta", "score": 0.5},
        {"id": "c", "content": "gamma", "score": 0.1},
    ]


async def test_local_backend_reorders_by_cross_encoder_score(monkeypatch):
    monkeypatch.setattr(settings, "rerank_backend", "local")
    fake = _FakeCrossEncoder({"alpha": 0.2, "beta": 0.1, "gamma": 0.99})
    monkeypatch.setattr(rerank_mod, "_load_local_model", lambda: fake)

    out = await rerank("q", _chunks(), top_n=2)

    # gamma (0.99) then alpha (0.2); beta dropped by top_n. Scores overwritten.
    assert [c["id"] for c in out] == ["c", "a"]
    assert out[0]["score"] == 0.99


async def test_local_backend_missing_dep_falls_back_to_vector_order(monkeypatch):
    monkeypatch.setattr(settings, "rerank_backend", "local")

    def _boom():
        raise ImportError("No module named 'sentence_transformers'")

    monkeypatch.setattr(rerank_mod, "_load_local_model", _boom)

    out = await rerank("q", _chunks(), top_n=2)

    # Graceful: original vector order, sliced to top_n, no exception raised.
    assert [c["id"] for c in out] == ["a", "b"]


async def test_empty_chunks_short_circuits(monkeypatch):
    monkeypatch.setattr(settings, "rerank_backend", "local")
    assert await rerank("q", [], top_n=5) == []
