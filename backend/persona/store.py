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
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path

from backend import runtime_config
from backend.persona import live2d
from backend.persona.defaults import DEFAULT_ID, DEFAULT_PERSONA
from backend.persona.voice import EMOTIONS

NAME_MAX = 30
TEXT_MAX = 2000
EXAMPLE_MAX = 300
EXAMPLES_MAX = 20
CARDS_MAX = 50
APPEARANCE_KINDS = ("none", "image", "live2d")
EDITABLE = ("name", "personality", "speaking_style", "examples", "appearance")

# Appearance pictures: one per slot, "default" plus one per emotion. Files are
# saved under data/personas/<id>/ with names the server makes up itself.
IMAGE_SLOTS = ("default",) + EMOTIONS
IMAGE_MAX_BYTES = 10 * 1024 * 1024
IMAGE_TYPES = {                       # extension → (media type, file signature check)
    "png":  ("image/png",  lambda b: b.startswith(b"\x89PNG\r\n\x1a\n")),
    "gif":  ("image/gif",  lambda b: b[:6] in (b"GIF87a", b"GIF89a")),
    "jpg":  ("image/jpeg", lambda b: b.startswith(b"\xff\xd8\xff")),
    "webp": ("image/webp", lambda b: b[:4] == b"RIFF" and b[8:12] == b"WEBP"),
}
_IMAGE_FILE_RE = re.compile(r"^(%s)\.(%s)$" % ("|".join(IMAGE_SLOTS), "|".join(IMAGE_TYPES)))

_ID_RE = re.compile(r"^[a-z0-9]{1,32}$")
LIVE2D_FOLDER = "live2d"               # data/personas/<id>/live2d/ holds an unpacked model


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
    # Only the kind comes from a request. Picture and model file names are added
    # by PersonaStore itself (set_image, set_live2d), so no path from outside is
    # ever stored.
    return {"kind": value["kind"]}


def _stored_images(value) -> dict:
    """Picture names read back from a card file: only names we could have made."""
    if not isinstance(value, dict):
        return {}
    return {slot: name for slot, name in value.items()
            if slot in IMAGE_SLOTS and isinstance(name, str)
            and (m := _IMAGE_FILE_RE.match(name)) and m.group(1) == slot}


def _stored_assets(appearance) -> dict:
    """Pictures and the Live2D model named in a card file, only if we could have made those names."""
    if not isinstance(appearance, dict):
        return {}
    out = {}
    images = _stored_images(appearance.get("images"))
    if images:
        out["images"] = images
    if live2d.is_settings_name(appearance.get("live2d")):
        out["live2d"] = appearance["live2d"]
    return out


def _assets(card: dict) -> dict:
    return {k: card["appearance"][k] for k in ("images", "live2d") if k in card["appearance"]}


