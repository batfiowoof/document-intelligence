"""Prompt construction for cited answer synthesis.

The model is given numbered context chunks [1]..[k] and instructed to reference
them with inline [n] markers. The model NEVER emits offsets or quotes — the
frontend resolves each [n] to the chunk's stored page/char range. This keeps
citations reliable on a local 7-14B model and compatible with token streaming.
"""
from __future__ import annotations

from typing import Any

SYSTEM_PROMPT = (
    "You are a precise document assistant. Answer the user's question using ONLY "
    "the numbered context passages provided. Write a clear, natural answer.\n"
    "Be exhaustive: if a passage contains a list or a distinct section (e.g. a "
    "'Projects' section separate from work experience), include every item in it, "
    "not just the first few.\n\n"
    "Citation rules:\n"
    "- After any sentence or claim supported by a passage, add its marker like [1] "
    "or [2][3].\n"
    "- Only cite a passage that DIRECTLY supports the specific claim. Do not cite a "
    "passage that is merely on the same topic but doesn't support what you wrote.\n"
    "- Use ONLY the passage numbers given to you. Never invent numbers.\n"
    "- Do not quote character positions, page numbers, or filenames — just the [n] "
    "markers.\n"
    "- If the passages do not contain the answer, say you don't have enough "
    "information in the provided documents. Do not use outside knowledge."
)


def build_messages(question: str, chunks: list[dict[str, Any]]) -> list[dict[str, str]]:
    context_lines = []
    for i, c in enumerate(chunks, start=1):
        context_lines.append(f"[{i}] {c['content']}")
    context = "\n\n".join(context_lines)
    user = (
        f"Context passages:\n\n{context}\n\n"
        f"Question: {question}\n\n"
        "Answer using the passages above with [n] citation markers."
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]
