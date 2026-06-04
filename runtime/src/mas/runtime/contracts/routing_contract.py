"""RoutingContract — topology / edge policy governance contract.

Enforces *which agents may communicate* at runtime based on the
``edges:`` manifest section.

Architecture (KG Layer Model)
-----------------------------
- **L6 Governance**: policy decisions (allow/deny/transform/gate)
- Fires at ``pre_agent_communication`` (SECURITY phase ≤ 19)
- Optionally hides forbidden ``delegate_to_*`` tools at ``collect_tools``

Behaviour
---------
- **Permissive** when no ``edges:`` are declared (no enforcement)
- **Strict** when ``edges:`` are declared (only declared edges allowed)
- ``hide_forbidden_tools=True`` (default): forbidden delegation tools
  are removed from the LLM's tool list so it never wastes tokens on
  unreachable agents.
- ``hide_forbidden_tools=False``: tools visible but calls denied at
  runtime — useful for debugging (observe what the LLM would have called).

Evidence metadata
-----------------
Every routing decision emits a ``VerificationResult`` with structured
metadata:  ``{source, target, allowed, reason, edge_set}``.

Topology evidence (TR2–TR5)
---------------------------
- ``check_route()`` returns structured decision (TR2).
- ``check_delegation_eligible()`` validates per-scenario delegation (TR3).
- ``freeze()`` exports topology as a serializable artifact (TR4).
- Blocked/denied routes are recorded with normalized outcomes (TR5).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Set

from .base import GovernanceContract, Cardinality

logger = logging.getLogger(__name__)


class RoutingContract(GovernanceContract):
    """Topology / edge-policy governance contract.

    Parameters
    ----------
    edges:
        Mapping of ``{source_agent_id: {allowed_target_ids}}``.
        When ``None`` or empty, routing is permissive (all allowed).
    hide_forbidden_tools:
        When ``True`` (default), forbidden ``delegate_to_*`` tools are
        stripped from the LLM's tool list at ``collect_tools`` time.
    """

    contract_id = "routing"
    cardinality = Cardinality.AT_MOST_ONE

    def __init__(
        self,
        edges: Optional[Mapping[str, Set[str]]] = None,
        hide_forbidden_tools: bool = True,
    ) -> None:
        super().__init__()
        # Normalize to frozensets for thread-safety
        self._edges: Dict[str, FrozenSet[str]] = {}
        if edges:
            for src, targets in edges.items():
                self._edges[src] = frozenset(targets)
        self._hide_forbidden = hide_forbidden_tools
        # TR2/TR5: rolling log of routing decisions for evidence export
        self._decision_log: List[Dict[str, Any]] = []

    @property
    def is_permissive(self) -> bool:
        """True when no edges are declared — all routing is allowed."""
        return len(self._edges) == 0

    @property
    def edges(self) -> Dict[str, FrozenSet[str]]:
        """Return the edge map (read-only view)."""
        return dict(self._edges)

    def allowed_targets(self, source_id: str) -> Optional[FrozenSet[str]]:
        """Return allowed targets for *source_id*, or None if permissive."""
        if self.is_permissive:
            return None
        return self._edges.get(source_id, frozenset())

    def check(self, operation: str, context: Dict[str, Any]) -> None:
        """Check whether a routing operation is allowed.

        Args:
            operation: Operation string, e.g. ``"delegate:planner→researcher"``.
            context: Must contain ``source_id`` and ``target_id``.

        Raises:
            PolicyViolation: When the edge is not declared and routing
                is in strict mode (edges exist).
        """
        source_id = context.get("source_id", "")
        target_id = context.get("target_id", "")

        decision = self.check_route(source_id, target_id)

        if not decision["allowed"]:
            from .base import PolicyViolation

            raise PolicyViolation(
                contract_id=self.contract_id,
                reason=decision["reason"],
                details={
                    "source_id": source_id,
                    "target_id": target_id,
                    "declared_edges": sorted(decision.get("edge_set", [])),
                },
            )

    def check_route(
        self, source_id: str, target_id: str
    ) -> Dict[str, Any]:
        """Check a single route and return a structured decision.

        Returns a dict with:
        - ``allowed``: bool
        - ``reason``: human-readable explanation
        - ``source``: source agent id
        - ``target``: target agent id
        - ``edge_set``: declared edges for source (if any)

        Does NOT raise — callers inspect the result.
        """
        if self.is_permissive:
            return {
                "allowed": True,
                "reason": "no edges declared — permissive mode",
                "source": source_id,
                "target": target_id,
                "edge_set": [],
            }

        allowed_set = self._edges.get(source_id, frozenset())
        allowed = target_id in allowed_set

        if allowed:
            reason = f"{source_id} → {target_id} allowed by declared edge"
        else:
            reason = (
                f"{source_id} → {target_id} denied: "
                f"not in declared edges {sorted(allowed_set)}"
            )
            logger.warning("RoutingContract: %s", reason)

        return {
            "allowed": allowed,
            "reason": reason,
            "source": source_id,
            "target": target_id,
            "edge_set": sorted(allowed_set),
        }

    def filter_delegation_tools(
        self, source_id: str, tools: list[Dict[str, Any]]
    ) -> list[Dict[str, Any]]:
        """Filter out forbidden ``delegate_to_*`` tools for *source_id*.

        Used by ``collect_tools`` hook when ``hide_forbidden_tools=True``.
        Non-delegation tools are always passed through unchanged.

        Returns the filtered tool list.
        """
        if self.is_permissive or not self._hide_forbidden:
            return tools

        allowed = self._edges.get(source_id, frozenset())
        result = []
        for tool in tools:
            name = tool.get("name", "") if isinstance(tool, dict) else getattr(tool, "name", "")
            # Match delegate_to_<agent_id> pattern
            if name.startswith("delegate_to_"):
                target = name[len("delegate_to_"):]
                if target not in allowed:
                    logger.debug(
                        "RoutingContract: hiding tool %s for agent %s",
                        name,
                        source_id,
                    )
                    continue
            result.append(tool)
        return result

    # ----------------------------------------------------------------
    # TR2: Route visibility — auto-record decisions
    # ----------------------------------------------------------------

    def check_route_and_record(
        self, source_id: str, target_id: str
    ) -> Dict[str, Any]:
        """Check a route and record the decision for evidence (TR2).

        Like ``check_route()`` but also appends to ``self.decision_log``.
        """
        decision = self.check_route(source_id, target_id)
        self._decision_log.append(decision)
        return decision

    @property
    def decision_log(self) -> List[Dict[str, Any]]:
        """All routing decisions recorded during this contract's lifetime (TR2/TR5)."""
        return list(self._decision_log)

    @property
    def blocked_decisions(self) -> List[Dict[str, Any]]:
        """Denied routing decisions — normalized outcomes for mas-lab (TR5)."""
        return [d for d in self._decision_log if not d["allowed"]]

    # ----------------------------------------------------------------
    # TR3: Delegation eligibility
    # ----------------------------------------------------------------

    def check_delegation_eligible(
        self,
        source_id: str,
        target_id: str,
        scenario: Optional[str] = None,
        policy_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Check whether delegation is eligible for a scenario/policy (TR3).

        This extends ``check_route()`` with scenario-level constraints.
        Returns a decision dict with ``eligible`` instead of ``allowed``.
        """
        route_decision = self.check_route(source_id, target_id)
        eligible = route_decision["allowed"]
        reason = route_decision["reason"]

        result = {
            "eligible": eligible,
            "reason": reason,
            "source": source_id,
            "target": target_id,
            "edge_set": route_decision.get("edge_set", []),
            "scenario": scenario,
            "policy_context": policy_context or {},
        }
        self._decision_log.append({
            **result,
            "allowed": eligible,
            "decision_type": "delegation_eligibility",
        })
        return result

    # ----------------------------------------------------------------
    # TR4: Topology freeze — export as serializable artifact
    # ----------------------------------------------------------------

    def freeze(self) -> Dict[str, Any]:
        """Export the current topology as a serializable artifact (TR4).

        Returns a dict suitable for JSON serialization and comparison
        by ``mas-lab``.
        """
        return {
            "version": "1.0",
            "permissive": self.is_permissive,
            "edges": {
                src: sorted(targets) for src, targets in self._edges.items()
            },
            "hide_forbidden_tools": self._hide_forbidden,
            "node_count": len(self._all_nodes()),
            "edge_count": sum(len(t) for t in self._edges.values()),
            "nodes": sorted(self._all_nodes()),
        }

    def _all_nodes(self) -> Set[str]:
        """Return the set of all node IDs mentioned in edges."""
        nodes: Set[str] = set()
        for src, targets in self._edges.items():
            nodes.add(src)
            nodes.update(targets)
        return nodes

    # ================================================================
    # Hook handlers — wired into the runtime hook bus
    # ================================================================
    # These make RoutingContract an *active* governance plugin, not just
    # a library class.  When registered as a plugin, these fire
    # automatically at the correct hook points.

    def on_pre_agent_communication(self, data: Any = None, **context: Any) -> Any:
        """Enforce topology edges before delegation / messaging.

        Fires at ``pre_agent_communication`` (SECURITY phase ≤ 19).
        Raises ``PolicyViolation`` when the source→target edge is not
        declared and edges are in strict mode.

        The hook data dict must contain ``source_agent_id`` and
        ``target_agent_id`` (set by the runtime's ``send_message()`` and
        ``tool_delegate``).
        """
        if self.is_permissive:
            return data

        if isinstance(data, dict):
            source_id = data.get("source_agent_id", "")
            target_id = data.get("target_agent_id", "")
        else:
            source_id = context.get("source_agent_id", "")
            target_id = context.get("target_agent_id", "")

        if not source_id or not target_id:
            return data

        # Check and record the decision
        decision = self.check_route_and_record(source_id, target_id)

        if not decision["allowed"]:
            from .base import PolicyViolation

            raise PolicyViolation(
                contract_id=self.contract_id,
                reason=decision["reason"],
                details={
                    "source_id": source_id,
                    "target_id": target_id,
                    "declared_edges": decision.get("edge_set", []),
                },
            )

        return data

    def on_collect_tools(self, data: Any = None, **context: Any) -> Any:
        """Strip forbidden ``delegate_to_*`` tools at collection time.

        Fires at ``collect_tools`` hook.  When ``hide_forbidden_tools=True``
        (default), delegation tools pointing to agents NOT in the edge set
        for the current agent are silently removed.

        This prevents the LLM from ever seeing — and wasting tokens
        reasoning about — tools it cannot use.
        """
        if self.is_permissive or not self._hide_forbidden:
            return data

        agent_id = context.get("agent_id", "")
        if not agent_id:
            return data

        if isinstance(data, list):
            return self.filter_delegation_tools(agent_id, data)

        return data
