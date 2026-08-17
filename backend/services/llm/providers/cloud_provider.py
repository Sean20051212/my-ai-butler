import asyncio

from openai import OpenAI

from backend.config import (
    CHAT_TEMPERATURE,
    CLOUD_API_KEY,
    CLOUD_BASE_URL,
    CLOUD_MODEL,
)
from backend.services.llm.base import BaseLLMProvider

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

    def __init__(self, model: str = CLOUD_MODEL) -> None:
        self._model = model
        # Construct with a placeholder so import/factory never fails; the real
        # check happens on first use with a clear message.
        self._client = OpenAI(base_url=CLOUD_BASE_URL, api_key=CLOUD_API_KEY or "not-set")

    @staticmethod
    def _require_key() -> None:
        if not CLOUD_API_KEY:
            raise ValueError(
                "LLM_PROVIDER=cloud 但 CLOUD_API_KEY 未設定——請在 .env 填入雲端 API 金鑰。"
            )

    def chat(self, messages: list) -> str:
        self._require_key()
        completion = self._client.chat.completions.create(
            model=self._model,
            messages=messages,
            temperature=CHAT_TEMPERATURE,
            frequency_penalty=0.3,
        )
        return completion.choices[0].message.content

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
