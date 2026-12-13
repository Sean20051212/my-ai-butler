"""Vector index over memory rows (ChromaDB), kept in step with ``memory.db``.

The SQLite store is the source of truth; this index is disposable. ``sync()``
reconciles the two: rows whose text changed are re-embedded, rows whose only
change is metadata (e.g. a fact became invalid) are updated without calling
the embedding service, and deleted rows are dropped. What has been indexed is
recorded in ``memory.db`` (``vector_index``), so a failed sync — quota gone,
no network — simply leaves the rest for the next one.

Each embedding model gets its own collection: vectors from different models
can't be compared, and switching models just builds a new index.

When the embedding service is remote, text is masked first
(``sensitive.mask``): IDs, phone numbers and the like never leave the computer.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from dataclasses import dataclass, field

from backend.memory import sensitive
from backend.memory.store import MemoryStore
from backend.services.embedding import Embedder, EmbeddingError

log = logging.getLogger(__name__)

DEFAULT_THRESHOLD = 0.55   # measured on scripts/data/embedding_eval.json with bge-m3
DEFAULT_LIMIT = 5
_BATCH = 64


@dataclass
class SyncResult:
    embedded: int = 0
    updated: int = 0
    removed: int = 0
    error: str = ""


@dataclass
class Hit:
    doc_id: str
    kind: str      # entity / fact / episode
    score: float   # cosine similarity, higher = closer
    row: dict = field(repr=False)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


class MemoryIndex:
    def __init__(self, store: MemoryStore, embedder: Embedder, client=None, path: str | None = None) -> None:
        self.store = store
        self.embedder = embedder
        if client is None:
            import chromadb
            from backend.config import CHROMA_DB_PATH
            client = chromadb.PersistentClient(path=str(path or CHROMA_DB_PATH))
        self.collection_name = f"memory-{embedder.index_key}"[:63].rstrip("-.")
        self._col = client.get_or_create_collection(
            name=self.collection_name,
            metadata={"hnsw:space": "cosine", "embedding_model": embedder.model},
        )
        self._sync_lock = threading.Lock()

    def _outgoing(self, text: str) -> str:
        """Text as sent to the embedding service."""
        return sensitive.mask(text) if self.embedder.settings.remote else text

    def sync(self) -> SyncResult:
        """Bring the index up to date. Never raises for service failures."""
        result = SyncResult()
        with self._sync_lock:
            state = self.store.index_state(self.collection_name)
            want: dict[str, tuple[str, dict, str]] = {}
            for doc_id, text, meta in self.store.index_documents():
                out = self._outgoing(text)
                want[doc_id] = (out, meta, f"{_hash(out)}:{_hash(json.dumps(meta, sort_keys=True))}")

            removed = [d for d in state if d not in want]
            if removed:
                self._col.delete(ids=removed)
                self.store.set_index_state(self.collection_name, {}, removed)
                result.removed = len(removed)

            meta_only, to_embed = [], []
            for doc_id, (text, meta, h) in want.items():
                old = state.get(doc_id)
                if old == h:
                    continue
                if old and old.split(":")[0] == h.split(":")[0]:
                    meta_only.append((doc_id, meta, h))
                else:
                    to_embed.append((doc_id, text, meta, h))

            if meta_only:
                self._col.update(ids=[d for d, _, _ in meta_only], metadatas=[m for _, m, _ in meta_only])
                self.store.set_index_state(self.collection_name, {d: h for d, _, h in meta_only}, [])
                result.updated = len(meta_only)

            for start in range(0, len(to_embed), _BATCH):
                batch = to_embed[start : start + _BATCH]
                try:
                    vectors = self.embedder.embed([t for _, t, _, _ in batch])
                except EmbeddingError as exc:
                    result.error = str(exc)
                    log.warning("memory index sync stopped: %s (%d left)", exc, len(to_embed) - start)
                    break
                self._col.upsert(ids=[d for d, _, _, _ in batch], embeddings=vectors,
                                 metadatas=[m for _, _, m, _ in batch])
                self.store.set_index_state(self.collection_name, {d: h for d, _, _, h in batch}, [])
                result.embedded += len(batch)
        return result

    def search(
        self,
        text: str,
        *,
        limit: int = DEFAULT_LIMIT,
        threshold: float = DEFAULT_THRESHOLD,
        kinds: tuple[str, ...] | None = None,
        include_invalid: bool = False,
    ) -> list[Hit]:
        """Closest memories at or above ``threshold``. Raises ``EmbeddingError``."""
        if not text.strip() or self._col.count() == 0:
            return []
        vector = self.embedder.embed_one(self._outgoing(text))
        filters = []
        if not include_invalid:
            filters.append({"valid": 1})
        if kinds:
            filters.append({"kind": {"$in": list(kinds)}})
        where = filters[0] if len(filters) == 1 else ({"$and": filters} if filters else None)
        res = self._col.query(query_embeddings=[vector], n_results=min(limit, self._col.count()), where=where)
        hits = []
        for doc_id, dist, meta in zip(res["ids"][0], res["distances"][0], res["metadatas"][0]):
            score = 1.0 - dist
            if score < threshold:
                continue
            row = self.store.resolve(doc_id)
            if row is not None:   # deleted since the last sync
                hits.append(Hit(doc_id, meta["kind"], score, row))
        return hits
