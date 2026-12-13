"""Layered long-term memory in SQLite (Python stdlib only).

Tables:
- ``entities``  things in the user's life: courses, assignments, people, files…
                ``status`` marks ongoing work (shown every turn) and when it ended.
- ``relations`` typed links between entities (作業三 —屬於→ 資料結構).
- ``facts``     single statements, about an entity or about the user (no entity).
- ``episodes``  one summary per conversation, plus the entities it mentioned.
- ``vector_index`` bookkeeping for the vector index (see ``backend/memory/index.py``).

Facts and relations are never overwritten when they stop being true: they get
``invalid_at`` and stay for history. Only an explicit delete removes them.

Every row records where it came from (``origin``: user / assistant / external,
plus the conversation and message). Profile and preference facts may only come
from the user; secrets are refused outright (``backend/memory/sensitive.py``).

Memory is shared by every persona; ``episodes.persona`` is informational only.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

from backend.memory import sensitive

SCHEMA_VERSION = 2

ORIGINS = ("user", "assistant", "external")
FACT_CATEGORIES = ("profile", "preference", "plan", "event", "knowledge")
# Facts that describe who the user is or what they like: user-sourced only.
USER_ONLY_CATEGORIES = ("profile", "preference")
STATUSES = ("ongoing", "done", "cancelled")
MAX_TEXT = 2000

_SCHEMA = f"""
CREATE TABLE entities (
    id           TEXT PRIMARY KEY,
    kind         TEXT NOT NULL,
    name         TEXT NOT NULL,
    aliases      TEXT NOT NULL DEFAULT '[]',
    summary      TEXT NOT NULL DEFAULT '',
    attrs        TEXT NOT NULL DEFAULT '{{}}',
    status       TEXT CHECK (status IN ('ongoing', 'done', 'cancelled')),
    due_at       TEXT,
    ended_at     TEXT,
    origin       TEXT NOT NULL CHECK (origin IN {ORIGINS}),
    sensitivity  TEXT NOT NULL DEFAULT 'none',
    source_conversation TEXT,
    source_message      INTEGER,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX idx_entities_status ON entities(status);

CREATE TABLE relations (
    id           TEXT PRIMARY KEY,
    src_id       TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    rel          TEXT NOT NULL,
    dst_id       TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    valid_from   TEXT NOT NULL,
    invalid_at   TEXT,
    origin       TEXT NOT NULL CHECK (origin IN {ORIGINS}),
    source_conversation TEXT,
    source_message      INTEGER,
    created_at   TEXT NOT NULL
);
CREATE INDEX idx_relations_src ON relations(src_id);
CREATE INDEX idx_relations_dst ON relations(dst_id);

CREATE TABLE facts (
    id           TEXT PRIMARY KEY,
    entity_id    TEXT REFERENCES entities(id) ON DELETE CASCADE,
    category     TEXT NOT NULL CHECK (category IN {FACT_CATEGORIES}),
    content      TEXT NOT NULL,
    valid_from   TEXT NOT NULL,
    invalid_at   TEXT,
    origin       TEXT NOT NULL CHECK (origin IN {ORIGINS}),
    sensitivity  TEXT NOT NULL DEFAULT 'none',
    source_conversation TEXT,
    source_message      INTEGER,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX idx_facts_entity ON facts(entity_id);

CREATE TABLE episodes (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT,
    persona         TEXT,
    summary         TEXT NOT NULL,
    sensitivity     TEXT NOT NULL DEFAULT 'none',
    origin          TEXT NOT NULL DEFAULT 'assistant' CHECK (origin IN ('assistant', 'external')),
    started_at      TEXT NOT NULL,
    ended_at        TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
CREATE INDEX idx_episodes_conversation ON episodes(conversation_id);

CREATE TABLE episode_entities (
    episode_id  TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    entity_id   TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    PRIMARY KEY (episode_id, entity_id)
);

CREATE TABLE vector_index (
    collection  TEXT NOT NULL,
    doc_id      TEXT NOT NULL,
    text_hash   TEXT NOT NULL,
    PRIMARY KEY (collection, doc_id)
);
"""


class MemoryNotFound(KeyError):
    """No memory row with that id."""


class SecretRefused(ValueError):
    """The text contains a password, key or similar; it must not be stored."""

    def __init__(self, labels: list[str]) -> None:
        self.labels = labels
        super().__init__(f"內容包含{'、'.join(labels)}，不會寫進記憶")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _id() -> str:
    return uuid.uuid4().hex


def _clean(text: str, field: str, *, allow_empty: bool = False) -> str:
    text = (text or "").strip()
    if not text and not allow_empty:
        raise ValueError(f"{field} 不能是空的")
    if len(text) > MAX_TEXT:
        raise ValueError(f"{field} 太長（上限 {MAX_TEXT} 字）")
    return text


def _iso(value: str | None, field: str) -> str | None:
    """Accept an ISO date or datetime string (or None); reject anything else."""
    if value is None:
        return None
    value = str(value).strip()
    try:
        datetime.fromisoformat(value) if "T" in value or " " in value else date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field} 不是有效的日期時間：{value}") from None
    return value


def _check_origin(origin: str) -> None:
    if origin not in ORIGINS:
        raise ValueError(f"未知的來源：{origin}")


def _check_episode_origin(origin: str) -> None:
    if origin not in ("assistant", "external"):
        raise ValueError(f"對話摘要的來源只能是 assistant 或 external：{origin}")


def _guard(*texts: str, tag: str | None = None) -> str:
    """Refuse secrets; return the row's sensitivity (rules + model tag)."""
    findings = [f for t in texts for f in sensitive.scan(t)]
    secrets = [f for f in findings if f.level == "secret"]
    if secrets:
        raise SecretRefused(sensitive.labels(secrets))
    if tag is not None and tag not in sensitive.LEVELS[:-1]:
        raise ValueError(f"未知的敏感等級：{tag}")
    return sensitive.max_level(tag, *(f.level for f in findings))


def _row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for key in ("aliases", "attrs"):
        if key in d:
            d[key] = json.loads(d[key])
    return d


class MemoryStore:
    """Thread-safe access to ``memory.db``. One connection, one lock (single user)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._depth = 0  # transaction nesting; only touched while holding _lock
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._migrate()

    def _migrate(self) -> None:
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"memory database is from a newer version of the app "
                f"(schema {version} > {SCHEMA_VERSION}); refusing to open it")
        if version == 0:
            with self.transaction():
                for stmt in _SCHEMA.split(";"):
                    if stmt.strip():
                        self._db.execute(stmt)
                self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            return
        if version < 2:
            # v2: episodes record whether the conversation read outside content.
            with self.transaction():
                self._db.execute(
                    "ALTER TABLE episodes ADD COLUMN origin TEXT NOT NULL DEFAULT 'assistant'"
                    " CHECK (origin IN ('assistant', 'external'))")
                self._db.execute("PRAGMA user_version = 2")

    @contextmanager
    def transaction(self):
        """Group writes so they all apply or none do. Nests; other threads wait."""
        with self._lock:
            if self._depth:
                self._depth += 1
                try:
                    yield self._db
                finally:
                    self._depth -= 1
                return
            self._db.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield self._db
            except BaseException:
                self._depth = 0
                self._db.execute("ROLLBACK")
                raise
            self._depth = 0
            self._db.execute("COMMIT")

    def _read(self, sql: str, args=()) -> list[dict]:
        with self._lock:
            return [_row(r) for r in self._db.execute(sql, args).fetchall()]

    def _one(self, sql: str, args=()) -> dict | None:
        rows = self._read(sql, args)
        return rows[0] if rows else None

    def _write(self, sql: str, args=()) -> int:
        with self.transaction() as db:
            return db.execute(sql, args).rowcount

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ── entities ────────────────────────────────────────────────────

    def add_entity(
        self,
        kind: str,
        name: str,
        *,
        origin: str,
        aliases: list[str] | tuple = (),
        summary: str = "",
        attrs: dict | None = None,
        status: str | None = None,
        due_at: str | None = None,
        sensitivity: str | None = None,
        source_conversation: str | None = None,
        source_message: int | None = None,
    ) -> dict:
        _check_origin(origin)
        kind, name = _clean(kind, "類型"), _clean(name, "名稱")
        summary = _clean(summary, "摘要", allow_empty=True)
        aliases = [a for a in (_clean(a, "別名", allow_empty=True) for a in aliases) if a and a != name]
        self._check_status(status)
        due_at = _iso(due_at, "期限")
        level = _guard(name, summary, *aliases, tag=sensitivity)
        ts, eid = now(), _id()
        self._write(
            "INSERT INTO entities (id, kind, name, aliases, summary, attrs, status, due_at, origin,"
            " sensitivity, source_conversation, source_message, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (eid, kind, name, json.dumps(aliases, ensure_ascii=False), summary,
             json.dumps(attrs or {}, ensure_ascii=False), status, due_at, origin, level,
             source_conversation, source_message, ts, ts))
        return self.entity(eid)

    def entity(self, entity_id: str) -> dict:
        row = self._one("SELECT * FROM entities WHERE id = ?", (entity_id,))
        if row is None:
            raise MemoryNotFound(entity_id)
        return row

    def entities(self, *, kind: str | None = None) -> list[dict]:
        if kind:
            return self._read("SELECT * FROM entities WHERE kind = ? ORDER BY name", (kind,))
        return self._read("SELECT * FROM entities ORDER BY kind, name")

    def update_entity(self, entity_id: str, **fields) -> dict:
        """Change name / aliases / summary / attrs / due_at / kind / sensitivity."""
        allowed = {"kind", "name", "aliases", "summary", "attrs", "due_at", "sensitivity"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"不能修改的欄位：{', '.join(sorted(unknown))}")
        with self.transaction():
            cur = self.entity(entity_id)
            new = {**cur, **fields}
            new["kind"], new["name"] = _clean(new["kind"], "類型"), _clean(new["name"], "名稱")
            new["summary"] = _clean(new["summary"], "摘要", allow_empty=True)
            new["due_at"] = _iso(new["due_at"], "期限")
            new["aliases"] = [a.strip() for a in new["aliases"] if a.strip() and a.strip() != new["name"]]
            tag = fields.get("sensitivity", "sensitive" if cur["sensitivity"] == "sensitive" else None)
            level = _guard(new["name"], new["summary"], *new["aliases"], tag=tag)
            self._write(
                "UPDATE entities SET kind=?, name=?, aliases=?, summary=?, attrs=?, due_at=?,"
                " sensitivity=?, updated_at=? WHERE id=?",
                (new["kind"], new["name"], json.dumps(new["aliases"], ensure_ascii=False), new["summary"],
                 json.dumps(new["attrs"] or {}, ensure_ascii=False), new["due_at"], level, now(), entity_id))
        return self.entity(entity_id)

    def set_status(self, entity_id: str, status: str | None) -> dict:
        """Mark ongoing / done / cancelled (None = not a task). Ending stamps ``ended_at``."""
        self._check_status(status)
        ended = now() if status in ("done", "cancelled") else None
        if not self._write("UPDATE entities SET status=?, ended_at=?, updated_at=? WHERE id=?",
                           (status, ended, now(), entity_id)):
            raise MemoryNotFound(entity_id)
        return self.entity(entity_id)

    def ongoing(self) -> list[dict]:
        """Ongoing items, soonest deadline first (no deadline last)."""
        return self._read(
            "SELECT * FROM entities WHERE status = 'ongoing'"
            " ORDER BY due_at IS NULL, due_at, updated_at DESC")

    def find_entities(self, name: str) -> list[dict]:
        """Entities whose name or an alias equals ``name`` (case-insensitive)."""
        key = name.strip().casefold()
        return [e for e in self.entities()
                if e["name"].casefold() == key or key in (a.casefold() for a in e["aliases"])]

    def mentioned_entities(self, text: str, *, min_len: int = 2) -> list[dict]:
        """Entities whose name or alias appears in ``text`` (longest names win)."""
        hay = text.casefold()
        hits = []
        for e in self.entities():
            names = [e["name"], *e["aliases"]]
            if any(len(n) >= min_len and n.casefold() in hay for n in names):
                hits.append(e)
        return hits

    def delete_entity(self, entity_id: str) -> None:
        """Delete for real, with its facts, relations and episode links."""
        if not self._write("DELETE FROM entities WHERE id = ?", (entity_id,)):
            raise MemoryNotFound(entity_id)

    @staticmethod
    def _check_status(status: str | None) -> None:
        if status is not None and status not in STATUSES:
            raise ValueError(f"未知的狀態：{status}")

    # ── relations ───────────────────────────────────────────────────

    def add_relation(self, src_id: str, rel: str, dst_id: str, *, origin: str,
                     source_conversation: str | None = None, source_message: int | None = None) -> dict:
        _check_origin(origin)
        rel = _clean(rel, "關係")
        if src_id == dst_id:
            raise ValueError("事物不能和自己建立關係")
        with self.transaction():
            self.entity(src_id), self.entity(dst_id)
            existing = self._one(
                "SELECT * FROM relations WHERE src_id=? AND rel=? AND dst_id=? AND invalid_at IS NULL",
                (src_id, rel, dst_id))
            if existing:
                return existing
            rid, ts = _id(), now()
            self._write(
                "INSERT INTO relations (id, src_id, rel, dst_id, valid_from, origin,"
                " source_conversation, source_message, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (rid, src_id, rel, dst_id, ts, origin, source_conversation, source_message, ts))
        return self._one("SELECT * FROM relations WHERE id = ?", (rid,))

    def relations(self, entity_id: str, *, include_invalid: bool = False) -> list[dict]:
        """Relations touching the entity, with the other side's name."""
        valid = "" if include_invalid else " AND r.invalid_at IS NULL"
        return self._read(
            "SELECT r.*, s.name AS src_name, d.name AS dst_name FROM relations r"
            " JOIN entities s ON s.id = r.src_id JOIN entities d ON d.id = r.dst_id"
            f" WHERE (r.src_id = ? OR r.dst_id = ?){valid} ORDER BY r.created_at",
            (entity_id, entity_id))

    def neighbours(self, entity_id: str) -> list[dict]:
        """Entities directly linked to this one by a valid relation."""
        return self._read(
            "SELECT DISTINCT e.* FROM relations r JOIN entities e"
            " ON e.id = CASE WHEN r.src_id = ? THEN r.dst_id ELSE r.src_id END"
            " WHERE (r.src_id = ? OR r.dst_id = ?) AND r.invalid_at IS NULL ORDER BY e.name",
            (entity_id, entity_id, entity_id))

    def invalidate_relation(self, relation_id: str, at: str | None = None) -> None:
        if not self._write("UPDATE relations SET invalid_at = ? WHERE id = ? AND invalid_at IS NULL",
                           (_iso(at, "失效時間") or now(), relation_id)):
            if not self._one("SELECT 1 AS x FROM relations WHERE id = ?", (relation_id,)):
                raise MemoryNotFound(relation_id)

    def delete_relation(self, relation_id: str) -> None:
        if not self._write("DELETE FROM relations WHERE id = ?", (relation_id,)):
            raise MemoryNotFound(relation_id)

    # ── facts ───────────────────────────────────────────────────────

    def add_fact(
        self,
        content: str,
        category: str,
        *,
        origin: str,
        entity_id: str | None = None,
        sensitivity: str | None = None,
        valid_from: str | None = None,
        source_conversation: str | None = None,
        source_message: int | None = None,
    ) -> dict:
        _check_origin(origin)
        self._check_category(category, origin)
        content = _clean(content, "內容")
        valid_from = _iso(valid_from, "成立時間")
        level = _guard(content, tag=sensitivity)
        fid, ts = _id(), now()
        with self.transaction():
            if entity_id is not None:
                self.entity(entity_id)
            self._write(
                "INSERT INTO facts (id, entity_id, category, content, valid_from, origin, sensitivity,"
                " source_conversation, source_message, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (fid, entity_id, category, content, valid_from or ts, origin, level,
                 source_conversation, source_message, ts, ts))
        return self.fact(fid)

    def fact(self, fact_id: str) -> dict:
        row = self._one("SELECT * FROM facts WHERE id = ?", (fact_id,))
        if row is None:
            raise MemoryNotFound(fact_id)
        return row

    def facts(self, *, entity_id: str | None = None, about_user: bool = False,
              category: str | None = None, include_invalid: bool = False) -> list[dict]:
        where, args = [], []
        if about_user:
            where.append("entity_id IS NULL")
        elif entity_id is not None:
            where.append("entity_id = ?")
            args.append(entity_id)
        if category:
            where.append("category = ?")
            args.append(category)
        if not include_invalid:
            where.append("invalid_at IS NULL")
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        return self._read(f"SELECT * FROM facts{clause} ORDER BY valid_from, created_at", args)

    def update_fact(self, fact_id: str, *, content: str | None = None, category: str | None = None,
                    sensitivity: str | None = None) -> dict:
        """User edits from the memory page (content / category / sensitivity tag)."""
        with self.transaction():
            cur = self.fact(fact_id)
            content = _clean(content if content is not None else cur["content"], "內容")
            category = category or cur["category"]
            self._check_category(category, cur["origin"])
            tag = sensitivity if sensitivity is not None else (
                "sensitive" if cur["sensitivity"] == "sensitive" else None)
            level = _guard(content, tag=tag)
            self._write("UPDATE facts SET content=?, category=?, sensitivity=?, updated_at=? WHERE id=?",
                        (content, category, level, now(), fact_id))
        return self.fact(fact_id)

    def invalidate_fact(self, fact_id: str, at: str | None = None) -> dict:
        """The fact stopped being true; keep it for history."""
        with self.transaction():
            self.fact(fact_id)
            self._write("UPDATE facts SET invalid_at = COALESCE(invalid_at, ?), updated_at = ? WHERE id = ?",
                        (_iso(at, "失效時間") or now(), now(), fact_id))
        return self.fact(fact_id)

    def delete_fact(self, fact_id: str) -> None:
        if not self._write("DELETE FROM facts WHERE id = ?", (fact_id,)):
            raise MemoryNotFound(fact_id)

    @staticmethod
    def _check_category(category: str, origin: str) -> None:
        if category not in FACT_CATEGORIES:
            raise ValueError(f"未知的類別：{category}")
        if category in USER_ONLY_CATEGORIES and origin != "user":
            raise ValueError("基本資料和偏好只能來自使用者自己說的話")

    # ── episodes ────────────────────────────────────────────────────

    def add_episode(self, summary: str, *, conversation_id: str | None = None,
                    persona: str | None = None, entity_ids: list[str] | tuple = (),
                    started_at: str | None = None, ended_at: str | None = None,
                    sensitivity: str | None = None, origin: str = "assistant") -> dict:
        """A conversation summary. ``origin='external'`` when the conversation
        read outside content (web pages, mail, files): the summary may then
        carry text a stranger wrote."""
        _check_episode_origin(origin)
        summary = _clean(summary, "摘要")
        started_at, ended_at = _iso(started_at, "開始時間"), _iso(ended_at, "結束時間")
        level = _guard(summary, tag=sensitivity)
        eid, ts = _id(), now()
        with self.transaction() as db:
            db.execute(
                "INSERT INTO episodes (id, conversation_id, persona, summary, sensitivity, origin,"
                " started_at, ended_at, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (eid, conversation_id, persona, summary, level, origin, started_at or ts, ended_at or ts, ts))
            for ent in dict.fromkeys(entity_ids):
                self.entity(ent)
                db.execute("INSERT INTO episode_entities (episode_id, entity_id) VALUES (?, ?)", (eid, ent))
        return self.episode(eid)

    def episode(self, episode_id: str) -> dict:
        row = self._one("SELECT * FROM episodes WHERE id = ?", (episode_id,))
        if row is None:
            raise MemoryNotFound(episode_id)
        row["entity_ids"] = [r["entity_id"] for r in self._read(
            "SELECT entity_id FROM episode_entities WHERE episode_id = ?", (episode_id,))]
        return row

    def episodes(self, *, entity_id: str | None = None, limit: int = 50) -> list[dict]:
        if entity_id:
            return self._read(
                "SELECT e.* FROM episodes e JOIN episode_entities x ON x.episode_id = e.id"
                " WHERE x.entity_id = ? ORDER BY e.ended_at DESC LIMIT ?", (entity_id, limit))
        return self._read("SELECT * FROM episodes ORDER BY ended_at DESC LIMIT ?", (limit,))

    def conversation_episode(self, conversation_id: str) -> dict | None:
        """The (latest) episode written for a conversation, if any."""
        row = self._one("SELECT id FROM episodes WHERE conversation_id = ? ORDER BY ended_at DESC LIMIT 1",
                        (conversation_id,))
        return self.episode(row["id"]) if row else None

    def update_episode(self, episode_id: str, *, summary: str | None = None,
                       entity_ids: list[str] | tuple = (), ended_at: str | None = None,
                       sensitivity: str | None = None, origin: str | None = None) -> dict:
        """Revise a conversation's summary as it goes on; links are only added.

        Once a conversation has read outside content its summary stays
        ``external`` (a later clean turn can't launder it)."""
        with self.transaction() as db:
            cur = self.episode(episode_id)
            if origin is not None:
                _check_episode_origin(origin)
            origin = "external" if "external" in (origin, cur["origin"]) else "assistant"
            summary = _clean(summary if summary is not None else cur["summary"], "摘要")
            tag = sensitivity if sensitivity is not None else (
                "sensitive" if cur["sensitivity"] == "sensitive" else None)
            level = _guard(summary, tag=tag)
            db.execute("UPDATE episodes SET summary=?, sensitivity=?, origin=?, ended_at=? WHERE id=?",
                       (summary, level, origin, _iso(ended_at, "結束時間") or cur["ended_at"], episode_id))
            for ent in dict.fromkeys(entity_ids):
                if ent in cur["entity_ids"]:
                    continue
                self.entity(ent)
                db.execute("INSERT INTO episode_entities (episode_id, entity_id) VALUES (?, ?)",
                           (episode_id, ent))
        return self.episode(episode_id)

    def delete_episode(self, episode_id: str) -> None:
        if not self._write("DELETE FROM episodes WHERE id = ?", (episode_id,)):
            raise MemoryNotFound(episode_id)

    # ── whole store ─────────────────────────────────────────────────

    def is_empty(self) -> bool:
        with self._lock:
            return not any(self._db.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone()
                           for t in ("entities", "facts", "episodes"))

    def export(self) -> dict:
        """Everything, for the user's "export" button (vector bookkeeping excluded)."""
        with self._lock:
            return {
                "schema": SCHEMA_VERSION,
                "exported_at": now(),
                "entities": self.entities(),
                "relations": self._read("SELECT * FROM relations ORDER BY created_at"),
                "facts": self._read("SELECT * FROM facts ORDER BY created_at"),
                "episodes": [self.episode(e["id"]) for e in
                             self._read("SELECT id FROM episodes ORDER BY ended_at")],
            }

    def clear(self) -> None:
        """Forget everything."""
        with self.transaction() as db:
            for table in ("episode_entities", "episodes", "facts", "relations", "entities", "vector_index"):
                db.execute(f"DELETE FROM {table}")

    # ── vector index support ────────────────────────────────────────

    def index_documents(self) -> list[tuple[str, str, dict]]:
        """(doc_id, text, metadata) for every row the vector index should hold.

        Fact text is prefixed with its entity's name so "週五截止" is findable
        as "作業三：週五截止". Invalid facts stay indexed (history questions)
        but are marked ``valid=0``.
        """
        docs: list[tuple[str, str, dict]] = []
        with self._lock:
            entities = self.entities()
            facts = self._read("SELECT * FROM facts")
            episodes = self._read("SELECT * FROM episodes")
        names = {e["id"]: e["name"] for e in entities}
        for e in entities:
            text = e["name"]
            if e["aliases"]:
                text += f"（{'、'.join(e['aliases'])}）"
            if e["summary"]:
                text += f"：{e['summary']}"
            docs.append((f"entity:{e['id']}", text, {"kind": "entity", "valid": 1, "origin": e["origin"]}))
        for f in facts:
            prefix = f"{names[f['entity_id']]}：" if f["entity_id"] else ""
            docs.append((f"fact:{f['id']}", prefix + f["content"],
                         {"kind": "fact", "valid": 0 if f["invalid_at"] else 1, "origin": f["origin"]}))
        for ep in episodes:
            docs.append((f"episode:{ep['id']}", ep["summary"],
                         {"kind": "episode", "valid": 1, "origin": ep["origin"]}))
        return docs

    def index_state(self, collection: str) -> dict[str, str]:
        rows = self._read("SELECT doc_id, text_hash FROM vector_index WHERE collection = ?", (collection,))
        return {r["doc_id"]: r["text_hash"] for r in rows}

    def set_index_state(self, collection: str, upserted: dict[str, str], removed: list[str]) -> None:
        with self.transaction() as db:
            db.executemany(
                "INSERT INTO vector_index (collection, doc_id, text_hash) VALUES (?,?,?)"
                " ON CONFLICT(collection, doc_id) DO UPDATE SET text_hash = excluded.text_hash",
                [(collection, d, h) for d, h in upserted.items()])
            db.executemany("DELETE FROM vector_index WHERE collection = ? AND doc_id = ?",
                           [(collection, d) for d in removed])

    def resolve(self, doc_id: str) -> dict | None:
        """The row behind an index doc id, or None if it was deleted since."""
        kind, _, rid = doc_id.partition(":")
        getter = {"entity": self.entity, "fact": self.fact, "episode": self.episode}.get(kind)
        if getter is None:
            return None
        try:
            return {"kind": kind, **getter(rid)}
        except MemoryNotFound:
            return None

