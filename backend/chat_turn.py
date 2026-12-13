"""One text-chat turn for the chat UI, as a stream of events.

The voice pipeline (``backend.conversation`` / ``conversation_manager``) is
built around sentences, audio and barge-in. Text chat is simpler: save the
user message, stream the model's tokens, save the reply. The event shapes are
the contract with the UI and are designed to grow into the agent loop later
(``thinking`` / ``tool_call`` / ``tool_result`` will join them):

    {"type": "user_message", "message": {...}}     the stored user message
    {"type": "emotion", "emotion": "happy"}        roleplay mode only
    {"type": "token", "text": "..."}               a piece of the reply
    {"type": "done", "message": {...}}             the stored assistant message
    {"type": "error", "error": "..."}              the turn failed

In assistant mode (roleplay off) with tools available, the turn runs the agent
loop instead (backend/agent.py), which adds ``thinking`` / ``tool_call`` /
``tool_result`` events. Roleplay stays plain chat for now: the role card is
written for a companion that "can only chat".

If the consumer goes away mid-reply (the user pressed stop), whatever was
generated so far is still saved, so the conversation shows what was seen.
"""

from __future__ import annotations

import asyncio

from backend import conversation as convo
from backend import runtime_config
from backend.agent import AgentTurn
from backend.memory.consolidate import Turn
from backend.memory.context import MemoryContext
from backend.services.llm import get_assistant_system_prompt, get_dynamic_system_prompt
from backend.services.llm.base import BaseLLMProvider
from backend.services.llm.parsing import parse_emotion_tag, try_resolve_emotion_prefix
from backend.storage.conversations import (
    DEFAULT_TITLE,
    ConversationNotFound,
    ConversationStore,
)
from backend.utils.text import converter

# Past messages sent to the model with each turn (user + assistant).
HISTORY_LIMIT = 20
# Recent user messages folded into the memory-retrieval query.
MEMORY_CONTEXT_TURNS = 3
AUTO_TITLE_LEN = 30


def to_llm_messages(history: list[dict]) -> list[dict]:
    """Stored messages → OpenAI chat messages, keeping tool exchanges valid.

    An assistant message that requested tools must be followed by one ``tool``
    message per call, and a ``tool`` message must answer a preceding request;
    APIs reject anything else. History is cut to the last N messages, which can
    split such an exchange, so incomplete exchanges are dropped here.
    """
    out: list[dict] = []
    i = 0
    while i < len(history):
        m = history[i]
        meta = m.get("meta") or {}
        if m["role"] == "tool":
            i += 1                       # orphan result: its request was cut off
            continue
        calls = meta.get("tool_calls") if m["role"] == "assistant" else None
        if calls:
            ids = {c.get("id") for c in calls}
            j = i + 1
            results = []
            while j < len(history) and history[j]["role"] == "tool":
                results.append(history[j])
                j += 1
            answered = {(r.get("meta") or {}).get("tool_call_id") for r in results}
            if ids <= answered:
                out.append({"role": "assistant", "content": m["content"] or None, "tool_calls": calls})
                out += [{"role": "tool", "tool_call_id": r["meta"]["tool_call_id"], "content": r["content"]}
                        for r in results if (r.get("meta") or {}).get("tool_call_id") in ids]
            elif m["content"]:
                out.append({"role": "assistant", "content": m["content"]})
            i = j
            continue
        out.append({"role": m["role"], "content": m["content"]})
        i += 1
    return out


