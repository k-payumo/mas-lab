"""Controller daemon paths and defaults."""
from __future__ import annotations

import os
from pathlib import Path

MAS_DIR = Path(os.environ.get("MAS_HOME", Path.home() / ".mas"))
CONTROLLER_DIR = Path(os.environ.get("MAS_CONTROLLER_DIR", MAS_DIR / "controller"))
SOCKET_PATH = Path(os.environ.get("MAS_CONTROLLER_SOCKET", MAS_DIR / "controller.sock"))
PID_PATH = Path(os.environ.get("MAS_CONTROLLER_PID", CONTROLLER_DIR / "controller.pid"))
DEFAULT_HTTP_PORT = int(os.environ.get("MAS_CONTROLLER_PORT", "9000"))


def ensure_mas_dirs() -> None:
    MAS_DIR.mkdir(parents=True, exist_ok=True)
    CONTROLLER_DIR.mkdir(parents=True, exist_ok=True)
