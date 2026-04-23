"""JSON tool — parse, format, query, and transform JSON data."""

import json
import logging
from typing import Any, Dict

from mas.runtime.contracts import plugin
from mas.runtime.contracts.tool_contract import ToolContract

logger = logging.getLogger(__name__)


@plugin
class JsonTool(ToolContract):
    """Parse, format, query, and transform JSON data."""

    def get_name(self) -> str:
        return "json"

    def get_description(self) -> str:
        return (
            "Work with JSON data: parse a JSON string, pretty-print, "
            "extract a value by dot-path, or merge objects."
        )

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": ["parse", "format", "get", "merge"],
                    "description": "Operation to perform.",
                },
                "data": {
                    "type": "string",
                    "description": "JSON string to process.",
                },
                "path": {
                    "type": "string",
                    "description": "Dot-separated path for 'get' operation (e.g. 'user.name').",
                },
                "merge_with": {
                    "type": "string",
                    "description": "Second JSON string for 'merge' operation.",
                },
            },
            "required": ["operation", "data"],
        }

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        op = kwargs.get("operation", "parse")
        raw = kwargs.get("data", "{}")

        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as e:
            return {"status": "error", "error": f"Invalid JSON: {e}"}

        if op == "parse":
            return {"status": "ok", "result": obj}

        elif op == "format":
            return {"status": "ok", "result": json.dumps(obj, indent=2, ensure_ascii=False)}

        elif op == "get":
            path = kwargs.get("path", "")
            current = obj
            for key in path.split("."):
                if not key:
                    continue
                if isinstance(current, dict) and key in current:
                    current = current[key]
                elif isinstance(current, list):
                    try:
                        current = current[int(key)]
                    except (ValueError, IndexError):
                        return {"status": "error", "error": f"Key not found: {key}"}
                else:
                    return {"status": "error", "error": f"Key not found: {key}"}
            return {"status": "ok", "result": current}

        elif op == "merge":
            merge_raw = kwargs.get("merge_with", "{}")
            try:
                merge_obj = json.loads(merge_raw)
            except json.JSONDecodeError as e:
                return {"status": "error", "error": f"Invalid merge JSON: {e}"}
            if isinstance(obj, dict) and isinstance(merge_obj, dict):
                merged = {**obj, **merge_obj}
                return {"status": "ok", "result": merged}
            return {"status": "error", "error": "Both values must be objects for merge"}

        return {"status": "error", "error": f"Unknown operation: {op}"}
