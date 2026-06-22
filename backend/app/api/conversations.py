"""Saved conversations — list/read/rename/delete.

Creation and message persistence are NOT here: the query endpoint
(`api/query.py`) lazily upserts the conversation and appends both messages while
it streams (it already holds the answer text and the raw citations). This router
covers the structural operations the sidebar needs.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.core.auth import get_org_id
from app.db import queries
from app.schemas.models import ConversationRename, MessageFeedback

router = APIRouter(prefix="/conversations", tags=["conversations"])

_RATING = {"up": 1, "down": -1}


@router.get("")
async def list_conversations(org_id: str = Depends(get_org_id)):
    return await queries.list_conversations(org_id)


@router.get("/{conversation_id}")
async def get_conversation(
    conversation_id: str, org_id: str = Depends(get_org_id)
):
    convo = await queries.get_conversation(org_id, conversation_id)
    if not convo:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return convo


@router.patch("/{conversation_id}")
async def rename_conversation(
    conversation_id: str,
    body: ConversationRename,
    org_id: str = Depends(get_org_id),
):
    if not await queries.rename_conversation(org_id, conversation_id, body.title):
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"id": conversation_id, "title": body.title}


@router.delete("/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: str, org_id: str = Depends(get_org_id)
):
    await queries.delete_conversation(org_id, conversation_id)
    return None


@router.post("/{conversation_id}/feedback", status_code=204)
async def set_feedback(
    conversation_id: str,
    body: MessageFeedback,
    org_id: str = Depends(get_org_id),
):
    """Record (or clear) a 👍/👎 vote on one assistant answer. The vote is keyed by
    (conversation_id, message_ordinal); `rating=null` un-votes."""
    await queries.set_message_feedback(
        org_id,
        conversation_id,
        body.message_ordinal,
        _RATING.get(body.rating) if body.rating else None,
    )
    return None
