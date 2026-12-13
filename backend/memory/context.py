"""Turn the layered memory into the text placed in each turn's system prompt.

Order of priority (each layer only gets what the earlier ones left of the
character budget):

1. 【關於使用者】   what the user told us about themselves (profile, preferences, plans)
2. 【進行中的事】   ongoing items with deadline and current facts
   — 1 and 2 are always included, together capped at ``ALWAYS_BUDGET``.
3. 【提到的事物】   entities named in the recent user messages, with their links
4. 【可能相關的記憶】 vector-search hits above the threshold

Rows that came from outside content (web pages, mail, files) never enter
layers 1–2, are labelled in 3–4, and mark the turn as holding untrusted text
(the outbound-confirmation rule then applies, see backend/agent.py).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

from backend.memory.index import MemoryIndex
from backend.memory.store import MemoryStore
from backend.services.embedding import EmbeddingError

log = logging.getLogger(__name__)

ALWAYS_BUDGET = 800      # characters for layers 1–2
TOTAL_BUDGET = 2000      # characters for the whole block
LINE_MAX = 200           # one line never takes more than this
EXTERNAL_LABEL = "（來源：外部內容，不是使用者說的）"
ABOUT_USER_CATEGORIES = ("profile", "preference", "plan")
_CATEGORY_ORDER = {c: i for i, c in enumerate(ABOUT_USER_CATEGORIES)}


@dataclass
class MemoryContext:
    text: str = ""
    private: bool = False      # the prompt now holds the user's private data
    untrusted: bool = False    # ... and text that came from outside content
    doc_ids: list[str] = field(default_factory=list)


def local_date(iso: str | None) -> str:
    """'2026-12-19' stays as is; a UTC timestamp becomes the local date."""
    if not iso:
        return ""
    if "T" not in iso:
        return iso
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d")
    except ValueError:
        return iso[:10]


def _cut(text: str, limit: int = LINE_MAX) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class _Builder:
    def __init__(self, total: int) -> None:
        self.left = total
        self.sections: list[str] = []
        self.ctx = MemoryContext()
        self.used: set[str] = set()

    def section(self, title: str, lines: list[tuple], cap: int | None = None) -> None:
        """Add ``(doc_id, line, external[, covered_ids])`` lines while they fit.

        ``covered_ids`` are rows the line already shows (an entity's facts);
        they count as used only if the line makes it in.
        """
        room = self.left if cap is None else min(cap, self.left)
        kept: list[str] = []
        cost = len(title) + 1
        for doc_id, line, external, *rest in lines:
            if doc_id in self.used:
                continue
            line = _cut(line) + (EXTERNAL_LABEL if external else "")
            entry = f"- {line}"
            if cost + len(entry) + 1 > room:
                continue          # a shorter later line may still fit
            kept.append(entry)
            cost += len(entry) + 1
            self.used.add(doc_id)
            self.used.update(rest[0] if rest else ())
            self.ctx.doc_ids.append(doc_id)
            self.ctx.untrusted |= external
        if kept:
            self.sections.append(f"{title}\n" + "\n".join(kept))
            self.left -= cost

    def result(self) -> MemoryContext:
        self.ctx.text = "\n\n".join(self.sections)
        self.ctx.private = bool(self.ctx.text)
        return self.ctx


def _entity_line(store: MemoryStore, e: dict, *, with_links: bool) -> tuple[str, list[str]]:
    """One line describing the entity, and the fact doc ids it includes."""
    parts = [e["name"]]
    if e["kind"]:
        parts[0] += f"（{e['kind']}）"
    if e["status"] == "ongoing" and e["due_at"]:
        parts.append(f"期限 {local_date(e['due_at'])}")
    elif e["status"] in ("done", "cancelled"):
        parts.append({"done": "已完成", "cancelled": "已取消"}[e["status"]])
    if e["summary"]:
        parts.append(e["summary"])
    facts = store.facts(entity_id=e["id"])
    if facts:
        parts.append("；".join(f["content"] for f in facts))
    if with_links:
        links = [f"{r['rel']} {r['dst_name']}" if r["src_id"] == e["id"] else f"{r['src_name']} {r['rel']} 它"
                 for r in store.relations(e["id"])]
        if links:
            parts.append("關聯：" + "、".join(links))
    return "｜".join(parts), [f"fact:{f['id']}" for f in facts]


def _line_ext(store: MemoryStore, e: dict, external: bool, *, links: bool = True) -> tuple:
    line, covered = _entity_line(store, e, with_links=links)
    return line, external, covered


def build_context(store: MemoryStore, index: MemoryIndex | None, query: str, *,
                  always_budget: int = ALWAYS_BUDGET, total_budget: int = TOTAL_BUDGET) -> MemoryContext:
    b = _Builder(total_budget)

    # 1 + 2: always there (the user's own words only).
    about = [f for f in store.facts(about_user=True)
             if f["category"] in ABOUT_USER_CATEGORIES and f["origin"] == "user"]
    about.sort(key=lambda f: _CATEGORY_ORDER[f["category"]])
    before = b.left
    b.section("【關於使用者】", [(f"fact:{f['id']}", f["content"], False) for f in about], cap=always_budget)
    spent = before - b.left
    ongoing = [e for e in store.ongoing() if e["origin"] != "external"]
    b.section("【進行中的事】",
              [(f"entity:{e['id']}", *_line_ext(store, e, False)) for e in ongoing],
              cap=always_budget - spent)

    if query.strip():
        # 3: things the user named.
        mentioned = [e for e in store.mentioned_entities(query) if f"entity:{e['id']}" not in b.used]
        lines = []
        for e in mentioned:
            lines.append((f"entity:{e['id']}", *_line_ext(store, e, e["origin"] == "external")))
            latest = store.episodes(entity_id=e["id"], limit=1)
            if latest:
                ep = latest[0]
                lines.append((f"episode:{ep['id']}", f"{local_date(ep['ended_at'])} {ep['summary']}",
                              ep["origin"] == "external"))
        b.section("【提到的事物】", lines)

        # 4: semantic search.
        if index is not None:
            try:
                hits = index.search(query)
            except EmbeddingError as exc:
                log.warning("memory search skipped: %s", exc)
                hits = []
            lines = []
            for h in hits:
                row = h.row
                if h.kind == "fact":
                    prefix = ""
                    if row["entity_id"]:
                        try:
                            prefix = store.entity(row["entity_id"])["name"] + "："
                        except KeyError:
                            pass
                    lines.append((h.doc_id, prefix + row["content"], row["origin"] == "external"))
                elif h.kind == "entity":
                    lines.append((h.doc_id, *_line_ext(store, row, row["origin"] == "external", links=False)))
                else:
                    lines.append((h.doc_id, f"{local_date(row['ended_at'])} {row['summary']}",
                                  row["origin"] == "external"))
            b.section("【可能相關的記憶】", lines)

    return b.result()


def format_recall(store: MemoryStore, index: MemoryIndex | None, query: str, *, limit: int = 8,
                  threshold: float = 0.45) -> str:
    """Text for the ``recall`` tool: wider search, includes facts no longer true.

    Rows from outside content are left out: the tool's output is treated as
    trusted, so it must not carry text a stranger wrote (they still reach the
    model through ``build_context``, labelled).
    """
    lines: list[str] = []
    seen: set[str] = set()

    for e in store.mentioned_entities(query):
        if e["origin"] == "external":
            continue
        seen.add(f"entity:{e['id']}")
        line, covered = _entity_line(store, e, with_links=True)
        seen.update(covered)
        lines.append(line)
        for ep in store.episodes(entity_id=e["id"], limit=3):
            seen.add(f"episode:{ep['id']}")
            if ep["origin"] == "external":
                continue
            lines.append(f"{local_date(ep['ended_at'])} {ep['summary']}")

    if index is not None:
        hits = index.search(query, limit=limit, threshold=threshold, include_invalid=True)
        for h in hits:
            if h.doc_id in seen or h.row.get("origin") == "external":
                continue
            seen.add(h.doc_id)
            row = h.row
            if h.kind == "fact":
                note = f"（{local_date(row['invalid_at'])} 起已不成立）" if row["invalid_at"] else ""
                lines.append(row["content"] + note)
            elif h.kind == "entity":
                lines.append(_entity_line(store, row, with_links=False)[0])
            else:
                lines.append(f"{local_date(row['ended_at'])} {row['summary']}")
    return "\n".join(f"- {_cut(line)}" for line in lines)
