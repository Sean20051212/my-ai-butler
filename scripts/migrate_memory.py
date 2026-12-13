"""Move the old memory into the layered memory (phase 3, step 6).

Sources:
- the old notes: ``{OBSIDIAN_VAULT_PATH}/AI-Butler-Memory/YYYY-MM-DD.md``
  (one entry per exchange; 「芙寧娜」/「助理」 lines are the assistant's);
- text-chat conversations from before automatic consolidation (replies that
  already carry ``meta.memory`` were consolidated when they happened).

Every exchange is consolidated like a live turn (backend/memory/consolidate.py),
dated on the day it happened so 「週五」 resolves against that week. Exchanges
in which tools ran count as outside content.

    python scripts/migrate_memory.py            preview: counts only, nothing sent or written
    python scripts/migrate_memory.py --run      consolidate and write (asks to confirm)
    python scripts/migrate_memory.py --run --model local    use the local Ollama model

Progress is kept in data/memory_migration.json, so a stopped run resumes.
Nothing from your memory is printed: only counts.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend import config, runtime_config  # noqa: E402

PROGRESS_PATH = config.PROJECT_DIR / "data" / "memory_migration.json"
NOTES_DIR = "AI-Butler-Memory"
_ENTRY_RE = re.compile(r"^## (\d{1,2}:\d{2})", re.M)
_USER_RE = re.compile(r"^\*\*(?:你說|使用者)：\*\*\s?", re.M)
_REPLY_RE = re.compile(r"^\*\*(?:芙寧娜|助理)：\*\*\s?", re.M)
_STATS_RE = re.compile(r"^\*\[trust:.*$", re.M)


@dataclass
class Exchange:
    key: str            # stable id for the progress file
    day: date
    user: str
    reply: str
    conversation_id: str
    untrusted: bool = False


def parse_note(text: str) -> list[tuple[str, str, str]]:
    """(time, user, reply) for each entry of one day's note."""
    out = []
    starts = [m.start() for m in _ENTRY_RE.finditer(text)] + [len(text)]
    for a, b in zip(starts, starts[1:]):
        block = text[a:b]
        clock = _ENTRY_RE.match(block).group(1)
        u, r = _USER_RE.search(block), _REPLY_RE.search(block)
        if not u or not r or r.start() < u.end():
            continue
        user = block[u.end():r.start()].strip()
        reply = _STATS_RE.sub("", block[r.end():]).strip()
        if user and reply:
            out.append((clock, user, reply))
    return out


def from_notes(vault: str) -> list[Exchange]:
    folder = Path(vault) / NOTES_DIR
    if not vault or not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob("*.md")):
        try:
            day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        for i, (clock, user, reply) in enumerate(parse_note(path.read_text(encoding="utf-8"))):
            out.append(Exchange(f"note:{path.stem}:{i}", day, user, reply, f"notes-{path.stem}"))
    return out


def from_conversations(db_path: Path) -> list[Exchange]:
    if not db_path.exists():
        return []
    from backend.storage.conversations import ConversationStore
    store = ConversationStore(db_path)
    out = []
    try:
        for conv in store.list():
            msgs = store.messages(conv["id"])
            i = 0
            while i < len(msgs):
                if msgs[i]["role"] != "user":
                    i += 1
                    continue
                user = msgs[i]
                j = i + 1
                tools, reply = False, None
                while j < len(msgs) and msgs[j]["role"] != "user":
                    if msgs[j]["role"] == "tool":
                        tools = True
                    elif msgs[j]["role"] == "assistant" and msgs[j]["content"].strip():
                        reply = msgs[j]
                    j += 1
                done_live = reply is not None and "memory" in (reply.get("meta") or {})
                if reply is not None and not done_live:
                    out.append(Exchange(f"chat:{user['id']}", date.fromisoformat(user["created_at"][:10]),
                                        user["content"], reply["content"], conv["id"], untrusted=tools))
                i = j
    finally:
        store.close()
    return out


