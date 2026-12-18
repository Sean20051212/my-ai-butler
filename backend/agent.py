"""The agent loop: think → call tools → observe → think again → answer.

One user turn may take several model calls. Each round the model either
answers (done) or asks for tools; requested tools run, their results go back
into the conversation, and the model is called again — up to MAX_STEPS rounds,
after which it must answer with what it has.

Everything the loop does is stored as it happens (assistant tool requests and
tool results as their own messages), so a stopped or failed turn leaves a
consistent conversation, and reloading shows what really happened.

Events yielded (on top of chat_turn's user_message / error):

    {"type": "thinking", "text": "..."}       the model's reasoning, streamed
    {"type": "token", "text": "..."}          visible reply text, streamed (the
                                              hidden <voice> block is removed)
    {"type": "tool_call", "call": {...}}      a tool is about to run (or be confirmed)
    {"type": "confirm_request", "id", "name", "arguments"}
                                              waiting for the user's yes/no
                                              (answer: POST /conversations/{id}/confirm)
    {"type": "tool_result", "id", "ok", "summary", "truncated"}
    {"type": "voice", "emotion", "text"}      what to say aloud / the expression
                                              (backend/persona/voice.py), before done
    {"type": "done", "message": {...}}        the stored final answer (meta.voice)
"""

from __future__ import annotations

import json
from collections.abc import Callable
from urllib.parse import unquote

from backend.confirmations import ConfirmationBroker
from backend.persona.voice import VoiceSplitter, voice_for
from backend.storage.conversations import ConversationStore
from backend.tools.manager import ToolManager

MAX_STEPS = 8                # model calls that may request tools, per user turn
SUMMARY_CHARS = 600          # tool output shown in the UI event (the model gets it all)

LIMIT_NOTE = ("（系統提示：這一輪已經使用太多次工具。請不要再呼叫工具，"
              "直接根據目前取得的資訊回答使用者，並說明還缺少哪些資訊。）")
NEEDS_CONFIRM_UNSUPPORTED = "這個動作需要使用者同意，但目前還無法詢問使用者，所以沒有執行。請告訴使用者你原本想做什麼。"
DENIED = "使用者拒絕了這個動作，所以沒有執行。請尊重使用者的決定，不要再試同樣的動作，詢問是否要換個做法。"
TIMED_OUT = "使用者一段時間沒有回應，所以沒有執行這個動作。請告訴使用者你原本想做什麼，等使用者回來再確認。"


def _display_args(raw: str):
    try:
        return json.loads(raw) if raw.strip() else {}
    except ValueError:
        return raw


# Tools whose only outbound payload is the URL they fetch. When that URL is
# quoted word for word from the user's messages or from public results (search
# hits, web pages), fetching it can't carry private data out: an injected
# instruction would have to make the model build a new URL. So the outbound
# confirmation is skipped for it.
URL_TOOLS = {("web", "fetch_url")}


def quoted_url(url, texts: list[str]) -> bool:
    """*url* appears verbatim (ignoring %-encoding) in one of *texts*."""
    if not isinstance(url, str):
        return False
    url = url.strip()
    if not url.lower().startswith(("http://", "https://")) or len(url) < 10:
        return False
    candidates = {unquote(url)}
    if url.endswith("/") and url.count("/") == 3:          # "https://a.com/" for "https://a.com"
        candidates.add(unquote(url[:-1]))
    texts = [unquote(t) for t in texts if t]
    return any(c in t for c in candidates for t in texts)


