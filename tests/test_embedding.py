import math
from types import SimpleNamespace

import httpx
import pytest
from openai import APIConnectionError

from backend.services import embedding as emb
from backend.services.embedding import Embedder, EmbeddingError, EmbeddingSettings, cosine, settings_from_env

REMOTE = EmbeddingSettings("https://example.test/v1", "k", "BAAI/bge-m3", remote=True)


class FakeEmbeddings:
    def __init__(self, dim=3, shuffle=False, drop=0, fail=None, vector=None):
        self.calls = []
        self.dim, self.shuffle, self.drop, self.fail, self.vector = dim, shuffle, drop, fail, vector

    def create(self, model, input):
        self.calls.append((model, list(input)))
        if self.fail:
            raise self.fail
        data = [
            SimpleNamespace(index=i, embedding=self.vector if self.vector is not None else [float(len(t)), 1.0, 0.0][: self.dim])
            for i, t in enumerate(input)
        ]
        if self.shuffle:
            data.reverse()
        return SimpleNamespace(data=data[: len(data) - self.drop])


def make(fake, **kw):
    return Embedder(REMOTE, client=SimpleNamespace(embeddings=fake), **kw)


def test_embed_returns_unit_vectors_in_input_order():
    fake = FakeEmbeddings(shuffle=True)
    vecs = make(fake).embed(["a", "abc"])
    assert len(vecs) == 2
    for v in vecs:
        assert math.isclose(math.sqrt(sum(x * x for x in v)), 1.0)
    # "abc" -> [3,1,0] normalised; the shuffled response is put back in order.
    assert vecs[1][0] > vecs[0][0]
    assert math.isclose(cosine(vecs[0], vecs[0]), 1.0)


def test_embed_batches_requests():
    fake = FakeEmbeddings()
    make(fake, batch_size=2).embed(["a", "b", "c", "d", "e"])
    assert [len(batch) for _, batch in fake.calls] == [2, 2, 1]
    assert all(model == "BAAI/bge-m3" for model, _ in fake.calls)


def test_empty_list_makes_no_request():
    fake = FakeEmbeddings()
    assert make(fake).embed([]) == []
    assert fake.calls == []


@pytest.mark.parametrize("texts", [[""], ["ok", "   "]])
def test_blank_text_is_rejected_before_sending(texts):
    fake = FakeEmbeddings()
    with pytest.raises(EmbeddingError):
        make(fake).embed(texts)
    assert fake.calls == []


def test_service_errors_become_embedding_error():
    err = APIConnectionError(request=httpx.Request("POST", "https://example.test/v1/embeddings"))
    with pytest.raises(EmbeddingError, match="向量服務呼叫失敗"):
        make(FakeEmbeddings(fail=err)).embed(["a"])


def test_wrong_count_is_an_error():
    with pytest.raises(EmbeddingError, match="預期"):
        make(FakeEmbeddings(drop=1)).embed(["a", "b"])


@pytest.mark.parametrize("vector", [[], [0.0, 0.0]])
def test_empty_or_zero_vector_is_an_error(vector):
    with pytest.raises(EmbeddingError):
        make(FakeEmbeddings(vector=vector)).embed(["a"])


def test_index_key_is_collection_safe_and_per_model():
    assert make(FakeEmbeddings()).index_key == "baai-bge-m3"
    other = Embedder(EmbeddingSettings("u", "k", "nomic-embed-text:latest", False), client=object())
    assert other.index_key == "nomic-embed-text-latest"


def test_settings_remote_when_base_url_set():
    s = settings_from_env(base_url=" https://x.test/v1/ ", api_key="k", model="bge-m3")
    assert s == EmbeddingSettings("https://x.test/v1", "k", "bge-m3", remote=True)


def test_settings_remote_requires_key_and_model():
    with pytest.raises(ValueError, match="EMBED_API_KEY.*EMBED_API_MODEL"):
        settings_from_env(base_url="https://x.test/v1", api_key="", model="")


def test_settings_fall_back_to_local_ollama(monkeypatch):
    monkeypatch.setattr(emb.config, "OLLAMA_BASE_URL", "http://localhost:11434/")
    monkeypatch.setattr(emb.config, "EMBED_MODEL", "nomic-embed-text")
    s = settings_from_env(base_url="", api_key="", model="")
    assert s == EmbeddingSettings("http://localhost:11434/v1", "ollama", "nomic-embed-text", remote=False)
