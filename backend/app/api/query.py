"""Streaming query endpoint (SSE).

Event sequence:
  1. event: citations  -> the resolved [n] -> chunk metadata map (sent first so
     the client can render clickable markers as text streams in)
  2. event: token      -> incremental answer text deltas
  3. event: done       -> end of stream
"""
from __future__ import annotations

import json
import logging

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

logger = logging.getLogger(__name__)


def _derive_title(question: str) -> str:
    """First line of the first question, capped — matches the client's deriveTitle
    in useConversations.ts so a server- and client-derived title agree."""
    first_line = question.strip().split("\n")[0].strip()
    if not first_line:
        return "New chat"
    return f"{first_line[:48].rstrip()}…" if len(first_line) > 48 else first_line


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
        # Where in the document's chapter tree this passage sits (migration 0013).
        # Null for flat-strategy and pre-0013 chunks — the UI just omits the
        # breadcrumb then. Note these describe the *chunk*, not the expanded
        # passage the LLM read: char_start/char_end above still bound the precise
        # cited range, which is what the highlight uses.
        "section_id": str(c["section_id"]) if c.get("section_id") else None,
        "section_path": c.get("section_path"),
        "section_title": c.get("section_title"),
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

    # Persist into a saved conversation when the client supplies an id. All
    # persistence is best-effort: a DB write error logs a warning and never breaks
    # the SSE stream (mirrors the client's best-effort localStorage write it
    # replaces). The user message is saved up front so the turn survives even if
    # the stream is aborted mid-answer.
    convo_id = body.conversation_id

    async def _persist(
        role: str, content: str, cites: list[dict] | None = None
    ) -> int | None:
        """Persist one turn (best-effort) and return its assigned ordinal so the
        assistant turn's ordinal can ride out in the `done` event (the client keys
        answer feedback off it). Returns None when there's no conversation to
        persist into or the write fails."""
        if not convo_id:
            return None
        try:
            return await queries.append_message(org_id, convo_id, role, content, cites)
        except Exception:
            logger.warning("Failed to persist %s message", role, exc_info=True)
            return None

    if convo_id:
        try:
            await queries.upsert_conversation(
                org_id, convo_id, _derive_title(body.question), body.document_ids
            )
            # Deduped append: a Retry re-POSTs the same question with this same
            # conversation_id, so a plain append would duplicate the user turn.
            await queries.append_user_message(org_id, convo_id, body.question)
        except Exception:
            logger.warning("Failed to persist user message", exc_info=True)

    async def event_gen():
        citations = [_citation(i + 1, c) for i, c in enumerate(chunks)]
        yield {"event": "citations", "data": json.dumps(citations)}

        if not chunks:
            answer = (
                "I couldn't find anything in the provided documents relevant "
                "to your question."
            )
            yield {"event": "token", "data": json.dumps(answer)}
            ordinal = await _persist("assistant", answer)
            yield {"event": "done", "data": json.dumps({"ordinal": ordinal})}
            return

        messages = build_messages(body.question, chunks, history=history)
        parts: list[str] = []
        async for delta in ollama.chat_stream(messages):
            parts.append(delta)
            yield {"event": "token", "data": json.dumps(delta)}

        # Persist the assistant turn with the raw citations the client re-renders.
        ordinal = await _persist("assistant", "".join(parts), citations)
        yield {"event": "done", "data": json.dumps({"ordinal": ordinal})}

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
