"""POST /tts: the main window's speech (no real speech service is called)."""

import pytest
from fastapi.testclient import TestClient

from backend import conversation as convo
from backend import runtime_config
from backend.app import app

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt "


class FakeCache:
    def __init__(self, audio=WAV):
        self.audio = audio
        self.calls = []

    def get_audio(self, text):
        self.calls.append(text)
        return self.audio


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(runtime_config._settings, "tts_enabled", True)
    fake = FakeCache()
    monkeypatch.setattr(convo, "tts_cache", fake)
    with TestClient(app) as c:
        c.fake = fake
        yield c


def test_speaks_the_text(client):
    r = client.post("/tts", json={"text": "好，我幫你記下來了。"})
    assert r.status_code == 200 and r.content == WAV
    assert r.headers["content-type"] == "audio/wav"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert client.fake.calls == ["好，我幫你記下來了。"]


def test_off_by_default_setting(client, monkeypatch):
    monkeypatch.setitem(runtime_config._settings, "tts_enabled", False)
    assert client.post("/tts", json={"text": "嗨"}).status_code == 409
    assert client.fake.calls == []


@pytest.mark.parametrize("text", ["", "   ", "字" * 201])
def test_bad_text(client, text):
    assert client.post("/tts", json={"text": text}).status_code == 422


def test_nothing_to_say(client):
    assert client.post("/tts", json={"text": "🎉🎉"}).status_code == 204
    assert client.fake.calls == []


def test_service_down(client):
    client.fake.audio = None
    r = client.post("/tts", json={"text": "嗨，你好。"})
    assert r.status_code == 503 and "語音" in r.json()["detail"]


def test_needs_the_token(client, monkeypatch):
    from backend import auth
    monkeypatch.setattr(auth, "enforced", True)
    assert client.post("/tts", json={"text": "嗨"}).status_code == 401


def test_setting_can_be_switched(client):
    assert client.post("/settings", json={"tts_enabled": False}).json()["tts_enabled"] is False
    assert client.post("/settings", json={"tts_enabled": True}).json()["tts_enabled"] is True
