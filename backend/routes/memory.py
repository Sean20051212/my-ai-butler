"""Memory management API for the settings page (see docs/plan-phase3-memory.md).

GET    /memory                       → everything stored, plus status
GET    /memory/export                → the same as a downloadable JSON file
POST   /memory/clear                 → forget everything
PATCH  /memory/facts/{id}            → edit content / category / sensitivity tag
POST   /memory/facts/{id}/invalidate → "no longer true" (kept for history)
DELETE /memory/facts/{id}
PATCH  /memory/entities/{id}         → edit name / aliases / summary / due date / status
DELETE /memory/entities/{id}         → with its facts and relations
DELETE /memory/relations/{id}
PATCH  /memory/episodes/{id}         → edit a conversation summary
DELETE /memory/episodes/{id}

Edits are the user's own words, so they go through ``MemoryStore`` like any
write: secrets are still refused, and a row keeps its original ``origin``
(editing an outside-content row doesn't make it the user's).
"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from backend import runtime_config
from backend.memory.store import MemoryNotFound, SecretRefused, now

router = APIRouter(prefix="/memory", tags=["memory"])


class FactPatch(BaseModel):
    content: str | None = None
    category: str | None = None
    sensitivity: str | None = None     # "sensitive" to flag it, "none" to clear the flag


class EntityPatch(BaseModel):
    name: str | None = None
    kind: str | None = None
    aliases: list[str] | None = None
    summary: str | None = None
    due_at: str | None = None          # "" clears the due date
    status: str | None = None          # ongoing / done / cancelled / "" (not a task)


class EpisodePatch(BaseModel):
    summary: str


def _memory(request: Request):
    mem = request.app.state.memory
    if mem is None or mem.store is None:
        raise HTTPException(status_code=503, detail="記憶資料庫無法使用，請看後端啟動訊息")
    return mem


def _run(request: Request, action):
    """Apply a change, map store errors to HTTP, then refresh the vector index."""
    mem = _memory(request)
    try:
        result = action(mem.store)
    except MemoryNotFound:
        raise HTTPException(status_code=404, detail="找不到這筆記憶（可能已經被刪除）")
    except SecretRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    mem.sync_index_async()
    return result


@router.get("")
def get_memory(request: Request):
    mem = _memory(request)
    data = mem.store.export()
    embedder = getattr(mem.index, "embedder", None)
    data["status"] = {
        "enabled": bool(runtime_config.get("memory_enabled")),
        "memory_llm": runtime_config.get("memory_llm"),
        "vector_search": None if embedder is None else {
            "model": embedder.model, "remote": embedder.settings.remote},
        # The old notes still answer while the new store is empty (until step 6).
        "legacy_active": mem.store.is_empty() and mem.legacy is not None,
    }
    return data


@router.get("/export")
def export_memory(request: Request):
    data = _memory(request).store.export()
    stamp = now()[:10]
    return Response(
        content=json.dumps(data, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="memory-{stamp}.json"'},
    )


@router.post("/clear", status_code=204)
def clear_memory(request: Request):
    _run(request, lambda s: s.clear())


# ── facts ───────────────────────────────────────────────────────────

@router.patch("/facts/{fact_id}")
def edit_fact(fact_id: str, patch: FactPatch, request: Request):
    # sensitivity "none" drops the model's flag; the rules still apply.
    return _run(request, lambda s: s.update_fact(
        fact_id, content=patch.content, category=patch.category, sensitivity=patch.sensitivity))


@router.post("/facts/{fact_id}/invalidate")
def invalidate_fact(fact_id: str, request: Request):
    return _run(request, lambda s: s.invalidate_fact(fact_id))


@router.delete("/facts/{fact_id}", status_code=204)
def delete_fact(fact_id: str, request: Request):
    _run(request, lambda s: s.delete_fact(fact_id))


# ── entities ────────────────────────────────────────────────────────

@router.patch("/entities/{entity_id}")
def edit_entity(entity_id: str, patch: EntityPatch, request: Request):
    def apply(store):
        with store.transaction():
            fields = patch.model_dump(exclude_none=True, exclude={"status"})
            if fields.get("due_at") == "":
                fields["due_at"] = None
            if fields:
                store.update_entity(entity_id, **fields)
            if patch.status is not None:
                store.set_status(entity_id, patch.status or None)
            return store.entity(entity_id)
    return _run(request, apply)


@router.delete("/entities/{entity_id}", status_code=204)
def delete_entity(entity_id: str, request: Request):
    _run(request, lambda s: s.delete_entity(entity_id))


@router.delete("/relations/{relation_id}", status_code=204)
def delete_relation(relation_id: str, request: Request):
    _run(request, lambda s: s.delete_relation(relation_id))


# ── episodes ────────────────────────────────────────────────────────

@router.patch("/episodes/{episode_id}")
def edit_episode(episode_id: str, patch: EpisodePatch, request: Request):
    return _run(request, lambda s: s.update_episode(episode_id, summary=patch.summary))


@router.delete("/episodes/{episode_id}", status_code=204)
def delete_episode(episode_id: str, request: Request):
    _run(request, lambda s: s.delete_episode(episode_id))
