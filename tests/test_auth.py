import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend import auth
from backend.app import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(auth, "enforced", True)
    with TestClient(app) as c:
        yield c


@pytest.mark.parametrize("method,path", [
    ("GET", "/conversations"), ("POST", "/conversations"), ("GET", "/settings"),
    ("POST", "/settings"), ("GET", "/tools"), ("POST", "/chat"),
    ("POST", "/conversations/x/confirm"), ("GET", "/docs"), ("GET", "/openapi.json"),
])
def test_requests_without_token_are_rejected(client, method, path):
    assert client.request(method, path, json={}).status_code == 401


def test_wrong_token_is_rejected(client):
    assert client.get("/conversations", headers={"X-Butler-Token": "nope"}).status_code == 401


def test_right_token_is_accepted(client):
    headers = {"X-Butler-Token": auth.get_token()}
    assert client.get("/conversations", headers=headers).status_code == 200
    assert client.post("/conversations", headers=headers).status_code == 201


def test_token_in_query_string_only_counts_for_websockets(client):
    assert client.get(f"/conversations?token={auth.get_token()}").status_code == 401


def test_cors_preflight_passes_and_allows_the_header(client):
    resp = client.options("/conversations", headers={
        "Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,x-butler-token",
    })
    assert resp.status_code == 200
    assert "x-butler-token" in resp.headers["access-control-allow-headers"].lower()
    assert resp.headers.get("access-control-allow-credentials") != "true"


def test_websocket_requires_token(client):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws") as ws:
            ws.receive_text()
    assert exc.value.code == 1008
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws?token=wrong") as ws:
            ws.receive_text()


def test_websocket_with_token_connects(client):
    with client.websocket_connect(f"/ws?token={auth.get_token()}") as ws:
        ws.close()


def test_token_file_is_created_once_and_reused(tmp_path, monkeypatch):
    from backend import config
    path = tmp_path / "sub" / "auth_token"
    monkeypatch.setattr(config, "AUTH_TOKEN_PATH", path)
    monkeypatch.setattr(auth, "_token", None)
    first = auth.get_token()
    assert len(first) >= 32 and path.read_text(encoding="utf-8") == first
    monkeypatch.setattr(auth, "_token", None)
    assert auth.get_token() == first            # read back, not regenerated


def test_short_or_empty_token_file_is_replaced(tmp_path, monkeypatch):
    from backend import config
    path = tmp_path / "auth_token"
    path.write_text("weak", encoding="utf-8")
    monkeypatch.setattr(config, "AUTH_TOKEN_PATH", path)
    monkeypatch.setattr(auth, "_token", None)
    assert auth.get_token() != "weak" and len(auth.get_token()) >= 32
