"""Built-in MCP server: read (and, with confirmation, write) local files.

Access is limited to the folders the user has explicitly allowed in settings
(``allowed_folders``, empty by default). Every path is resolved — following
symlinks and ``..`` — before it is checked, so a link or relative path can't
reach outside an allowed folder.
"""

from __future__ import annotations

import fnmatch
import os
from datetime import datetime
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from backend import runtime_config

MAX_READ_BYTES = 1_000_000         # refuse bigger files outright
DEFAULT_READ_CHARS = 6_000         # what one read returns unless asked otherwise
MAX_LIST_ENTRIES = 200
MAX_SEARCH_RESULTS = 50
MAX_SEARCH_VISITS = 20_000         # stop walking huge trees

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITES = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

server = MCPServer("files", instructions="存取使用者授權的本機資料夾。", log_level="WARNING")


def allowed_roots() -> list[Path]:
    roots = []
    for folder in runtime_config.get("allowed_folders") or []:
        try:
            p = Path(folder).expanduser().resolve()
        except (OSError, RuntimeError):
            continue
        if p.is_dir():
            roots.append(p)
    return roots


def resolve_allowed(path: str) -> Path:
    """Resolve *path* and make sure it lies inside an allowed folder."""
    roots = allowed_roots()
    if not roots:
        raise ToolError("使用者還沒有授權任何資料夾。請使用者到「設定 → 連接的應用程式」加入允許存取的資料夾。")
    try:
        target = Path(path).expanduser()
        if not target.is_absolute():
            target = roots[0] / target
        target = target.resolve()
    except (OSError, RuntimeError) as exc:
        raise ToolError(f"路徑無效：{path}（{exc}）")
    for root in roots:
        if target == root or target.is_relative_to(root):
            return target
    raise ToolError(f"沒有權限存取這個位置：{target}。可存取的資料夾：{', '.join(map(str, roots))}")


def _fmt_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def _fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


@server.tool(annotations=READ_ONLY)
def list_allowed_folders() -> str:
    """列出使用者授權你存取的資料夾。需要讀檔前，先用這個確認有哪些地方可以看。"""
    roots = allowed_roots()
    if not roots:
        return "目前沒有任何授權的資料夾。"
    return "\n".join(str(r) for r in roots)


@server.tool(annotations=READ_ONLY)
def list_directory(path: str) -> str:
    """列出資料夾內容（名稱、類型、大小、修改時間）。path 必須在授權的資料夾內。"""
    folder = resolve_allowed(path)
    if not folder.is_dir():
        raise ToolError(f"不是資料夾：{folder}")
    try:
        entries = sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    except OSError as exc:
        raise ToolError(f"無法讀取資料夾：{exc}")
    lines = []
    for entry in entries[:MAX_LIST_ENTRIES]:
        try:
            st = entry.stat()
        except OSError:
            continue
        kind = "資料夾" if entry.is_dir() else _fmt_size(st.st_size)
        lines.append(f"{entry.name}\t{kind}\t{_fmt_time(st.st_mtime)}")
    more = len(entries) - MAX_LIST_ENTRIES
    if more > 0:
        lines.append(f"…還有 {more} 個項目沒有列出")
    return f"{folder}\n" + ("\n".join(lines) if lines else "（空資料夾）")


@server.tool(annotations=READ_ONLY)
def read_text_file(path: str, start: int = 0, max_chars: int = DEFAULT_READ_CHARS) -> str:
    """讀取文字檔內容。檔案很長時，用 start 指定從第幾個字開始讀，分段讀取。"""
    file = resolve_allowed(path)
    if not file.is_file():
        raise ToolError(f"找不到檔案：{file}")
    size = file.stat().st_size
    if size > MAX_READ_BYTES:
        raise ToolError(f"檔案太大（{_fmt_size(size)}），上限是 {_fmt_size(MAX_READ_BYTES)}。")
    data = file.read_bytes()
    if b"\x00" in data[:8192]:
        raise ToolError("這看起來是二進位檔（例如圖片、PDF、Office 檔），目前只能讀純文字檔。")
    text = data.decode("utf-8", errors="replace")
    start = max(0, start)
    max_chars = max(1, min(max_chars, DEFAULT_READ_CHARS * 2))
    chunk = text[start:start + max_chars]
    end = start + len(chunk)
    note = f"\n\n[第 {start}–{end} 字，共 {len(text)} 字" + ("；要繼續讀請用 start=" + str(end) + "]" if end < len(text) else "]")
    return chunk + note


@server.tool(annotations=READ_ONLY)
def search_files(folder: str, pattern: str) -> str:
    """在資料夾（含子資料夾）裡用檔名找檔案。pattern 可以是部分檔名（如「報告」）或萬用字元（如 *.pdf）。"""
    root = resolve_allowed(folder)
    if not root.is_dir():
        raise ToolError(f"不是資料夾：{root}")
    wildcard = any(ch in pattern for ch in "*?[")
    needle = pattern.lower()
    hits, visited = [], 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            visited += 1
            ok = fnmatch.fnmatch(name.lower(), needle) if wildcard else needle in name.lower()
            if ok:
                p = Path(dirpath) / name
                try:
                    st = p.stat()
                    hits.append(f"{p}\t{_fmt_size(st.st_size)}\t{_fmt_time(st.st_mtime)}")
                except OSError:
                    continue
                if len(hits) >= MAX_SEARCH_RESULTS:
                    return "\n".join(hits) + f"\n…只列出前 {MAX_SEARCH_RESULTS} 筆"
        if visited >= MAX_SEARCH_VISITS:
            return "\n".join(hits) + f"\n…資料夾太大，只搜尋了前 {MAX_SEARCH_VISITS} 個檔案"
    return "\n".join(hits) if hits else f"在 {root} 找不到符合「{pattern}」的檔案。"


@server.tool(annotations=WRITES)
def write_text_file(path: str, content: str, overwrite: bool = False) -> str:
    """把文字寫成檔案（UTF-8）。預設不覆蓋已存在的檔案；要覆蓋必須明確設定 overwrite=true。執行前會先徵求使用者同意。"""
    file = resolve_allowed(path)
    if file.exists() and not overwrite:
        raise ToolError(f"檔案已經存在：{file}。若要覆蓋，請設定 overwrite=true（會再次徵求使用者同意）。")
    if not file.parent.is_dir():
        raise ToolError(f"資料夾不存在：{file.parent}")
    try:
        file.write_text(content, encoding="utf-8")
    except OSError as exc:
        raise ToolError(f"寫入失敗：{exc}")
    return f"已寫入 {file}（{len(content)} 字）"
