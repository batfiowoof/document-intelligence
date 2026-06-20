"""Streaming query endpoint (SSE).

Event sequence:
  1. event: citations  -> the resolved [n] -> chunk metadata map (sent first so
     the client can render clickable markers as text streams in)
  2. event: token      -> incremental answer text deltas
  3. event: done       -> end of stream
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from sse_starlette.sse import EventSourceResponse

from app.core.auth import get_org_id
from app.core.ollama import ollama
from app.db import queries
from app.rag.condense import condense_question
from app.rag.highlight import narrow_to_sentence
from app.rag.prompt import build_messages
from app.rag.retrieval import retrieve
from app.schemas.models import QueryRequest, RefinedHighlight, RefineHighlightRequest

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
        # Full chunk text — the client uses it to suppress citation chips whose
        # passage doesn't lexically overlap the claim sentence (the model mislabels
        # which [n] supports a claim ~30% of the time). Highlight/[n] protocol
        # unchanged; this is only a render-time relevance gate.
        "content": c["content"],
        # Highlight rects for the rendered PDF; null for docx/txt / legacy chunks.
        "bbox": c.get("bbox"),
    }


@router.post("")
async def query(body: QueryRequest, org_id: str = Depends(get_org_id)):
    history = [t.model_dump() for t in (body.history or [])]
    # Rewrite a follow-up into a standalone query so retrieval matches it; no-op
    # (returns body.question) when there's no history.
    search_q = await condense_question(body.question, history)
    chunks = await retrieve(
        org_id,
        search_q,
        body.collection_id,
        body.top_k,
        document_ids=body.document_ids,
    )

    async def event_gen():
        citations = [_citation(i + 1, c) for i, c in enumerate(chunks)]
        yield {"event": "citations", "data": json.dumps(citations)}

        if not chunks:
            yield {
                "event": "token",
                "data": json.dumps(
                    "I couldn't find anything in the provided documents relevant "
                    "to your question."
                ),
            }
            yield {"event": "done", "data": "{}"}
            return

        messages = build_messages(body.question, chunks, history=history)
        async for delta in ollama.chat_stream(messages):
            yield {"event": "token", "data": json.dumps(delta)}

        yield {"event": "done", "data": "{}"}

    return EventSourceResponse(event_gen())


@router.post("/highlight", response_model=RefinedHighlight)
async def refine_highlight(
    body: RefineHighlightRequest, org_id: str = Depends(get_org_id)
):
    """Re-narrow one chunk's highlight against the answer sentence at the clicked
    `[n]` marker. The answer prose pinpoints the cited text far better than the
    original question. Highlight-only — the [n] protocol is untouched."""
    chunk = await queries.get_chunk(org_id, body.chunk_id)
    if not chunk:
        raise HTTPException(status_code=404, detail="Chunk not found")
    # narrow_to_sentence is a no-op when the answer sentence doesn't lexically
    # overlap the chunk — leaving the range at the whole chunk. Detect that so the
    # client keeps its tighter coarse highlight instead of widening to the block.
    orig = (chunk["char_start"], chunk["char_end"])
    narrow_to_sentence(body.text, chunk)
    return RefinedHighlight(
        char_start=chunk["char_start"],
        char_end=chunk["char_end"],
        page=chunk["page"],
        bbox=chunk.get("bbox"),
        narrowed=(chunk["char_start"], chunk["char_end"]) != orig,
    )
