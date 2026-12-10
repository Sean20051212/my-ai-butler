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

If the consumer goes away mid-reply (the user pressed stop), whatever was
generated so far is still saved, so the conversation shows what was seen.
"""

from __future__ import annotations

import asyncio

from backend import conversation as convo
from backend import runtime_config
from backend.services.llm import get_assistant_system_prompt, get_dynamic_system_prompt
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


def _auto_title(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= AUTO_TITLE_LEN else line[:AUTO_TITLE_LEN] + "…"


def _clean(token: str) -> str:
    return converter.convert(convo._ARTIFACT_RE.sub("", token))


def _memory_context(memory, history: list[dict]) -> str:
    if memory is None:
        return ""
    recent = [m["content"] for m in history if m["role"] == "user"][-MEMORY_CONTEXT_TURNS:]
    query = "\n".join(recent)
    if not query.strip():
        return ""
    try:
        return memory.query(query)
    except Exception as exc:  # memory is best-effort
        print(f"chat memory query error: {exc}")
        return ""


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


async def stream_reply(store: ConversationStore, conversation_id: str, text: str,
                       state, memory):
    """Async generator of turn events. Raises ConversationNotFound up front."""
    conv = store.get(conversation_id)
    if conv is None:
        raise ConversationNotFound(conversation_id)

    user_msg = store.add_message(conversation_id, "user", text)
    if conv["title"] == DEFAULT_TITLE:
        store.rename(conversation_id, _auto_title(text))
    yield {"type": "user_message", "message": user_msg}

    roleplay = bool(runtime_config.get("roleplay_enabled"))
    history = store.messages(conversation_id, limit=HISTORY_LIMIT)

    system_prompt = get_dynamic_system_prompt(state) if roleplay else get_assistant_system_prompt()
    memory_text = await asyncio.to_thread(_memory_context, memory, history)
    if memory_text:
        system_prompt += f"\n\n【相關記憶】\n{memory_text}"
    messages = [{"role": "system", "content": system_prompt}]
    messages += [{"role": m["role"], "content": m["content"]} for m in history]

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
        _remember(memory, text, reply, emotion_found[0] if emotion_found else "neutral", state)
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


def _remember(memory, user_text: str, reply: str, emotion: str, state) -> None:
    """Write the exchange to long-term memory off the request path (best-effort)."""
    if memory is None:
        return

    def _write():
        try:
            memory.write_memory(user_text, reply, emotion, state)
        except Exception as exc:
            print(f"chat memory write error: {exc}")

    try:
        asyncio.get_running_loop().run_in_executor(None, _write)
    except RuntimeError:
        _write()