class AgentTurn:
    """Runs one user turn. Use ``events()``; call ``save_partial()`` if the
    consumer stops early (chat_turn does this in its ``finally``)."""

    def __init__(self, *, llm, tools: ToolManager, store: ConversationStore,
                 conversation_id: str, messages: list[dict],
                 clean: Callable[[str], str] = lambda s: s,
                 confirm: ConfirmationBroker | None = None,
                 private_context: bool = False,
                 untrusted_context: bool = False) -> None:
        self.llm = llm
        self.tools = tools
        self.store = store
        self.cid = conversation_id
        self.messages = messages
        self.clean = clean
        self.confirm = confirm
        self.round_text: list[str] = []     # visible text of the round in progress
        self.round_voice: VoiceSplitter = VoiceSplitter()
        # What the conversation already holds decides when going online needs
        # the user's OK (see ToolManager.confirmation_reason):
        #   private_data_seen — the user's files, mail, … (or *private_context*:
        #                       private text in the prompt itself, e.g. memories)
        #   untrusted_seen    — text written by others (web pages, mail, files;
        #                       or *untrusted_context*: memories taken from such text)
        names = {}                          # tool_call_id → tool name, from history
        for m in messages:
            if m.get("role") == "assistant":
                for c in m.get("tool_calls") or []:
                    names[c.get("id")] = c.get("function", {}).get("name", "")
        earlier = [tools.get(n) for n in names.values()]
        self.private_data_seen = private_context or any(i is not None and i.private_data for i in earlier)
        self.untrusted_seen = untrusted_context or any(i is not None and i.untrusted_output for i in earlier)
        # Text a fetched URL may be quoted from: the user's words, public results.
        self.quotable: list[str] = [m["content"] for m in messages
                                    if m.get("role") == "user" and isinstance(m.get("content"), str)]
        for m in messages:
            if m.get("role") == "tool" and isinstance(m.get("content"), str):
                info = tools.get(names.get(m.get("tool_call_id"), ""))
                if info is not None and not info.private_data:
                    self.quotable.append(m["content"])
        self.final_message: dict | None = None
        self.finished = False

    def _quoted_url(self, info, call) -> bool:
        if (info.server, info.name) not in URL_TOOLS:
            return False
        args = _display_args(call.arguments)
        if not isinstance(args, dict) or set(args) - {"url", "max_chars", "start"}:
            return False                    # anything else could carry data too
        return quoted_url(args.get("url"), self.quotable)

    def save_partial(self) -> None:
        """Store the visible text of an interrupted round (if any)."""
        if self.finished:
            return
        text = "".join(self.round_text).strip()
        self.round_text = []
        self.finished = True
        if text:
            try:
                self.store.add_message(self.cid, "assistant", text)
            except Exception as exc:
                print(f"agent partial save error: {exc}")

    async def events(self):
        schemas = self.tools.openai_tools()
        for step in range(MAX_STEPS + 1):
            last = step == MAX_STEPS
            if last:
                self.messages.append({"role": "user", "content": LIMIT_NOTE})
            calls, thought = [], False
            async for ev in self._round(None if last else schemas, think=None):
                if ev["type"] == "_calls":
                    calls = ev["calls"]
                else:
                    thought = thought or ev["type"] == "thinking"
                    yield ev
            text = "".join(self.round_text).strip()
            if not calls and not text and thought:
                # Qwen3.5 in thinking mode sometimes writes its whole answer into
                # the reasoning channel after a tool result, leaving the reply
                # empty. Ask again once with thinking off.
                async for ev in self._round(None if last else schemas, think=False):
                    if ev["type"] == "_calls":
                        calls = ev["calls"]
                    else:
                        yield ev
                text = "".join(self.round_text).strip()
            if not calls:
                self.round_text = []
                self.finished = True
                if not text:
                    yield {"type": "error", "error": "模型沒有回傳任何內容。"}
                    return
                voice = voice_for(self.round_voice, text)
                self.final_message = self.store.add_message(self.cid, "assistant", text,
                                                            meta={"voice": voice})
                yield {"type": "voice", **voice}
                yield {"type": "done", "message": self.final_message}
                return

            # The model asked for tools: record the request, then run each one.
            tool_calls = [c.to_message() for c in calls]
            self.store.add_message(self.cid, "assistant", text, meta={"tool_calls": tool_calls})
            self.round_text = []
            self.messages.append({"role": "assistant", "content": text or None, "tool_calls": tool_calls})
            for call in calls:
                async for ev in self._run_call(call):
                    yield ev

        self.finished = True   # unreachable: the last round has no tools

    async def _round(self, schemas, think):
        """One model call, as UI events plus a private {"type": "_calls"} at the end."""
        self.round_text = []
        self.round_voice = splitter = VoiceSplitter()
        calls = []
        async for ev in self.llm.chat_events(self.messages, tools=schemas, think=think):
            if ev.kind == "reasoning":
                piece = self.clean(ev.data)
                if piece:
                    yield {"type": "thinking", "text": piece}
            elif ev.kind == "text":
                piece = splitter.feed(self.clean(ev.data))
                if piece:
                    self.round_text.append(piece)
                    yield {"type": "token", "text": piece}
            elif ev.kind == "tool_calls":
                calls = ev.data
        tail = splitter.finish()
        if tail:
            self.round_text.append(tail)
            yield {"type": "token", "text": tail}
        yield {"type": "_calls", "calls": calls}

    async def _run_call(self, call):
        info = self.tools.get(call.name)
        reason = self.tools.confirmation_reason(call.name, self.private_data_seen, self.untrusted_seen)
        if reason == "outbound" and info is not None and self._quoted_url(info, call):
            reason = None
        needs_confirm = reason is not None
        yield {"type": "tool_call", "call": {
            "id": call.id, "name": call.name,
            "server": info.server if info else None, "tool": info.name if info else call.name,
            "arguments": _display_args(call.arguments), "needs_confirmation": needs_confirm,
            "confirm_reason": reason,
        }}

        if needs_confirm and info is not None:
            allowed, note = False, NEEDS_CONFIRM_UNSUPPORTED
            if self.confirm is not None:
                # Register first, then tell the UI, then wait: an answer can't
                # arrive before anyone is listening for it.
                future = self.confirm.open(self.cid, call.id)
                try:
                    yield {"type": "confirm_request", "id": call.id, "name": call.name,
                           "server": info.server, "tool": info.name,
                           "description": info.description, "reason": reason,
                           "arguments": _display_args(call.arguments)}
                    allowed, why = await self.confirm.wait(self.cid, call.id, future)
                finally:
                    # Also reached when the user stops while the card is showing.
                    self.confirm.discard(self.cid, call.id, future)
                note = TIMED_OUT if why == "timeout" else DENIED
            if not allowed:
                ok, text, truncated = False, note, False
            else:
                outcome = await self.tools.call(call.name, call.arguments)
                ok, text, truncated = not outcome.is_error, outcome.text, outcome.truncated
        else:
            outcome = await self.tools.call(call.name, call.arguments)
            ok, text, truncated = not outcome.is_error, outcome.text, outcome.truncated

        if ok and info is not None:
            self.private_data_seen |= info.private_data
            self.untrusted_seen |= info.untrusted_output
            if not info.private_data:
                self.quotable.append(text)
        content = text if ok else f"[錯誤] {text}"
        self.store.add_message(self.cid, "tool", content,
                               meta={"tool_call_id": call.id, "name": call.name, "ok": ok})
        self.messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
        summary = text if len(text) <= SUMMARY_CHARS else text[:SUMMARY_CHARS] + "…"
        yield {"type": "tool_result", "id": call.id, "ok": ok, "summary": summary,
               "truncated": truncated}
