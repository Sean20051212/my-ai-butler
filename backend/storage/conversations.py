"""Local storage for chat conversations (SQLite, Python stdlib only).

Each conversation is a titled thread of messages. The chat UI lists
conversations newest-activity first and reloads a thread's messages when it
is opened, so history survives app restarts.

One connection is shared across FastAPI's worker threads and serialised with a
lock: chat traffic is one user at a time, so this stays simple and safe.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_TITLE = "新對話"
MAX_TITLE_LEN = 200
ROLES = ("user", "assistant", "system", "tool")

# Bump when the schema changes and add a step to _MIGRATIONS.
#   1 — phase 1: user / assistant / system messages
#   2 — "tool" role + per-message JSON `meta` (assistant tool_calls, tool_call_id, …)
SCHEMA_VERSION = 2

_CONVERSATIONS_TABLE = """
CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
"""

_MESSAGES_TABLE = """
CREATE TABLE {name} (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id  TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role             TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'tool')),
    content          TEXT NOT NULL,
    meta             TEXT,
    created_at       TEXT NOT NULL
);
"""

_MESSAGES_INDEX = """
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id);
"""


def _migrate_1_to_2(db: sqlite3.Connection) -> None:
    """Rebuild `messages`: SQLite can't alter a CHECK constraint in place.

    Uses execute(), never executescript(): the latter commits first, which
    would break the all-or-nothing migration transaction.
    """
    db.execute(_MESSAGES_TABLE.format(name="messages_v2"))
    db.execute(
        "INSERT INTO messages_v2 (id, conversation_id, role, content, meta, created_at) "
        "SELECT id, conversation_id, role, content, NULL, created_at FROM messages")
    db.execute("DROP TABLE messages")
    db.execute("ALTER TABLE messages_v2 RENAME TO messages")
    db.execute(_MESSAGES_INDEX)


_MIGRATIONS = {1: _migrate_1_to_2}   # from-version → step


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
        self._migrate()
        self._db.execute("PRAGMA foreign_keys = ON")

    def _migrate(self) -> None:
        """Create a fresh schema, or upgrade an older database in place."""
        db = self._db
        version = db.execute("PRAGMA user_version").fetchone()[0]
        has_messages = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'messages'"
        ).fetchone() is not None
        if not has_messages:
            db.executescript(_CONVERSATIONS_TABLE + _MESSAGES_TABLE.format(name="messages")
                             + _MESSAGES_INDEX)
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            db.commit()
            return
        if version == 0:
            version = 1          # phase-1 databases never set user_version
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"conversation database is from a newer version of the app "
                f"(schema {version} > {SCHEMA_VERSION}); refusing to open it")
        if version == SCHEMA_VERSION:
            return
        # Table rebuilds need foreign keys off; one transaction so a failure
        # leaves the old data untouched.
        db.execute("PRAGMA foreign_keys = OFF")
        try:
            db.execute("BEGIN")
            while version < SCHEMA_VERSION:
                _MIGRATIONS[version](db)
                version += 1
            db.execute(f"PRAGMA user_version = {version}")
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise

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

    def add_message(self, conversation_id: str, role: str, content: str,
                    meta: dict | None = None) -> dict:
        """Append a message. *meta* holds structured extras, e.g. an assistant
        message's ``tool_calls`` or a tool result's ``tool_call_id``."""
        if role not in ROLES:
            raise ValueError(f"unknown role: {role!r}")
        meta_json = json.dumps(meta, ensure_ascii=False) if meta else None
        now = _now()
        with self._lock, self._db:
            exists = self._db.execute(
                "SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if not exists:
                raise ConversationNotFound(conversation_id)
            cur = self._db.execute(
                "INSERT INTO messages (conversation_id, role, content, meta, created_at) "
                "VALUES (?, ?, ?, ?, ?)", (conversation_id, role, content, meta_json, now))
            # New activity moves the conversation to the top of the list.
            self._db.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id))
        return {"id": cur.lastrowid, "conversation_id": conversation_id,
                "role": role, "content": content, "meta": meta or None, "created_at": now}

    def update_meta(self, message_id: int, **meta) -> dict | None:
        """Merge keys into a message's meta (e.g. the memory changes of its turn).

        Returns the new meta, or None when the message no longer exists
        (the conversation was deleted meanwhile)."""
        with self._lock, self._db:
            row = self._db.execute("SELECT meta FROM messages WHERE id = ?", (message_id,)).fetchone()
            if row is None:
                return None
            try:
                cur = json.loads(row["meta"]) if row["meta"] else {}
            except (TypeError, ValueError):
                cur = {}
            cur.update(meta)
            self._db.execute("UPDATE messages SET meta = ? WHERE id = ?",
                             (json.dumps(cur, ensure_ascii=False), message_id))
        return cur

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
        return [_row_to_message(r) for r in rows]


def _row_to_message(row: sqlite3.Row) -> dict:
    msg = dict(row)
    try:
        msg["meta"] = json.loads(msg["meta"]) if msg.get("meta") else None
    except (TypeError, ValueError):
        msg["meta"] = None          # a corrupt meta must not hide the message
    return msg
