"""WebSocket transport for the butler.

A persistent channel is what makes streaming audio, barge-in and free-form
(non-turn-based) conversation possible; the one-shot HTTP ``/chat`` route
cannot stop a reply mid-flight or speak unprompted.

Client → Server
    {"type": "text", "text": "..."}        a typed message
    {"type": "interrupt", "heard": N}      the user started talking: stop now.
                                           ``heard`` (optional) = how many reply
                                           segments the user started hearing
    {"type": "user_pause", "speech_ms": N} a short pause mid-utterance
                                           (backchannel opportunity)
    {"type": "config", "backchannel": B}   frontend feature flags
    <binary frame>                         one complete recorded utterance (any
                                           container faster-whisper decodes)
    b"PART" + <binary>                     the utterance *so far* (incremental
                                           STT for live captions)

Server → Client
    {"type": "transcript", "text": ...}          what STT heard from the audio
    {"type": "partial_transcript", "text": ...}  incremental STT while talking
    {"type": "turn_start", "proactive": true}    she starts a topic herself
    {"type": "emotion", "emotion": ...}
    {"type": "reply_chunk", "text": ...}         one sentence of the reply
    {"type": "audio", "seq": N, "base64": ...}   one audio segment (0-based)
    {"type": "backchannel", "text", "base64"}    a short listener cue
    {"type": "turn_end"}                          this turn produced all output
    {"type": "stopped"}                           the turn was interrupted

All "whether/when to speak" decisions live in ``ConversationManager``; this
module only translates frames into manager events.
"""

import asyncio
import json
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend import runtime_config
from backend.conversation import backchannel_audio, run_turn_streaming, speak_sentences
from backend.conversation_manager import ConversationManager
from backend.services.stt import get_stt_provider

router = APIRouter()

# One STT provider per process. Instantiation is cheap — the whisper model is
# loaded lazily on the first transcribe() — so importing this module (and the
# test suite) stays fast and free of the optional faster-whisper dependency.
stt_provider = get_stt_provider()

PARTIAL_MAGIC = b"PART"


def _nonneg_int(value):
    """A non-negative int from a client message, else None."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    state = ws.app.state.character
    memory = ws.app.state.memory

    # The turn runner is looked up on this module at call time so tests can
    # monkeypatch it (and so the brain stays swappable).
    async def _run_turn(text, emit, register_queue, proactive=False):
        if proactive:
            await run_turn_streaming(text, state, memory, emit, register_queue, proactive=True)
        else:
            await run_turn_streaming(text, state, memory, emit, register_queue)

    async def _speak(sentences, emit, register_queue):
        await speak_sentences(sentences, emit, register_queue)

    manager = ConversationManager(
        state, memory, ws.send_json, _run_turn,
        speak=_speak,
        backchannel_audio=backchannel_audio,
        proactive_enabled=lambda: bool(runtime_config.get("proactive_enabled")),
    )
    manager.start()

    # Final transcription always wins over a live-caption pass: partials skip
    # when STT is busy, finals wait for it.
    stt_lock = asyncio.Lock()
    partial_tasks: set[asyncio.Task] = set()

    async def _partial(audio: bytes) -> None:
        if stt_lock.locked():
            return
        async with stt_lock:
            try:
                text = (await asyncio.to_thread(stt_provider.transcribe, audio)).strip()
            except Exception as exc:
                print(f"[STT partial] 失敗: {exc}")
                return
        manager.note_partial(text)
        try:
            await ws.send_json({"type": "partial_transcript", "text": text})
        except Exception:
            pass

    try:
        while True:
            # Raw receive() so we can handle both binary audio and text control
            # frames on the same socket.
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break

            audio = msg.get("bytes")
            if audio is not None:
                if audio.startswith(PARTIAL_MAGIC):
                    # Incremental STT runs in the background so the receive
                    # loop stays free for interrupts.
                    task = asyncio.create_task(_partial(audio[len(PARTIAL_MAGIC):]))
                    partial_tasks.add(task)
                    task.add_done_callback(partial_tasks.discard)
                    continue

                # A complete recorded utterance. Transcription blocks (CPU/GPU
                # whisper), so run it off the event loop. Guard it so an STT
                # error can't drop the whole connection, and log timing.
                t0 = time.time()
                try:
                    async with stt_lock:
                        text = (await asyncio.to_thread(stt_provider.transcribe, audio)).strip()
                    print(f"[STT] {time.time() - t0:.2f}s -> {text!r}")
                except Exception as exc:
                    print(f"[STT] 失敗（{time.time() - t0:.2f}s）: {exc}")
                    text = ""
                await ws.send_json({"type": "transcript", "text": text})
                # Empty transcripts still go to the manager: a held or
                # talked-over reply resumes when the user said nothing real.
                await manager.handle_user_text(text)
                continue

            raw = msg.get("text")
            if raw is None:
                continue
            try:
                data = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if not isinstance(data, dict):
                continue

            mtype = data.get("type")
            if mtype == "text":
                text = (data.get("text") or "").strip()
                if text:
                    await manager.handle_user_text(text)
            elif mtype == "interrupt":
                heard = data.get("heard")
                await manager.interrupt(
                    heard if isinstance(heard, int) and heard >= 0 else None,
                    audible=data.get("audible") is True,
                    resume_from=_nonneg_int(data.get("resume_from")),
                    buffered=_nonneg_int(data.get("buffered")) or 0,
                )
            elif mtype == "heard":
                heard = data.get("heard")
                if isinstance(heard, int) and heard >= 0:
                    manager.note_heard(heard)
            elif mtype == "user_pause":
                speech_ms = data.get("speech_ms")
                if isinstance(speech_ms, (int, float)):
                    await manager.on_user_pause(int(speech_ms))
            elif mtype == "config":
                if data.get("backchannel"):
                    manager.prewarm_backchannels()

    except WebSocketDisconnect:
        pass
    finally:
        for task in partial_tasks:
            task.cancel()
        manager.shutdown()
