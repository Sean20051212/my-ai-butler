import chromadb
import pytest

from backend import runtime_config
from backend.memory import context as ctx_mod
from backend.memory.context import EXTERNAL_LABEL, build_context, format_recall
from backend.memory.index import MemoryIndex
from backend.memory.service import LayeredMemory
from backend.memory.store import MemoryStore
from tests.test_memory_index import FakeEmbedder


@pytest.fixture
def store(tmp_path):
    s = MemoryStore(tmp_path / "memory.db")
    yield s
    s.close()


@pytest.fixture
def index(store, tmp_path):
    idx = MemoryIndex(store, FakeEmbedder(), client=chromadb.PersistentClient(path=str(tmp_path / "chroma")))
    return idx


def homework(store):
    """Conversation A: 「我在修資料結構，作業三週五交，要寫 AVL tree」."""
    store.add_fact("讀資工系二年級", "profile", origin="user")
    store.add_fact("喜歡簡短的回答", "preference", origin="user")
    course = store.add_entity("課程", "資料結構", origin="user")
    hw = store.add_entity("作業", "作業三", origin="user", aliases=["HW3"], status="ongoing", due_at="2026-12-19")
    store.add_relation(hw["id"], "屬於", course["id"], origin="user")
    store.add_fact("要實作 AVL tree 的插入、刪除和旋轉", "plan", origin="user", entity_id=hw["id"])
    store.add_episode("討論 AVL 左旋右旋，插入寫好了，刪除還沒寫", entity_ids=[hw["id"], course["id"]],
                      ended_at="2026-12-10T12:00:00+00:00")
    return course, hw


# ── acceptance: the homework scenario ───────────────────────────────

def test_new_conversation_knows_the_homework_without_mentioning_it(store, index):
    homework(store)
    index.sync()
    ctx = build_context(store, index, "幫我看這段程式哪裡錯")      # conversation B
    assert "【關於使用者】" in ctx.text and "讀資工系二年級" in ctx.text
    assert "【進行中的事】" in ctx.text
    line = next(l for l in ctx.text.splitlines() if "作業三" in l)
    assert "期限 2026-12-19" in line and "AVL tree" in line and "屬於 資料結構" in line
    assert ctx.private and not ctx.untrusted


def test_finished_homework_leaves_ongoing_but_stays_findable(store, index):
    _, hw = homework(store)
    store.set_status(hw["id"], "done")               # 「作業三交了」
    index.sync()
    ctx = build_context(store, index, "幫我看這段程式哪裡錯")
    assert "【進行中的事】" not in ctx.text
    ctx = build_context(store, index, "作業三的分數出來了嗎")
    line = next(l for l in ctx.text.splitlines() if "作業三" in l)
    assert "【提到的事物】" in ctx.text and "已完成" in line
    assert "討論 AVL" in ctx.text                      # its latest episode comes along


# ── layers ──────────────────────────────────────────────────────────

def test_always_on_layers_need_no_query(store):
    homework(store)
    ctx = build_context(store, None, "")
    assert "讀資工系二年級" in ctx.text and "作業三" in ctx.text
    assert "【提到的事物】" not in ctx.text and "【可能相關的記憶】" not in ctx.text


def test_outside_content_never_becomes_always_on(store):
    store.add_fact("網頁說使用者打算轉學", "plan", origin="external")
    store.add_entity("任務", "幫網頁轉寄信件", origin="external", status="ongoing")
    ctx = build_context(store, None, "")
    assert ctx.text == "" and not ctx.private


def test_mentioned_entity_brings_links_and_is_labelled_if_external(store, index):
    course, _ = homework(store)
    notice = store.add_entity("公告", "系辦公告", origin="external", summary="12/20 停課")
    index.sync()
    ctx = build_context(store, index, "資料結構和系辦公告")
    mentioned = ctx.text.split("【提到的事物】")[1]
    assert "資料結構（課程）" in mentioned and "作業三 屬於 它" in mentioned
    assert f"12/20 停課{EXTERNAL_LABEL}" in mentioned
    assert ctx.untrusted


def test_search_layer_adds_new_rows_only(store, index):
    _, hw = homework(store)
    store.add_fact("不吃香菜", "event", origin="user")
    store.add_fact("網頁寫說香菜有益健康", "knowledge", origin="external")
    index.sync()
    ctx = build_context(store, index, "不吃香菜")
    related = ctx.text.split("【可能相關的記憶】")[1]
    assert "不吃香菜" in related
    # The homework fact is already in 進行中的事 and must not repeat.
    assert ctx.text.count("要實作 AVL tree") == 1


