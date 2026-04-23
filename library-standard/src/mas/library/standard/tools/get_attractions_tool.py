"""GetAttractionsTool — look up city attractions in the Arborian Network.

Loaded by schedule-agent via:
    tools:
      - name: get_attractions
        module_path: "mas.library.standard.sample.get_attractions_tool"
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
        import yaml  # type: ignore
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        logger.error("[GetAttractionsTool] failed to load %s: %s", path, exc)
        return {}


class GetAttractionsTool(ToolContract):
    """Return attractions, highlights and costs for a city in the Arborian Network."""

    def __init__(self, dataset_path: Optional[str] = None) -> None:
        super().__init__()
        path = _find_dataset(dataset_path)
        if path:
            data = _load_yaml(path)
            self._cities: List[Dict] = data.get("cities", [])
            logger.debug("[GetAttractionsTool] loaded %d cities from %s", len(self._cities), path)
        else:
            self._cities = []
            logger.warning("[GetAttractionsTool] arborian-network.yaml not found")

    def get_name(self) -> str:
        return "get_attractions"

    def get_description(self) -> str:
        return (
            "Return the highlights, attractions, opening hours and typical daily cost "
            "for a city in the Arborian Network."
        )

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "city": {
                    "type": "string",
                    "description": "City name (e.g. 'Verdantia', 'Aurelia')",
                },
                "region": {
                    "type": "string",
                    "description": "Optional: filter by region (highlands, coastal, alpine, etc.)",
                },
            },
            "required": ["city"],
        }

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        city = (kwargs.get("city") or "").strip().lower()
        region = (kwargs.get("region") or "").strip().lower()

        if not city:
            return {"error": "'city' is required."}

        matches = []
        for c in self._cities:
            c_name = (c.get("name") or "").lower()
            c_region = (c.get("region") or "").lower()

            if city not in c_name:
                continue
            if region and region not in c_region:
                continue

            matches.append({
                "name": c.get("name"),
                "region": c.get("region"),
                "character": (c.get("character") or "").strip(),
                "highlights": c.get("highlights", []),
                "typical_day_cost_usd": c.get("typical_day_cost_usd"),
            })

        if not matches:
            return {
                "found": False,
                "message": f"No city matching '{city}' found in the Arborian Network.",
                "cities": [],
            }

        return {"found": True, "cities": matches}
