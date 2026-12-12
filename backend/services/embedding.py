"""Text embeddings behind one small interface.

Any OpenAI-compatible ``/v1/embeddings`` endpoint works: a remote API (set
``EMBED_API_BASE_URL`` / ``EMBED_API_KEY`` / ``EMBED_API_MODEL``) or the local
Ollama server (the default, model ``EMBED_MODEL``). Ollama serves the same
OpenAI-style route, so one class covers both.

Vectors from different models live in different spaces and must never be
mixed in one index; ``Embedder.index_key`` gives a name to keep them apart.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from openai import OpenAI, OpenAIError

from backend import config


class EmbeddingError(RuntimeError):
    """The embedding service failed or returned something unusable."""


@dataclass(frozen=True)
class EmbeddingSettings:
    base_url: str
    api_key: str
    model: str
    remote: bool  # True = text leaves this computer


def settings_from_env(
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
) -> EmbeddingSettings:
    """Pick the embedding backend from the environment.

    A remote API is used when ``EMBED_API_BASE_URL`` is set; then the key and
    model must be set too (raises ``ValueError`` naming what is missing).
    Otherwise the local Ollama server with ``EMBED_MODEL``.
    """
    base_url = (config.EMBED_API_BASE_URL if base_url is None else base_url).strip()
    api_key = (config.EMBED_API_KEY if api_key is None else api_key).strip()
    model = (config.EMBED_API_MODEL if model is None else model).strip()
    if base_url:
        missing = [name for name, value in (("EMBED_API_KEY", api_key), ("EMBED_API_MODEL", model)) if not value]
        if missing:
            raise ValueError(f"EMBED_API_BASE_URL 已設定，但缺少 {', '.join(missing)}（請填進 .env）")
        return EmbeddingSettings(base_url.rstrip("/"), api_key, model, remote=True)
    return EmbeddingSettings(
        f"{config.OLLAMA_BASE_URL.rstrip('/')}/v1", "ollama", config.EMBED_MODEL, remote=False
    )


class Embedder:
    """Turns texts into unit-length vectors (so dot product = cosine similarity)."""

    def __init__(
        self,
        settings: EmbeddingSettings,
        *,
        batch_size: int = 32,
        timeout: float = 30.0,
        client: OpenAI | None = None,
    ) -> None:
        self.settings = settings
        self.batch_size = batch_size
        self._client = client or OpenAI(
            base_url=settings.base_url, api_key=settings.api_key, timeout=timeout, max_retries=2
        )

    @property
    def model(self) -> str:
        return self.settings.model

    @property
    def index_key(self) -> str:
        """A name safe for a vector-collection name, unique per model."""
        return re.sub(r"[^a-zA-Z0-9]+", "-", self.model).strip("-").lower() or "default"

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed ``texts`` in order. Raises ``EmbeddingError`` on any failure."""
        if not texts:
            return []
        if any(not isinstance(t, str) or not t.strip() for t in texts):
            raise EmbeddingError("不能對空白文字計算向量")
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            vectors.extend(self._embed_batch(texts[start : start + self.batch_size]))
        return vectors

    def embed_one(self, text: str) -> list[float]:
        return self.embed([text])[0]

    def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        try:
            resp = self._client.embeddings.create(model=self.model, input=batch)
        except OpenAIError as exc:
            # The message may echo the request URL but never the key.
            raise EmbeddingError(f"向量服務呼叫失敗（{type(exc).__name__}）：{exc}") from exc
        data = sorted(resp.data, key=lambda d: d.index)
        if len(data) != len(batch):
            raise EmbeddingError(f"向量服務回傳 {len(data)} 筆，預期 {len(batch)} 筆")
        out = []
        for item in data:
            vec = list(item.embedding or [])
            norm = math.sqrt(sum(x * x for x in vec))
            if not vec or norm == 0 or not math.isfinite(norm):
                raise EmbeddingError("向量服務回傳了空的或無效的向量")
            out.append([x / norm for x in vec])
        return out


def cosine(a: list[float], b: list[float]) -> float:
    """Cosine similarity of two unit vectors from ``Embedder.embed``."""
    return sum(x * y for x, y in zip(a, b))


def make_embedder(**kwargs) -> Embedder:
    return Embedder(settings_from_env(), **kwargs)
