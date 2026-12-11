"""Google Calendar and Gmail through Google's official remote MCP servers.

Google's servers take a normal Google OAuth access token
(``Authorization: Bearer …``) and don't offer MCP's dynamic client
registration, so the app signs the user in itself, with the flow Google
documents for desktop apps:

  1. ``LoginFlow.start`` opens a one-shot listener on 127.0.0.1 and returns the
     Google sign-in URL (PKCE + a random ``state``);
  2. the user signs in in their own browser, Google redirects to the listener;
  3. the code is exchanged for tokens, stored in ``data/google_token.json``.

``GoogleAuth`` then adds the access token to every MCP request and refreshes
it when it expires. The ``/mcp/v1self`` endpoints are used: they leave out
the tools that need MCP form elicitation (sending, replying, forwarding mail,
deleting events), so the assistant can draft mail but you send it yourself.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx2
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from backend import config

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"

LOGIN_TIMEOUT = 300.0        # seconds the user has to finish signing in
EXPIRY_MARGIN = 60.0         # refresh this many seconds before the token expires


@dataclass(frozen=True)
class Service:
    name: str                # also the MCP server name → tools are calendar__* / gmail__*
    label: str
    url: str
    scopes: tuple[str, ...]


SERVICES: dict[str, Service] = {
    "calendar": Service(
        "calendar", "Google 日曆", "https://calendarmcp.googleapis.com/mcp/v1self",
        ("https://www.googleapis.com/auth/calendar.calendarlist.readonly",
         "https://www.googleapis.com/auth/calendar.events.freebusy",
         "https://www.googleapis.com/auth/calendar.events.readonly",
         "https://www.googleapis.com/auth/calendar.events")),
    "gmail": Service(
        "gmail", "Gmail", "https://gmailmcp.googleapis.com/mcp/v1self",
        # gmail.settings.basic is only for create_filter — not requested.
        ("https://www.googleapis.com/auth/gmail.readonly",
         "https://www.googleapis.com/auth/gmail.compose",
         "https://www.googleapis.com/auth/gmail.modify")),
}


class GoogleAuthError(Exception):
    """Signing in or refreshing failed; the message is shown to the user."""


def configured() -> bool:
    return bool(config.GOOGLE_CLIENT_ID and config.GOOGLE_CLIENT_SECRET)


# ── token storage ──────────────────────────────────────────────────

class TokenStore:
    """The user's Google tokens in one JSON file (refresh token, access token,
    expiry, granted scopes). One Google account at a time."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or config.GOOGLE_TOKEN_PATH
        self._lock = asyncio.Lock()

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            print(f"Google: cannot read {self.path}: {exc}")
            return {}

    def save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, self.path)

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    def granted(self) -> set[str]:
        data = self.load()
        return set(data.get("scopes") or []) if data.get("refresh_token") else set()

    def connected(self, service: str) -> bool:
        return set(SERVICES[service].scopes) <= self.granted()

    def connected_services(self) -> list[str]:
        return [name for name in SERVICES if self.connected(name)]

    async def access_token(self, force_refresh: bool = False) -> str:
        """A valid access token, refreshed with the refresh token when needed."""
        async with self._lock:
            data = self.load()
            if not data.get("refresh_token"):
                raise GoogleAuthError("還沒有連接 Google 帳號")
            fresh = data.get("access_token") and data.get("expires_at", 0) - EXPIRY_MARGIN > time.time()
            if fresh and not force_refresh:
                return data["access_token"]
            tokens = await _token_request({
                "grant_type": "refresh_token",
                "refresh_token": data["refresh_token"],
            })
            data.update(_from_token_response(tokens, keep_scopes=data.get("scopes")))
            self.save(data)
            return data["access_token"]


def _from_token_response(tokens: dict, keep_scopes=None) -> dict:
    out = {
        "access_token": tokens["access_token"],
        "expires_at": time.time() + float(tokens.get("expires_in", 3600)),
    }
    if tokens.get("refresh_token"):
        out["refresh_token"] = tokens["refresh_token"]
    scope = tokens.get("scope")
    out["scopes"] = sorted(scope.split()) if scope else list(keep_scopes or [])
    return out


