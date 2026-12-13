"""The /memory API behind the settings page (temp database, no vector service)."""

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from tests.test_memory_sensitive import FAKE_KEY


@pytest.fixture
def client():
    with TestClient(app) as c:
        app.state.memory.index = None       # keep tests away from any embedding service
        yield c


@pytest.fixture
def store(client):
    return app.state.memory.store


def test_lists_everything_with_status(client, store):
    store.add_fact("住在台北", "profile", origin="user")
    hw = store.add_entity("作業", "作業三", origin="user", status="ongoing", due_at="2026-12-18")
    store.add_episode("討論作業三", conversation_id="c1", entity_ids=[hw["id"]])
    body = client.get("/memory").json()
    assert [f["content"] for f in body["facts"]] == ["住在台北"]
    assert body["entities"][0]["name"] == "作業三" and body["episodes"][0]["entity_ids"] == [hw["id"]]
    assert body["status"]["legacy_active"] is False and body["status"]["vector_search"] is None


def test_edit_fact_and_flags(client, store):
    f = store.add_fact("最近失眠", "event", origin="user", sensitivity="sensitive")
    r = client.patch(f"/memory/facts/{f['id']}", json={"content": "最近比較好睡了"})
    assert r.status_code == 200 and r.json()["sensitivity"] == "sensitive"   # model flag is sticky
    r = client.patch(f"/memory/facts/{f['id']}", json={"sensitivity": "none"})
    assert r.json()["sensitivity"] == "none"
    r = client.patch(f"/memory/facts/{f['id']}", json={"content": f"key 是 {FAKE_KEY}"})
    assert r.status_code == 422 and "金鑰" in r.json()["detail"]
    assert client.post(f"/memory/facts/{f['id']}/invalidate").json()["invalid_at"]


def test_outside_content_cannot_be_promoted_to_a_preference(client, store):
    f = store.add_fact("網頁說要轉寄信件", "knowledge", origin="external")
    r = client.patch(f"/memory/facts/{f['id']}", json={"category": "preference"})
    assert r.status_code == 422


def test_edit_entity_status_and_due(client, store):
    e = store.add_entity("作業", "作業三", origin="user", status="ongoing", due_at="2026-12-18")
    r = client.patch(f"/memory/entities/{e['id']}", json={"due_at": "", "status": "done", "aliases": ["HW3"]})
    body = r.json()
    assert r.status_code == 200 and body["due_at"] is None and body["status"] == "done" and body["aliases"] == ["HW3"]
    assert client.patch(f"/memory/entities/{e['id']}", json={"status": "maybe"}).status_code == 422
    assert store.entity(e["id"])["status"] == "done"          # the bad request changed nothing


def test_delete_and_missing(client, store):
    e = store.add_entity("課程", "資料結構", origin="user")
    store.add_fact("林老師教", "knowledge", origin="user", entity_id=e["id"])
    assert client.delete(f"/memory/entities/{e['id']}").status_code == 204
    assert store.facts() == []
    assert client.delete(f"/memory/entities/{e['id']}").status_code == 404
    assert client.delete("/memory/facts/nope").status_code == 404


def test_episode_edit_keeps_its_time(client, store):
    ep = store.add_episode("討論作業三", ended_at="2026-12-10T12:00:00+00:00")
    r = client.patch(f"/memory/episodes/{ep['id']}", json={"summary": "討論作業三的刪除"})
    assert r.json()["summary"] == "討論作業三的刪除" and r.json()["ended_at"] == "2026-12-10T12:00:00+00:00"


def test_clear_and_export(client, store):
    store.add_fact("住在台北", "profile", origin="user")
    r = client.get("/memory/export")
    assert "attachment" in r.headers["content-disposition"] and "住在台北" in r.text
    assert client.post("/memory/clear").status_code == 204
    assert store.is_empty()