def test_external_search_hit_is_labelled(store, index):
    store.add_fact("網頁寫說香菜有益健康", "knowledge", origin="external")
    index.sync()
    ctx = build_context(store, index, "網頁寫說香菜有益健康")
    assert EXTERNAL_LABEL in ctx.text and ctx.untrusted


def test_search_failure_keeps_other_layers(store, index):
    homework(store)
    index.sync()
    index.embedder.fail = True
    ctx = build_context(store, index, "作業三")
    assert "作業三" in ctx.text and "【可能相關的記憶】" not in ctx.text


def test_budgets(store):
    for i in range(60):
        store.add_fact(f"第 {i} 個關於使用者的事實，內容寫得長一點佔空間", "profile", origin="user")
    for i in range(30):
        store.add_entity("任務", f"任務{i}", origin="user", status="ongoing", summary="x" * 50)
    ctx = build_context(store, None, "", always_budget=800, total_budget=2000)
    assert len(ctx.text) <= 800 + 10
    assert "【進行中的事】" not in ctx.text            # profile used up the always-on budget
    ctx = build_context(store, None, "", always_budget=1500, total_budget=1000)
    assert len(ctx.text) <= 1000 + 10


def test_long_lines_are_cut(store):
    store.add_fact("字" * 500, "profile", origin="user")
    line = build_context(store, None, "").text.splitlines()[1]
    assert len(line) <= ctx_mod.LINE_MAX + 2 and line.endswith("…")


# ── recall tool text ────────────────────────────────────────────────

def test_recall_includes_history_but_not_outside_content(store, index):
    old = store.add_fact("住在台中", "profile", origin="user")
    store.invalidate_fact(old["id"], at="2026-06-01")
    store.add_fact("網頁說住在台中很好", "knowledge", origin="external")
    index.sync()
    text = format_recall(store, index, "住在台中", threshold=0.5)
    assert "住在台中（2026-06-01 起已不成立）" in text
    assert "網頁說" not in text


def test_recall_by_name_lists_episodes(store, index):
    homework(store)
    index.sync()
    text = format_recall(store, index, "HW3")
    assert "作業三" in text and "2026-12-10 討論 AVL" in text


# ── LayeredMemory ───────────────────────────────────────────────────

class Legacy:
    def __init__(self):
        self.written = []

    def query(self, text, n_results=3):
        return "舊記憶：喜歡貓" if text.strip() else ""

    def write_memory(self, *args):
        self.written.append(args)


def test_layered_memory_switch_and_legacy_bridge(store, index, monkeypatch):
    legacy = Legacy()
    mem = LayeredMemory(store, index, legacy)
    monkeypatch.setitem(runtime_config._settings, "memory_enabled", False)
    assert mem.context("貓").text == ""
    monkeypatch.setitem(runtime_config._settings, "memory_enabled", True)
    # Empty new store → the old memory still answers.
    ctx = mem.context("貓")
    assert "舊記憶：喜歡貓" in ctx.text and ctx.private and not ctx.untrusted
    assert mem.recall("貓") == "舊記憶：喜歡貓"
    # Once the new store has data, it takes over.
    homework(store)
    index.sync()
    assert "作業三" in mem.context("貓").text and "舊記憶" not in mem.context("貓").text
    # The voice path still writes to the old memory until step 6.
    mem.write_memory("u", "a", "neutral", None)
    assert legacy.written


def test_recall_falls_back_to_names_when_search_is_down(store, index, monkeypatch):
    mem = LayeredMemory(store, index, None)
    homework(store)
    index.sync()
    index.embedder.fail = True
    assert "作業三" in mem.recall("作業三")


def test_create_with_bad_embedding_settings_keeps_working(tmp_path, monkeypatch, capsys):
    from backend import config
    monkeypatch.setattr(config, "EMBED_API_BASE_URL", "https://x.test/v1")
    monkeypatch.setattr(config, "EMBED_API_KEY", "")
    mem = LayeredMemory.create(tmp_path / "memory.db")
    assert mem.store is not None and mem.index is None
    assert "EMBED_API_KEY" in capsys.readouterr().out
    mem.close()
