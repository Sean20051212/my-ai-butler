"""Agent tools status for the UI.

GET /tools → {"servers": {name: "ok" | error}, "tools": [{name, server, description, read_only}]}
"""

from fastapi import APIRouter, Request

router = APIRouter()


@router.get("/tools")
def list_tools(request: Request):
    manager = request.app.state.tools
    return {
        "servers": dict(manager.status),
        "tools": [
            {"name": t.qualified, "server": t.server, "tool": t.name,
             "description": t.description, "read_only": t.read_only}
            for t in manager.tools()
        ],
    }
