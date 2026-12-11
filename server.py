import sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from pathlib import Path

from backend import config, logfile

if config.BACKEND_LOG_PATH:
    logfile.install(Path(config.BACKEND_LOG_PATH))

from backend.app import app  # noqa: F401  — uvicorn server:app