def _auto_title(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= AUTO_TITLE_LEN else line[:AUTO_TITLE_LEN] + "…"


def _clean(token: str) -> str:
    return converter.convert(convo._ARTIFACT_RE.sub("", token))


def _memory_context(memory, history: list[dict]) -> MemoryContext:
    """Memories for this turn, looked up with the last few user messages."""
    if memory is None:
        return MemoryContext()
    recent = [m["content"] for m in history
              if m["role"] == "user" and isinstance(m.get("content"), str)][-MEMORY_CONTEXT_TURNS:]
    try:
        return memory.context("\n".join(recent))
    except Exception as exc:  # memory is best-effort
        print(f"chat memory query error: {exc}")
        return MemoryContext()


async def _strip_emotion(tokens, found: list):
    """Drop a leading ``[emotion]`` tag from a token stream; report it in *found*."""
    buffer, resolved = "", False
    async for token in tokens:
        if resolved:
            yield token
            continue
        buffer += token
        outcome = try_resolve_emotion_prefix(buffer)
        if outcome is not None:
            resolved = True
            found.append(outcome[0])
            if outcome[1]:
                yield outcome[1]
    if not resolved:
        emotion, rest = parse_emotion_tag(buffer)
        found.append(emotion)
        if rest:
            yield rest


def _supports_tools(llm) -> bool:
    impl = getattr(type(llm), "chat_events", None)
    return impl is not None and impl is not BaseLLMProvider.chat_events


async def stream_reply(store: ConversationStore, conversation_id: str, text: str,
                       state, memory, tools=None, confirm=None):
    """Async generator of turn events. Raises ConversationNotFound up front.

    *tools* is the app's ToolManager (None → plain chat); *confirm* is the
    callback that asks the user before a tool that changes things runs.
    """
    conv = store.get(conversation_id)
    if conv is None:
        raise ConversationNotFound(conversation_id)

    user_msg = store.add_message(conversation_id, "user", text)
    if conv["title"] == DEFAULT_TITLE:
        store.rename(conversation_id, _auto_title(text))
    yield {"type": "user_message", "message": user_msg}

    roleplay = bool(runtime_config.get("roleplay_enabled"))
    history = store.messages(conversation_id, limit=HISTORY_LIMIT)

    llm = convo.llm_provider
    use_agent = (not roleplay and tools is not None and bool(tools.tools())
                 and _supports_tools(llm))
    if roleplay:
        system_prompt = get_dynamic_system_prompt(state)
    else:
        system_prompt = get_assistant_system_prompt(tools_enabled=use_agent)
    # Memories go into every turn (the memory tool can dig deeper).
    mem = await asyncio.to_thread(_memory_context, memory, history)
    if mem.text:
        system_prompt += f"\n\n{mem.text}"
    messages = [{"role": "system", "content": system_prompt}]
    messages += to_llm_messages(history)

    if use_agent:
        turn = AgentTurn(llm=llm, tools=tools, store=store, conversation_id=conversation_id,
                         messages=messages, clean=_clean, confirm=confirm,
                         # Memories are private; ones taken from web pages or
                         # mail also count as text written by others.
                         private_context=mem.private, untrusted_context=mem.untrusted)
        try:
            async for event in turn.events():
                yield event
            if turn.final_message:
                _remember(memory, store, conversation_id, user_msg, turn.final_message,
                          untrusted=turn.untrusted_seen)
        except Exception as exc:
            turn.save_partial()
            yield {"type": "error", "error": f"{type(exc).__name__}: {exc}"}
        finally:
            turn.save_partial()       # no-op unless stopped mid-round
        return

    parts: list[str] = []
    saved = False           # the assistant reply (full or partial) is stored
    emotion_sent = False
    emotion_found: list[str] = []
    try:
        tokens = convo.llm_provider.chat_stream(messages)
        if roleplay:
            tokens = _strip_emotion(tokens, emotion_found)
        async for token in tokens:
            if emotion_found and not emotion_sent:
                # Emit the emotion once, right before the first piece of text.
                emotion_sent = True
                yield {"type": "emotion", "emotion": emotion_found[0]}
            piece = _clean(token)
            if not piece:
                continue
            parts.append(piece)
            yield {"type": "token", "text": piece}

        reply = "".join(parts).strip()
        if not reply:
            yield {"type": "error", "error": "模型沒有回傳任何內容。"}
            saved = True
            return
        assistant_msg = store.add_message(conversation_id, "assistant", reply)
        saved = True
        yield {"type": "done", "message": assistant_msg}
        _remember(memory, store, conversation_id, user_msg, assistant_msg,
                  untrusted=mem.untrusted)
    except Exception as exc:
        if not saved:
            _save_partial(store, conversation_id, parts)
            saved = True
        yield {"type": "error", "error": f"{type(exc).__name__}: {exc}"}
    finally:
        # Reached on stop / disconnect (generator closed early): keep what was shown.
        if not saved:
            _save_partial(store, conversation_id, parts)


def _save_partial(store: ConversationStore, conversation_id: str, parts: list[str]) -> None:
    partial = "".join(parts).strip()
    if not partial:
        return
    try:
        store.add_message(conversation_id, "assistant", partial)
    except Exception as exc:
        print(f"chat partial save error: {exc}")


def _tools_used(store: ConversationStore, conversation_id: str, after_id: int) -> list[str]:
    """Names of the tools that ran in this turn (their output stays out of memory)."""
    try:
        msgs = store.messages(conversation_id, limit=HISTORY_LIMIT * 2)
    except ConversationNotFound:
        return []
    return [(m.get("meta") or {}).get("name", "?") for m in msgs
            if m["role"] == "tool" and m["id"] > after_id]


def _remember(memory, store: ConversationStore, conversation_id: str, user_msg: dict,
              reply_msg: dict, *, untrusted: bool) -> None:
    """Tidy this exchange into long-term memory, off the request path.

    The changes are stored on the reply's ``meta["memory"]`` so the chat can
    show 「已更新記憶」 under it. *untrusted*: outside content was in play
    this turn, so the reply may carry a stranger's words (see consolidate.py).
    """
    if memory is None or not hasattr(memory, "consolidate"):
        return
    turn = Turn(user_text=user_msg["content"], reply=reply_msg["content"],
                conversation_id=conversation_id, user_message_id=user_msg["id"],
                tools_used=_tools_used(store, conversation_id, user_msg["id"]),
                untrusted=untrusted)   # persona: set once persona cards exist (phase 4)
    if not getattr(memory, "enabled", True):
        return
    llm = convo.memory_llm()
    # Lets the chat know a 「已更新記憶」 line may still appear under this reply.
    store.update_meta(reply_msg["id"], memory={"pending": True})

    def _write():
        result = None
        try:
            outcome = memory.consolidate(turn, llm)
            if outcome is not None and outcome.noteworthy:
                result = outcome.to_meta()
        except Exception as exc:
            print(f"chat memory write error: {exc}")
        finally:
            try:
                store.update_meta(reply_msg["id"], memory=result)
            except Exception as exc:
                print(f"chat memory note error: {exc}")

    try:
        asyncio.get_running_loop().run_in_executor(None, _write)
    except RuntimeError:
        _write()
