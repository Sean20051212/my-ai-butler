import asyncio
import json
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

from backend import config, runtime_config
from backend.app import app
from backend.tools import manager as manager_mod
from backend.tools.builtin import web
from backend.tools.manager import ToolManager, builtin_servers, qualify


def run(coro):
    return asyncio.run(coro)


async def _with_manager(fn, builtins=None, external=None):
    m = ToolManager(builtins if builtins is not None else builtin_servers(), external)
    await m.start()
    try:
        return await fn(m)
    finally:
        await m.close()


def call(name, args=None, **kw):
    """Start the built-in tools, run one call, return the outcome."""
    return run(_with_manager(lambda m: m.call(name, json.dumps(args or {})), **kw))


@pytest.fixture
def folder(tmp_path, monkeypatch):
    root = tmp_path / "allowed"
    root.mkdir()
    (root / "notes.txt").write_text("第一行\n第二行", encoding="utf-8")
    (root / "sub").mkdir()
    (root / "sub" / "報告.md").write_text("# 報告", encoding="utf-8")
    (root / "image.bin").write_bytes(b"\x89PNG\x00\x00data")
    (tmp_path / "secret.txt").write_text("不該被讀到", encoding="utf-8")
    monkeypatch.setitem(runtime_config._settings, "allowed_folders", [str(root)])
    return root


# ── manager ──────────────────────────────────────────────────────────

def test_builtin_tools_are_listed_with_safe_names():
    async def check(m):
        names = {t.qualified for t in m.tools()}
        assert {"files__read_text_file", "files__write_text_file", "web__fetch_url",
                "web__web_search", "clock__now"} <= names
        assert all(len(n) <= 64 for n in names)
        assert m.status == {"files": "ok", "web": "ok", "clock": "ok"}
        schema = next(s for s in m.openai_tools() if s["function"]["name"] == "files__read_text_file")
        assert "path" in schema["function"]["parameters"]["properties"]
    run(_with_manager(check))


def test_only_read_only_tools_skip_confirmation():
    async def check(m):
        assert m.needs_confirmation("files__read_text_file") is False
        assert m.needs_confirmation("files__write_text_file") is True
        assert m.needs_confirmation("unknown__tool") is True
    run(_with_manager(check))


def test_bad_calls_come_back_as_errors():
    async def check(m):
        assert (await m.call("nope__x", "{}")).is_error
        assert "JSON" in (await m.call("clock__now", "{not json")).text
        assert (await m.call("clock__now", "[1, 2]")).is_error
    run(_with_manager(check))


def test_long_output_is_truncated(monkeypatch):
    srv = MCPServer("big")

    @srv.tool(annotations=ToolAnnotations(read_only_hint=True))
    def dump() -> str:
        """Lots of text."""
        return "字" * 50_000

    out = call("big__dump", builtins={"big": srv})
    assert out.truncated and len(out.text) < 9_000


def test_slow_tool_times_out(monkeypatch):
    monkeypatch.setattr(manager_mod, "CALL_TIMEOUT", 0.2)
    srv = MCPServer("slow")

    @srv.tool()
    async def wait() -> str:
        """Sleeps."""
        await asyncio.sleep(5)
        return "done"

    out = call("slow__wait", builtins={"slow": srv})
    assert out.is_error and "秒" in out.text


def test_broken_external_server_does_not_stop_others(tmp_path):
    cfg = tmp_path / "mcp.json"
    cfg.write_text(json.dumps({"mcpServers": {
        "ghost": {"command": "this-command-does-not-exist-xyz"},
        "nothing": {},
        "skipped": {"command": "x", "disabled": True},
        "files": {"command": "x"},
    }}), encoding="utf-8")

    async def check(m):
        assert m.status["clock"] == "ok"
        assert m.status["ghost"].startswith("無法連線")
        assert m.status["nothing"].startswith("設定錯誤")
        assert "skipped" not in m.status
        assert m.status["files"] == "ok"
        assert "同名" in m.status["files（自訂）"]
        assert not (await m.call("clock__now", "{}")).is_error
    run(_with_manager(check, external=cfg))


def test_corrupt_external_config_is_ignored(tmp_path):
    cfg = tmp_path / "mcp.json"
    cfg.write_text("{broken", encoding="utf-8")
    run(_with_manager(lambda m: asyncio.sleep(0), external=cfg))


def test_qualify_sanitises():
    assert qualify("my server", "do.it") == "my_server__do_it"
    assert len(qualify("s" * 50, "t" * 50)) == 64


# ── files ────────────────────────────────────────────────────────────

def test_files_without_permission_explains(monkeypatch):
    monkeypatch.setitem(runtime_config._settings, "allowed_folders", [])
    out = call("files__list_directory", {"path": "C:/"})
    assert out.is_error and "授權" in out.text


def test_files_list_read_search(folder):
    assert "notes.txt" in call("files__list_directory", {"path": str(folder)}).text
    out = call("files__read_text_file", {"path": str(folder / "notes.txt")})
    assert not out.is_error and "第二行" in out.text
    out = call("files__read_text_file", {"path": "notes.txt"})      # relative to the first root
    assert "第一行" in out.text
    assert "報告.md" in call("files__search_files", {"folder": str(folder), "pattern": "報告"}).text
    assert "報告.md" in call("files__search_files", {"folder": str(folder), "pattern": "*.md"}).text


