"""Tool policy layers (T2) — provider, group, sub-agent, skill-scoped.

OC has a 9-layer tool policy stack. MAS has 5 enforcement contracts
(Budget, TBAC, Sandbox, Routing, Governance). This module adds the
missing layers as a composable stack.

Layer model (aligned with OC)::

    L1: Global defaults (agent manifest)       → existing (manifest tools)
    L2: Agent-level policy                     → existing (manifest allow/deny)
    L3: Provider-specific policy               → NEW (this module)
    L4: Task-scoped access control             → existing (TBACContract)
    L5: Group policy                           → NEW (this module)
    L6: Sandbox enforcement                    → existing (SandboxContract)
    L7: Sub-agent policy                       → NEW (this module)
    L8: Skill-scoped policy                    → skill_tool_policy.py (SK4)
    L9: Budget / rate limiting                 → existing (BudgetContract)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Optional, Set

from mas.runtime.contracts.base import BasePlugin

logger = logging.getLogger(__name__)


@dataclass
class ToolPolicyLayer:
    """A single policy layer in the tool policy stack."""
    layer_id: str
    layer_number: int      # 1-9 per OC model
    description: str = ""
    allowed_tools: Optional[FrozenSet[str]] = None   # None = no constraint
    denied_tools: FrozenSet[str] = field(default_factory=frozenset)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def is_tool_permitted(self, tool_name: str) -> bool:
        if tool_name in self.denied_tools:
            return False
        if self.allowed_tools is not None and tool_name not in self.allowed_tools:
            return False
        return True


class ToolPolicyStack(BasePlugin):
    """Composable tool policy stack (T2).

    Layers are evaluated in order (L1 → L9). A tool must pass ALL
    layers to be permitted.
    """

    plugin_id: str = "tool_policy_stack@v1"

    def __init__(self) -> None:
        self._layers: Dict[str, ToolPolicyLayer] = {}
        self._evaluation_log: List[Dict[str, Any]] = []

    def add_layer(self, layer: ToolPolicyLayer) -> None:
        """Add a policy layer to the stack."""
        self._layers[layer.layer_id] = layer
        logger.debug("T2: added policy layer %s (L%d)", layer.layer_id, layer.layer_number)

    def remove_layer(self, layer_id: str) -> None:
        """Remove a policy layer."""
        self._layers.pop(layer_id, None)

    def evaluate(self, tool_name: str) -> Dict[str, Any]:
        """Evaluate a tool against all policy layers.

        Returns a decision dict with:
        - ``permitted``: bool
        - ``layers_checked``: list of layer results
        - ``blocking_layer``: first layer that denied (if any)
        """
        layers_checked = []
        blocking_layer = None

        # Sort by layer number
        sorted_layers = sorted(self._layers.values(), key=lambda l: l.layer_number)

        for layer in sorted_layers:
            permitted = layer.is_tool_permitted(tool_name)
            layers_checked.append({
                "layer_id": layer.layer_id,
                "layer_number": layer.layer_number,
                "permitted": permitted,
            })
            if not permitted and blocking_layer is None:
                blocking_layer = layer.layer_id

        overall = blocking_layer is None
        result = {
            "tool": tool_name,
            "permitted": overall,
            "layers_checked": layers_checked,
            "blocking_layer": blocking_layer,
        }
        self._evaluation_log.append(result)
        return result

    def filter_tools(
        self, tools: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Filter a tool list through the policy stack."""
        return [
            t for t in tools
            if self.evaluate(
                t.get("name", "") if isinstance(t, dict) else getattr(t, "name", "")
            )["permitted"]
        ]

    @property
    def evaluation_log(self) -> List[Dict[str, Any]]:
        return list(self._evaluation_log)

    @property
    def layer_count(self) -> int:
        return len(self._layers)

    def summary(self) -> Dict[str, Any]:
        """Export policy stack summary."""
        return {
            "layer_count": len(self._layers),
            "layers": [
                {
                    "layer_id": l.layer_id,
                    "layer_number": l.layer_number,
                    "description": l.description,
                    "has_allow_list": l.allowed_tools is not None,
                    "deny_count": len(l.denied_tools),
                }
                for l in sorted(self._layers.values(), key=lambda l: l.layer_number)
            ],
        }
