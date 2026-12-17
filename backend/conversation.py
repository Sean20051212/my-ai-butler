"""One turn of conversation, transport-agnostic.

``run_turn`` holds the full perceive → think → speak pipeline that used to live
inline in the ``/chat`` route.  Pulling it out lets both the HTTP endpoint and
the WebSocket endpoint drive the same brain without duplicating logic.

The heavy service singletons (LLM, vision, TTS cache) are created once at import
and shared across transports; tests monkeypatch them here.
"""

import asyncio
import base64
import re
import time
from datetime import date

from backend import runtime_config
from backend.memory.consolidate import Turn
from backend.memory.context import MemoryContext
from backend.models.character import CharacterState
from backend.persona.defaults import DEFAULT_PERSONA
from backend.services.llm.prompts import build_voice_prompt
from backend.services.llm.parsing import parse_emotion_tag, try_resolve_emotion_prefix
from backend.services.llm.providers.cloud_provider import CloudLLMProvider
from backend.services.llm.providers.ollama_provider import OllamaProvider
from backend.services.sentence_segmenter import SentenceSegmenter
from backend.services.tts import TTSCache, get_tts_provider
from backend.services.tts_task_queue import TTSTaskQueue
from backend.services.vision import get_vision_chain
from backend.utils.text import converter


def _build_llm():
    """Build the active LLM provider from the current runtime settings."""
    if runtime_config.get("llm_provider") == "cloud":
        prov = runtime_config.active_cloud_provider()
        if prov:
            return CloudLLMProvider(
                base_url=prov["base_url"], api_key=prov.get("api_key", ""), model=prov["model"],
            )
        return CloudLLMProvider()  # nothing configured → fall back to .env defaults
    return OllamaProvider(model=runtime_config.get("chat_model"))


llm_provider = _build_llm()

# The app's PersonaStore (backend/persona/store.py), set at startup.
persona_store = None


def active_persona() -> dict:
    """The persona card in use; the built-in one when the store isn't there."""
    if persona_store is not None:
        try:
            return persona_store.active()
        except Exception as exc:  # a broken card must not break the chat
            print(f"persona load error: {exc}")
    return dict(DEFAULT_PERSONA)


def memory_llm():
    """The model that tidies memory after each turn (setting ``memory_llm``)."""
    if runtime_config.get("memory_llm") == "local" and not isinstance(llm_provider, OllamaProvider):
        return OllamaProvider(model=runtime_config.get("chat_model"))
    return llm_provider


def reload_llm() -> str:
    """Rebuild the active LLM provider (call after the settings change)."""
    global llm_provider
    llm_provider = _build_llm()
    return type(llm_provider).__name__


vision_chain = get_vision_chain()
tts_cache    = TTSCache(get_tts_provider())

# Model artefacts to strip before parsing the reply JSON.
_ARTIFACT_RE = re.compile(
    r"(/INFO/|<\|im_start\|>|<\|im_end\|>|<\|.*?\|>|\[System\]|\[Assistant\])"
)


_vision_refreshing = False
_last_vision_refresh = 0.0
# Screen awareness is background and coarse; refresh at most this often so the
# last-resort VLM (llava) isn't reloaded constantly. Two-minute-stale is fine.
_VISION_REFRESH_INTERVAL = 120.0


def _refresh_vision_in_background(state) -> None:
    """Capture screen context off the critical path.

    Perception (DOM → accessibility → VLM) costs ~3.5s and used to block every
    reply. Instead we kick it off in the background and let this turn use the
    last captured result (``state.latest_vision``); it updates for the next
    turn. Throttled and single-flight so the VLM isn't run every turn.
    """
    global _vision_refreshing, _last_vision_refresh
    now = time.monotonic()
    if _vision_refreshing or (now - _last_vision_refresh) < _VISION_REFRESH_INTERVAL:
        return
    _vision_refreshing = True
    _last_vision_refresh = now

    async def _run():
        global _vision_refreshing
        try:
            vision = await asyncio.to_thread(vision_chain.capture)
            if vision is not None:
                state.latest_vision = vision
        except Exception as exc:  # pragma: no cover - perception is best-effort
            print(f"vision refresh error: {exc}")
        finally:
            _vision_refreshing = False

    asyncio.create_task(_run())


# How many recent user turns to fold into the memory-retrieval query. Retrieving
# on a rolling window (not the lone latest utterance) so elliptical follow-ups
# ("那牠呢？", "所以呢") still pull the right context instead of embedding a
# pronoun in a vacuum. Groundwork for free-form conversation — see
# plan-freeform-conversation.md (Phase 0).
_MEMORY_CONTEXT_TURNS = 3


def _memory_query_text(message: str, state) -> str:
    """Build the RAG query from the last few user turns + the current message.

    The current message still dominates (it is the last, most-weighted line),
    but recent user turns give the embedding enough context that pronouns and
    elliptical follow-ups retrieve sensibly instead of matching a bare fragment.
    """
    recent_user = [
        m["content"] for m in getattr(state, "chat_history", [])
        if m.get("role") == "user" and m.get("content")
    ][-_MEMORY_CONTEXT_TURNS:]
    parts = recent_user + [message]
    return "\n".join(p for p in parts if p and p.strip())


