"""Prompt construction for cited answer synthesis.

The model is given numbered context chunks [1]..[k] and instructed to reference
them with inline [n] markers. The model NEVER emits offsets or quotes — the
frontend resolves each [n] to the chunk's stored page/char range. This keeps
citations reliable on a local 7-14B model and compatible with token streaming.
"""
from __future__ import annotations

import re
from typing import Any

from app.core.config import settings

SYSTEM_PROMPT = (
    "You are a precise document assistant. Answer the user's question using ONLY "
    "the numbered context passages provided. Write a clear, natural answer.\n"
    "Be exhaustive: if a passage contains a list or a distinct section (e.g. a "
    "'Projects' section separate from work experience), include every item in it, "
    "not just the first few.\n"
    "The numbered passages apply to the CURRENT question only. Any earlier "
    "conversation turns are background context and have no passage numbers — never "
    "cite them.\n\n"
    "Citation rules:\n"
    "- After any sentence or claim supported by a passage, add its marker like [1] "
    "or [2][3].\n"
    "- Only cite a passage that DIRECTLY supports the specific claim. Do not cite a "
    "passage that is merely on the same topic but doesn't support what you wrote.\n"
    "- Use ONLY the passage numbers given to you. Never invent numbers.\n"
    "- Do not quote character positions, page numbers, or filenames — just the [n] "
    "markers.\n"
    "- A passage may start with its section breadcrumb in parentheses (e.g. "
    "'(Handbook › Benefits › Leave)'). Use it to understand where the passage "
    "comes from; never quote or mention it in your answer.\n"
    "- If the passages do not contain the answer, say you don't have enough "
    "information in the provided documents. Do not use outside knowledge."
)

# Rough bytes→tokens factor for budgeting the prompt against `llm_num_ctx`. ~4
# chars/token is a safe overestimate for English; being generous here just means
# we leave a little extra headroom under the window.
CHARS_PER_TOKEN = 4
_MARKER_RE = re.compile(r"\[\d+\]")


def _strip_markers(text: str) -> str:
    """Remove `[n]` citation markers from assistant history — those numbers refer
    to *past* passage numbering and would collide with the current context block's
    [1..k], confusing the model."""
    return _MARKER_RE.sub("", text)


def select_history(
    history: list[dict[str, str]],
    budget_chars: int,
    max_messages: int | None = None,
) -> list[dict[str, str]]:
    """Pick prior turns (returned oldest→newest) that fit within `budget_chars`,
    assistant `[n]` markers stripped. Walks newest→oldest so the most recent turns
    survive; truncates the oldest *kept* turn if it would spill, and drops empty
    turns (e.g. in-flight placeholders that slipped through)."""
    if not history or budget_chars <= 0:
        return []
    pool = history[-max_messages:] if max_messages else history
    kept: list[dict[str, str]] = []
    used = 0
    for turn in reversed(pool):
        content = turn["content"]
        if turn["role"] == "assistant":
            content = _strip_markers(content)
        content = content.strip()
        if not content:
            continue
        remaining = budget_chars - used
        if remaining <= 0:
            break
        if len(content) > remaining:
            kept.append({"role": turn["role"], "content": content[:remaining].rstrip() + "…"})
            break
        kept.append({"role": turn["role"], "content": content})
        used += len(content)
    kept.reverse()
    return kept


def build_messages(
    question: str,
    chunks: list[dict[str, Any]],
    history: list[dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    # `passage_text` is the section-expanded text from app/rag/expand.py; it falls
    # back to the bare chunk for the flat strategy and pre-section documents. The
    # breadcrumb tells the model *where* the passage sits, which is what lets it
    # tell two similarly-worded policies from different chapters apart.
    context_lines = []
    for i, c in enumerate(chunks, start=1):
        body = c.get("passage_text") or c["content"]
        crumb = c.get("section_path")
        context_lines.append(f"[{i}] ({crumb})\n{body}" if crumb else f"[{i}] {body}")
    context = "\n\n".join(context_lines)
    user = (
        f"Context passages:\n\n{context}\n\n"
        f"Question: {question}\n\n"
        "Answer using the passages above with [n] citation markers."
    )
    messages: list[dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    if history:
        # Budget = whole window minus what's already committed (system + the
        # numbered-context user turn) minus answer headroom. Keeps the request
        # under num_ctx so Ollama never front-truncates the citation rules.
        window = settings.llm_num_ctx * CHARS_PER_TOKEN
        reserve = settings.answer_reserve_tokens * CHARS_PER_TOKEN
        budget = window - len(SYSTEM_PROMPT) - len(user) - reserve
        messages += select_history(history, budget, settings.chat_history_messages)
    messages.append({"role": "user", "content": user})
    return messages
