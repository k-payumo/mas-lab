"""EventLogPlugin — compact stdout event tracer for CLI sessions.

Registers as a plugin that mirrors key events from the agent lifecycle
to stderr in a compact, human-readable format.  Useful for tutorials to
show what the agent is doing under the hood (tool calls, memory access,
LLM reasoning steps) without needing a full observability backend.

Enable via the agent manifest::

    spec:
      plugins:
        - module_path: mas.runtime.plugins.event_log_plugin
          class_name: EventLogPlugin

Or programmatically::

    builder._plugins.append(EventLogPlugin())

The output deliberately stays compact — one line per event — so it
interleaves cleanly with the interactive REPL.
"""

from __future__ import annotations

import logging
import sys
import time
from typing import Any, Dict, Optional

from .core_plugins import BasePlugin

logger = logging.getLogger(__name__)

# ANSI colors for different event types (stderr is typically a TTY in interactive)
_RESET = "\033[0m"
_DIM = "\033[2m"
_CYAN = "\033[36m"
_YELLOW = "\033[33m"
_GREEN = "\033[32m"
_MAGENTA = "\033[35m"
_BLUE = "\033[34m"


def _tty_safe(color: str) -> str:
    """Return color code only if stderr is a TTY."""
    return color if hasattr(sys.stderr, "isatty") and sys.stderr.isatty() else ""


class EventLogPlugin(BasePlugin):
    """Compact event logger that prints agent activity to stderr.

    Priority 8999 — runs just before ObservabilityPlugin (9000) so the
    trace output appears before the full event is recorded.
    """

    priority: int = 8999

    def __init__(self, show_content: bool = False) -> None:
        """
        Args:
            show_content: If True, show truncated LLM response content.
                          Default False to keep output compact.
        """
        self._show_content = show_content
        self._call_start: Optional[float] = None
        self._tool_start: Optional[float] = None

    def _log(self, icon: str, color: str, msg: str) -> None:
        c = _tty_safe(color)
        r = _tty_safe(_RESET)
        d = _tty_safe(_DIM)
        print(f"  {c}{icon}{r} {d}{msg}{r}", file=sys.stderr)

    # -- Execution lifecycle --

    def on_pre_execution(self, data: Optional[Dict] = None, **ctx: Any) -> Optional[Dict]:
        prompt = (data or {}).get("prompt", "")[:80] if data else ""
        self._log("▶", _CYAN, f"execution start — {prompt!r}")
        return data

    def on_post_execution(self, data: Optional[Dict] = None, **ctx: Any) -> Optional[Dict]:
        self._log("◼", _CYAN, "execution end")
        return data

    # -- LLM calls --

    def on_post_context_assembly(self, data: Optional[Dict] = None, **ctx: Any) -> None:
        self._call_start = time.time()
        messages = (data or {}).get("messages", [])
        n_msgs = len(messages)
        model = ctx.get("model") or (data or {}).get("model", "?")
        self._log("🤖", _BLUE, f"llm call → {model} ({n_msgs} messages assembled)")

    def on_post_llm_call(self, data: Optional[Dict] = None, **ctx: Any) -> Optional[Dict]:
        elapsed = (time.time() - self._call_start) * 1000 if self._call_start else 0
        content = (data or {}).get("content", "")
        if self._show_content and content:
            preview = content[:120].replace("\n", "↵")
            self._log("💬", _BLUE, f"llm response ({elapsed:.0f}ms): {preview}")
        else:
            self._log("✓", _BLUE, f"llm response ({elapsed:.0f}ms)")
        self._call_start = None
        return data

    # -- Tool calls --

    def on_pre_tool_call(self, data: Optional[Dict] = None, **ctx: Any) -> Optional[Dict]:
        self._tool_start = time.time()
        name = (data or {}).get("tool_name", "?")
        args = (data or {}).get("arguments", {})
        args_preview = str(args)[:80]
        self._log("🔧", _YELLOW, f"tool call → {name}({args_preview})")
        return data

    def on_post_tool_call(self, data: Optional[Dict] = None, **ctx: Any) -> Optional[Dict]:
        elapsed = (time.time() - self._tool_start) * 1000 if self._tool_start else 0
        name = (data or {}).get("tool_name", "?")
        result = (data or {}).get("result", {})
        result_preview = str(result)[:100]
        self._log("✓", _YELLOW, f"{name} → {result_preview} ({elapsed:.0f}ms)")
        self._tool_start = None
        return data

    # -- Memory --

    def on_pre_memory_read(self, data: Optional[Dict] = None, **ctx: Any) -> Optional[Dict]:
        query = (data or {}).get("query", "?")
        self._log("📖", _MAGENTA, f"memory read — {query!r}")
        return data

    def on_post_memory_read(self, data: Optional[Dict] = None, **ctx: Any) -> Optional[Dict]:
        results = (data or {}).get("results", [])
        self._log("✓", _MAGENTA, f"memory → {len(results)} result(s)")
        return data

    def on_pre_memory_store(self, data: Optional[Dict] = None, **ctx: Any) -> Optional[Dict]:
        self._log("💾", _GREEN, "memory store")
        return data

    def on_post_memory_store(self, data: Optional[Dict] = None, **ctx: Any) -> Optional[Dict]:
        self._log("✓", _GREEN, "memory stored")
        return data
