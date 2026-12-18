"""POST /stt: the main window's voice input (no real speech model is loaded)."""

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.routes import stt as stt_route
from backend.routes import ws as ws_route

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\0" * 64


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_returns_the_text_in_traditional_chinese(client, monkeypatch):
    seen = []
    monkeypatch.setattr(ws_route.stt_provider, "transcribe", lambda audio: seen.append(audio) or " 今天天气怎么样 ")
    r = client.post("/stt", content=WAV)
    assert r.status_code == 200 and r.json() == {"text": "今天天氣怎麼樣"}
    assert seen == [WAV]


def test_silence_is_empty_text(client, monkeypatch):
    monkeypatch.setattr(ws_route.stt_provider, "transcribe", lambda audio: "")
    assert client.post("/stt", content=WAV).json() == {"text": ""}


@pytest.mark.parametrize("body", [b"", b"<html>", b"\x1aE\xdf\xa3webm"])
def test_only_wav(client, monkeypatch, body):
    monkeypatch.setattr(ws_route.stt_provider, "transcribe", lambda audio: pytest.fail("should not run"))
    assert client.post("/stt", content=body).status_code == 422


def test_too_long(client, monkeypatch):
    monkeypatch.setattr(stt_route, "AUDIO_MAX_BYTES", 32)
    assert client.post("/stt", content=WAV).status_code == 413


def test_model_missing_or_failing(client, monkeypatch):
    def missing(audio):
        raise ImportError("faster_whisper")
    monkeypatch.setattr(ws_route.stt_provider, "transcribe", missing)
    assert client.post("/stt", content=WAV).status_code == 503

    def broken(audio):
        raise RuntimeError("decoder exploded")
    monkeypatch.setattr(ws_route.stt_provider, "transcribe", broken)
    r = client.post("/stt", content=WAV)
    assert r.status_code == 500 and "語音辨識失敗" in r.json()["detail"]


def test_needs_the_token(client, monkeypatch):
    from backend import auth
    monkeypatch.setattr(auth, "enforced", True)
    assert client.post("/stt", content=WAV).status_code == 401
