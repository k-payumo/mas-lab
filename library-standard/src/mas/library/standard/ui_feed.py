from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict


def emit_ui_event(feed_path: Path, event: Dict[str, Any], source: str) -> None:
    feed_path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(event)
    payload.setdefault("timestamp", time.time())
    payload["source"] = source
    with feed_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload) + "\n")
