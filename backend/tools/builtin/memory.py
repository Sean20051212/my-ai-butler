"""Built-in MCP server: recall past conversations on demand.

The assistant used to get the closest memories pasted into every turn. That
put old private text into every conversation, so every later web request had
to be confirmed. Now memories stay aside until the model asks for them with
``recall``; only then does the conversation count as holding private data
(the server is not in PUBLIC_DATA_SERVERS).
"""

from __future__ import annotations

import asyncio

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

from backend import runtime_config

NO_RESULTS = "沒有找到相關的記憶。"
DISABLED = "記憶功能目前是關閉的（設定 → 記憶）。"


def make_server(memory) -> MCPServer:
    """A memory server bound to the app's MemoryService."""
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
        found = await asyncio.to_thread(memory.query, query)
        return found or NO_RESULTS

    return server
