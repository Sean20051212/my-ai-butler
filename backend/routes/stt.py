"""Voice input for the main window (docs/plan-phase4-persona-voice.md, step 7).

POST /stt   body: one recorded utterance as a WAV file (raw bytes)
            → {"text": "..."}   ("" when nothing was said)

The main window records, finds where speech starts and ends (in the page),
and sends each finished utterance here; the text then goes out as an ordinary
chat message. The whisper model is the same instance the pet window's /ws
route uses, so only one copy is ever loaded.

Behind the token middleware like every other route (docs/SECURITY.md).
"""

from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from backend.routes import ws as ws_route
from backend.utils.text import converter

router = APIRouter(tags=["stt"])

AUDIO_MAX_BYTES = 15 * 1024 * 1024     # about 2.5 minutes of 48 kHz 16-bit mono
_lock = asyncio.Lock()                  # one transcription at a time from this window


def _is_wav(head: bytes) -> bool:
    return len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE"


@router.post("/stt")
async def transcribe(request: Request):
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > AUDIO_MAX_BYTES:
        raise HTTPException(status_code=413, detail="錄音太長，請分段講")
    audio = bytearray()
    async for chunk in request.stream():
        audio += chunk
        if len(audio) > AUDIO_MAX_BYTES:
            raise HTTPException(status_code=413, detail="錄音太長，請分段講")
    if not _is_wav(bytes(audio[:12])):
        raise HTTPException(status_code=422, detail="錄音格式不對（需要 WAV）")

    t0 = time.time()
    try:
        async with _lock:
            text = await run_in_threadpool(ws_route.stt_provider.transcribe, bytes(audio))
    except ImportError:
        raise HTTPException(status_code=503, detail="還沒安裝語音辨識（faster-whisper，見 requirements-optional.txt）")
    except Exception as exc:
        print(f"[STT] main window failed ({time.time() - t0:.2f}s): {exc}")
        raise HTTPException(status_code=500, detail=f"語音辨識失敗：{exc}")
    # whisper sometimes answers in Simplified Chinese; the app speaks Taiwan Traditional.
    text = converter.convert((text or "").strip())
    print(f"[STT] main window {time.time() - t0:.2f}s, {len(text)} chars")
    return {"text": text}
