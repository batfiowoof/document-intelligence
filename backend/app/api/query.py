"""Streaming query endpoint (SSE).

Event sequence:
  1. event: citations  -> the resolved [n] -> chunk metadata map (sent first so
     the client can render clickable markers as text streams in)
  2. event: token      -> incremental answer text deltas
  3. event: done       -> end of stream
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends
from sse_starlette.sse import EventSourceResponse

from app.core.auth import get_org_id
from app.core.ollama import ollama
from app.rag.prompt import build_messages
from app.rag.retrieval import retrieve
from app.schemas.models import QueryRequest

router = APIRouter(prefix="/query", tags=["query"])


def _citation(marker: int, c: dict) -> dict:
    return {
        "marker": marker,
        "chunk_id": str(c["id"]),
        "document_id": str(c["document_id"]),
        "filename": c["filename"],
        "page": c["page"],
        "char_start": c["char_start"],
        "char_end": c["char_end"],
        "score": float(c["score"]),
        "snippet": c["content"][:240],
        # Highlight rects for the rendered PDF; null for docx/txt / legacy chunks.
        "bbox": c.get("bbox"),
    }


@router.post("")
async def query(body: QueryRequest, org_id: str = Depends(get_org_id)):
    chunks = await retrieve(org_id, body.question, body.collection_id, body.top_k)

    async def event_gen():
        citations = [_citation(i + 1, c) for i, c in enumerate(chunks)]
        yield {"event": "citations", "data": json.dumps(citations)}

        if not chunks:
            yield {
                "event": "token",
                "data": json.dumps(
                    "I don't have any documents to answer from yet."
                ),
            }
            yield {"event": "done", "data": "{}"}
            return

        messages = build_messages(body.question, chunks)
        async for delta in ollama.chat_stream(messages):
            yield {"event": "token", "data": json.dumps(delta)}

        yield {"event": "done", "data": "{}"}

    return EventSourceResponse(event_gen())
