"""GetScheduleTool — look up train / air schedules in the Arborian Network.

Loaded by schedule-agent via:
    tools:
      - name: get_schedule
        module_path: "mas.library.standard.sample.get_schedule_tool"
        params:
          dataset_path: "../../datasets/arborian-network.yaml"
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from mas.runtime.contracts import ToolContract

logger = logging.getLogger(__name__)


def _find_dataset(hint: Optional[str] = None) -> Optional[Path]:
    """Locate arborian-network.yaml using, in order:
    1. ``hint`` argument (from manifest params)
    2. ``MAS_ARBORIAN_DATASET`` environment variable
    3. Walk up from CWD looking for the canonical relative path
    """
    candidates: List[Path] = []

    if hint:
        candidates.append(Path(hint).expanduser())

    if ev := os.environ.get("MAS_ARBORIAN_DATASET"):
        candidates.append(Path(ev))

    rel = Path("mas-ctl") / "examples" / "trip-planner" / "datasets" / "arborian-network.yaml"
    root = Path.cwd()
    for _ in range(8):
        candidates.append(root / rel)
        root = root.parent

    for c in candidates:
        if c.exists():
            return c.resolve()

    return None


def _load_yaml(path: Path) -> Dict:
    try:
        import yaml  # type: ignore[import-untyped]
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        logger.error("[GetScheduleTool] failed to load %s: %s", path, exc)
        return {}


class GetScheduleTool(ToolContract):
    """Return matching train/air routes from the Arborian Network dataset."""

    def __init__(self, dataset_path: Optional[str] = None) -> None:
        super().__init__()
        path = _find_dataset(dataset_path)
        if path:
            data = _load_yaml(path)
            self._routes: List[Dict] = data.get("routes", [])
            logger.debug("[GetScheduleTool] loaded %d routes from %s", len(self._routes), path)
        else:
            self._routes = []
            logger.warning("[GetScheduleTool] arborian-network.yaml not found")

    def get_name(self) -> str:
        return "get_schedule"

    def get_description(self) -> str:
        return (
            "Look up train or air schedules between two cities in the Arborian Network. "
            "Returns available routes with travel time, frequency, fares and sample departures."
        )

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "origin": {
                    "type": "string",
                    "description": "Departure city name (e.g. 'Celestia')",
                },
                "destination": {
                    "type": "string",
                    "description": "Arrival city name (e.g. 'Verdantia')",
                },
                "mode": {
                    "type": "string",
                    "enum": ["train", "airplane", "any"],
                    "description": "Transport mode filter (default: any)",
                },
            },
            "required": ["origin", "destination"],
        }

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        origin = (kwargs.get("origin") or "").strip().lower()
        destination = (kwargs.get("destination") or "").strip().lower()
        mode = (kwargs.get("mode") or "any").strip().lower()

        if not origin or not destination:
            return {"error": "Both 'origin' and 'destination' are required."}

        matches = []
        for route in self._routes:
            r_from = (route.get("from") or "").lower()
            r_to = (route.get("to") or "").lower()
            r_mode = (route.get("mode") or "").lower()

            fwd = origin in r_from and destination in r_to
            rev = origin in r_to and destination in r_from

            if not (fwd or rev):
                continue

            if mode != "any" and mode not in r_mode:
                continue

            entry: Dict[str, Any] = {
                "route_id": route.get("id"),
                "from": route.get("from"),
                "to": route.get("to"),
                "mode": route.get("mode"),
                "travel_time": route.get("travel_time"),
                "frequency": route.get("frequency"),
                "fares_usd": route.get("fares_usd", {}),
            }

            dep_key = (
                f"sample_departures_from_{route.get('from')}"
                if fwd
                else f"sample_departures_from_{route.get('to')}"
            )
            if dep_key in route:
                entry["sample_departures"] = route[dep_key]

            if "note" in route:
                entry["note"] = route["note"]

            matches.append(entry)

        if not matches:
            return {
                "found": False,
                "message": (
                    f"No {mode if mode != 'any' else ''} route found "
                    f"between '{origin}' and '{destination}'."
                ),
                "routes": [],
            }

        return {"found": True, "routes": matches}
