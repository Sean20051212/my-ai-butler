import asyncio
import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

from backend import config
from backend.app import app
from backend.tools import google
from backend.tools.google import SERVICES, GoogleAuth, GoogleAuthError, GoogleConnector, LoginFlow, TokenStore
from backend.tools.manager import ToolManager

CAL = list(SERVICES["calendar"].scopes)
MAIL = list(SERVICES["gmail"].scopes)


@pytest.fixture
def client_configured(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "test-client.apps.googleusercontent.com")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRET", "test-secret")


@pytest.fixture
def store(tmp_path):
    return TokenStore(tmp_path / "google_token.json")


class FakeGoogle:
    """Stands in for Google's token endpoint."""

    def __init__(self, monkeypatch, scope=" ".join(CAL), refresh_token="refresh-1"):
        self.requests = []
        self.scope = scope
        self.refresh_token = refresh_token
        self.fail = None
        monkeypatch.setattr(google, "_token_request", self.token_request)

    async def token_request(self, form, client=None):
        self.requests.append(form)
        if self.fail:
            raise GoogleAuthError(self.fail)
        body = {"access_token": f"access-{len(self.requests)}", "expires_in": 3600, "scope": self.scope}
        if form["grant_type"] == "authorization_code" and self.refresh_token:
            body["refresh_token"] = self.refresh_token
        return body


async def _browser_hits(url: str) -> tuple[int, str]:
    async with httpx2.AsyncClient() as c:
        resp = await c.get(url)
    return resp.status_code, resp.text


# ── token store ──────────────────────────────────────────────────────

def test_store_knows_which_services_are_connected(store):
    assert store.connected_services() == []
    store.save({"refresh_token": "r", "scopes": CAL})
    assert store.connected_services() == ["calendar"]
    store.save({"refresh_token": "r", "scopes": CAL + MAIL})
    assert store.connected_services() == ["calendar", "gmail"]
    store.save({"scopes": CAL + MAIL})                    # no refresh token → nothing
    assert store.connected_services() == []


def test_fresh_access_token_is_reused_and_expired_one_refreshed(store, monkeypatch, client_configured):
    fake = FakeGoogle(monkeypatch)
    store.save({"refresh_token": "r", "access_token": "old", "expires_at": time.time() + 600, "scopes": CAL})
    assert asyncio.run(store.access_token()) == "old" and fake.requests == []
    store.save({"refresh_token": "r", "access_token": "old", "expires_at": time.time() + 10, "scopes": CAL})
    assert asyncio.run(store.access_token()) == "access-1"
    assert fake.requests[0]["grant_type"] == "refresh_token" and fake.requests[0]["refresh_token"] == "r"
    saved = store.load()
    assert saved["refresh_token"] == "r"                  # kept: Google doesn't resend it
    assert saved["access_token"] == "access-1"


def test_no_token_means_not_connected(store):
    with pytest.raises(GoogleAuthError):
        asyncio.run(store.access_token())


def test_refresh_errors_surface_as_google_auth_error(store, monkeypatch):
    fake = FakeGoogle(monkeypatch)
    fake.fail = "Google 登入已失效或被撤銷，請到設定重新連接"
    store.save({"refresh_token": "r", "scopes": CAL})
    with pytest.raises(GoogleAuthError, match="重新連接"):
        asyncio.run(store.access_token())


def test_token_request_maps_invalid_grant(monkeypatch, client_configured):
    def handler(request):
        return httpx2.Response(400, json={"error": "invalid_grant"})
    transport = httpx2.MockTransport(handler)

    async def go():
        async with httpx2.AsyncClient(transport=transport) as c:
            await google._token_request({"grant_type": "refresh_token", "refresh_token": "x"}, client=c)
    with pytest.raises(GoogleAuthError, match="重新連接"):
        asyncio.run(go())


# ── sign-in ──────────────────────────────────────────────────────────

def _login(store, monkeypatch, services, browser, **fake_kw):
    """Start a login, let *browser(url_parts)* play the user, return (flow, fake, done)."""
    fake = FakeGoogle(monkeypatch, **fake_kw)
    done = []

    async def on_done(connected):
        done.append(connected)

    async def go():
        flow = LoginFlow(services, store, on_done=on_done)
        url = await flow.start()
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        await browser(flow, q)
        await flow._task
        return flow, q
    flow, q = asyncio.run(go())
    return flow, q, fake, done


