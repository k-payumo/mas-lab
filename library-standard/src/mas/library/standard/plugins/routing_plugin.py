"""RoutingPlugin — concrete governance plugin for MAS topology enforcement.

Wraps :class:`RoutingContract` with plugin metadata for auto-discovery
and provides a ``from_config()`` factory that extracts edges from the
MAS manifest dict.

Usage in ``mas.yaml`` or overlay::

    spec:
      workflow:
        entry: orchestrator
        nodes:
          - id: orchestrator
            delegates_to: [sre, comms]
          - id: sre
            delegates_to: []

The supervisor main-loop constructs the plugin automatically from
``runtime.config`` — no manual wiring required.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Set

from mas.runtime.contracts.routing_contract import RoutingContract

logger = logging.getLogger(__name__)


def _edges_from_config(config: Dict[str, Any]) -> Dict[str, Set[str]]:
    """Extract ``{source: {targets}}`` from the MAS config dict.

    Supports three manifest shapes (tried in order):

    1. ``spec.workflow.nodes[].delegates_to`` — canonical shape::

           spec:
             workflow:
               entry: orchestrator
               nodes:
                 - id: orchestrator
                   delegates_to: [sre, comms]

    Returns an empty dict when no edges are declared (→ permissive mode).
    """
    edges: Dict[str, Set[str]] = {}

    mas = config.get("mas", config)
    spec = mas.get("spec", mas)

    # workflow nodes (canonical)
    workflow = spec.get("workflow", {})
    for node in workflow.get("nodes", []) or []:
        nid = node.get("id", "")
        delegates = node.get("delegates_to", [])
        if nid and delegates:
            if isinstance(delegates, str):
                delegates = [delegates]
            edges[nid] = set(delegates)

    # agency agents delegates_to (agency sub-section)
    if not edges:
        agency = spec.get("agency", {})
        for agent in agency.get("agents", []) or []:
            aid = agent.get("id", "")
            delegates = agent.get("delegates_to", [])
            if aid and delegates:
                edges[aid] = set(delegates)

    return edges


class RoutingPlugin(RoutingContract):
    """Concrete routing governance plugin for MAS topology enforcement.

    Inherits all enforcement logic from :class:`RoutingContract`:

    - ``on_pre_agent_communication``: deny undeclared edges (SECURITY phase)
    - ``on_collect_tools``: hide forbidden ``delegate_to_*`` tools
    - ``check_route()``, ``freeze()``, ``decision_log``: evidence (TR2–TR5)

    Additionally provides ``on_pre_llm_call`` for hook-bus integration:
    filters ``delegate_to_*`` tools from the ``available_tools`` list
    in the LLM call data dict, matching the hook signature used by
    ``entry_agent.register_plugin()``.
    """

    plugin_id = "routing_plugin@v1"
    implements = ["routing"]
    requires: List[str] = []
    governed_by: List[str] = []

    def __init__(
        self,
        edges: Optional[Dict[str, Set[str]]] = None,
        hide_forbidden_tools: bool = True,
        agent_id: str = "",
    ) -> None:
        super().__init__(edges=edges, hide_forbidden_tools=hide_forbidden_tools)
        self._agent_id = agent_id

    @classmethod
    def from_config(
        cls,
        config: Dict[str, Any],
        *,
        agent_id: str = "",
        hide_forbidden_tools: bool = True,
    ) -> "RoutingPlugin":
        """Build a RoutingPlugin from the MAS runtime config dict.

        Parameters
        ----------
        config:
            The ``runtime.config`` dict (or ``mas.yaml`` loaded as dict).
        agent_id:
            The agent this plugin is registered on (used for tool filtering).
        hide_forbidden_tools:
            Strip forbidden ``delegate_to_*`` tools from the LLM context.
        """
        edges = _edges_from_config(config)
        return cls(
            edges=edges,
            hide_forbidden_tools=hide_forbidden_tools,
            agent_id=agent_id,
        )

    # ----------------------------------------------------------------
    # Hook-bus integration: on_pre_llm_call
    # ----------------------------------------------------------------
    # The hook bus fires ``on_pre_llm_call`` before each LLM invocation.
    # We intercept here to strip forbidden delegation tools from the
    # ``available_tools`` list — same behaviour as the old
    # ``_DelegationToolFilter`` but topology-aware.

    def on_pre_llm_call(self, data: Dict[str, Any], **_kwargs: Any) -> Dict[str, Any]:
        """Filter delegation tools from the LLM context (hook-bus compatible).

        Falls back to blanket stripping when ``agent_id`` is unknown or
        when routing is in permissive mode with ``hide_forbidden_tools=True``
        and the plugin is registered on a supervisor-mode orchestrator
        (i.e. all delegation should go through JSON routing, not tools).
        """
        if self.is_permissive and not self._agent_id:
            return data

        tools: List[Dict] = data.get("available_tools", [])
        if not tools:
            return data

        agent_id = self._agent_id or _kwargs.get("agent_id", "")
        filtered = self.filter_delegation_tools(agent_id, tools)

        if len(filtered) != len(tools):
            logger.debug(
                "[RoutingPlugin] stripped %d delegation tool(s) for agent %s",
                len(tools) - len(filtered),
                agent_id,
            )

        return {**data, "available_tools": filtered}