def _memory_for_turn(memory, message: str, state) -> MemoryContext:
    """This voice turn's memories (best-effort: a failure means no memories)."""
    if memory is None:
        return MemoryContext()
    try:
        return memory.context(_memory_query_text(message, state))
    except Exception as exc:
        print(f"voice memory query error: {exc}")
        return MemoryContext()


async def _prepare_messages(message: str, state, memory) -> tuple[list, bool]:
    """Perceive (in background) and build the OpenAI-format message list.

    Shared by the blocking (``run_turn``) and streaming (``run_turn_streaming``)
    paths so perception, memory injection and the role card stay identical.
    Also returns whether the prompt holds text written by others (the screen
    glimpse, or memories taken from outside content): memory consolidation
    then treats the turn as untrusted.
    """
    _refresh_vision_in_background(state)  # non-blocking; this turn uses cached vision

    vision = getattr(state, "latest_vision", "")
    seen = vision if vision and vision != CharacterState.latest_vision else ""
    card = active_persona()
    system_prompt = build_voice_prompt(card, seen)
    mem = await asyncio.to_thread(_memory_for_turn, memory, message, state)
    if mem.text:
        system_prompt += f"\n\n{mem.text}"

    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(state.chat_history)
    messages.append({"role": "user", "content": message})
    untrusted = mem.untrusted or bool(seen)
    return messages, untrusted


def remember_voice_turn(memory, message: str, reply: str, untrusted: bool) -> None:
    """Tidy a voice exchange into memory, off the request path.

    Voice has no stored conversation, so each day's voice chat shares one
    conversation summary (``voice-YYYY-MM-DD``).
    """
    if memory is None or not hasattr(memory, "consolidate") or not getattr(memory, "enabled", True):
        return
    turn = Turn(user_text=message, reply=reply, conversation_id=f"voice-{date.today().isoformat()}",
                untrusted=untrusted, persona=active_persona().get("name"))
    llm = memory_llm()

    def _write():
        try:
            memory.consolidate(turn, llm)
        except Exception as exc:
            print(f"voice memory write error: {exc}")

    try:
        asyncio.get_running_loop().run_in_executor(None, _write)
    except RuntimeError:
        _write()


async def run_turn(message: str, state, memory) -> dict:
    """Run one full conversation turn and return the result dict.

    The dict always contains at least ``reply`` and ``emotion``; when TTS
    succeeds it also carries ``audio_base64``.  Any failure degrades to a safe
    fallback reply rather than raising, so every transport behaves identically.
    """
    start_time = time.time()

    try:
        messages, untrusted = await _prepare_messages(message, state, memory)

        # ── LLM call ───────────────────────────────────────────────────
        raw_content = llm_provider.chat(messages)

        # Strip model artefacts and convert to Traditional Chinese
        raw_content = _ARTIFACT_RE.sub("", raw_content)
        raw_content = converter.convert(raw_content)

        # New format: "[emotion]spoken text" (no JSON). Parsing is forgiving —
        # a missing/unknown tag falls back to neutral with the text intact.
        emotion, reply_text = parse_emotion_tag(raw_content)
        reply_text = reply_text.strip()
        if not reply_text:
            # Diagnostic on the failure case: show the model's raw output so we
            # can tell an empty response from a formatting slip.
            print(f"[空回覆] LLM 原始輸出：{raw_content!r}")
            # Clean, speakable fallback: no parenthetical stage direction (which
            # TTS would either read aloud or choke on into a short screech).
            reply_text = "嗯……讓我想一下。"

        result = {"reply": reply_text, "emotion": emotion}

        # ── State updates ──────────────────────────────────────────────
        state.add_to_history(message, reply_text)
        state.apply_emotion(emotion)

        elapsed = time.time() - start_time
        print(f"\n{'='*40}")
        print(f"Thinking: {elapsed:.2f}s")
        print(f"Vision:   {state.latest_vision}")
        print(f"Emotion:  {emotion}")
        print(f"Reply:    {reply_text}")
        print(f"{'='*40}\n")

        # ── TTS (cache-aware) ──────────────────────────────────────────
        audio_bytes = tts_cache.get_audio(reply_text)
        if audio_bytes:
            result["audio_base64"] = base64.b64encode(audio_bytes).decode("utf-8")

        # ── Persist memory ─────────────────────────────────────────────
        remember_voice_turn(memory, message, reply_text, untrusted)

        return result

    except Exception as exc:
        print(f"Chat error: {exc}")
        return {"reply": "嗚...我的大腦好像有點當機了...", "emotion": "sad"}


