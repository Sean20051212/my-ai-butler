"""Live2D models for persona cards (docs/plan-phase4-persona-voice.md, step 5).

A model arrives as one zip file. We unpack only what a Cubism 3+ model needs
into ``data/personas/<id>/live2d/`` and serve those files back to the main
window, which can't read local files itself (it runs sandboxed).

The zip is untrusted input, so:
  * every path is checked part by part (no ``..``, no absolute or drive paths,
    no Windows reserved names) and only allowed file types are kept;
  * sizes are counted while unpacking (the sizes a zip declares can lie);
  * the model settings file must only point at files inside the model folder;
  * the moc and textures are checked by their content, not their names.
"""

from __future__ import annotations

import json
import re
import shutil
import zipfile
from pathlib import Path

ZIP_MAX_BYTES = 300 * 1024 * 1024          # the upload itself
UNPACKED_MAX_BYTES = 600 * 1024 * 1024     # everything kept, after unpacking
FILES_MAX = 2000
SETTINGS_MAX_BYTES = 1024 * 1024

# What a model folder may contain, and the media type each is served as.
FILE_TYPES = {
    ".json": "application/json",
    ".moc3": "application/octet-stream",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
TEXTURE_CHECKS = (
    lambda b: b.startswith(b"\x89PNG\r\n\x1a\n"),
    lambda b: b.startswith(b"\xff\xd8\xff"),
    lambda b: b[:4] == b"RIFF" and b[8:12] == b"WEBP",
)

SETTINGS_SUFFIX = ".model3.json"
_PART_RE = re.compile(r'^(?!\.)[^<>:"/\\|?*\x00-\x1f]{1,120}(?<![ .])$')
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", re.IGNORECASE)


def safe_parts(relpath: str) -> list[str] | None:
    """The parts of a relative path inside a model folder, or None if unsafe."""
    if not isinstance(relpath, str) or not relpath or "\\" in relpath or relpath.startswith("/"):
        return None
    parts = relpath.split("/")
    for part in parts:
        if not _PART_RE.match(part) or _RESERVED.match(part):
            return None
    return parts


def media_type(name: str) -> str | None:
    return FILE_TYPES.get(Path(name).suffix.lower())


def is_settings_name(name) -> bool:
    """A model settings file name as we store it on a card (one file name, no folders)."""
    return (isinstance(name, str) and name.lower().endswith(SETTINGS_SUFFIX)
            and safe_parts(name) is not None and "/" not in name)


def referenced_files(settings: dict) -> tuple[list[str], list[str]]:
    """(required, optional) file paths a model3.json points at. Sounds are ignored."""
    refs = settings.get("FileReferences")
    if not isinstance(refs, dict):
        raise ValueError("模型設定檔缺少 FileReferences")
    moc, textures = refs.get("Moc"), refs.get("Textures")
    if not isinstance(moc, str) or not isinstance(textures, list) or not textures \
            or not all(isinstance(t, str) for t in textures):
        raise ValueError("模型設定檔缺少 moc 或貼圖")
    optional = [refs[k] for k in ("Physics", "Pose", "DisplayInfo", "UserData") if isinstance(refs.get(k), str)]
    for exp in refs.get("Expressions") or []:
        if isinstance(exp, dict) and isinstance(exp.get("File"), str):
            optional.append(exp["File"])
    motions = refs.get("Motions") or {}
    if isinstance(motions, dict):
        for group in motions.values():
            for motion in group if isinstance(group, list) else []:
                if isinstance(motion, dict) and isinstance(motion.get("File"), str):
                    optional.append(motion["File"])
    return [moc, *textures], optional


def _entries(archive: zipfile.ZipFile) -> list[tuple[zipfile.ZipInfo, list[str]]]:
    """Files in the zip worth keeping, with their checked path parts."""
    kept = []
    for info in archive.infolist():
        if info.is_dir():
            continue
        name = info.filename.replace("\\", "/")
        if name.startswith("/") or ":" in name or any(p in ("", ".", "..") for p in name.split("/")):
            raise ValueError(f"壓縮檔裡有不安全的檔名：{name[:80]}")
        if name.startswith("__MACOSX/") or any(p.startswith(".") for p in name.split("/")):
            continue                                   # macOS / hidden leftovers
        if media_type(name) is None:
            continue                                   # sounds, read-me files, source files…
        parts = safe_parts(name)
        if parts is None:
            raise ValueError(f"壓縮檔裡有不安全的檔名：{name[:80]}")
        if info.flag_bits & 0x1:
            raise ValueError("壓縮檔有密碼保護，請改用沒有密碼的 zip")
        kept.append((info, parts))
    if len(kept) > FILES_MAX:
        raise ValueError(f"模型檔案太多（最多 {FILES_MAX} 個）")
    return kept


def extract_model(zip_path: Path, dest: Path) -> str:
    """Unpack the model in *zip_path* into *dest* (created; must not exist).

    Returns the settings file name (``xxx.model3.json``, at the top of *dest*).
    Raises ValueError with a message for the user if the zip isn't a usable model.
    """
    try:
        archive = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError):
        raise ValueError("不是有效的 zip 壓縮檔")
    with archive:
        entries = _entries(archive)
        settings_entries = [(i, p) for i, p in entries if p[-1].lower().endswith(SETTINGS_SUFFIX)]
        if not settings_entries:
            raise ValueError("壓縮檔裡找不到 Live2D 模型（.model3.json）；目前只支援 Cubism 3 以上的模型")
        if len(settings_entries) > 1:
            raise ValueError("壓縮檔裡有不只一個模型，請一個 zip 只放一個模型")
        base = settings_entries[0][1][:-1]                 # the folder holding the settings file

        wanted = {}
        for info, parts in entries:
            if parts[:len(base)] == base:
                rel = parts[len(base):]
                key = "/".join(rel).lower()
                if key in wanted:
                    raise ValueError(f"壓縮檔裡有只差大小寫的同名檔案：{'/'.join(rel)[:80]}")
                wanted[key] = (info, rel)

        dest.mkdir(parents=True)
        total = 0
        for info, rel in wanted.values():
            target = dest.joinpath(*rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, open(target, "wb") as out:
                while chunk := src.read(1024 * 1024):
                    total += len(chunk)
                    if total > UNPACKED_MAX_BYTES:
                        raise ValueError(f"模型解壓後超過 {UNPACKED_MAX_BYTES // (1024 * 1024)} MB")
                    out.write(chunk)

    settings_name = settings_entries[0][1][-1]
    _check_model(dest, settings_name)
    return settings_name


def _check_model(folder: Path, settings_name: str) -> None:
    path = folder / settings_name
    if path.stat().st_size > SETTINGS_MAX_BYTES:
        raise ValueError("模型設定檔太大")
    try:
        settings = json.loads(path.read_text(encoding="utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("模型設定檔不是有效的 JSON")
    if not isinstance(settings, dict):
        raise ValueError("模型設定檔格式不對")
    required, optional = referenced_files(settings)
    for ref in required + optional:
        parts = safe_parts(ref)
        if parts is None or media_type(ref) is None:
            raise ValueError(f"模型設定檔指到不允許的檔案：{ref[:80]}")
        if not folder.joinpath(*parts).is_file():
            raise ValueError(f"模型設定檔提到的檔案不在壓縮檔裡：{ref[:80]}")
    moc, *textures = required
    with open(folder.joinpath(*safe_parts(moc)), "rb") as f:
        if f.read(4) != b"MOC3":
            raise ValueError("moc3 檔案內容不對")
    for tex in textures:
        with open(folder.joinpath(*safe_parts(tex)), "rb") as f:
            head = f.read(16)
        if not any(check(head) for check in TEXTURE_CHECKS):
            raise ValueError(f"貼圖不是 PNG、JPG 或 WebP：{tex[:80]}")


def replace_folder(new: Path, target: Path) -> None:
    """Swap *new* in as *target*, removing what was there."""
    trash = target.with_name(target.name + ".old")
    shutil.rmtree(trash, ignore_errors=True)
    if target.exists():
        target.rename(trash)
    new.rename(target)
    shutil.rmtree(trash, ignore_errors=True)
