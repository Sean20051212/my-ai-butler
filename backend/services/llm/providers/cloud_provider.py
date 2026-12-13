import asyncio

from openai import BadRequestError, OpenAI

from backend.config import (
    CHAT_TEMPERATURE,
    CLOUD_API_KEY,
    CLOUD_BASE_URL,
    CLOUD_MODEL,
)
from backend.services.llm.base import BaseLLMProvider
from backend.services.llm.openai_compat import stream_chat_events

# Sentinel so a blocking generator drained in a thread can signal "no more".
_STREAM_DONE = object()


class CloudLLMProvider(BaseLLMProvider):
    """A hosted LLM behind any OpenAI-compatible API.

    Works with OpenAI, DeepSeek, OpenRouter, Groq, Qwen/DashScope, Moonshot, …
    — just point CLOUD_BASE_URL / CLOUD_MODEL / CLOUD_API_KEY at your provider.
    Much smarter than the local 7B (better instruction-following, fewer stray
    English words, more common sense), at the cost of latency, money, internet,
    and no longer being local/private.
    """

    def __init__(
        self,
        base_url: str = CLOUD_BASE_URL,
        api_key: str = CLOUD_API_KEY,
        model: str = CLOUD_MODEL,
    ) -> None:
        self._model = model
        self._api_key = api_key
        # Construct with a placeholder so import/factory never fails; the real
        # check happens on first use with a clear message.
        self._client = OpenAI(base_url=base_url, api_key=api_key or "not-set")

    def _require_key(self) -> None:
        if not self._api_key:
            raise ValueError("外部模型未設定 API 金鑰，請在設定面板為它填入 key。")

    def chat(self, messages: list) -> str:
        self._require_key()
        completion = self._client.chat.completions.create(
            model=self._model,
            messages=messages,
            temperature=CHAT_TEMPERATURE,
            frequency_penalty=0.3,
        )
        return completion.choices[0].message.content

    def chat_json(self, messages: list) -> str:
        """JSON mode, low temperature, no repetition penalty (it breaks JSON)."""
        self._require_key()
        try:
            completion = self._client.chat.completions.create(
                model=self._model, messages=messages, temperature=0.2,
                response_format={"type": "json_object"},
            )
        except BadRequestError:
            # Some OpenAI-compatible APIs don't know response_format.
            completion = self._client.chat.completions.create(
                model=self._model, messages=messages, temperature=0.2,
            )
        return completion.choices[0].message.content or ""

    async def chat_stream(self, messages: list):
        self._require_key()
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
        """Stream text, thinking and tool calls (see openai_compat)."""
        self._require_key()
        async for event in stream_chat_events(
            self._client, model=self._model, messages=messages, tools=tools,
            temperature=CHAT_TEMPERATURE,
        ):
            yield event
