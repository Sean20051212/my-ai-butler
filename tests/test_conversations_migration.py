import sqlite3

import pytest

from backend.chat_turn import to_llm_messages
from backend.storage.conversations import SCHEMA_VERSION, ConversationStore

# The exact phase-1 schema (user_version never set → 0).
_V1_SCHEMA = """
CREATE TABLE conversations (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content TEXT NOT NULL,
    created_at TEXT NOT NULL);
CREATE INDEX idx_messages_conversation ON messages(conversation_id, id);
INSERT INTO conversations VALUES ('c1', '舊對話', '2026-12-11T00:00:00.000+00:00', '2026-12-11T00:00:01.000+00:00');
INSERT INTO messages (conversation_id, role, content, created_at)
    VALUES ('c1', 'user', '你好', '2026-12-11T00:00:00.000+00:00'),
           ('c1', 'assistant', '嗨', '2026-12-11T00:00:01.000+00:00');
"""


def _make_v1(path):
    db = sqlite3.connect(path)
    db.executescript(_V1_SCHEMA)
    db.commit()
    db.close()


def _version(path):
    db = sqlite3.connect(path)
    try:
        return db.execute("PRAGMA user_version").fetchone()[0]
    finally:
        db.close()


# ── schema & migration ──────────────────────────────────────────────

def test_fresh_database_gets_current_version(tmp_path):
    ConversationStore(tmp_path / "c.db").close()
    assert _version(tmp_path / "c.db") == SCHEMA_VERSION


def test_phase1_database_is_migrated_without_losing_data(tmp_path):
    path = tmp_path / "old.db"
    _make_v1(path)

    store = ConversationStore(path)
    msgs = store.messages("c1")
    assert [(m["id"], m["role"], m["content"], m["meta"]) for m in msgs] == [
        (1, "user", "你好", None), (2, "assistant", "嗨", None)]
    assert store.get("c1")["title"] == "舊對話"

    # New capabilities work on the migrated table, ids keep counting up.
    added = store.add_message("c1", "tool", "結果", meta={"tool_call_id": "x"})
    assert added["id"] == 3
    store.delete("c1")                         # cascade still wired after the rebuild
    assert store._db.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
    store.close()
    assert _version(path) == SCHEMA_VERSION


def test_migration_is_idempotent(tmp_path):
    path = tmp_path / "old.db"
    _make_v1(path)
    ConversationStore(path).close()
    store = ConversationStore(path)            # second open: nothing to do
    assert len(store.messages("c1")) == 2
    store.close()


def test_newer_database_is_refused(tmp_path):
    path = tmp_path / "future.db"
    ConversationStore(path).close()
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    db.commit()
    db.close()
    with pytest.raises(RuntimeError):
        ConversationStore(path)


def test_meta_round_trip_and_tool_role(tmp_path):
    store = ConversationStore(tmp_path / "c.db")
    c = store.create()
    calls = [{"id": "t1", "type": "function", "function": {"name": "now", "arguments": "{}"}}]
    store.add_message(c["id"], "assistant", "", meta={"tool_calls": calls})
    store.add_message(c["id"], "tool", "12:00", meta={"tool_call_id": "t1", "name": "now"})
    msgs = store.messages(c["id"])
    assert msgs[0]["meta"] == {"tool_calls": calls}
    assert msgs[1]["role"] == "tool" and msgs[1]["meta"]["tool_call_id"] == "t1"
    store.close()


def test_corrupt_meta_does_not_hide_message(tmp_path):
    store = ConversationStore(tmp_path / "c.db")
    c = store.create()
    store.add_message(c["id"], "user", "hi")
    store._db.execute("UPDATE messages SET meta = '{broken'")
    store._db.commit()
    assert store.messages(c["id"])[0]["meta"] is None
    store.close()


# ── stored history → model messages ─────────────────────────────────

def _call(cid):
    return {"id": cid, "type": "function", "function": {"name": "now", "arguments": "{}"}}


def _m(role, content="", **meta):
    return {"role": role, "content": content, "meta": meta or None}


def test_complete_tool_exchange_is_kept():
    history = [
        _m("user", "幾點？"),
        _m("assistant", "", tool_calls=[_call("a")]),
        _m("tool", "12:00", tool_call_id="a"),
        _m("assistant", "中午十二點"),
    ]
    out = to_llm_messages(history)
    assert out[1] == {"role": "assistant", "content": None, "tool_calls": [_call("a")]}
    assert out[2] == {"role": "tool", "tool_call_id": "a", "content": "12:00"}
    assert out[3] == {"role": "assistant", "content": "中午十二點"}


def test_orphan_tool_results_at_the_cut_are_dropped():
    history = [_m("tool", "12:00", tool_call_id="a"), _m("assistant", "中午十二點")]
    assert to_llm_messages(history) == [{"role": "assistant", "content": "中午十二點"}]


def test_request_without_all_results_is_dropped_but_text_kept():
    history = [
        _m("assistant", "我查一下", tool_calls=[_call("a"), _call("b")]),
        _m("tool", "12:00", tool_call_id="a"),     # "b" never answered (stopped)
        _m("user", "算了"),
    ]
    assert to_llm_messages(history) == [
        {"role": "assistant", "content": "我查一下"}, {"role": "user", "content": "算了"}]
