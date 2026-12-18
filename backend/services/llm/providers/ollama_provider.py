import asyncio

from ollama import AsyncClient, Client, ResponseError
from openai import OpenAI

from backend.config import CHAT_MODEL, CHAT_TEMPERATURE, OLLAMA_BASE_URL, OLLAMA_NUM_CTX
from backend.services.llm.base import BaseLLMProvider
from backend.services.llm.ollama_native import stream_native_events

# Sentinel so a blocking generator drained in a thread can signal "no more".
_STREAM_DONE = object()


def _thinking_unsupported(exc: ResponseError) -> bool:
    """Ollama's 400 for a model without a thinking mode: '"x" does not support thinking'."""
    return "does not support thinking" in str(getattr(exc, "error", "") or exc)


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
        self._sync_native = None   # blocking native client for chat_json
        # Set once the model says it has no thinking mode (then "think" is never sent).
        self._no_thinking = False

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

    def chat_json(self, messages: list) -> str:
        """Native API: output constrained to JSON, thinking off (faster; the
        task is extraction, not reasoning)."""
        if self._sync_native is None:
            self._sync_native = Client(host=OLLAMA_BASE_URL)
        kwargs = dict(model=self._model, messages=messages, format="json",
                      options={"temperature": 0.2, "num_ctx": OLLAMA_NUM_CTX})
        if not self._no_thinking:
            kwargs["think"] = False
        try:
            response = self._sync_native.chat(**kwargs)
        except ResponseError as exc:
            if self._no_thinking or not _thinking_unsupported(exc):
                raise
            self._no_thinking = True
            kwargs.pop("think", None)
            response = self._sync_native.chat(**kwargs)
        return response.message.content or ""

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
        started = False
        try:
            async for event in stream_native_events(
                self._native, model=self._model, messages=messages, tools=tools,
                temperature=CHAT_TEMPERATURE, num_ctx=OLLAMA_NUM_CTX,
                think=None if self._no_thinking else (True if think is None else think),
            ):
                started = True
                yield event
        except ResponseError as exc:
            # Models without a thinking mode (e.g. qwen2.5) reject the "think"
            # option outright. Remember that and ask again without it.
            if started or self._no_thinking or not _thinking_unsupported(exc):
                raise
            self._no_thinking = True
            async for event in stream_native_events(
                self._native, model=self._model, messages=messages, tools=tools,
                temperature=CHAT_TEMPERATURE, num_ctx=OLLAMA_NUM_CTX, think=None,
            ):
                yield event