async def _emotion_then_text(token_stream, on_emotion):
    """Strip the leading ``[emotion]`` from the front of a token stream.

    Buffers only until the tag resolves, calls *on_emotion* once with the
    detected emotion, then yields every subsequent chunk of spoken text.
    """
    buffer = ""
    resolved = False
    async for token in token_stream:
        if resolved:
            yield token
            continue
        buffer += token
        outcome = try_resolve_emotion_prefix(buffer)
        if outcome is not None:
            emotion, rest = outcome
            await on_emotion(emotion)
            resolved = True
            if rest:
                yield rest
    if not resolved:
        # Stream ended before the tag resolved (very short reply / no tag).
        emotion, rest = parse_emotion_tag(buffer)
        await on_emotion(emotion)
        if rest:
            yield rest


async def run_turn_streaming(message, state, memory, emit, register_queue=None, proactive=False):
    """Stream one turn: emotion first, then sentence-by-sentence text + audio.

    *emit* is an async ``dict -> None`` sink (the WebSocket's ``send_json``).
    Emits: ``emotion`` → ``reply_chunk`` (per sentence, in order) → ``audio``
    (per sentence, parallel synth but delivered in order) → ``turn_end``.

    *register_queue*, if given, is called with the TTSTaskQueue so the caller
    can ``cancel_all()`` it on barge-in.

    *proactive* marks a turn she starts on her own (the "message" is a stand-in
    for silence); it still enters the short-term history but is not written to
    long-term memory, since the user said nothing worth remembering.
    """
    turn_start = time.time()
    try:
        messages, untrusted = await _prepare_messages(message, state, memory)
        print(f"[TURN] 準備(視覺+記憶) {time.time() - turn_start:.2f}s")

        collected: list[str] = []
        emotion_seen = {"value": "neutral"}
        _timing = {"first_audio": False}

        async def on_emotion(emotion):
            emotion_seen["value"] = emotion
            state.apply_emotion(emotion)
            await emit({"type": "emotion", "emotion": emotion})

        async def on_audio_ready(seq, audio):
            if not _timing["first_audio"]:
                _timing["first_audio"] = True
                print(f"[TURN] 首段語音就緒(LLM+TTS) {time.time() - turn_start:.2f}s")
            print(f"[TTS] seq={seq} {'OK ' + str(len(audio)) + 'B' if audio else 'SILENT/FAIL'}")
            await emit({
                "type": "audio",
                "seq": seq,
                "base64": base64.b64encode(audio).decode("utf-8") if audio else None,
            })

        tts_queue = TTSTaskQueue(tts_cache.get_audio, on_audio_ready)
        if register_queue is not None:
            register_queue(tts_queue)

        # Segment by sentences, merging sub-min_len bits. faster_first_response
        # splits the first sentence at its first comma so a long opening line's
        # front half starts synthesising immediately — min_len guards against
        # tiny fragments (no lone "哼哼，"), so first audio lands ~2s sooner.
        segmenter = SentenceSegmenter(faster_first_response=True, min_len=8)
        text_stream = _emotion_then_text(llm_provider.chat_stream(messages), on_emotion)

        async for sentence in segmenter.process_stream(text_stream):
            # Per-sentence artefact strip + Simplified→Traditional conversion.
            clean = converter.convert(_ARTIFACT_RE.sub("", sentence.text)).strip()
            if not clean:
                continue
            if not collected:
                print(f"[TURN] 首句文字就緒(LLM) {time.time() - turn_start:.2f}s")
            print(f"[SEG] {clean!r}")
            collected.append(clean)
            await emit({"type": "reply_chunk", "text": clean})
            tts_queue.submit(clean)

        await tts_queue.wait_all()

        full_reply = "".join(collected).strip()
        if not full_reply:
            full_reply = "嗯……讓我想一下。"
            await emit({"type": "reply_chunk", "text": full_reply})

        state.add_to_history(message, full_reply)
        if not proactive:
            remember_voice_turn(memory, message, full_reply, untrusted)
        await emit({"type": "turn_end"})

    except asyncio.CancelledError:
        raise  # barge-in — stop emitting immediately
    except Exception as exc:
        print(f"Streaming turn error: {exc}")
        await emit({"type": "reply_chunk", "text": "嗚...我的大腦好像有點當機了..."})
        await emit({"type": "turn_end"})


async def speak_sentences(sentences, emit, register_queue=None):
    """Voice ready-made sentences without the LLM (resuming after a talk-over).

    Same wire contract as a streaming turn: ``reply_chunk`` per sentence,
    ``audio`` per sentence in order, then ``turn_end``.
    """
    try:
        async def on_audio_ready(seq, audio):
            await emit({
                "type": "audio",
                "seq": seq,
                "base64": base64.b64encode(audio).decode("utf-8") if audio else None,
            })

        tts_queue = TTSTaskQueue(tts_cache.get_audio, on_audio_ready)
        if register_queue is not None:
            register_queue(tts_queue)
        for sentence in sentences:
            text = (sentence or "").strip()
            if not text:
                continue
            await emit({"type": "reply_chunk", "text": text})
            tts_queue.submit(text)
        await tts_queue.wait_all()
        await emit({"type": "turn_end"})
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        print(f"Resume speech error: {exc}")
        await emit({"type": "turn_end"})


def backchannel_audio(text: str):
    """WAV bytes for a short listener cue (cached after the first synth)."""
    return tts_cache.get_audio(text)