def test_successful_sign_in_stores_tokens(store, monkeypatch, client_configured):
    async def browser(flow, q):
        assert q["redirect_uri"].startswith("http://127.0.0.1:")
        assert q["access_type"] == "offline" and q["code_challenge_method"] == "S256"
        assert set(q["scope"].split()) == set(CAL)
        status, _ = await _browser_hits(f"{q['redirect_uri']}?state=wrong&code=evil")
        assert status == 400 and flow.pending              # a forged callback is ignored
        status, body = await _browser_hits(f"{q['redirect_uri']}?state={q['state']}&code=good")
        assert status == 200 and "可以關閉" in body
    flow, q, fake, done = _login(store, monkeypatch, ["calendar"], browser)
    assert flow.result == "ok"
    exchange = fake.requests[0]
    assert exchange["code"] == "good" and exchange["redirect_uri"] == q["redirect_uri"]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(exchange["code_verifier"].encode()).digest())
    assert challenge.rstrip(b"=").decode() == q["code_challenge"]      # PKCE matches
    assert store.load()["refresh_token"] == "refresh-1"
    assert done == [["calendar"]]


def test_user_cancelling_sign_in(store, monkeypatch, client_configured):
    async def browser(flow, q):
        await _browser_hits(f"{q['redirect_uri']}?state={q['state']}&error=access_denied")
    flow, _, fake, done = _login(store, monkeypatch, ["calendar"], browser)
    assert flow.result == "你取消了登入" and fake.requests == [] and store.load() == {}
    assert done == [[]]


def test_unticked_scopes_are_reported(store, monkeypatch, client_configured):
    async def browser(flow, q):
        await _browser_hits(f"{q['redirect_uri']}?state={q['state']}&code=c")
    flow, _, _, _ = _login(store, monkeypatch, ["calendar", "gmail"], browser, scope=" ".join(CAL))
    assert "Gmail" in flow.result and store.connected_services() == ["calendar"]


def test_missing_refresh_token_is_an_error(store, monkeypatch, client_configured):
    async def browser(flow, q):
        await _browser_hits(f"{q['redirect_uri']}?state={q['state']}&code=c")
    flow, _, _, _ = _login(store, monkeypatch, ["calendar"], browser, refresh_token=None)
    assert "refresh token" in flow.result and store.load() == {}


def test_sign_in_times_out(store, monkeypatch, client_configured):
    monkeypatch.setattr(google, "LOGIN_TIMEOUT", 0.2)

    async def browser(flow, q):
        pass
    flow, _, _, _ = _login(store, monkeypatch, ["calendar"], browser)
    assert "逾時" in flow.result


# ── bearer auth on MCP requests ──────────────────────────────────────

def test_requests_carry_the_token_and_retry_once_on_401(store, monkeypatch, client_configured):
    FakeGoogle(monkeypatch)
    store.save({"refresh_token": "r", "access_token": "stale", "expires_at": time.time() + 600, "scopes": CAL})
    seen = []

    def handler(request):
        seen.append(request.headers["Authorization"])
        return httpx2.Response(401 if len(seen) == 1 else 200)

    async def go():
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler), auth=GoogleAuth(store)) as c:
            return await c.post("https://calendarmcp.googleapis.com/mcp/v1self", json={})
    assert asyncio.run(go()).status_code == 200
    assert seen == ["Bearer stale", "Bearer access-1"]


# ── connecting the tools ─────────────────────────────────────────────

fake_calendar = MCPServer("calendar")


@fake_calendar.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def list_events() -> str:
    """List events."""
    return "明天 10:00 牙醫"


@fake_calendar.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False))
def create_event(summary: str) -> str:
    """Create an event."""
    return "已建立"


