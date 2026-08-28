"""WebSocket transport for the butler.

A persistent channel is what makes streaming audio and barge-in possible; the
one-shot HTTP ``/chat`` route cannot stop a reply mid-flight.  It carries both
typed text and microphone audio, and is shaped for the streaming pipeline
(task 8) and barge-in (task 9) to come:

Client → Server
    {"type": "text", "text": "..."}   a typed message
    {"type": "interrupt"}             stop the current reply now
    <binary frame>                    one complete recorded utterance (any
                                      container faster-whisper can decode, e.g.
                                      webm/opus from MediaRecorder)

Server → Client
    {"type": "transcript", "text": ...}          what STT heard from the audio
    {"type": "reply", "text": ..., "emotion": ...}
    {"type": "audio", "seq": N, "base64": ...}   one audio segment (0-based)
    {"type": "turn_end"}                          this turn produced all output
    {"type": "stopped"}                           the turn was interrupted

Each connection runs at most one turn at a time; a new message (typed or
spoken) or an ``interrupt`` cancels any in-flight turn.  The turn runs as a
background task so the receive loop stays free to catch the interrupt while
audio is streaming.
"""

import asyncio
import json
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend.conversation import run_turn_streaming
from backend.conversation_manager import ConversationManager
from backend.services.stt import get_stt_provider

router = APIRouter()

# One STT provider per process. Instantiation is cheap — the whisper model is
# loaded lazily on the first transcribe() — so importing this module (and the
# test suite) stays fast and free of the optional faster-whisper dependency.
stt_provider = get_stt_provider()


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    state = ws.app.state.character
    memory = ws.app.state.memory

    # The manager owns the turn lifecycle and the "whether/when to speak"
    # decisions. run_turn_streaming is looked up on this module at call time so
    # tests can monkeypatch it (and so the brain stays swappable).
    async def _run_turn(text, emit, register_queue):
        await run_turn_streaming(text, state, memory, emit, register_queue)

    manager = ConversationManager(state, memory, ws.send_json, _run_turn)

    try:
        while True:
            # Raw receive() so we can handle both binary audio and text control
            # frames on the same socket.
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break

            audio = msg.get("bytes")
            if audio is not None:
                # A complete recorded utterance. Transcription blocks (CPU/GPU
                # whisper), so run it off the event loop. Guard it so an STT
                # error can't drop the whole connection, and log timing.
                t0 = time.time()
                try:
                    text = (await asyncio.to_thread(stt_provider.transcribe, audio)).strip()
                    print(f"[STT] {time.time() - t0:.2f}s -> {text!r}")
                except Exception as exc:
                    print(f"[STT] 失敗（{time.time() - t0:.2f}s）: {exc}")
                    text = ""
                await ws.send_json({"type": "transcript", "text": text})
                await manager.handle_user_text(text)
                continue

            raw = msg.get("text")
            if raw is None:
                continue
            try:
                data = json.loads(raw)
            except (ValueError, TypeError):
                continue

            mtype = data.get("type")
            if mtype == "text":
                await manager.handle_user_text(data.get("text") or "")
            elif mtype == "interrupt":
                await manager.interrupt()

    except WebSocketDisconnect:
        pass
    finally:
        manager.shutdown()
