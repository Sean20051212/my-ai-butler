"""Mutable runtime settings, persisted to data/settings.json.

Lets the GUI change the LLM provider/model and toggle memory *without* a
restart. Falls back to the .env/config defaults for any key not overridden;
the JSON file is the runtime override layer on top of .env.
"""

import json
import threading

from backend.config import (
    CHAT_MODEL,
    CLOUD_MODEL,
    LLM_PROVIDER,
    OBSIDIAN_VAULT_PATH,
    PROJECT_DIR,
)

_PATH = PROJECT_DIR / "data" / "settings.json"
_lock = threading.Lock()

# Only these keys are settable at runtime; each falls back to its .env default.
_DEFAULTS = {
    "llm_provider":   LLM_PROVIDER,            # "ollama" | "cloud"
    "chat_model":     CHAT_MODEL,              # local (Ollama) model
    "cloud_model":    CLOUD_MODEL,             # cloud model
    "memory_enabled": bool(OBSIDIAN_VAULT_PATH),
}

_settings = dict(_DEFAULTS)


def _load() -> None:
    global _settings
    try:
        if _PATH.exists():
            data = json.loads(_PATH.read_text(encoding="utf-8"))
            _settings = {**_DEFAULTS, **{k: v for k, v in data.items() if k in _DEFAULTS}}
    except Exception as exc:  # pragma: no cover - corrupt file shouldn't crash startup
        print(f"settings load error: {exc}")


_load()


def all() -> dict:
    return dict(_settings)


def get(key: str):
    return _settings.get(key)


def update(patch: dict) -> dict:
    """Apply and persist a partial update; unknown keys are ignored."""
    with _lock:
        for k, v in patch.items():
            if k in _DEFAULTS and v is not None:
                _settings[k] = v
        try:
            _PATH.parent.mkdir(parents=True, exist_ok=True)
            _PATH.write_text(
                json.dumps(_settings, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception as exc:  # pragma: no cover
            print(f"settings save error: {exc}")
    return dict(_settings)