def test_connector_adds_and_removes_google_tools(store, monkeypatch, client_configured):
    monkeypatch.setattr(google, "transport", lambda name, st: fake_calendar)

    async def go():
        tools = ToolManager({})
        await tools.start()
        conn = GoogleConnector(tools, store)
        try:
            await conn.sync()
            assert tools.tools() == []                     # not signed in: no Google tools
            store.save({"refresh_token": "r", "scopes": CAL})
            await conn.sync()
            names = {t.qualified for t in tools.tools()}
            assert names == {"calendar__list_events", "calendar__create_event"}
            assert tools.confirmation_reason("calendar__list_events") is None
            assert tools.confirmation_reason("calendar__create_event") == "changes"
            assert tools.get("calendar__list_events").private_data      # calendar is private
            assert (await tools.call("calendar__list_events", {})).text == "明天 10:00 牙醫"
            st = conn.status()
            assert st["services"][0] == {"name": "calendar", "label": "Google 日曆",
                                         "connected": True, "status": "ok"}
            monkeypatch.setattr(google, "revoke", lambda s: _clear(s))
            await conn.disconnect()
            assert tools.tools() == [] and "calendar" not in tools.status
        finally:
            await conn.close()
            await tools.close()
    asyncio.run(go())


async def _clear(store):
    store.clear()


def test_without_oauth_client_google_stays_off(store, monkeypatch):
    monkeypatch.setattr(google, "transport", lambda name, st: fake_calendar)
    store.save({"refresh_token": "r", "scopes": CAL})

    async def go():
        tools = ToolManager({})
        await tools.start()
        conn = GoogleConnector(tools, store)
        await conn.sync()
        try:
            assert tools.tools() == []
            with pytest.raises(GoogleAuthError, match="GOOGLE_CLIENT_ID"):
                await conn.begin_login(["calendar"])
        finally:
            await tools.close()
    asyncio.run(go())


def test_begin_login_rejects_unknown_services(store, client_configured):
    async def go():
        conn = GoogleConnector(ToolManager({}), store)
        with pytest.raises(GoogleAuthError):
            await conn.begin_login(["dropbox"])
        with pytest.raises(GoogleAuthError):
            await conn.begin_login([])
    asyncio.run(go())


def test_adding_gmail_asks_again_for_calendar(store, monkeypatch, client_configured):
    store.save({"refresh_token": "r", "scopes": CAL})

    async def go():
        conn = GoogleConnector(ToolManager({}), store)
        url = await conn.begin_login(["gmail"])
        await conn.close()
        return url
    scopes = parse_qs(urlsplit(asyncio.run(go())).query)["scope"][0].split()
    assert set(scopes) == set(CAL + MAIL)


def test_failed_server_is_reported_and_others_keep_working():
    async def go():
        tools = ToolManager({"calendar": fake_calendar})
        await tools.start()
        try:
            ok = await tools.connect("broken", "http://127.0.0.1:9/nothing-here")
            assert ok is False and tools.status["broken"].startswith("無法連線")
            assert tools.connected("calendar") and not tools.connected("broken")
            await tools.disconnect("calendar")
            assert tools.tools() == []
        finally:
            await tools.close()
    asyncio.run(go())


# ── API ──────────────────────────────────────────────────────────────

def test_api_status_and_connect_without_client():
    with TestClient(app) as c:
        st = c.get("/google").json()
        assert st["configured"] is False and [s["name"] for s in st["services"]] == ["calendar", "gmail"]
        assert all(s["connected"] is False for s in st["services"]) and st["login"] is None
        resp = c.post("/google/connect", json={"services": ["calendar"]})
        assert resp.status_code == 400 and "GOOGLE_CLIENT_ID" in resp.json()["detail"]


def test_api_connect_returns_a_google_url(client_configured):
    with TestClient(app) as c:
        resp = c.post("/google/connect", json={"services": ["calendar"]})
        assert resp.status_code == 200
        url = resp.json()["auth_url"]
        assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
        assert "test-client.apps.googleusercontent.com" in url and "test-secret" not in url
        assert c.get("/google").json()["login"] == {"pending": True, "result": None}
        assert c.post("/google/disconnect").json()["login"] is None


def test_google_token_file_is_gitignored():
    import subprocess
    out = subprocess.run(["git", "check-ignore", "data/google_token.json"],
                         capture_output=True, text=True, cwd=config.PROJECT_DIR)
    assert out.returncode == 0
