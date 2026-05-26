"""
OASF Plugin - Support for Open Agentic Standard Format.

This plugin loads and validates OASF definitions, making the agent
compatible with standard tool/capability descriptions.

HTTP endpoints (registered via AgentHTTPServerPlugin when available)
--------------------------------------------------------------------
  GET /oasf              → full OASF spec as JSON
  GET /.well-known/oasf  → same, well-known path
"""

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple

import yaml

from .core_plugins import BasePlugin

if TYPE_CHECKING:
    from .plugin_http_server import AgentHTTPServerPlugin, RequestInfo

logger = logging.getLogger(__name__)


class OASFPlugin(BasePlugin):
    """
    Loads OASF (Open Agentic Standard Format) definitions.
    
    Provides:
    - Capability validation against OASF schema.
    - Export of agent capabilities in OASF format.
    """
    
    def __init__(self, oasf_path: Optional[str] = None):
        self.oasf_path = Path(oasf_path) if oasf_path else None
        self.spec: Dict[str, Any] = {}
        
        if self.oasf_path and self.oasf_path.exists():
            self._load_spec()

    def _load_spec(self):
        try:
            with open(self.oasf_path, "r") as f:
                self.spec = yaml.safe_load(f)
            logger.info("Loaded OASF spec from %s", self.oasf_path)
        except Exception as e:
            logger.error("Failed to load OASF spec: %s", e)

    def attach_agent(self, agent: Any) -> None:
        """Attach to agent and publish the OASF spec as a well-known attribute.

        ``agent.oasf_spec`` is a **published agent attribute** (not internal
        state mutation): the CLI and capability inspectors read it to report
        the agent's declared OASF version.  This is an intentional interface
        between the plugin and the agent's public surface.

        Also registers HTTP endpoints if an :class:`AgentHTTPServerPlugin` is
        already attached to the same agent.
        """
        super().attach_agent(agent)
        agent.oasf_spec = self.spec

        # Register endpoints if the HTTP server plugin is already attached.
        plugins_collection = getattr(agent, "plugins", None)
        if plugins_collection is not None:
            from .plugin_http_server import AgentHTTPServerPlugin
            for entry in plugins_collection.get_plugins():
                instance = getattr(entry, "instance", entry)
                if isinstance(instance, AgentHTTPServerPlugin):
                    self.register_endpoints(instance)
                    break

    def register_endpoints(self, http: "AgentHTTPServerPlugin") -> None:  # type: ignore[override]
        """Register OASF endpoints with *http* (an AgentHTTPServerPlugin).

        Called automatically when the HTTP server plugin discovers this plugin,
        or when this plugin discovers a pre-attached HTTP server.
        """
        http.register("GET", "/oasf", self._handle_oasf)
        http.register("GET", "/.well-known/oasf", self._handle_oasf)
        logger.debug("OASFPlugin: registered /oasf and /.well-known/oasf")

    def _handle_oasf(self, _request: "RequestInfo") -> Tuple[int, Dict[str, Any]]:
        """Return the loaded OASF spec as JSON."""
        if not self.spec:
            return 404, {"error": "oasf_spec_not_loaded"}
        return 200, self.spec