def image_type(data: bytes) -> str:
    """The picture's extension, from its content (not its name); ValueError if not allowed."""
    if len(data) > IMAGE_MAX_BYTES:
        raise ValueError(f"圖片最大 {IMAGE_MAX_BYTES // (1024 * 1024)} MB")
    for ext, (_, check) in IMAGE_TYPES.items():
        if check(data):
            return ext
    raise ValueError("只能上傳 PNG、GIF、JPG 或 WebP 圖片")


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
            card["appearance"].update(_stored_assets(data.get("appearance")))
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
            assets = _assets(card)
            saved.update(changes)
            # Pictures and the model stay when the kind is edited.
            saved["appearance"] = {**saved["appearance"], **assets}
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
            shutil.rmtree(self._image_dir(persona_id), ignore_errors=True)
            if runtime_config.get("active_persona") == persona_id:
                runtime_config.update({"active_persona": DEFAULT_ID})

    def reset_default(self) -> dict:
        with self._lock:
            self._path(DEFAULT_ID).unlink(missing_ok=True)
            shutil.rmtree(self._image_dir(DEFAULT_ID), ignore_errors=True)
        return self.get(DEFAULT_ID)

    def activate(self, persona_id: str) -> dict:
        card = self.get(persona_id)
        if card is None:
            raise PersonaNotFound(persona_id)
        runtime_config.update({"active_persona": persona_id})
        return card

    # ── appearance pictures ────────────────────────────────────────────
    def _image_dir(self, persona_id: str) -> Path:
        self._path(persona_id)                       # validates the id
        return self.dir / persona_id

    def set_image(self, persona_id: str, slot: str, data: bytes) -> dict:
        """Save a picture for *slot* ("default" or an emotion); the card turns into an image card."""
        if slot not in IMAGE_SLOTS:
            raise ValueError(f"圖片位置只能是 {'、'.join(IMAGE_SLOTS)}")
        ext = image_type(data)
        with self._lock:
            card = self.get(persona_id)
            if card is None:
                raise PersonaNotFound(persona_id)
            folder = self._image_dir(persona_id)
            folder.mkdir(parents=True, exist_ok=True)
            images = dict(card["appearance"].get("images") or {})
            name = f"{slot}.{ext}"
            tmp = folder / f"{name}.tmp"
            tmp.write_bytes(data)
            tmp.replace(folder / name)
            old = images.get(slot)
            if old and old != name:
                (folder / old).unlink(missing_ok=True)
            images[slot] = name
            self._save_appearance(card, {**card["appearance"], "kind": "image", "images": images})
        return self.get(persona_id)

    def delete_image(self, persona_id: str, slot: str) -> dict:
        with self._lock:
            card = self.get(persona_id)
            if card is None:
                raise PersonaNotFound(persona_id)
            images = dict(card["appearance"].get("images") or {})
            name = images.pop(slot, None)
            if name is None:
                raise PersonaNotFound(f"{persona_id}/{slot}")
            (self._image_dir(persona_id) / name).unlink(missing_ok=True)
            appearance = {**card["appearance"], "images": images}
            if not images:
                del appearance["images"]
            self._save_appearance(card, appearance)
        return self.get(persona_id)

    def image_file(self, persona_id: str, slot: str) -> tuple[Path, str] | None:
        """(path, media type) of a picture, or None."""
        card = self.get(persona_id)
        if card is None:
            return None
        name = (card["appearance"].get("images") or {}).get(slot)
        if not name:
            return None
        path = self._image_dir(persona_id) / name
        if not path.is_file():
            return None
        return path, IMAGE_TYPES[name.rsplit(".", 1)[1]][0]

    def _save_appearance(self, card: dict, appearance: dict) -> None:
        saved = {k: card[k] for k in EDITABLE}
        saved["appearance"] = appearance
        self._write({"id": card["id"], **saved,
                     "created_at": card["created_at"] or _now(), "updated_at": _now()})

    def duplicate(self, persona_id: str) -> dict:
        """A copy named 「…（副本）」, pictures included; not activated."""
        card = self.get(persona_id)
        if card is None:
            raise PersonaNotFound(persona_id)
        fields = {k: card[k] for k in EDITABLE}
        fields["name"] = (card["name"] + "（副本）")[:NAME_MAX]
        fields["appearance"] = {"kind": card["appearance"]["kind"]}
        copy = self.create(fields)
        images = card["appearance"].get("images") or {}
        for slot, name in images.items():
            src = self._image_dir(persona_id) / name
            if src.is_file():
                copy = self.set_image(copy["id"], slot, src.read_bytes())
        model = card["appearance"].get("live2d")
        src_model = self._image_dir(persona_id) / LIVE2D_FOLDER
        if model and src_model.is_dir():
            with self._lock:
                folder = self._image_dir(copy["id"])
                folder.mkdir(parents=True, exist_ok=True)
                shutil.copytree(src_model, folder / LIVE2D_FOLDER)
                fresh = self.get(copy["id"])
                self._save_appearance(fresh, {**fresh["appearance"], "live2d": model})
        if images or model:                          # set_image switched the kind to image
            copy = self.update(copy["id"], {"appearance": {"kind": card["appearance"]["kind"]}})
        return copy

    # ── Live2D model ───────────────────────────────────────────────────
    def set_live2d(self, persona_id: str, zip_path: Path) -> dict:
        """Unpack a model zip for the card (replacing any earlier model); the card turns into a Live2D card."""
        if self.get(persona_id) is None:
            raise PersonaNotFound(persona_id)
        folder = self._image_dir(persona_id)
        folder.mkdir(parents=True, exist_ok=True)
        staging = folder / f"{LIVE2D_FOLDER}.new"
        shutil.rmtree(staging, ignore_errors=True)
        try:
            # Unpacking can take a while; the card itself is only locked for the swap.
            name = live2d.extract_model(Path(zip_path), staging)
            with self._lock:
                card = self.get(persona_id)
                if card is None:
                    raise PersonaNotFound(persona_id)
                live2d.replace_folder(staging, folder / LIVE2D_FOLDER)
                self._save_appearance(card, {**card["appearance"], "kind": "live2d", "live2d": name})
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        return self.get(persona_id)

    def delete_live2d(self, persona_id: str) -> dict:
        with self._lock:
            card = self.get(persona_id)
            if card is None or "live2d" not in card["appearance"]:
                raise PersonaNotFound(f"{persona_id}/live2d")
            shutil.rmtree(self._image_dir(persona_id) / LIVE2D_FOLDER, ignore_errors=True)
            appearance = dict(card["appearance"])
            del appearance["live2d"]
            self._save_appearance(card, appearance)
        return self.get(persona_id)

    def live2d_file(self, persona_id: str, relpath: str) -> tuple[Path, str] | None:
        """(path, media type) of one file of the card's model, or None.

        Only files inside the card's model folder with an allowed type; the
        path from the request is checked part by part and again after
        resolving (links can't lead outside)."""
        card = self.get(persona_id)
        if card is None or "live2d" not in card["appearance"]:
            return None
        parts = live2d.safe_parts(relpath)
        media = live2d.media_type(relpath)
        if parts is None or media is None:
            return None
        base = (self._image_dir(persona_id) / LIVE2D_FOLDER).resolve()
        try:
            path = base.joinpath(*parts).resolve(strict=True)
        except OSError:
            return None
        if not path.is_relative_to(base) or not path.is_file():
            return None
        return path, media
