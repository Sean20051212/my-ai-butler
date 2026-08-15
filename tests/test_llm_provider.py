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


def test_cloud_provider_requires_api_key(monkeypatch):
    # Without CLOUD_API_KEY set, using the cloud provider fails with a clear
    # message instead of a confusing auth error deep in the SDK.
    import backend.services.llm.providers.cloud_provider as cp
    monkeypatch.setattr(cp, "CLOUD_API_KEY", "")
    with pytest.raises(ValueError, match="CLOUD_API_KEY"):
        CloudLLMProvider().chat([])
