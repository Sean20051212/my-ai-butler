"""The app's memory: layered store + vector index, with the old memory as a bridge.

Until the old Obsidian/Chroma memory is migrated (phase 3, step 6), two things
still go to it:
- while the new store is empty, ``context`` / ``recall`` fall back to the old
  search so the assistant doesn't suddenly forget everything;
- ``query`` / ``write_memory`` (used by the voice path) are passed straight
  through. Text chat writes with ``consolidate`` (backend/memory/consolidate.py).
"""

from __future__ import annotations

import logging
import threading

from backend import runtime_config
from backend.memory.consolidate import Outcome, Turn, consolidate
from backend.memory.context import MemoryContext, build_context, format_recall
from backend.memory.index import MemoryIndex
from backend.memory.store import MemoryStore
from backend.services.embedding import EmbeddingError, make_embedder

log = logging.getLogger(__name__)

LEGACY_TITLE = "【相關記憶】"


class LayeredMemory:
    def __init__(self, store: MemoryStore | None, index: MemoryIndex | None = None, legacy=None) -> None:
        self.store = store
        self.index = index
        self.legacy = legacy
        self._sync_thread: threading.Thread | None = None
        self._sync_lock = threading.Lock()
        self._sync_again = False
        self._write_lock = threading.Lock()   # one consolidation at a time

    @classmethod
    def create(cls, db_path, legacy=None) -> "LayeredMemory":
        """Open ``memory.db`` and the vector index; report problems loudly but keep chat working."""
        try:
            store = MemoryStore(db_path)
        except Exception as exc:
            print(f"Memory: 無法開啟記憶資料庫 {db_path}：{exc}（新的記憶功能停用）")
            return cls(None, None, legacy)
        index = None
        try:
            embedder = make_embedder()
            index = MemoryIndex(store, embedder)
            where = "遠端 API" if embedder.settings.remote else "本機 Ollama"
            print(f"Memory: 向量模型 {embedder.model}（{where}）")
        except ValueError as exc:          # incomplete EMBED_API_* settings
            print(f"Memory: 向量搜尋停用：{exc}")
        except Exception as exc:
            print(f"Memory: 向量搜尋停用（{type(exc).__name__}: {exc}）")
        return cls(store, index, legacy)

    # ── state ───────────────────────────────────────────────────────

    @property
    def enabled(self) -> bool:
        return bool(runtime_config.get("memory_enabled"))

    def _use_legacy(self) -> bool:
        return self.store is None or self.store.is_empty()

    def sync_index_async(self) -> None:
        """Re-index in the background (startup, after writes). One run at a time;
        a request during a run makes it go once more, so no write is missed."""
        if self.index is None:
            return
        with self._sync_lock:
            if self._sync_thread and self._sync_thread.is_alive():
                self._sync_again = True
                return

        def run():
            while True:
                result = self.index.sync()
                if result.error:
                    print(f"Memory: 向量索引同步未完成，之後會再試：{result.error}")
                elif result.embedded or result.removed:
                    print(f"Memory: 向量索引已更新（新增 {result.embedded}、移除 {result.removed}）")
                with self._sync_lock:
                    if result.error or not self._sync_again:
                        self._sync_again = False
                        return
                    self._sync_again = False

        self._sync_thread = threading.Thread(target=run, name="memory-index-sync", daemon=True)
        self._sync_thread.start()

    # ── reading ─────────────────────────────────────────────────────

    def context(self, query: str) -> MemoryContext:
        """What to put in this turn's system prompt. Never raises."""
        if not self.enabled:
            return MemoryContext()
        try:
            if self._use_legacy():
                text = self.legacy.query(query) if self.legacy is not None and query.strip() else ""
                return MemoryContext(text=f"{LEGACY_TITLE}\n{text}" if text else "", private=bool(text))
            return build_context(self.store, self.index, query)
        except Exception as exc:
            log.warning("memory context failed: %s", exc, exc_info=True)
            print(f"Memory: 讀取記憶失敗：{type(exc).__name__}: {exc}")
            return MemoryContext()

    def recall(self, query: str) -> str:
        """Text for the recall tool ('' = nothing found). Raises on service errors."""
        if self._use_legacy():
            return self.legacy.query(query) if self.legacy is not None else ""
        try:
            return format_recall(self.store, self.index, query)
        except EmbeddingError as exc:
            # Name matches still work without the embedding service.
            found = format_recall(self.store, None, query)
            return found or f"記憶搜尋暫時無法使用（{exc}）"

    # ── writing ─────────────────────────────────────────────────────

    def consolidate(self, turn: Turn, llm) -> Outcome | None:
        """Remember what matters from one exchange (blocking; run it off the
        request path). None when memory is off or unavailable. Never raises."""
        if not self.enabled or self.store is None:
            return None
        with self._write_lock:
            outcome = consolidate(self.store, self.index, llm, turn)
        if outcome.error:
            print(f"Memory: 整理記憶失敗：{outcome.error}")
        elif outcome.changes:
            self.sync_index_async()
        return outcome

    # ── old memory (voice path), until step 6 ───────────────────────

    def query(self, text: str, n_results: int = 3) -> str:
        return self.legacy.query(text, n_results) if self.legacy is not None else ""

    def write_memory(self, *args, **kwargs) -> None:
        if self.legacy is not None:
            self.legacy.write_memory(*args, **kwargs)

    def close(self) -> None:
        if self.store is not None:
            self.store.close()
