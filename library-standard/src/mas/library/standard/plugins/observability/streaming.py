"""Streaming observability plugin — native JSONL + real-time UI feed.

Architecture
------------
UI feed emission is an *observability concern*, not a recorder concern.
This plugin extends NativeObservabilityPlugin and, for every event it
records to the JSONL trace, also appends a normalized entry to a UI feed
file that the demo frontend tails in real time.

Usage
-----
Declared in a flavour:

    observability:
      plugins:
        - streaming          # instead of "native"

Or registered automatically by observability_setup when MAS_LOG_FEED is
set in the environment (backward-compatible upgrade of "native").

The feed path is resolved in priority order:
  1. ``feed_path`` constructor argument (explicit).
  2. ``MAS_LOG_FEED`` env var (set by MasController for demo mode).
  3. ``UI_FEED_PATH`` env var (legacy, deprecated).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional

from .native.plugin import NativeObservabilityPlugin

logger = logging.getLogger(__name__)


class StreamingObservabilityPlugin(NativeObservabilityPlugin):
    """NativeObservabilityPlugin that also streams events to a UI feed file.

    The JSONL trace (``events.jsonl``) is written by the shared recorder as
    usual.  In addition, every ``_emit_event`` call appends the same event
    to ``ui_feed.jsonl`` so the demo frontend can tail it in real time.

    UI feed failures are silently swallowed (debug-level log only) — they
    must never corrupt the trace or interrupt the agent.
    """

    priority: int = 9000

    def __init__(self, recorder: Any = None, feed_path: Optional[str] = None) -> None:
        super().__init__(recorder)
        resolved = feed_path or os.getenv("MAS_LOG_FEED") or os.getenv("UI_FEED_PATH")
        if resolved:
            self._feed_path: Optional[Path] = Path(resolved).expanduser()
            self._feed_path.parent.mkdir(parents=True, exist_ok=True)
        else:
            self._feed_path = None

    def _emit_event(self, event: Dict[str, Any]) -> None:
        """Emit to JSONL trace (via recorder) then to UI feed."""
        super()._emit_event(event)
        if self._feed_path:
            try:
                with self._feed_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(event) + "\n")
            except Exception as exc:
                logger.debug("UI feed write skipped: %s", exc)
