"""Runtime settings API for the GUI settings panel.

GET  /settings  → current runtime settings
POST /settings  → apply a partial update (persisted); rebuilds the LLM provider
                  when an LLM-related key changes, so the switch is hot (no
                  restart).
"""

from fastapi import APIRouter
from pydantic import BaseModel

from backend import runtime_config
from backend.conversation import reload_llm

router = APIRouter()


class SettingsPatch(BaseModel):
    llm_provider: str | None = None      # "ollama" | "cloud"
    chat_model: str | None = None
    cloud_model: str | None = None
    memory_enabled: bool | None = None


@router.get("/settings")
async def get_settings():
    return runtime_config.all()


@router.post("/settings")
async def update_settings(patch: SettingsPatch):
    changes = patch.model_dump(exclude_none=True)
    updated = runtime_config.update(changes)
    if any(k in changes for k in ("llm_provider", "chat_model", "cloud_model")):
        updated["_active_provider"] = reload_llm()
    return updated
