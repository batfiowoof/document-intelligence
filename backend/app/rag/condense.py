"""Rewrite a follow-up question into a standalone search query.

Retrieval embeds a single string, so a bare follow-up ("Tell me more about the
second one") finds nothing useful. Given the recent conversation, an LLM rewrites
it into a self-contained question ("Tell me more about the second project in
Bozhidar's CV") that retrieval can actually match. History-only and best-effort:
no history → no call; any failure → fall back to the original question so a query
never fails here.
"""
from __future__ import annotations

from app.core.config import settings
from app.core.ollama import ollama
from app.rag.prompt import CHARS_PER_TOKEN, select_history

CONDENSE_SYSTEM = (
    "You rewrite a user's follow-up question into a standalone search query. "
    "Using the conversation so far, resolve pronouns and references so the result "
    "stands on its own without the chat history. Keep it concise and faithful to "
    "the user's intent — do not answer it. Output ONLY the rewritten question, "
    "with no preamble, quotes, or explanation."
)

# Cap the rewrite so a runaway generation can't silently replace the query with
# prose; a standalone question is short.
_MAX_OUTPUT_CHARS = 500
_NUM_PREDICT = 64


async def condense_question(question: str, history: list[dict[str, str]]) -> str:
    if not history:
        return question

    window = settings.llm_num_ctx * CHARS_PER_TOKEN
    reserve = _NUM_PREDICT * CHARS_PER_TOKEN
    budget = window - len(CONDENSE_SYSTEM) - len(question) - reserve
    turns = select_history(history, budget, settings.chat_history_messages)
    if not turns:
        return question

    convo = "\n".join(f"{t['role']}: {t['content']}" for t in turns)
    user = (
        f"Conversation so far:\n{convo}\n\n"
        f"Follow-up question: {question}\n\n"
        "Standalone question:"
    )
    try:
        out = await ollama.chat(
            [
                {"role": "system", "content": CONDENSE_SYSTEM},
                {"role": "user", "content": user},
            ],
            temperature=0.0,
            num_predict=_NUM_PREDICT,
        )
    except Exception:
        return question

    out = (out or "").strip().strip('"').strip()
    if not out or len(out) > _MAX_OUTPUT_CHARS:
        return question
    return out
