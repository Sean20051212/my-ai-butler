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

Pictures are checked by their content (PNG / GIF / JPG / WebP, at most 10 MB)
and saved under names the server picks; nothing from the request becomes a path.

Behind the token middleware like every other route (docs/SECURITY.md).
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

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
