"""run_ndt_impact_assessment tool — run impact assessment tests on the Network Digital Twin.

Gracefully degrades when the NDT MCP server is unavailable.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from mas.runtime.contracts import ToolContract

logger = logging.getLogger(__name__)


class RunNDTImpactAssessmentTool(ToolContract):
    """Run impact assessment tests against the Network Digital Twin (NDT MCP server)."""

    def __init__(self, ndt_mcp_url: Optional[str] = None) -> None:
        self._url = (ndt_mcp_url or "").rstrip("/")

    def get_name(self) -> str:
        return "run_ndt_impact_assessment"

    def get_description(self) -> str:
        return (
            "Run impact assessment tests on the Network Digital Twin (NDT). "
            "Tests reachability, traffic flows, and ACL impact after a proposed change. "
            "Returns affected devices, layer changes, and flow differentials."
        )

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "change_description": {
                    "type": "string",
                    "description": "Description of the network change to assess",
                },
                "snapshot_id": {
                    "type": "string",
                    "description": "NDT snapshot ID to test against",
                },
                "source_device": {
                    "type": "string",
                    "description": "Source device for reachability test (optional)",
                },
                "target_device": {
                    "type": "string",
                    "description": "Target device for reachability test (optional)",
                },
            },
            "required": ["change_description"],
        }

    def execute(self, **kwargs) -> Dict[str, Any]:
        change_description = kwargs.get("change_description", "")
        snapshot_id = kwargs.get("snapshot_id")

        if not self._url:
            logger.warning("[RunNDTImpactAssessmentTool] ndt_mcp_url not configured — degraded mode")
            return self._degraded_response(change_description)

        try:
            import httpx  # type: ignore[import]

            payload: Dict[str, Any] = {
                "tool": "run_impact_assessment",
                "arguments": {
                    "change_description": change_description,
                },
            }
            if snapshot_id:
                payload["arguments"]["snapshot_id"] = snapshot_id

            resp = httpx.post(
                f"{self._url}/call",
                json=payload,
                timeout=120.0,
            )
            resp.raise_for_status()
            return {"status": "ok", "result": resp.json()}

        except Exception as exc:
            logger.warning(f"[RunNDTImpactAssessmentTool] NDT call failed: {exc}")
            return self._degraded_response(change_description, reason=str(exc))

    @staticmethod
    def _degraded_response(change_description: str, reason: str = "NDT MCP not configured") -> Dict[str, Any]:
        return {
            "status": "service_unavailable",
            "reason": reason,
            "change_description": change_description,
            "affected_devices": [],
            "flow_differential": None,
            "note": (
                "NDT service is not available. Agent should produce best-effort "
                "impact assessment based on change description and network knowledge."
            ),
        }
