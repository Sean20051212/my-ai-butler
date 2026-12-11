"""Copy everything the backend prints and logs into logs/backend.log.

The console window stays as it is; the file is for looking at a session
afterwards. Secrets (the access token in WebSocket URLs, API keys) are masked
before anything reaches the file. The file is appended to across restarts and
rotated to backend.log.1 when it grows past MAX_BYTES at startup.
"""
from __future__ import annotations

import logging
import re
import sys
import threading
from datetime import datetime
from pathlib import Path

MAX_BYTES = 5 * 1024 * 1024

_SECRETS = [
    (re.compile(r"(token=)[^&\s\"']+"), r"\1***"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}"), "sk-***"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{12,}"), r"\1***"),
]


def redact(text: str) -> str:
    for pattern, repl in _SECRETS:
        text = pattern.sub(repl, text)
    return text


class _Tee:
    """Writes to the original stream and, line by line with a timestamp, to the file."""

    def __init__(self, stream, file, lock) -> None:
        self._stream = stream
        self._file = file
        self._lock = lock
        self._buf = ""

    def write(self, data: str) -> int:
        n = self._stream.write(data)
        try:
            with self._lock:
                self._buf += data
                *lines, self._buf = self._buf.split("\n")
                for line in lines:
                    self._file.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {redact(line)}\n")
                if lines:
                    self._file.flush()
        except Exception:
            pass                     # logging must never break the backend
        return n

    def flush(self) -> None:
        self._stream.flush()

    def __getattr__(self, name):     # isatty, encoding, fileno, …
        return getattr(self._stream, name)


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


_installed = False


def install(path: Path) -> None:
    """Start copying stdout, stderr and uvicorn's logs into *path* (idempotent)."""
    global _installed
    if _installed:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > MAX_BYTES:
            path.replace(path.with_name(path.name + ".1"))
        file = open(path, "a", encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"backend log disabled: cannot open {path}: {exc}", file=sys.stderr)
        return
    _installed = True
    lock = threading.RLock()  # also used as the logging handler lock
    file.write(f"\n===== backend started {datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
    file.flush()
    sys.stdout = _Tee(sys.stdout, file, lock)
    sys.stderr = _Tee(sys.stderr, file, lock)

    # uvicorn's handlers hold the original console streams, so they need their own.
    handler = logging.StreamHandler(file)
    handler.setFormatter(_RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s",
                                             "%Y-%m-%d %H:%M:%S"))
    handler.lock = lock  # share the lock with the tees so lines don't interleave
    for name in ("uvicorn", "uvicorn.access"):
        logging.getLogger(name).addHandler(handler)