def test_files_read_in_chunks(folder):
    (folder / "long.txt").write_text("a" * 100, encoding="utf-8")
    out = call("files__read_text_file", {"path": str(folder / "long.txt"), "start": 90, "max_chars": 50})
    assert "a" * 10 in out.text and "共 100 字" in out.text


def test_files_cannot_escape_allowed_folder(folder):
    for path in (str(folder.parent / "secret.txt"), str(folder / ".." / "secret.txt"), "../secret.txt"):
        out = call("files__read_text_file", {"path": path})
        assert out.is_error and "沒有權限" in out.text, path
        assert "不該被讀到" not in out.text


def test_files_refuses_binary(folder):
    out = call("files__read_text_file", {"path": str(folder / "image.bin")})
    assert out.is_error and "二進位" in out.text


def test_files_write_requires_overwrite_flag(folder):
    target = folder / "new.txt"
    assert not call("files__write_text_file", {"path": str(target), "content": "嗨"}).is_error
    assert target.read_text(encoding="utf-8") == "嗨"
    out = call("files__write_text_file", {"path": str(target), "content": "蓋掉"})
    assert out.is_error and target.read_text(encoding="utf-8") == "嗨"
    call("files__write_text_file", {"path": str(target), "content": "蓋掉", "overwrite": True})
    assert target.read_text(encoding="utf-8") == "蓋掉"


# ── web ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url", [
    "http://localhost:8000/settings", "http://127.0.0.1:11434", "http://10.0.0.1/",
    "http://192.168.1.1/admin", "http://[::1]/", "file:///C:/Windows/win.ini", "ftp://example.com",
])
def test_fetch_refuses_local_and_non_http(url):
    out = call("web__fetch_url", {"url": url})
    assert out.is_error


def test_fetch_redirect_to_private_address_is_refused(monkeypatch):
    def fake_get(self, url, **kw):
        return NS(is_redirect=True, is_permanent_redirect=False,
                  headers={"Location": "http://127.0.0.1/secret"}, close=lambda: None)
    monkeypatch.setattr(web, "check_public_url",
                        lambda u: (_ for _ in ()).throw(web.ToolError("內部")) if "127.0.0.1" in u else None)
    monkeypatch.setattr(web.requests.Session, "get", fake_get)
    out = call("web__fetch_url", {"url": "https://example.com/"})
    assert out.is_error and "內部" in out.text


def test_html_to_text_drops_scripts_and_keeps_structure():
    title, text = web.html_to_text(
        "<html><head><title>標題</title><script>alert(1)</script></head>"
        "<body><nav>選單</nav><h1>大標</h1><p>第一段</p><p>第二段&amp;更多</p></body></html>")
    assert title == "標題"
    assert "alert" not in text and "選單" not in text
    assert "## 大標" in text and "第二段&更多" in text


def test_fetch_url_returns_text(monkeypatch):
    monkeypatch.setattr(web, "fetch", lambda url: (url, "text/html; charset=utf-8",
                                                   "<title>T</title><p>" + "內容" * 10 + "</p>"))
    out = call("web__fetch_url", {"url": "https://example.com"})
    assert not out.is_error and "標題：T" in out.text and "內容" in out.text


def test_web_search_without_key_explains(monkeypatch):
    monkeypatch.setattr(config, "BRAVE_API_KEY", "")
    out = call("web__web_search", {"query": "台北天氣"})
    assert out.is_error and "BRAVE_API_KEY" in out.text


def test_brave_results_are_formatted(monkeypatch):
    monkeypatch.setattr(config, "BRAVE_API_KEY", "test-key")
    seen = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        seen.update(params=params, headers=headers)
        return NS(status_code=200, json=lambda: {"web": {"results": [
            {"title": "台北天氣", "url": "https://example.com/w", "description": "明天<strong>雨</strong>"}]}})
    monkeypatch.setattr(web.requests, "get", fake_get)
    out = call("web__web_search", {"query": "台北天氣", "count": 3})
    assert not out.is_error and "https://example.com/w" in out.text and "明天雨" in out.text
    assert seen["params"] == {"q": "台北天氣", "count": 3}
    assert seen["headers"]["X-Subscription-Token"] == "test-key"


def test_brave_bad_key_is_explained(monkeypatch):
    monkeypatch.setattr(config, "BRAVE_API_KEY", "bad")
    monkeypatch.setattr(web.requests, "get", lambda *a, **k: NS(status_code=401))
    out = call("web__web_search", {"query": "x"})
    assert out.is_error and "無效" in out.text


# ── clock & API ──────────────────────────────────────────────────────

def test_clock_now():
    out = call("clock__now")
    assert not out.is_error and "星期" in out.text


def test_tools_endpoint():
    with TestClient(app) as client:
        body = client.get("/tools").json()
    assert body["servers"]["files"] == "ok"
    names = {t["name"]: t for t in body["tools"]}
    assert names["files__read_text_file"]["read_only"] is True
    assert names["files__write_text_file"]["read_only"] is False


def test_html_to_text_prefers_main_content():
    page = ("<body><div>" + "<a>語言</a>" * 100 + "</div><main><h1>臺北市</h1><p>"
            + "臺北市是中華民國的首都。" * 30 + "</p></main><aside>側欄</aside></body>")
    _, text = web.html_to_text(page)
    assert text.startswith("## 臺北市") and "語言" not in text and "側欄" not in text
