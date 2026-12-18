"""Speech for the main window (docs/plan-phase4-persona-voice.md, step 6).

POST /tts  {"text": "..."}  → audio/wav of the reply's spoken summary
                              (meta.voice.text), one sentence at a time.

Only when the 「語音合成」 setting is on. Text goes through the same
preprocessing and audio cache as the pet window's voice route. 204 when the
text has nothing to say (only symbols, say); 503 when the speech service gave
no audio (e.g. the local CosyVoice service isn't running).

Behind the token middleware like every other route (docs/SECURITY.md).
"""

from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel

from backend import conversation as convo
from backend import runtime_config
from backend.utils.text import preprocess_for_tts

router = APIRouter(tags=["tts"])

TEXT_MAX = 200


class SpeechIn(BaseModel):
    text: str


@router.post("/tts")
async def synthesize(body: SpeechIn):
    if not runtime_config.get("tts_enabled"):
        raise HTTPException(status_code=409, detail="語音合成沒有打開（設定 → 角色）")
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="沒有要唸的文字")
    if len(text) > TEXT_MAX:
        raise HTTPException(status_code=422, detail=f"一次最多唸 {TEXT_MAX} 個字")
    if not re.search(r"\w", preprocess_for_tts(text)):   # only symbols / emoji left
        return Response(status_code=204)
    audio = await run_in_threadpool(convo.tts_cache.get_audio, text)
    if not audio:
        raise HTTPException(status_code=503, detail="語音合成沒有回應：本機語音服務可能沒啟動（start.bat 會一起啟動），或還沒設定語音")
    return Response(audio, media_type="audio/wav",
                    headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})