def load_progress() -> set[str]:
    try:
        return set(json.loads(PROGRESS_PATH.read_text(encoding="utf-8"))["done"])
    except (OSError, ValueError, KeyError):
        return set()


def save_progress(done: set[str]) -> None:
    PROGRESS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PROGRESS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps({"done": sorted(done)}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(PROGRESS_PATH)


def make_llm(which: str):
    from backend.services.llm.providers.cloud_provider import CloudLLMProvider
    from backend.services.llm.providers.ollama_provider import OllamaProvider
    if which == "local" or runtime_config.get("llm_provider") != "cloud":
        return OllamaProvider(model=runtime_config.get("chat_model")), f"本地 {runtime_config.get('chat_model')}"
    p = runtime_config.active_cloud_provider()
    if not p:
        raise SystemExit("設定裡沒有外部模型；改用 --model local")
    return CloudLLMProvider(base_url=p["base_url"], api_key=p.get("api_key", ""), model=p["model"]), \
        f"{p['name']}（{p['model']}）"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", action="store_true", help="really consolidate and write")
    ap.add_argument("--model", choices=("chat", "local"), default=runtime_config.get("memory_llm") or "chat")
    ap.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    ap.add_argument("--limit", type=int, default=0, help="only this many exchanges (for a trial)")
    args = ap.parse_args()

    notes = from_notes(config.OBSIDIAN_VAULT_PATH)
    chats = from_conversations(config.CONVERSATIONS_DB_PATH)
    done = load_progress()
    todo = sorted((x for x in notes + chats if x.key not in done), key=lambda x: (x.day, x.key))
    if args.limit:
        todo = todo[:args.limit]

    def span(xs):
        return f"{min(x.day for x in xs)} ～ {max(x.day for x in xs)}" if xs else "—"

    print(f"舊筆記：{len(notes)} 段（{span(notes)}）")
    print(f"文字聊天（還沒整理過的）：{len(chats)} 段（{span(chats)}），其中用過工具的 {sum(x.untrusted for x in chats)} 段")
    print(f"已經搬過：{len(done)} 段；這次要整理：{len(todo)} 段，"
          f"約 {sum(len(x.user) + len(x.reply) for x in todo)} 字")
    if not todo:
        return
    llm, label = make_llm(args.model)
    print(f"整理模型：{label}")
    if not args.run:
        print("\n這是預覽，什麼都沒有送出或寫入。要真的搬，加上 --run。")
        return
    if not args.yes and input("確定開始？內容會送到上面的整理模型（y/N）").strip().lower() != "y":
        return

    from backend.memory.consolidate import Turn, consolidate
    from backend.memory.service import LayeredMemory
    mem = LayeredMemory.create(config.MEMORY_DB_PATH)
    if mem.store is None:
        raise SystemExit("記憶資料庫打不開")
    added = refused = failed = 0
    t0 = time.time()
    try:
        for n, x in enumerate(todo, 1):
            out = consolidate(mem.store, None, llm, Turn(
                user_text=x.user, reply=x.reply, conversation_id=x.conversation_id,
                untrusted=x.untrusted, today=x.day))
            if out.error:
                failed += 1      # not marked done: a later run retries it
            else:
                done.add(x.key)
                added += sum(1 for c in out.changes if c.kind != "episode")
                refused += len(out.refused)
            if n % 10 == 0 or n == len(todo):
                save_progress(done)
                print(f"  {n}/{len(todo)}　記住 {added} 項　擋下機密 {refused}　失敗 {failed}　"
                      f"{time.time() - t0:.0f} 秒", flush=True)
    finally:
        save_progress(done)
        stale = [e for e in mem.store.ongoing() if e["due_at"] and e["due_at"] < date.today().isoformat()]
        print(f"\n完成。期限已過但還標成進行中的事：{len(stale)} 項（到設定 → 記憶 → 進行中 確認）")
        if mem.index is not None:
            print("更新向量索引中…")
            result = mem.index.sync()
            print(f"向量索引：新增 {result.embedded}" + (f"，未完成：{result.error}" if result.error else ""))
        mem.close()


if __name__ == "__main__":
    main()
