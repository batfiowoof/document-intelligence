"""Async Ollama client for embeddings and streaming chat completion."""
from __future__ import annotations

import json
from typing import AsyncIterator

import httpx

from app.core.config import settings


class OllamaClient:
    def __init__(self, base_url: str | None = None) -> None:
        self.base_url = (base_url or settings.ollama_base_url).rstrip("/")

    async def embed(
        self,
        texts: list[str],
        model: str | None = None,
        keep_alive: str | int | None = None,
    ) -> list[list[float]]:
        """Embed a batch of texts. Returns one vector per input.

        keep_alive=0 unloads the embedding model immediately after the request,
        freeing VRAM before the LLM loads (important on small GPUs).
        """
        model = model or settings.embed_model
        payload: dict = {"model": model, "input": texts}
        if keep_alive is not None:
            payload["keep_alive"] = keep_alive
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(f"{self.base_url}/api/embed", json=payload)
            resp.raise_for_status()
            data = resp.json()
        return data["embeddings"]

    async def embed_one(
        self,
        text: str,
        model: str | None = None,
        keep_alive: str | int | None = None,
    ) -> list[float]:
        return (await self.embed([text], model=model, keep_alive=keep_alive))[0]

    async def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.0,
        num_predict: int | None = None,
    ) -> str:
        """Non-streaming chat — returns the full assistant message as one string.

        Used for short utility generations (e.g. condensing a follow-up into a
        standalone search query) where streaming buys nothing. `num_predict` caps
        the output length to keep such calls cheap.
        """
        model = model or settings.llm_model
        options: dict = {
            "temperature": temperature,
            "num_ctx": settings.llm_num_ctx,
            "repeat_penalty": settings.llm_repeat_penalty,
        }
        if num_predict is not None:
            options["num_predict"] = num_predict
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            # Disable "thinking" for reasoning models (e.g. qwen3.x): we stream
            # plain-text answers with inline [n] markers and never surface a
            # chain-of-thought, so reasoning is pure latency — and on a small GPU
            # with a modest num_ctx it can consume the whole budget before any
            # answer is emitted. Harmless/ignored for non-thinking models.
            "think": False,
            "options": options,
        }
        async with httpx.AsyncClient(timeout=None) as client:
            resp = await client.post(f"{self.base_url}/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()
        return data.get("message", {}).get("content", "")

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.2,
    ) -> AsyncIterator[str]:
        """Stream assistant tokens from /api/chat as plain text deltas."""
        model = model or settings.llm_model
        payload = {
            "model": model,
            "messages": messages,
            "stream": True,
            # See chat(): disable reasoning-model "thinking" so the answer (with its
            # inline [n] markers) streams immediately instead of after a long, hidden
            # CoT that can exhaust num_ctx. No-op for non-thinking models.
            "think": False,
            "options": {
                "temperature": temperature,
                "num_ctx": settings.llm_num_ctx,
                # Discourage verbatim repetition loops (the 3B model would echo the
                # context block several times before answering). Does not cap length.
                "repeat_penalty": settings.llm_repeat_penalty,
                # Hard length cap so a paraphrased degeneration loop (which
                # repeat_penalty does NOT stop) terminates instead of generating
                # until num_ctx is exhausted. See config.answer_max_tokens.
                "num_predict": settings.answer_max_tokens,
            },
        }
        async with httpx.AsyncClient(timeout=None) as client:
            async with client.stream(
                "POST", f"{self.base_url}/api/chat", json=payload
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    chunk = json.loads(line)
                    if chunk.get("done"):
                        break
                    delta = chunk.get("message", {}).get("content", "")
                    if delta:
                        yield delta


ollama = OllamaClient()
