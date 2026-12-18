"""Persona card API for the settings page (docs/plan-phase4-persona-voice.md).

GET    /personas                 → all cards (built-in first) and the active id
POST   /personas                 → new card
GET    /personas/{id}
PATCH  /personas/{id}            → edit name / personality / speaking style / examples / appearance
DELETE /personas/{id}            → the built-in card can't be deleted
POST   /personas/{id}/activate   → use this card from the next reply on
POST   /personas/default/reset   → bring back the built-in 「個人管家」
POST   /personas/{id}/duplicate  → a copy, pictures included
POST   /personas/{id}/images/{slot}   → upload a picture (raw bytes; slot = default or an emotion)
GET    /personas/{id}/images/{slot}
DELETE /personas/{id}/images/{slot}
POST   /personas/{id}/live2d          → upload a Live2D model as one zip (raw bytes)
GET    /personas/{id}/live2d/{path}   → one file of that model (the main window loads it with the token)
DELETE /personas/{id}/live2d

Pictures are checked by their content (PNG / GIF / JPG / WebP, at most 10 MB)
and saved under names the server picks; nothing from the request becomes a path.
Model zips are unpacked by backend/persona/live2d.py, which checks every path
and keeps only model file types; reads are limited to the card's model folder.

Behind the token middleware like every other route (docs/SECURITY.md).
"""

from __future__ import annotations

import os
import tempfile

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from backend.persona import live2d
from backend.persona.store import IMAGE_MAX_BYTES, PersonaNotFound

router = APIRouter(prefix="/personas", tags=["personas"])


class Example(BaseModel):
    user: str
    reply: str


class Appearance(BaseModel):
    kind: str


class PersonaIn(BaseModel):
    name: str | None = None
    personality: str | None = None
    speaking_style: str | None = None
    examples: list[Example] | None = None
    appearance: Appearance | None = None

    def fields(self) -> dict:
        return self.model_dump(exclude_none=True)


def _run(action):
    try:
        return action()
    except HTTPException:
        raise
    except PersonaNotFound:
        raise HTTPException(status_code=404, detail="找不到這張角色卡")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"角色卡存檔失敗：{exc}")


@router.get("")
def list_personas(request: Request):
    store = request.app.state.personas
    return {"personas": store.list(), "active_id": store.active_id()}


@router.post("", status_code=201)
def create_persona(body: PersonaIn, request: Request):
    return _run(lambda: request.app.state.personas.create(body.fields()))


@router.post("/default/reset")
def reset_default(request: Request):
    return _run(request.app.state.personas.reset_default)


@router.get("/{persona_id}")
def get_persona(persona_id: str, request: Request):
    card = request.app.state.personas.get(persona_id)
    if card is None:
        raise HTTPException(status_code=404, detail="找不到這張角色卡")
    return card


@router.patch("/{persona_id}")
def edit_persona(persona_id: str, body: PersonaIn, request: Request):
    return _run(lambda: request.app.state.personas.update(persona_id, body.fields()))


@router.delete("/{persona_id}", status_code=204)
def delete_persona(persona_id: str, request: Request):
    _run(lambda: request.app.state.personas.delete(persona_id))
    return Response(status_code=204)


@router.post("/{persona_id}/activate")
def activate_persona(persona_id: str, request: Request):
    return _run(lambda: request.app.state.personas.activate(persona_id))


@router.post("/{persona_id}/duplicate", status_code=201)
def duplicate_persona(persona_id: str, request: Request):
    return _run(lambda: request.app.state.personas.duplicate(persona_id))


@router.post("/{persona_id}/images/{slot}")
async def upload_image(persona_id: str, slot: str, request: Request):
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > IMAGE_MAX_BYTES:
        raise HTTPException(status_code=413, detail=f"圖片最大 {IMAGE_MAX_BYTES // (1024 * 1024)} MB")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > IMAGE_MAX_BYTES:
            raise HTTPException(status_code=413, detail=f"圖片最大 {IMAGE_MAX_BYTES // (1024 * 1024)} MB")
    return _run(lambda: request.app.state.personas.set_image(persona_id, slot, bytes(data)))


@router.get("/{persona_id}/images/{slot}")
def get_image(persona_id: str, slot: str, request: Request):
    found = request.app.state.personas.image_file(persona_id, slot)
    if found is None:
        raise HTTPException(status_code=404, detail="找不到這張圖片")
    path, media_type = found
    return FileResponse(path, media_type=media_type,
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@router.delete("/{persona_id}/images/{slot}")
def delete_image(persona_id: str, slot: str, request: Request):
    return _run(lambda: request.app.state.personas.delete_image(persona_id, slot))


def _too_big(limit: int) -> HTTPException:
    return HTTPException(status_code=413, detail=f"檔案最大 {limit // (1024 * 1024)} MB")


@router.post("/{persona_id}/live2d")
async def upload_live2d(persona_id: str, request: Request):
    store = request.app.state.personas
    if store.get(persona_id) is None:
        raise HTTPException(status_code=404, detail="找不到這張角色卡")
    limit = live2d.ZIP_MAX_BYTES
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise _too_big(limit)
    # Big uploads go to a temp file next to the cards, not into memory.
    store.dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="upload-", suffix=".zip.tmp", dir=store.dir)
    try:
        size = 0
        with os.fdopen(fd, "wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise _too_big(limit)
                out.write(chunk)
        return await run_in_threadpool(_run, lambda: store.set_live2d(persona_id, tmp))
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


@router.get("/{persona_id}/live2d/{relpath:path}")
def get_live2d_file(persona_id: str, relpath: str, request: Request):
    found = request.app.state.personas.live2d_file(persona_id, relpath)
    if found is None:
        raise HTTPException(status_code=404, detail="找不到這個模型檔案")
    path, media_type = found
    return FileResponse(path, media_type=media_type,
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@router.delete("/{persona_id}/live2d")
def delete_live2d(persona_id: str, request: Request):
    return _run(lambda: request.app.state.personas.delete_live2d(persona_id))
