"""query_ndm tool — query the Network Data Model via aether-api.

Gracefully degrades when aether-api is unavailable: returns a structured
"service unavailable" payload so the agent can produce a best-effort report.

URL injection: pass ``aether_api_url`` and ``aether_api_key`` via tool params
in the agent spec, or leave None to use graceful degradation.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

from mas.runtime.contracts import ToolContract

logger = logging.getLogger(__name__)


class QueryNDMTool(ToolContract):
    """Execute an AQL query against the Network Data Model (aether-api)."""

    def __init__(
        self,
        aether_api_url: Optional[str] = None,
        aether_api_key: Optional[str] = None,
    ) -> None:
        self._url = (aether_api_url or "").rstrip("/")
        self._key = aether_api_key or ""

    def get_name(self) -> str:
        return "query_ndm"

    def get_description(self) -> str:
        return (
            "Execute an AQL query against the Network Data Model (NDM). "
            "Returns device topology, interface configurations, routing instances. "
            "Use collection names: device, interface, network-instance, acl, platform, performance."
        )

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "AQL query string (e.g. 'FOR d IN device RETURN d.hostname')",
                },
                "tenant_id": {
                    "type": "string",
                    "description": "Tenant identifier for multi-tenant NDM",
                },
                "snapshot_id": {
                    "type": "string",
                    "description": "Optional: NDT snapshot ID to query against a forked state",
                },
            },
            "required": ["query"],
        }

    def execute(self, **kwargs) -> Dict[str, Any]:
        query = kwargs.get("query", "")
        tenant_id = kwargs.get("tenant_id", "default")
        snapshot_id = kwargs.get("snapshot_id")

        if not self._url:
            logger.warning("[QueryNDMTool] aether_api_url not configured — degraded mode")
            return self._degraded_response(query, reason="aether-api not configured")

        try:
            import httpx  # type: ignore[import]

            headers = {"Content-Type": "application/json"}
            if self._key:
                headers["Authorization"] = f"Bearer {self._key}"

            payload: Dict[str, Any] = {"query": query, "tenant_id": tenant_id}
            if snapshot_id:
                payload["snapshot_id"] = snapshot_id

            resp = httpx.post(
                f"{self._url}/api/v1/ndm/query",
                json=payload,
                headers=headers,
                timeout=30.0,
            )
            resp.raise_for_status()
            return {"status": "ok", "results": resp.json()}

        except Exception as exc:
            logger.warning(f"[QueryNDMTool] NDM query failed: {exc}")
            return self._degraded_response(query, reason=str(exc))

    @staticmethod
    def _degraded_response(query: str, reason: str) -> Dict[str, Any]:
        return {
            "status": "service_unavailable",
            "reason": reason,
            "query": query,
            "results": [],
            "note": (
                "NDM service is not available. Agent should produce best-effort "
                "analysis based on the change description and network knowledge."
            ),
        }
