"""Persona card API for the settings page (docs/plan-phase4-persona-voice.md).

GET    /personas                 → all cards (built-in first) and the active id
POST   /personas                 → new card
GET    /personas/{id}
PATCH  /personas/{id}            → edit name / personality / speaking style / examples / appearance
DELETE /personas/{id}            → the built-in card can't be deleted
POST   /personas/{id}/activate   → use this card from the next reply on
POST   /personas/default/reset   → bring back the built-in 「個人管家」

Behind the token middleware like every other route (docs/SECURITY.md).
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from backend.persona.store import PersonaNotFound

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
