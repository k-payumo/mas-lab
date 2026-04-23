"""MASManifest — normalized internal representation of a Multi-Agent System config.

The MASManifest wraps the current ``configs/*.json`` format and adds a typed
``WorkflowSpec`` object.  It is the MAS-side counterpart of ``AgentManifest``.

Loading is delegated to ManifestContract loaders (json_mas.py, etc.).
The ``JSONMASLoader`` is the primary loader for the current JSON configuration
format used in ``cognitive-mas/examples/*/configs/``.

Extending the JSON config with a workflow
------------------------------------------
Add the optional ``workflow`` key alongside ``mas`` and ``agents``::

    {
      "mas": { "id": "incident-triage", "entry_agent": "sre", ... },
      "agents": [ ... ],
      "workflow": {
        "type": "dynamic",
        "entry": "sre",
        "nodes": [
          {"id": "sre",       "agent": "sre",
           "delegates_to": ["telemetry", "db", "comms", "verifier"]},
          {"id": "telemetry", "agent": "telemetry"},
          {"id": "db",        "agent": "db"},
          {"id": "comms",     "agent": "comms"},
          {"id": "verifier",  "agent": "verifier"}
        ]
      }
    }

If the ``workflow`` key is absent the loader auto-generates a minimal LLM_ROUTED
workflow derived from ``mas.entry_agent`` (entry_agent = broker, rest = specialists).
This keeps backward compatibility with all existing configs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from mas.runtime.manifest.agent_manifest import AgentManifest
from mas.runtime.manifest.workflow import FlowType, WorkflowSpec, WorkflowNode, NodeRole


# ---------------------------------------------------------------------------
# MASManifest
# ---------------------------------------------------------------------------

@dataclass
class MASManifest:
    """Normalized internal form of a MAS configuration.

    Fields mirror the flat JSON config used in cognitive-mas/examples/*/configs/
    but replace raw dicts with typed objects where appropriate.
    """

    # Core identity
    mas_id: str
    version: str = "0.1.0"
    description: str = ""

    # Entry agent (orchestrator)
    entry_agent: str = ""

    # Typed agent manifests (one per agent in agents[])
    agents: List[AgentManifest] = field(default_factory=list)

    # Workflow spec (auto-derived if not declared in the source)
    workflow: Optional[WorkflowSpec] = None

    # Capabilities flags
    capabilities: Dict[str, Any] = field(default_factory=dict)

    # Transport config (a2a-slim / local / etc.)
    transport: Dict[str, Any] = field(default_factory=dict)

    # Telemetry config
    telemetry: Dict[str, Any] = field(default_factory=dict)

    # Path to the source config file (for relative reference resolution)
    source_path: Optional[Path] = None

    # Raw source dict (kept for round-trip use or debugging)
    _raw: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    # ------------------------------------------------------------------
    # Accessors
    # ------------------------------------------------------------------

    def get_agent(self, agent_id: str) -> Optional[AgentManifest]:
        """Look up an AgentManifest by ID."""
        for a in self.agents:
            if a.agent_id == agent_id:
                return a
        return None

    def entry_agent_manifest(self) -> Optional[AgentManifest]:
        """Return the AgentManifest for the entry (orchestrator) agent."""
        return self.get_agent(self.entry_agent)

    def resolved_path(self, ref: str) -> Optional[Path]:
        """Resolve an artifact reference relative to the source config file."""
        if not ref:
            return None
        ref_path = Path(ref)
        if ref_path.is_absolute():
            return ref_path
        if self.source_path:
            return (self.source_path.parent / ref_path).resolve()
        return ref_path

    # ------------------------------------------------------------------
    # Auto-derive workflow (backward compatibility)
    # ------------------------------------------------------------------

    def ensure_workflow(self) -> WorkflowSpec:
        """Return the workflow spec, auto-generating one if absent.

        For configs that don't declare a ``workflow`` key we synthesize a
        minimal LLM_ROUTED workflow:
        - The ``entry_agent`` becomes the BROKER node.
        - All other agents become SPECIALIST nodes.
        - The broker's ``delegates_to`` = all non-entry agents.

        This means ALL existing configs work out of the box.
        """
        if self.workflow is not None:
            return self.workflow

        # Build synthetic workflow from agents list
        # Single-agent case: the only agent becomes a SPECIALIST with no delegates.
        # No BROKER node is created — entry points directly to the sole agent.
        if not self.entry_agent and len(self.agents) == 1:
            self.entry_agent = self.agents[0].agent_id

        other_ids = [a.agent_id for a in self.agents if a.agent_id != self.entry_agent]

        nodes: List[WorkflowNode] = []
        if self.entry_agent:
            nodes.append(WorkflowNode(
                id=self.entry_agent,
                agent_id=self.entry_agent,
                role=NodeRole.BROKER,
                delegates_to=other_ids,
            ))
        for aid in other_ids:
            agent = self.get_agent(aid)
            role = NodeRole.VERIFIER if agent and agent.pattern_framework in ("critic", "verifier") else NodeRole.SPECIALIST
            nodes.append(WorkflowNode(
                id=aid,
                agent_id=aid,
                role=role,
                delegates_to=[],
            ))

        self.workflow = WorkflowSpec(
            flow_type=FlowType.DYNAMIC,
            entry=self.entry_agent,
            nodes=nodes,
        )
        return self.workflow
