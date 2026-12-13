"""scripts/migrate_memory.py: reading the old notes and chats (fake data)."""

import importlib.util
import sys
from pathlib import Path

from backend.storage.conversations import ConversationStore

_spec = importlib.util.spec_from_file_location(
    "migrate_memory", Path(__file__).resolve().parents[1] / "scripts" / "migrate_memory.py")
mig = importlib.util.module_from_spec(_spec)
sys.modules["migrate_memory"] = mig          # dataclasses look their module up here
_spec.loader.exec_module(mig)

NOTE = """
## 09:12 — happy
**你說：** 早安，我今天要交作業三
**芙寧娜：** 早安！加油喔
第二行也是回答
*[trust: 50 | stress: 10 | energy: 80]*

## 10:00
**使用者：** 幫我查天氣
**助理：** 今天晴天

## 11:00 — sad
**你說：** 只有使用者沒有回答
"""


def test_parse_note_handles_both_formats_and_drops_stats():
    entries = mig.parse_note(NOTE)
    assert entries == [
        ("09:12", "早安，我今天要交作業三", "早安！加油喔\n第二行也是回答"),
        ("10:00", "幫我查天氣", "今天晴天"),
    ]


def test_from_notes_dates_each_day(tmp_path):
    (tmp_path / "AI-Butler-Memory").mkdir()
    (tmp_path / "AI-Butler-Memory" / "2026-11-03.md").write_text(NOTE, encoding="utf-8")
    (tmp_path / "AI-Butler-Memory" / "README.md").write_text("x", encoding="utf-8")
    xs = mig.from_notes(str(tmp_path))
    assert [x.key for x in xs] == ["note:2026-11-03:0", "note:2026-11-03:1"]
    assert xs[0].day.isoformat() == "2026-11-03" and xs[0].conversation_id == "notes-2026-11-03"
    assert mig.from_notes("") == []


def test_from_conversations_skips_consolidated_and_flags_tools(tmp_path):
    db = tmp_path / "c.db"
    s = ConversationStore(db)
    c = s.create()
    s.add_message(c["id"], "user", "我住台中")
    s.add_message(c["id"], "assistant", "好")
    s.add_message(c["id"], "user", "幫我讀這個網頁")
    s.add_message(c["id"], "assistant", "", meta={"tool_calls": [{"id": "t1"}]})
    s.add_message(c["id"], "tool", "網頁內容", meta={"tool_call_id": "t1"})
    s.add_message(c["id"], "assistant", "網頁說…")
    s.add_message(c["id"], "user", "新的一輪")
    s.add_message(c["id"], "assistant", "已整理過", meta={"memory": None})
    s.close()
    xs = mig.from_conversations(db)
    assert [(x.user, x.reply, x.untrusted) for x in xs] == [
        ("我住台中", "好", False), ("幫我讀這個網頁", "網頁說…", True)]
