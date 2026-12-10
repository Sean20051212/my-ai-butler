import asyncio

from ollama import AsyncClient
from openai import OpenAI

from backend.config import CHAT_MODEL, CHAT_TEMPERATURE, OLLAMA_BASE_URL, OLLAMA_NUM_CTX
from backend.services.llm.base import BaseLLMProvider
from backend.services.llm.ollama_native import stream_native_events

# Sentinel so a blocking generator drained in a thread can signal "no more".
_STREAM_DONE = object()


class OllamaProvider(BaseLLMProvider):
    """Local inference via Ollama's OpenAI-compatible endpoint."""

    def __init__(self, model: str = CHAT_MODEL) -> None:
        self._model = model
        # Module-equivalent client, re-used across requests.
        self._client = OpenAI(
            base_url=f"{OLLAMA_BASE_URL}/v1",
            api_key="ollama",
        )
        # Native client for tool-using turns; created lazily (needs a running loop).
        self._native = None

    def chat(self, messages: list) -> str:
        # Plain-text output ([emotion]spoken text); no JSON mode now that the
        # reply is streamed sentence by sentence.
        completion = self._client.chat.completions.create(
            model=self._model,
            messages=messages,
            temperature=CHAT_TEMPERATURE,
            frequency_penalty=0.3,
        )
        return completion.choices[0].message.content

    async def chat_stream(self, messages: list):
        """Yield reply text chunks as the model produces them.

        The OpenAI client's stream is a blocking iterator, so each ``next`` is
        pushed off the event loop with ``asyncio.to_thread``; that keeps the WS
        receive loop (and barge-in) responsive while tokens arrive.
        """
        stream = await asyncio.to_thread(
            self._client.chat.completions.create,
            model=self._model,
            messages=messages,
            temperature=CHAT_TEMPERATURE,
            frequency_penalty=0.3,
            stream=True,
        )

        def _next():
            try:
                return next(stream)
            except StopIteration:
                return _STREAM_DONE

        while True:
            chunk = await asyncio.to_thread(_next)
            if chunk is _STREAM_DONE:
                break
            delta = chunk.choices[0].delta.content
            if delta:
                yield delta

    async def chat_events(self, messages: list, tools: list | None = None, think: bool | None = None):
        """Stream text, thinking and tool calls over the native API (see ollama_native)."""
        if self._native is None:
            self._native = AsyncClient(host=OLLAMA_BASE_URL)
        async for event in stream_native_events(
            self._native, model=self._model, messages=messages, tools=tools,
            temperature=CHAT_TEMPERATURE, num_ctx=OLLAMA_NUM_CTX,
            think=True if think is None else think,
        ):
            yield event
