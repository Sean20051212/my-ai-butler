"""Runtime settings API for the GUI settings panel.

GET    /settings              → current settings (API keys masked)
POST   /settings              → apply a partial update (llm mode / model /
                                selected external model / memory /
                                proactive talk); rebuilds the
                                LLM provider on any brain-related change (hot).
POST   /cloud-providers       → add (or replace) an external model + key, select it
DELETE /cloud-providers/{name}→ remove one
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend import runtime_config
from backend.conversation import reload_llm

router = APIRouter()


class SettingsPatch(BaseModel):
    llm_provider: str | None = None       # "ollama" | "cloud"
    chat_model: str | None = None         # local model
    active_cloud: str | None = None       # selected external model name
    memory_enabled: bool | None = None
    memory_llm: str | None = None          # "chat" (same model as chat) | "local" (Ollama)
    proactive_enabled: bool | None = None  # she may start a topic when idle
    allowed_folders: list[str] | None = None  # folders the file tools may access
    tts_enabled: bool | None = None        # main window reads replies aloud (POST /tts)
    voice_barge_in: bool | None = None     # hands-free voice input may talk over a reply


class CloudProviderIn(BaseModel):
    name: str
    base_url: str
    model: str
    api_key: str


@router.get("/settings")
async def get_settings():
    return runtime_config.public_settings()


@router.post("/settings")
async def update_settings(patch: SettingsPatch):
    changes = patch.model_dump(exclude_none=True)
    try:
        updated = runtime_config.update(changes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if any(k in changes for k in ("llm_provider", "chat_model", "active_cloud")):
        updated["_active_provider"] = reload_llm()
    return updated


@router.post("/cloud-providers")
async def add_cloud_provider(p: CloudProviderIn):
    updated = runtime_config.add_cloud_provider(p.name, p.base_url, p.model, p.api_key)
    updated["_active_provider"] = reload_llm()  # the new one becomes active
    return updated


@router.delete("/cloud-providers/{name}")
async def delete_cloud_provider(name: str):
    updated = runtime_config.remove_cloud_provider(name)
    updated["_active_provider"] = reload_llm()
    return updated