async def _token_request(form: dict, client: httpx2.AsyncClient | None = None) -> dict:
    form = {**form, "client_id": config.GOOGLE_CLIENT_ID, "client_secret": config.GOOGLE_CLIENT_SECRET}
    try:
        if client is None:
            async with httpx2.AsyncClient(timeout=30) as c:
                resp = await c.post(TOKEN_URL, data=form)
        else:
            resp = await client.post(TOKEN_URL, data=form)
    except httpx2.HTTPError as exc:
        raise GoogleAuthError(f"連不上 Google：{exc}") from exc
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if resp.status_code != 200 or "access_token" not in body:
        err = body.get("error_description") or body.get("error") or f"HTTP {resp.status_code}"
        if body.get("error") == "invalid_grant":
            err = "Google 登入已失效或被撤銷，請到設定重新連接"
        raise GoogleAuthError(f"Google 拒絕了登入：{err}")
    return body


async def revoke(store: TokenStore) -> None:
    """Revoke the token at Google (best effort) and forget it locally."""
    data = store.load()
    token = data.get("refresh_token") or data.get("access_token")
    store.clear()
    if not token:
        return
    try:
        async with httpx2.AsyncClient(timeout=15) as c:
            await c.post(REVOKE_URL, data={"token": token})
    except httpx2.HTTPError as exc:
        print(f"Google: revoke failed (token deleted locally anyway): {exc}")


# ── sign-in ────────────────────────────────────────────────────────

_PAGE = """<!doctype html><meta charset="utf-8"><title>my-ai-butler</title>
<body style="font-family:sans-serif;max-width:32em;margin:4em auto;line-height:1.6">
<h2>{title}</h2><p>{body}</p></body>"""


