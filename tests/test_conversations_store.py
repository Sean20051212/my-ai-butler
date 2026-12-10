import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.storage.conversations import (
    DEFAULT_TITLE,
    MAX_TITLE_LEN,
    ConversationNotFound,
    ConversationStore,
)


@pytest.fixture
def store(tmp_path):
    s = ConversationStore(tmp_path / "c.db")
    yield s
    s.close()


# ── store ────────────────────────────────────────────────────────────

def test_create_uses_default_title_for_blank(store):
    assert store.create()["title"] == DEFAULT_TITLE
    assert store.create("   ")["title"] == DEFAULT_TITLE
    assert store.create("  旅行計畫 ")["title"] == "旅行計畫"


def test_title_is_truncated(store):
    assert len(store.create("字" * 500)["title"]) == MAX_TITLE_LEN


def test_list_orders_by_latest_activity(store):
    a = store.create("A")
    b = store.create("B")
    assert [c["id"] for c in store.list()] == [b["id"], a["id"]]
    store.add_message(a["id"], "user", "hi")   # activity bumps A to the top
    assert [c["id"] for c in store.list()] == [a["id"], b["id"]]


def test_messages_are_oldest_first_and_limit_keeps_latest(store):
    c = store.create()
    for i in range(5):
        store.add_message(c["id"], "user" if i % 2 == 0 else "assistant", f"m{i}")
    assert [m["content"] for m in store.messages(c["id"])] == ["m0", "m1", "m2", "m3", "m4"]
    assert [m["content"] for m in store.messages(c["id"], limit=2)] == ["m3", "m4"]


def test_rename_and_delete(store):
    c = store.create("old")
    assert store.rename(c["id"], "new")["title"] == "new"
    store.delete(c["id"])
    assert store.get(c["id"]) is None
    assert store.list() == []


def test_delete_cascades_messages(store):
    c = store.create()
    store.add_message(c["id"], "user", "hi")
    store.delete(c["id"])
    count = store._db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    assert count == 0


def test_missing_conversation_raises(store):
    with pytest.raises(ConversationNotFound):
        store.add_message("nope", "user", "hi")
    with pytest.raises(ConversationNotFound):
        store.rename("nope", "x")
    with pytest.raises(ConversationNotFound):
        store.delete("nope")
    with pytest.raises(ConversationNotFound):
        store.messages("nope")


def test_unknown_role_rejected(store):
    c = store.create()
    with pytest.raises(ValueError):
        store.add_message(c["id"], "robot", "hi")


def test_data_survives_reopen(tmp_path):
    path = tmp_path / "c.db"
    s = ConversationStore(path)
    c = s.create("persist")
    s.add_message(c["id"], "user", "還在嗎")
    s.close()
    s2 = ConversationStore(path)
    assert s2.get(c["id"])["title"] == "persist"
    assert s2.messages(c["id"])[0]["content"] == "還在嗎"
    s2.close()


# ── API ──────────────────────────────────────────────────────────────

@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_api_crud_flow(client):
    assert client.get("/conversations").json() == []

    r = client.post("/conversations", json={"title": "工作"})
    assert r.status_code == 201
    cid = r.json()["id"]

    r = client.post("/conversations")          # body is optional
    assert r.status_code == 201
    assert r.json()["title"] == DEFAULT_TITLE

    assert client.get(f"/conversations/{cid}").json()["title"] == "工作"
    assert client.patch(f"/conversations/{cid}", json={"title": "改名"}).json()["title"] == "改名"

    client.app.state.conversations.add_message(cid, "user", "hi")
    msgs = client.get(f"/conversations/{cid}/messages").json()
    assert [(m["role"], m["content"]) for m in msgs] == [("user", "hi")]

    assert client.delete(f"/conversations/{cid}").status_code == 204
    assert client.get(f"/conversations/{cid}").status_code == 404
    assert len(client.get("/conversations").json()) == 1


def test_api_missing_conversation_is_404(client):
    assert client.get("/conversations/nope").status_code == 404
    assert client.patch("/conversations/nope", json={"title": "x"}).status_code == 404
    assert client.delete("/conversations/nope").status_code == 404
    assert client.get("/conversations/nope/messages").status_code == 404


def test_api_uses_temp_db_not_real_data(client, tmp_path):
    # conftest redirects the store; the real data/conversations.db is untouched.
    assert client.app.state.conversations.path.parent == tmp_path
