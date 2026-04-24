"""run_ndt_test tool — execute a network test (ping, traceroute, bandwidth, etc.) via NDT.

Gracefully degrades when the NDT MCP server is unavailable.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from mas.runtime.contracts import ToolContract

logger = logging.getLogger(__name__)


class RunNDTTestTool(ToolContract):
    """Execute a network test against the Network Digital Twin (NDT MCP server)."""

    def __init__(self, ndt_mcp_url: Optional[str] = None) -> None:
        self._url = (ndt_mcp_url or "").rstrip("/")

    def get_name(self) -> str:
        return "run_ndt_test"

    def get_description(self) -> str:
        return (
            "Execute a network test on the Network Digital Twin. "
            "Supported types: ping (connectivity), traceroute (path), "
            "reachability (flow reachability), acl_check (ACL policy validation). "
            "Returns PASS/FAIL with detailed results."
        )

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "test_type": {
                    "type": "string",
                    "enum": ["ping", "traceroute", "reachability", "acl_check", "bandwidth"],
                    "description": "Type of network test to execute",
                },
                "source": {
                    "type": "string",
                    "description": "Source device or IP for the test",
                },
                "destination": {
                    "type": "string",
                    "description": "Destination device or IP for the test",
                },
                "snapshot_id": {
                    "type": "string",
                    "description": "NDT snapshot ID to test against",
                },
                "parameters": {
                    "type": "object",
                    "description": "Additional test parameters (protocol, port, vrf, etc.)",
                },
            },
            "required": ["test_type", "source", "destination"],
        }

    def execute(self, **kwargs) -> Dict[str, Any]:
        test_type = kwargs.get("test_type", "ping")
        source = kwargs.get("source", "")
        destination = kwargs.get("destination", "")
        snapshot_id = kwargs.get("snapshot_id")
        parameters = kwargs.get("parameters", {})

        if not self._url:
            logger.warning("[RunNDTTestTool] ndt_mcp_url not configured — degraded mode")
            return self._degraded_response(test_type, source, destination)

        try:
            import httpx  # type: ignore[import]

            arguments: Dict[str, Any] = {
                "test_type": test_type,
                "source": source,
                "destination": destination,
                **parameters,
            }
            if snapshot_id:
                arguments["snapshot_id"] = snapshot_id

            resp = httpx.post(
                f"{self._url}/call",
                json={"tool": "run_test", "arguments": arguments},
                timeout=60.0,
            )
            resp.raise_for_status()
            return {"status": "ok", "result": resp.json()}

        except Exception as exc:
            logger.warning(f"[RunNDTTestTool] NDT test failed: {exc}")
            return self._degraded_response(test_type, source, destination, reason=str(exc))

    @staticmethod
    def _degraded_response(
        test_type: str, source: str, destination: str, reason: str = "NDT MCP not configured"
    ) -> Dict[str, Any]:
        return {
            "status": "service_unavailable",
            "reason": reason,
            "test_type": test_type,
            "source": source,
            "destination": destination,
            "result": "SIMULATED - NDT unavailable",
            "note": (
                "NDT service is not available. Mark results as [SIMULATED] "
                "and produce expected results based on network knowledge."
            ),
        }
