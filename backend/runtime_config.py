"""Mutable runtime settings, persisted to data/settings.json.

Lets the GUI change the brain (local Ollama ↔ one of several saved external
models) and toggle memory *without* a restart. The JSON file is the runtime
override layer on top of .env; API keys live here (local, gitignored).
"""

import json
import threading
from pathlib import Path
from urllib.parse import urlparse

from backend import config
from backend.config import (
    CHAT_MODEL,
    CLOUD_API_KEY,
    CLOUD_BASE_URL,
    CLOUD_MODEL,
    LLM_PROVIDER,
    PROJECT_DIR,
)

_PATH = config.SETTINGS_PATH
_lock = threading.Lock()

_DEFAULTS = {
    "llm_provider":   LLM_PROVIDER,             # "ollama" | "cloud"
    "chat_model":     CHAT_MODEL,               # local (Ollama) model
    "active_cloud":   "",                       # name of the selected external model
    "cloud_providers": [],                      # [{name, base_url, model, api_key}]
    "memory_enabled": True,
    "memory_llm":     "chat",                   # who tidies memory: "chat" (same model) | "local" (Ollama)
    "proactive_enabled": True,                  # she may start a topic when idle
    "allowed_folders": [],                      # folders the file tools may read (none by default)
    "active_persona": "default",                # id of the persona card in use (backend/persona/)
    "tts_enabled":    False,                    # main window reads each reply's spoken summary aloud
    "voice_barge_in": False,                    # hands-free voice input may talk over a reply (headphones)
}

_settings = dict(_DEFAULTS)


def _name_from_url(url: str) -> str:
    host = (urlparse(url).hostname or "").split(".")
    parts = [p for p in host if p not in ("api", "www", "com", "cn", "ai", "net", "org", "io", "v1")]
    return parts[-1] if parts else "cloud"


def _seed_from_env() -> None:
    """If no external models saved yet but .env has a cloud key, seed one."""
    if not _settings["cloud_providers"] and CLOUD_API_KEY:
        name = _name_from_url(CLOUD_BASE_URL)
        _settings["cloud_providers"] = [{
            "name": name, "base_url": CLOUD_BASE_URL,
            "model": CLOUD_MODEL, "api_key": CLOUD_API_KEY,
        }]
        if not _settings["active_cloud"]:
            _settings["active_cloud"] = name


def _save() -> None:
    try:
        _PATH.parent.mkdir(parents=True, exist_ok=True)
        _PATH.write_text(json.dumps(_settings, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:  # pragma: no cover
        print(f"settings save error: {exc}")


def _load() -> None:
    global _settings
    try:
        if _PATH.exists():
            data = json.loads(_PATH.read_text(encoding="utf-8"))
            _settings = {**_DEFAULTS, **{k: v for k, v in data.items() if k in _DEFAULTS}}
    except Exception as exc:  # pragma: no cover
        print(f"settings load error: {exc}")
    _seed_from_env()


_load()


# --- reads --------------------------------------------------------------------

def get(key: str):
    return _settings.get(key)


def active_cloud_provider() -> dict | None:
    """The currently selected external model config (dict), or None."""
    provs = _settings.get("cloud_providers", [])
    for p in provs:
        if p.get("name") == _settings.get("active_cloud"):
            return p
    return provs[0] if provs else None


MAX_ALLOWED_FOLDERS = 20
MEMORY_LLM_CHOICES = ("chat", "local")


def clean_folders(folders) -> list[str]:
    """Validate folders the file tools may use: existing absolute directories,
    resolved (no '..' or links left), duplicates and nested repeats removed."""
    if not isinstance(folders, list):
        raise ValueError("allowed_folders 必須是資料夾路徑的清單")
    out: list[str] = []
    for raw in folders:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("資料夾路徑不能是空的")
        p = Path(raw.strip()).expanduser()
        if not p.is_absolute():
            raise ValueError(f"必須是完整路徑：{raw}")
        try:
            p = p.resolve(strict=True)
        except (OSError, RuntimeError):
            raise ValueError(f"找不到這個資料夾：{raw}")
        if not p.is_dir():
            raise ValueError(f"這不是資料夾：{raw}")
        if p.parent == p:
            raise ValueError(f"不能授權整個磁碟：{raw}")
        if str(p) not in out:
            out.append(str(p))
    if len(out) > MAX_ALLOWED_FOLDERS:
        raise ValueError(f"最多只能授權 {MAX_ALLOWED_FOLDERS} 個資料夾")
    return out


def public_settings() -> dict:
    """Settings safe to send to the frontend — API keys masked out."""
    s = dict(_settings)
    s["web_search_configured"] = bool(config.BRAVE_API_KEY)
    s["cloud_providers"] = [
        {"name": p["name"], "base_url": p["base_url"], "model": p["model"],
         "has_key": bool(p.get("api_key"))}
        for p in _settings.get("cloud_providers", [])
    ]
    return s


# --- writes -------------------------------------------------------------------

def update(patch: dict) -> dict:
    """Apply and persist a partial update of the top-level scalar keys."""
    allowed = ("llm_provider", "chat_model", "active_cloud", "memory_enabled", "memory_llm",
               "proactive_enabled", "allowed_folders", "active_persona", "tts_enabled",
               "voice_barge_in")
    if patch.get("memory_llm") is not None and patch["memory_llm"] not in MEMORY_LLM_CHOICES:
        raise ValueError(f"memory_llm 只能是 {' 或 '.join(MEMORY_LLM_CHOICES)}")
    if patch.get("allowed_folders") is not None:
        patch = {**patch, "allowed_folders": clean_folders(patch["allowed_folders"])}
    with _lock:
        for k, v in patch.items():
            if k in allowed and v is not None:
                _settings[k] = v
        _save()
    return public_settings()


def add_cloud_provider(name: str, base_url: str, model: str, api_key: str) -> dict:
    """Add (or replace by name) an external model, and select it."""
    with _lock:
        provs = [p for p in _settings["cloud_providers"] if p.get("name") != name]
        provs.append({"name": name, "base_url": base_url.strip(),
                      "model": model.strip(), "api_key": api_key.strip()})
        _settings["cloud_providers"] = provs
        _settings["active_cloud"] = name
        _save()
    return public_settings()


def remove_cloud_provider(name: str) -> dict:
    with _lock:
        _settings["cloud_providers"] = [
            p for p in _settings["cloud_providers"] if p.get("name") != name
        ]
        if _settings.get("active_cloud") == name:
            provs = _settings["cloud_providers"]
            _settings["active_cloud"] = provs[0]["name"] if provs else ""
        _save()
    return public_settings()
