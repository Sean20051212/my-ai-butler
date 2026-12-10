"""Local storage for chat conversations (SQLite, Python stdlib only).

Each conversation is a titled thread of messages. The chat UI lists
conversations newest-activity first and reloads a thread's messages when it
is opened, so history survives app restarts.

One connection is shared across FastAPI's worker threads and serialised with a
lock: chat traffic is one user at a time, so this stays simple and safe.
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_TITLE = "新對話"
MAX_TITLE_LEN = 200
ROLES = ("user", "assistant", "system")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id  TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role             TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content          TEXT NOT NULL,
    created_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conversation
    ON messages(conversation_id, id);
"""


class ConversationNotFound(KeyError):
    """Raised when an operation targets a conversation id that doesn't exist."""


def _now() -> str:
    # Millisecond precision keeps "most recent first" ordering meaningful.
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def clean_title(title: str | None) -> str:
    """Normalise a user-supplied title; blank becomes the default."""
    title = (title or "").strip()
    return title[:MAX_TITLE_LEN] if title else DEFAULT_TITLE


class ConversationStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(_SCHEMA)
        self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ── conversations ───────────────────────────────────────────────

    def create(self, title: str | None = None) -> dict:
        now = _now()
        conv = {"id": uuid.uuid4().hex, "title": clean_title(title),
                "created_at": now, "updated_at": now}
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO conversations (id, title, created_at, updated_at) "
                "VALUES (:id, :title, :created_at, :updated_at)", conv)
        return conv

    def list(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM conversations ORDER BY updated_at DESC, rowid DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get(self, conversation_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
        return dict(row) if row else None

    def rename(self, conversation_id: str, title: str) -> dict:
        with self._lock, self._db:
            cur = self._db.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (clean_title(title), _now(), conversation_id))
        if cur.rowcount == 0:
            raise ConversationNotFound(conversation_id)
        return self.get(conversation_id)

    def delete(self, conversation_id: str) -> None:
        with self._lock, self._db:
            cur = self._db.execute(
                "DELETE FROM conversations WHERE id = ?", (conversation_id,))
        if cur.rowcount == 0:
            raise ConversationNotFound(conversation_id)

    # ── messages ────────────────────────────────────────────────────

    def add_message(self, conversation_id: str, role: str, content: str) -> dict:
        if role not in ROLES:
            raise ValueError(f"unknown role: {role!r}")
        now = _now()
        with self._lock, self._db:
            exists = self._db.execute(
                "SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if not exists:
                raise ConversationNotFound(conversation_id)
            cur = self._db.execute(
                "INSERT INTO messages (conversation_id, role, content, created_at) "
                "VALUES (?, ?, ?, ?)", (conversation_id, role, content, now))
            # New activity moves the conversation to the top of the list.
            self._db.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id))
        return {"id": cur.lastrowid, "conversation_id": conversation_id,
                "role": role, "content": content, "created_at": now}

    def messages(self, conversation_id: str, limit: int | None = None) -> list[dict]:
        """Messages oldest-first; with *limit*, only the most recent *limit*."""
        if self.get(conversation_id) is None:
            raise ConversationNotFound(conversation_id)
        with self._lock:
            if limit is None:
                rows = self._db.execute(
                    "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id",
                    (conversation_id,)).fetchall()
            else:
                rows = self._db.execute(
                    "SELECT * FROM (SELECT * FROM messages WHERE conversation_id = ? "
                    "ORDER BY id DESC LIMIT ?) ORDER BY id",
                    (conversation_id, max(0, limit))).fetchall()
        return [dict(r) for r in rows]
