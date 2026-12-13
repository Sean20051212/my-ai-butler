"""Built-in MCP server: dig deeper into memory on demand.

Each turn already carries the always-on memory and the closest matches
(backend/memory/context.py). ``recall`` searches wider: more results, a lower
threshold, and facts that are no longer true (history questions).

Its output is trusted (TRUSTED_OUTPUT_SERVERS) but private (not in
PUBLIC_DATA_SERVERS), so memories taken from outside content are left out of
it (``format_recall``).
"""

from __future__ import annotations

import asyncio

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

from backend import runtime_config

NO_RESULTS = "沒有找到相關的記憶。"
DISABLED = "記憶功能目前是關閉的（設定 → 記憶）。"


def make_server(memory) -> MCPServer:
    """A memory server bound to the app's LayeredMemory."""
    server = MCPServer("memory", instructions="回想過去和使用者的對話。", log_level="WARNING")

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    async def recall(query: str) -> str:
        """回想過去和使用者的對話：使用者的偏好、個人資訊、提過的計畫、之前聊過或做過的事。
        使用者提到「之前、上次、我說過、你記得」或問題跟使用者本人有關時使用。query 用幾個關鍵字描述要找的事。"""
        if not runtime_config.get("memory_enabled"):
            return DISABLED
        query = (query or "").strip()
        if not query:
            return "請提供要回想的關鍵字。"
        try:
            found = await asyncio.to_thread(memory.recall, query)
        except Exception as exc:
            return f"記憶搜尋失敗：{type(exc).__name__}: {exc}"
        return found or NO_RESULTS

    return server
