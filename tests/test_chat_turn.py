import asyncio
import json

import pytest
from fastapi.testclient import TestClient

import backend.conversation as convo_mod
from backend import runtime_config
from backend.app import app
from backend.chat_turn import stream_reply
from backend.models.character import CharacterState
from backend.storage.conversations import DEFAULT_TITLE, ConversationStore


class FakeLLM:
    """Streams fixed tokens; records the messages it was given."""

    def __init__(self, tokens, fail_after=None):
        self.tokens = tokens
        self.fail_after = fail_after
        self.seen = None

    async def chat_stream(self, messages):
        self.seen = messages
        for i, t in enumerate(self.tokens):
            if self.fail_after is not None and i == self.fail_after:
                raise RuntimeError("model exploded")
            await asyncio.sleep(0)
            yield t


@pytest.fixture
def store(tmp_path):
    s = ConversationStore(tmp_path / "c.db")
    yield s
    s.close()


@pytest.fixture
def roleplay(monkeypatch):
    def _set(on: bool):
        monkeypatch.setitem(runtime_config._settings, "roleplay_enabled", on)
    _set(False)
    return _set


async def _collect(gen):
    return [e async for e in gen]


def _sse_events(resp) -> list[dict]:
    return [json.loads(line[len("data: "):]) for line in resp.iter_lines()
            if line.startswith("data: ")]


# ── generator ───────────────────────────────────────────────────────

def test_stream_saves_both_messages_and_auto_titles(store, roleplay, monkeypatch):
    llm = FakeLLM(["你好", "，", "有什麼事？"])
    monkeypatch.setattr(convo_mod, "llm_provider", llm)
    c = store.create()

    events = asyncio.run(_collect(stream_reply(store, c["id"], "幫我想晚餐", CharacterState(), None)))

    assert [e["type"] for e in events] == ["user_message", "token", "token", "token", "done"]
    assert events[-1]["message"]["content"] == "你好，有什麼事？"
    assert [(m["role"], m["content"]) for m in store.messages(c["id"])] == [
        ("user", "幫我想晚餐"), ("assistant", "你好，有什麼事？")]
    assert store.get(c["id"])["title"] == "幫我想晚餐"


def test_custom_title_is_kept(store, roleplay, monkeypatch):
    monkeypatch.setattr(convo_mod, "llm_provider", FakeLLM(["ok"]))
    c = store.create("我的標題")
    asyncio.run(_collect(stream_reply(store, c["id"], "hi", CharacterState(), None)))
    assert store.get(c["id"])["title"] == "我的標題"


def test_assistant_mode_prompt_and_history(store, roleplay, monkeypatch):
    llm = FakeLLM(["ok"])
    monkeypatch.setattr(convo_mod, "llm_provider", llm)
    c = store.create()
    store.add_message(c["id"], "user", "前一句")
    store.add_message(c["id"], "assistant", "前一個回答")

    asyncio.run(_collect(stream_reply(store, c["id"], "現在這句", CharacterState(), None)))

    assert llm.seen[0]["role"] == "system"
    assert "my-ai-butler" in llm.seen[0]["content"]
    assert "芙寧娜" not in llm.seen[0]["content"]
    assert [m["content"] for m in llm.seen[1:]] == ["前一句", "前一個回答", "現在這句"]


def test_roleplay_mode_emits_emotion_and_strips_tag(store, roleplay, monkeypatch):
    roleplay(True)
    llm = FakeLLM(["[hap", "py]", "嗨嗨"])
    monkeypatch.setattr(convo_mod, "llm_provider", llm)
    c = store.create()

    events = asyncio.run(_collect(stream_reply(store, c["id"], "嗨", CharacterState(), None)))

    assert "芙寧娜" in llm.seen[0]["content"]
    assert [e["type"] for e in events] == ["user_message", "emotion", "token", "done"]
    assert events[1]["emotion"] == "happy"
    assert events[-1]["message"]["content"] == "嗨嗨"


def test_stop_midway_keeps_partial_reply(store, roleplay, monkeypatch):
    monkeypatch.setattr(convo_mod, "llm_provider", FakeLLM(["一", "二", "三", "四"]))
    c = store.create()

    async def consume_two_tokens():
        gen = stream_reply(store, c["id"], "數數", CharacterState(), None)
        seen = 0
        async for e in gen:
            if e["type"] == "token":
                seen += 1
                if seen == 2:
                    break
        await gen.aclose()

    asyncio.run(consume_two_tokens())
    msgs = store.messages(c["id"])
    assert [(m["role"], m["content"]) for m in msgs] == [("user", "數數"), ("assistant", "一二")]


def test_model_error_reports_and_keeps_partial(store, roleplay, monkeypatch):
    monkeypatch.setattr(convo_mod, "llm_provider", FakeLLM(["前半", "後半"], fail_after=1))
    c = store.create()

    events = asyncio.run(_collect(stream_reply(store, c["id"], "hi", CharacterState(), None)))

    assert events[-1]["type"] == "error"
    assert "model exploded" in events[-1]["error"]
    assert store.messages(c["id"])[-1]["content"] == "前半"


def test_empty_reply_is_an_error_and_not_saved(store, roleplay, monkeypatch):
    monkeypatch.setattr(convo_mod, "llm_provider", FakeLLM(["  "]))
    c = store.create()
    events = asyncio.run(_collect(stream_reply(store, c["id"], "hi", CharacterState(), None)))
    assert events[-1]["type"] == "error"
    assert [m["role"] for m in store.messages(c["id"])] == ["user"]


# ── HTTP / SSE ──────────────────────────────────────────────────────

@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_api_streams_sse(client, roleplay, monkeypatch):
    monkeypatch.setattr(convo_mod, "llm_provider", FakeLLM(["哈", "囉"]))
    cid = client.post("/conversations").json()["id"]

    with client.stream("POST", f"/conversations/{cid}/messages", json={"content": "嗨"}) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        events = _sse_events(resp)

    assert [e["type"] for e in events] == ["user_message", "token", "token", "done"]
    msgs = client.get(f"/conversations/{cid}/messages").json()
    assert [m["content"] for m in msgs] == ["嗨", "哈囉"]
    assert client.get(f"/conversations/{cid}").json()["title"] != DEFAULT_TITLE


def test_api_rejects_empty_and_missing(client):
    cid = client.post("/conversations").json()["id"]
    assert client.post(f"/conversations/{cid}/messages", json={"content": "  "}).status_code == 422
    assert client.post("/conversations/nope/messages", json={"content": "hi"}).status_code == 404


def test_roleplay_setting_is_exposed(client, roleplay):
    assert client.get("/settings").json()["roleplay_enabled"] is False
    try:
        assert client.post("/settings", json={"roleplay_enabled": True}).json()["roleplay_enabled"] is True
    finally:
        runtime_config._settings["roleplay_enabled"] = False
