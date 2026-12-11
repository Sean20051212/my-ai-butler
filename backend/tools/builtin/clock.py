"""Built-in MCP server: the current date and time (models don't know it)."""

from __future__ import annotations

from datetime import datetime

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

server = MCPServer("clock", instructions="取得目前的日期與時間。", log_level="WARNING")

_WEEKDAYS = "一二三四五六日"


@server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def now() -> str:
    """取得使用者電腦目前的日期、時間、星期與時區。問到今天、明天、幾點、星期幾時先用這個。"""
    t = datetime.now().astimezone()
    return (f"{t:%Y-%m-%d %H:%M:%S}（星期{_WEEKDAYS[t.weekday()]}），"
            f"時區 {t.tzname()}（UTC{t:%z}）")