class LoginFlow:
    """One pending sign-in. Only one may run at a time (``LoginManager``)."""

    def __init__(self, services: list[str], store: TokenStore,
                 on_done: Callable[[list[str]], Awaitable[None]] | None = None) -> None:
        self.services = services
        self.store = store
        self.on_done = on_done
        self.state = secrets.token_urlsafe(24)
        self.verifier = secrets.token_urlsafe(64)
        self.result: str | None = None          # None while pending, then "ok" or an error
        self._server: asyncio.base_events.Server | None = None
        self._got_code: asyncio.Future | None = None
        self._task: asyncio.Task | None = None
        self.redirect_uri = ""

    @property
    def pending(self) -> bool:
        return self.result is None

    async def start(self) -> str:
        """Open the local listener and return the Google sign-in URL."""
        loop = asyncio.get_running_loop()
        self._got_code = loop.create_future()
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        port = self._server.sockets[0].getsockname()[1]
        self.redirect_uri = f"http://127.0.0.1:{port}/"
        scopes = sorted({s for name in self.services for s in SERVICES[name].scopes})
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        url = AUTH_URL + "?" + urlencode({
            "client_id": config.GOOGLE_CLIENT_ID,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": " ".join(scopes),
            "state": self.state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "consent",                # always hand out a refresh token
            "include_granted_scopes": "true",   # keep earlier services when adding one
        })
        self._task = asyncio.create_task(self._finish())
        return url

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = (await asyncio.wait_for(reader.readline(), 10)).decode("latin-1")
            while (await asyncio.wait_for(reader.readline(), 10)) not in (b"\r\n", b"\n", b""):
                pass                            # skip the headers
            parts = line.split()
            target = parts[1] if len(parts) >= 2 else "/"
            query = parse_qs(urlsplit(target).query)
            if urlsplit(target).path != "/" or "state" not in query:
                await _respond(writer, 404, "找不到", "這不是登入用的網址。")
                return
            if query["state"][0] != self.state:
                await _respond(writer, 400, "登入失敗", "驗證碼不符，請回到程式重新連接。")
                return
            if self._got_code.done():
                await _respond(writer, 200, "已處理", "這次登入已經處理過了，可以關閉這個分頁。")
                return
            if "error" in query:
                self._got_code.set_exception(GoogleAuthError(
                    "你取消了登入" if query["error"][0] == "access_denied" else f"Google 回報錯誤：{query['error'][0]}"))
                await _respond(writer, 200, "沒有連接", "登入已取消，可以關閉這個分頁。")
                return
            self._got_code.set_result(query.get("code", [""])[0])
            await _respond(writer, 200, "已收到登入", "可以關閉這個分頁，回到 my-ai-butler。")
        except Exception as exc:  # noqa: BLE001 — a bad request must not kill the flow
            print(f"Google: login callback error: {exc}")
        finally:
            writer.close()

    async def _finish(self) -> None:
        try:
            code = await asyncio.wait_for(self._got_code, LOGIN_TIMEOUT)
            if not code:
                raise GoogleAuthError("Google 沒有回傳授權碼")
            tokens = await _token_request({
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "code_verifier": self.verifier,
            })
            data = _from_token_response(tokens)
            if not data.get("refresh_token"):
                raise GoogleAuthError("Google 沒有給長期授權（refresh token），請重新連接")
            missing = [SERVICES[s].label for s in self.services
                       if not set(SERVICES[s].scopes) <= set(data["scopes"])]
            self.store.save(data)
            self.result = ("ok" if not missing else
                           f"登入成功，但你沒有勾選 {'、'.join(missing)} 的權限，所以它不會被連接")
        except asyncio.TimeoutError:
            self.result = "登入逾時（5 分鐘內沒有完成），請重新連接"
        except asyncio.CancelledError:
            self.result = "登入已取消"
            raise
        except GoogleAuthError as exc:
            self.result = str(exc)
        except Exception as exc:  # noqa: BLE001
            self.result = f"登入失敗：{type(exc).__name__}: {exc}"
        finally:
            if self._server is not None:
                self._server.close()
            if self.result is None:
                self.result = "登入已取消"
        print(f"Google: sign-in finished: {self.result}")
        if self.on_done is not None:
            try:
                await self.on_done(self.store.connected_services())
            except Exception as exc:  # noqa: BLE001
                print(f"Google: reconnect after sign-in failed: {exc}")

    async def cancel(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass


async def _respond(writer: asyncio.StreamWriter, status: int, title: str, body: str) -> None:
    html = _PAGE.format(title=title, body=body).encode("utf-8")
    reason = {200: "OK", 400: "Bad Request", 404: "Not Found"}[status]
    writer.write(f"HTTP/1.1 {status} {reason}\r\nContent-Type: text/html; charset=utf-8\r\n"
                 f"Content-Length: {len(html)}\r\nConnection: close\r\n\r\n".encode("latin-1") + html)
    await writer.drain()


# ── MCP connection ─────────────────────────────────────────────────

class GoogleAuth(httpx2.Auth):
    """Adds the user's access token to each request; on a 401 refreshes once."""

    def __init__(self, store: TokenStore) -> None:
        self.store = store

    async def async_auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {await self.store.access_token()}"
        response = yield request
        if response.status_code == 401:
            request.headers["Authorization"] = f"Bearer {await self.store.access_token(force_refresh=True)}"
            yield request


def transport(service: str, store: TokenStore):
    """An MCP transport (async context manager) for one Google service."""
    url = SERVICES[service].url

    @asynccontextmanager
    async def _connect():
        async with create_mcp_http_client(auth=GoogleAuth(store)) as http:
            async with streamable_http_client(url, http_client=http) as streams:
                yield streams

    return _connect()


# ── what the app holds ─────────────────────────────────────────────

class GoogleConnector:
    """Keeps the ToolManager's Google servers in line with what the user connected."""

    def __init__(self, tools, store: TokenStore | None = None) -> None:
        self.tools = tools
        self.store = store or TokenStore()
        self.flow: LoginFlow | None = None

    async def sync(self, _connected: list[str] | None = None) -> None:
        connected = set(self.store.connected_services()) if configured() else set()
        for name in SERVICES:
            if name in connected and not self.tools.connected(name):
                await self.tools.connect(name, transport(name, self.store))
            elif name not in connected and (self.tools.connected(name) or name in self.tools.status):
                await self.tools.disconnect(name)

    async def begin_login(self, services: list[str]) -> str:
        if not configured():
            raise GoogleAuthError("還沒有設定 Google OAuth 用戶端（.env 的 GOOGLE_CLIENT_ID、GOOGLE_CLIENT_SECRET）")
        unknown = [s for s in services if s not in SERVICES]
        if unknown or not services:
            raise GoogleAuthError(f"不認得的服務：{', '.join(unknown) or '（空）'}")
        if self.flow is not None:
            await self.flow.cancel()
        # Ask again for what is already connected too, so one consent covers all.
        wanted = sorted(set(services) | set(self.store.connected_services()))
        self.flow = LoginFlow(wanted, self.store, on_done=self.sync)
        return await self.flow.start()

    async def disconnect(self) -> None:
        if self.flow is not None:
            await self.flow.cancel()
            self.flow = None
        await revoke(self.store)
        await self.sync()

    def status(self) -> dict:
        connected = set(self.store.connected_services())
        return {
            "configured": configured(),
            "services": [{
                "name": s.name, "label": s.label, "connected": s.name in connected,
                "status": self.tools.status.get(s.name),
            } for s in SERVICES.values()],
            "login": None if self.flow is None else {
                "pending": self.flow.pending, "result": self.flow.result,
            },
        }

    async def close(self) -> None:
        if self.flow is not None:
            await self.flow.cancel()
