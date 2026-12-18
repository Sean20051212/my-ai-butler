import pytest

import backend.services.llm.factory as factory
from backend.services.llm.providers.cloud_provider import CloudLLMProvider
from backend.services.llm.providers.ollama_provider import OllamaProvider


def test_factory_selects_ollama(monkeypatch):
    monkeypatch.setattr(factory, "LLM_PROVIDER", "ollama")
    assert isinstance(factory.get_llm_provider(), OllamaProvider)


def test_factory_selects_cloud(monkeypatch):
    monkeypatch.setattr(factory, "LLM_PROVIDER", "cloud")
    assert isinstance(factory.get_llm_provider(), CloudLLMProvider)


def test_factory_unknown_provider_raises(monkeypatch):
    monkeypatch.setattr(factory, "LLM_PROVIDER", "does-not-exist")
    with pytest.raises(ValueError) as exc:
        factory.get_llm_provider()
    # Error should name the bad value and list valid options, not fail silently.
    assert "does-not-exist" in str(exc.value)


def test_cloud_provider_requires_api_key():
    # An external model with no key fails with a clear message instead of a
    # confusing auth error deep in the SDK.
    with pytest.raises(ValueError, match="金鑰"):
        CloudLLMProvider(api_key="").chat([])


# ── models without a thinking mode (e.g. qwen2.5) ───────────────────

class _Msg:
    def __init__(self, content):
        self.content, self.thinking, self.tool_calls = content, None, None


class _Part:
    def __init__(self, content, done=False):
        self.message, self.done, self.done_reason = _Msg(content), done, "stop" if done else None


class _NoThinkClient:
    """Like ollama's AsyncClient for a model that rejects the think option."""

    def __init__(self):
        self.calls = []

    async def chat(self, **kwargs):
        from ollama import ResponseError
        self.calls.append(kwargs)
        if "think" in kwargs:
            raise ResponseError('"qwen2.5:7b" does not support thinking', 400)

        async def gen():
            yield _Part("好")
            yield _Part("", done=True)
        return gen()


def test_ollama_retries_without_think_and_remembers():
    import asyncio
    p = OllamaProvider(model="qwen2.5:7b")
    p._native = client = _NoThinkClient()

    async def run():
        return [e async for e in p.chat_events([{"role": "user", "content": "嗨"}], tools=None)]

    events = asyncio.run(run())
    assert [(e.kind, e.data) for e in events if e.kind == "text"] == [("text", "好")]
    assert ["think" in c for c in client.calls] == [True, False]
    asyncio.run(run())                                # second turn: no failed attempt first
    assert ["think" in c for c in client.calls] == [True, False, False]


def test_other_ollama_errors_are_not_retried():
    import asyncio
    from ollama import ResponseError
    p = OllamaProvider(model="x")

    class Broken:
        async def chat(self, **kwargs):
            raise ResponseError("model not found", 404)
    p._native = Broken()

    async def run():
        return [e async for e in p.chat_events([], tools=None)]
    with pytest.raises(ResponseError):
        asyncio.run(run())
