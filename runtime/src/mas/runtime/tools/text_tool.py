"""Text processing tool — common string operations for agents."""

import logging
import re
import signal
from typing import Any, Dict

from mas.runtime.contracts import plugin
from mas.runtime.contracts.tool_contract import ToolContract

logger = logging.getLogger(__name__)

# Safety: max input length for regex operations to mitigate ReDoS
_MAX_REGEX_INPUT_LEN = 500_000
_REGEX_TIMEOUT_SECONDS = 5


def _safe_regex(func, *args, **kwargs):
    """Execute a regex operation with a timeout to mitigate ReDoS.

    Uses SIGALRM on Unix.  Falls back to unguarded execution on
    platforms where SIGALRM is unavailable (Windows) or when called
    from a non-main thread.
    """
    def _alarm_handler(signum, frame):
        raise TimeoutError("Regex operation timed out (possible ReDoS)")

    use_alarm = hasattr(signal, "SIGALRM")
    if use_alarm:
        try:
            old_handler = signal.signal(signal.SIGALRM, _alarm_handler)
            signal.alarm(_REGEX_TIMEOUT_SECONDS)
        except (ValueError, OSError):
            # ValueError: not in main thread; OSError: signal not supported
            use_alarm = False

    try:
        return func(*args, **kwargs)
    finally:
        if use_alarm:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old_handler)


@plugin
class TextTool(ToolContract):
    """Perform common text processing operations."""

    def get_name(self) -> str:
        return "text"

    def get_description(self) -> str:
        return (
            "Perform text operations: word/char/line count, "
            "search/replace with regex, extract patterns, "
            "truncate, split, or summarize structure."
        )

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": [
                        "count", "search", "replace",
                        "extract", "split", "truncate",
                    ],
                    "description": "Operation to perform.",
                },
                "text": {
                    "type": "string",
                    "description": "The text to process.",
                },
                "pattern": {
                    "type": "string",
                    "description": "Regex pattern for search/replace/extract.",
                },
                "replacement": {
                    "type": "string",
                    "description": "Replacement string for 'replace' operation.",
                },
                "delimiter": {
                    "type": "string",
                    "description": "Delimiter for 'split' operation (default: newline).",
                },
                "max_length": {
                    "type": "integer",
                    "description": "Max characters for 'truncate' operation.",
                },
            },
            "required": ["operation", "text"],
        }

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        op = kwargs.get("operation", "count")
        text = kwargs.get("text", "")

        if op == "count":
            return {
                "characters": len(text),
                "words": len(text.split()),
                "lines": text.count("\n") + (1 if text else 0),
            }

        elif op == "search":
            pattern = kwargs.get("pattern", "")
            if not pattern:
                return {"status": "error", "error": "Pattern is required for search"}
            try:
                text_limited = text[:_MAX_REGEX_INPUT_LEN]
                matches = [
                    {"match": m.group(), "start": m.start(), "end": m.end()}
                    for m in _safe_regex(re.finditer, pattern, text_limited)
                ]
                return {"status": "ok", "count": len(matches), "matches": matches}
            except re.error as e:
                return {"status": "error", "error": f"Invalid regex: {e}"}
            except TimeoutError:
                return {"status": "error", "error": "Regex timed out (pattern may be too complex)"}

        elif op == "replace":
            pattern = kwargs.get("pattern", "")
            replacement = kwargs.get("replacement", "")
            if not pattern:
                return {"status": "error", "error": "Pattern is required for replace"}
            try:
                text_limited = text[:_MAX_REGEX_INPUT_LEN]
                result = _safe_regex(re.sub, pattern, replacement, text_limited)
                return {"status": "ok", "result": result}
            except re.error as e:
                return {"status": "error", "error": f"Invalid regex: {e}"}
            except TimeoutError:
                return {"status": "error", "error": "Regex timed out (pattern may be too complex)"}

        elif op == "extract":
            pattern = kwargs.get("pattern", "")
            if not pattern:
                return {"status": "error", "error": "Pattern is required for extract"}
            try:
                text_limited = text[:_MAX_REGEX_INPUT_LEN]
                matches = _safe_regex(re.findall, pattern, text_limited)
                return {"status": "ok", "matches": matches}
            except re.error as e:
                return {"status": "error", "error": f"Invalid regex: {e}"}
            except TimeoutError:
                return {"status": "error", "error": "Regex timed out (pattern may be too complex)"}

        elif op == "split":
            delimiter = kwargs.get("delimiter", "\n")
            parts = text.split(delimiter)
            return {"status": "ok", "parts": parts, "count": len(parts)}

        elif op == "truncate":
            max_len = kwargs.get("max_length", 100)
            if len(text) <= max_len:
                return {"status": "ok", "result": text, "truncated": False}
            return {
                "status": "ok",
                "result": text[:max_len] + "…",
                "truncated": True,
                "original_length": len(text),
            }

        return {"status": "error", "error": f"Unknown operation: {op}"}
