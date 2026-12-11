import pytest
from fastapi.testclient import TestClient

from backend import config, runtime_config
from backend.app import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(runtime_config._settings, "allowed_folders", [])
    with TestClient(app) as c:
        yield c


def test_folders_are_validated_and_normalised(client, tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    resp = client.post("/settings", json={"allowed_folders": [str(a), str(a / ".." / "a")]})
    assert resp.status_code == 200
    assert resp.json()["allowed_folders"] == [str(a.resolve())]


@pytest.mark.parametrize("bad", [["relative/path"], ["C:/definitely/missing/xyz"], [""], ["C:\\\\"]])
def test_bad_folders_are_rejected(client, bad):
    resp = client.post("/settings", json={"allowed_folders": bad})
    assert resp.status_code == 422
    assert runtime_config.get("allowed_folders") == []


def test_file_is_not_a_folder(client, tmp_path):
    f = tmp_path / "x.txt"
    f.write_text("x")
    assert client.post("/settings", json={"allowed_folders": [str(f)]}).status_code == 422


def test_web_search_status_never_exposes_the_key(client, monkeypatch):
    monkeypatch.setattr(config, "BRAVE_API_KEY", "secret-key-123")
    body = client.get("/settings").json()
    assert body["web_search_configured"] is True
    assert "secret-key-123" not in str(body)
