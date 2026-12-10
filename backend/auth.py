"""Local access token: only this app may talk to the backend.

The backend listens on 127.0.0.1, but any web page open in the user's browser
can still send requests to localhost (and WebSockets ignore CORS entirely). A
page could then read conversations, drive the agent and even approve its own
tool confirmations. So every request must carry a secret that only local
programs can read: a random token stored in ``data/auth_token``.

  * HTTP: header ``X-Butler-Token: <token>``
  * WebSocket (browsers can't set headers): query string ``?token=<token>``

The Electron app reads the file and hands the token to its windows. CORS
preflight (OPTIONS) passes through so the browser can ask permission to send
the header at all.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
from pathlib import Path
from urllib.parse import parse_qs

from backend import config

HEADER = "x-butler-token"
_token: str | None = None
enforced = True          # tests switch this off except where they test auth itself


def token_path() -> Path:
    return Path(config.AUTH_TOKEN_PATH)


def get_token() -> str:
    """The token, created on first use and kept in data/auth_token."""
    global _token
    if _token:
        return _token
    path = token_path()
    try:
        existing = path.read_text(encoding="utf-8").strip()
    except OSError:
        existing = ""
    if len(existing) >= 32:
        _token = existing
        return _token
    path.parent.mkdir(parents=True, exist_ok=True)
    new = secrets.token_urlsafe(32)
    # Write then rename so a reader never sees a half-written token.
    tmp = path.with_suffix(".tmp")
    tmp.write_text(new, encoding="utf-8")
    os.replace(tmp, path)
    _token = new
    return _token


def _valid(candidate: str | None) -> bool:
    return bool(candidate) and hmac.compare_digest(candidate, get_token())


class TokenAuthMiddleware:
    """Pure ASGI middleware so it covers both HTTP and WebSocket."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        kind = scope.get("type")
        if not enforced or kind not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        if kind == "http" and scope.get("method") == "OPTIONS":
            return await self.app(scope, receive, send)

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        candidate = headers.get(HEADER)
        if candidate is None and kind == "websocket":
            query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
            candidate = (query.get("token") or [None])[0]
        if _valid(candidate):
            return await self.app(scope, receive, send)

        if kind == "websocket":
            # Closing before accept rejects the handshake (HTTP 403).
            await send({"type": "websocket.close", "code": 1008})
            return
        body = json.dumps({"detail": "unauthorized"}).encode()
        await send({"type": "http.response.start", "status": 401,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
