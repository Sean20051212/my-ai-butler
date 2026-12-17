"""Persona cards: who the assistant is and how it talks (docs/plan-phase4-persona-voice.md).

Each card is one JSON file in ``data/personas/``. The built-in 「個人管家」 lives
in code (``defaults.py``); editing it saves ``default.json`` over it and
``reset_default`` removes that copy. Which card is in use is the
``active_persona`` runtime setting.

A card only says who the assistant is and how it speaks. The safety rules are
added outside the card when the prompt is built, and a card cannot change them.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path

from backend import runtime_config
from backend.persona.defaults import DEFAULT_ID, DEFAULT_PERSONA

NAME_MAX = 30
TEXT_MAX = 2000
EXAMPLE_MAX = 300
EXAMPLES_MAX = 20
CARDS_MAX = 50
APPEARANCE_KINDS = ("none", "image", "live2d")
EDITABLE = ("name", "personality", "speaking_style", "examples", "appearance")

_ID_RE = re.compile(r"^[a-z0-9]{1,32}$")


class PersonaNotFound(LookupError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _text(value, field: str, limit: int, *, required: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} 必須是文字")
    value = value.strip()
    if required and not value:
        raise ValueError(f"{field} 不能是空的")
    if len(value) > limit:
        raise ValueError(f"{field} 最多 {limit} 個字")
    return value


def _examples(value) -> list[dict]:
    if not isinstance(value, list):
        raise ValueError("對話範例必須是清單")
    if len(value) > EXAMPLES_MAX:
        raise ValueError(f"對話範例最多 {EXAMPLES_MAX} 組")
    out = []
    for i, ex in enumerate(value, 1):
        if not isinstance(ex, dict):
            raise ValueError(f"第 {i} 組對話範例格式不對")
        user = _text(ex.get("user", ""), f"第 {i} 組範例的使用者", EXAMPLE_MAX, required=True)
        reply = _text(ex.get("reply", ""), f"第 {i} 組範例的回答", EXAMPLE_MAX, required=True)
        out.append({"user": user, "reply": reply})
    return out


def _appearance(value) -> dict:
    if not isinstance(value, dict) or value.get("kind") not in APPEARANCE_KINDS:
        raise ValueError(f"外觀只能是 {'、'.join(APPEARANCE_KINDS)}")
    # Uploaded files (images, Live2D) are added in a later step; until then a
    # card keeps only the kind, so no path from the request is ever stored.
    return {"kind": value["kind"]}


def clean(data: dict, *, partial: bool = False) -> dict:
    """Validate the editable fields of a card; unknown keys are an error."""
    if not isinstance(data, dict):
        raise ValueError("角色卡格式不對")
    unknown = set(data) - set(EDITABLE)
    if unknown:
        raise ValueError(f"不認得的欄位：{'、'.join(sorted(unknown))}")
    if not partial and "name" not in data:
        raise ValueError("名字不能是空的")
    out: dict = {}
    if "name" in data:
        out["name"] = _text(data["name"], "名字", NAME_MAX, required=True)
    for key, label in (("personality", "個性"), ("speaking_style", "說話方式")):
        if key in data:
            out[key] = _text(data[key], label, TEXT_MAX)
    if "examples" in data:
        out["examples"] = _examples(data["examples"])
    if "appearance" in data:
        out["appearance"] = _appearance(data["appearance"])
    if not partial:
        out.setdefault("personality", "")
        out.setdefault("speaking_style", "")
        out.setdefault("examples", [])
        out.setdefault("appearance", {"kind": "none"})
    return out


class PersonaStore:
    def __init__(self, directory: Path) -> None:
        self.dir = Path(directory)
        self._lock = threading.Lock()

    # ── files ──────────────────────────────────────────────────────────
    def _path(self, persona_id: str) -> Path:
        if not isinstance(persona_id, str) or not _ID_RE.match(persona_id):
            raise PersonaNotFound(persona_id)
        return self.dir / f"{persona_id}.json"

    def _read(self, path: Path) -> dict | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            card = clean({k: data[k] for k in EDITABLE if k in data})
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            print(f"Persona: skipping unreadable card {path.name}: {exc}")
            return None
        card["id"] = path.stem
        card["created_at"] = data.get("created_at") or ""
        card["updated_at"] = data.get("updated_at") or ""
        return card

    def _write(self, card: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self._path(card["id"])
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    @staticmethod
    def _builtin() -> dict:
        card = json.loads(json.dumps(DEFAULT_PERSONA))   # deep copy
        card.update(created_at="", updated_at="")
        return card

    # ── reads ──────────────────────────────────────────────────────────
    def get(self, persona_id: str) -> dict | None:
        try:
            card = self._read(self._path(persona_id))
        except PersonaNotFound:
            return None
        if persona_id == DEFAULT_ID:
            card = card or self._builtin()
            card["builtin"] = True
            card["modified"] = bool(card.get("updated_at"))
        elif card is not None:
            card["builtin"] = False
        return card

    def list(self) -> list[dict]:
        cards = []
        if self.dir.is_dir():
            for path in sorted(self.dir.glob("*.json")):
                if path.stem != DEFAULT_ID and _ID_RE.match(path.stem):
                    card = self._read(path)
                    if card is not None:
                        card["builtin"] = False
                        cards.append(card)
        cards.sort(key=lambda c: c["created_at"])
        return [self.get(DEFAULT_ID)] + cards

    def active_id(self) -> str:
        pid = runtime_config.get("active_persona") or DEFAULT_ID
        return pid if self.get(pid) is not None else DEFAULT_ID

    def active(self) -> dict:
        return self.get(self.active_id())

    # ── writes ─────────────────────────────────────────────────────────
    def create(self, data: dict) -> dict:
        card = clean(data)
        with self._lock:
            if len(self.list()) >= CARDS_MAX:
                raise ValueError(f"最多只能保存 {CARDS_MAX} 張角色卡")
            while True:
                pid = secrets.token_hex(6)
                if not self._path(pid).exists():
                    break
            stamp = _now()
            self._write({"id": pid, **card, "created_at": stamp, "updated_at": stamp})
        return self.get(pid)

    def update(self, persona_id: str, patch: dict) -> dict:
        changes = clean(patch, partial=True)
        with self._lock:
            card = self.get(persona_id)
            if card is None:
                raise PersonaNotFound(persona_id)
            saved = {k: card[k] for k in EDITABLE}
            saved.update(changes)
            self._write({"id": persona_id, **saved,
                         "created_at": card["created_at"] or _now(), "updated_at": _now()})
        return self.get(persona_id)

    def delete(self, persona_id: str) -> None:
        if persona_id == DEFAULT_ID:
            raise ValueError("預設角色不能刪除，可以用「還原預設」")
        with self._lock:
            path = self._path(persona_id)
            if not path.exists():
                raise PersonaNotFound(persona_id)
            path.unlink()
            if runtime_config.get("active_persona") == persona_id:
                runtime_config.update({"active_persona": DEFAULT_ID})

    def reset_default(self) -> dict:
        with self._lock:
            self._path(DEFAULT_ID).unlink(missing_ok=True)
        return self.get(DEFAULT_ID)

    def activate(self, persona_id: str) -> dict:
        card = self.get(persona_id)
        if card is None:
            raise PersonaNotFound(persona_id)
        runtime_config.update({"active_persona": persona_id})
        return card
