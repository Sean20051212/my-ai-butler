"""Built-in MCP server: read web pages and search the web.

Safety: fetching only allows public http(s) addresses. Loopback, private and
link-local targets are refused (checked again after every redirect), so text
on a web page can't steer the agent into this computer's own services
(the backend, Ollama, the router admin page, …).

Web search goes through a provider so the vendor can be swapped; Brave Search
is the first one (needs BRAVE_API_KEY).
"""

from __future__ import annotations

import abc
import asyncio
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import requests
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from backend import config

TIMEOUT = 15
MAX_DOWNLOAD = 2_000_000
DEFAULT_PAGE_CHARS = 6_000
MAX_REDIRECTS = 5
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) my-ai-butler/0.1"

READ_WEB = ToolAnnotations(read_only_hint=True, open_world_hint=True)

server = MCPServer("web", instructions="搜尋網路、讀取網頁內容。", log_level="WARNING")


# ── page fetching ───────────────────────────────────────────────────

def check_public_url(url: str) -> None:
    """Raise ToolError unless *url* is http(s) to a public internet address."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ToolError("只能讀取 http 或 https 網址。")
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror:
        raise ToolError(f"找不到這個網站：{parsed.hostname}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global:
            raise ToolError("基於安全考量，不能讀取本機或內部網路的位址。")


class _TextExtractor(HTMLParser):
    """Minimal HTML → readable text: drops scripts/styles/nav, keeps block breaks."""

    SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer", "form", "iframe"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section",
             "article", "header", "blockquote", "pre", "table", "ul", "ol"}

    MAIN = {"main", "article"}     # the page's own content, when the site marks it

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.main_parts: list[str] = []
        self.title = ""
        self._skip = 0
        self._main = 0
        self._in_title = False

    def _emit(self, text: str) -> None:
        self.parts.append(text)
        if self._main:
            self.main_parts.append(text)

    def handle_starttag(self, tag, attrs):
        if tag in self.MAIN:
            self._main += 1
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        if tag in self.BLOCK:
            self._emit("\n")
        if tag in ("h1", "h2", "h3"):
            self._emit("## ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        if tag in self.BLOCK:
            self._emit("\n")
        if tag in self.MAIN and self._main:
            self._main -= 1

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self._emit(data)


def html_to_text(html: str) -> tuple[str, str]:
    parser = _TextExtractor()
    parser.feed(html)
    main = "".join(parser.main_parts)
    # Prefer the marked-up main content (skips menus, language lists, sidebars)
    # unless it is suspiciously short compared with the whole page.
    text = main if len(main.strip()) >= 200 else "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return parser.title.strip(), text.strip()


def fetch(url: str) -> tuple[str, str, str]:
    """Download *url* safely; returns (final_url, content_type, text)."""
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    for _ in range(MAX_REDIRECTS + 1):
        check_public_url(url)
        try:
            resp = session.get(url, timeout=TIMEOUT, allow_redirects=False, stream=True)
        except requests.RequestException as exc:
            raise ToolError(f"無法連線：{exc}")
        if resp.is_redirect or resp.is_permanent_redirect:
            url = urljoin(url, resp.headers.get("Location", ""))
            resp.close()
            continue
        if resp.status_code >= 400:
            resp.close()
            raise ToolError(f"網站回應錯誤 {resp.status_code}")
        body = b""
        for block in resp.iter_content(65536):
            body += block
            if len(body) > MAX_DOWNLOAD:
                break
        resp.close()
        ctype = resp.headers.get("Content-Type", "")
        encoding = resp.encoding if "charset" in ctype.lower() else (resp.apparent_encoding or "utf-8")
        return url, ctype, body.decode(encoding or "utf-8", errors="replace")
    raise ToolError("重新導向次數太多。")


@server.tool(annotations=READ_WEB)
async def fetch_url(url: str, start: int = 0, max_chars: int = DEFAULT_PAGE_CHARS) -> str:
    """讀取網頁並轉成純文字。網頁很長時，用 start 指定從第幾個字開始分段讀。"""
    final_url, ctype, raw = await asyncio.to_thread(fetch, url)
    if "html" in ctype or raw.lstrip()[:200].lower().startswith(("<!doctype html", "<html")):
        title, text = html_to_text(raw)
    elif ctype.startswith("text/") or "json" in ctype or "xml" in ctype:
        title, text = "", raw
    else:
        raise ToolError(f"這不是文字網頁（{ctype or '未知格式'}），目前無法讀取。")
    start = max(0, start)
    max_chars = max(1, min(max_chars, DEFAULT_PAGE_CHARS * 2))
    chunk = text[start:start + max_chars]
    end = start + len(chunk)
    head = f"網址：{final_url}\n" + (f"標題：{title}\n" if title else "")
    tail = f"\n\n[第 {start}–{end} 字，共 {len(text)} 字" + (f"；要繼續讀請用 start={end}]" if end < len(text) else "]")
    return head + "\n" + chunk + tail


# ── web search ──────────────────────────────────────────────────────

class SearchProvider(abc.ABC):
    name = "search"

    @abc.abstractmethod
    def search(self, query: str, count: int) -> list[dict]:
        """Return [{"title", "url", "snippet"}, ...]."""


class BraveSearch(SearchProvider):
    name = "Brave Search"
    ENDPOINT = "https://api.search.brave.com/res/v1/web/search"

    def __init__(self, api_key: str) -> None:
        self._key = api_key

    def search(self, query: str, count: int) -> list[dict]:
        try:
            resp = requests.get(
                self.ENDPOINT,
                params={"q": query, "count": count},
                headers={"Accept": "application/json", "X-Subscription-Token": self._key},
                timeout=TIMEOUT,
            )
        except requests.RequestException as exc:
            raise ToolError(f"搜尋服務連線失敗：{exc}")
        if resp.status_code in (401, 403):
            raise ToolError("Brave Search API key 無效或沒有權限，請使用者檢查 BRAVE_API_KEY。")
        if resp.status_code == 429:
            raise ToolError("搜尋次數超過 Brave Search 的額度限制，請稍後再試。")
        if resp.status_code >= 400:
            raise ToolError(f"搜尋服務回應錯誤 {resp.status_code}")
        results = (resp.json().get("web") or {}).get("results") or []
        return [{"title": r.get("title", ""), "url": r.get("url", ""),
                 "snippet": re.sub(r"<[^>]+>", "", r.get("description", ""))} for r in results]


def get_search_provider() -> SearchProvider | None:
    if config.BRAVE_API_KEY:
        return BraveSearch(config.BRAVE_API_KEY)
    return None


@server.tool(annotations=READ_WEB)
async def web_search(query: str, count: int = 5) -> str:
    """用關鍵字搜尋網路，回傳標題、網址和摘要。需要最新資訊或你不確定的事實時使用；要看全文再用 fetch_url。"""
    provider = get_search_provider()
    if provider is None:
        raise ToolError("網路搜尋還沒設定：請使用者在 .env 填入 BRAVE_API_KEY 後重新啟動。")
    count = max(1, min(count, 10))
    results = await asyncio.to_thread(provider.search, query, count)
    if not results:
        return f"搜尋「{query}」沒有結果。"
    lines = [f"{i}. {r['title']}\n   {r['url']}\n   {r['snippet']}" for i, r in enumerate(results, 1)]
    return f"搜尋「{query}」（{provider.name}）：\n\n" + "\n\n".join(lines)
