"""DateTime tool — returns current date/time in various formats."""

import logging
from datetime import datetime, timezone
from typing import Any, Dict

from mas.runtime.contracts import plugin
from mas.runtime.contracts.tool_contract import ToolContract

logger = logging.getLogger(__name__)


@plugin
class DateTimeTool(ToolContract):
    """Returns the current date and time."""

    def get_name(self) -> str:
        return "datetime"

    def get_description(self) -> str:
        return (
            "Get the current date and time. "
            "Supports ISO 8601, Unix timestamp, and custom strftime formats."
        )

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "format": {
                    "type": "string",
                    "description": (
                        "Output format: 'iso' (default), 'unix', "
                        "or a strftime pattern like '%Y-%m-%d'."
                    ),
                    "default": "iso",
                },
                "timezone": {
                    "type": "string",
                    "description": "Timezone as UTC offset like '+02:00', or 'utc' (default).",
                    "default": "utc",
                },
            },
        }

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        fmt = kwargs.get("format", "iso")
        tz_str = kwargs.get("timezone", "utc")

        now = datetime.now(timezone.utc)

        if tz_str and tz_str.lower() != "utc":
            # Parse simple UTC offset like "+05:30" or "-08:00"
            try:
                from datetime import timedelta
                sign = 1 if tz_str.startswith("+") else -1
                parts = tz_str.lstrip("+-").split(":")
                hours = int(parts[0])
                minutes = int(parts[1]) if len(parts) > 1 else 0
                offset = timedelta(hours=sign * hours, minutes=sign * minutes)
                now = now.astimezone(timezone(offset))
            except (ValueError, IndexError):
                pass  # fall back to UTC

        if fmt == "unix":
            return {"timestamp": now.timestamp(), "format": "unix"}
        elif fmt == "iso":
            return {"datetime": now.isoformat(), "format": "iso"}
        else:
            return {"datetime": now.strftime(fmt), "format": fmt}
