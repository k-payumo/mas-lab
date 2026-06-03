"""Workflow specification — the declarative execution graph of a MAS.

The workflow defines:
1. Which agents an orchestrator can delegate to (WorkflowNode.delegates_to).
2. Explicit edges for deterministic paths (WorkflowEdge.condition).
3. Context propagation between nodes (WorkflowContext).

Routing behaviour (how an agent decides *which* neighbor to call) is declared
per-agent via ``spec.collaboration`` in the agent manifest — not here.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

class FlowType(str, Enum):
    """Internal execution model — derived from per-agent ``collaboration`` declarations.

    Not exposed in the YAML schema.  Used by runtime workflow plugins to
    determine their dispatch strategy.
    """

    GRAPH = "graph"
    """Unified graph execution — each node's dispatch is driven by its
    ``collaboration`` setting.  This is the canonical runtime mode."""

    CUSTOM = "custom"
    """Lab-local workflow plugin — execution model defined entirely by
    a Python module referenced via ``workflow.plugin`` in the MAS manifest."""

    @classmethod
    def _missing_(cls, value: object) -> "FlowType":
        obj = cls.CUSTOM
        obj._value_ = value  # type: ignore[attr-defined]
        return obj


class DispatchMode(str, Enum):
    """How a node dispatches to its outgoing edges."""

    SEQUENTIAL = "sequential"
    """Execute eligible children one by one in topological order (default)."""

    PARALLEL = "parallel"
    """Fan-out: execute all eligible children concurrently via asyncio.gather."""

    LLM = "llm"
    """The node's LLM decides which child(ren) to route to."""

    SUPERVISED = "supervised"
    """External loop: re-invoke this node after each child finishes,
    until it signals DONE via JSON routing block."""


class NodeRole(str, Enum):
    """Semantic role of a node in the workflow."""

    BROKER = "broker"
    """Orchestrating node that understands intent and delegates sub-tasks."""

    SPECIALIST = "specialist"
    """Domain expert node that executes a specific task."""

    VERIFIER = "verifier"
    """Validation / critic node that checks quality or compliance."""

    HUMAN = "human"
    """Human-in-the-loop approval gate (HYBRID flows only)."""

    TOOL = "tool"
    """Non-agent node: a deterministic tool (API call, script, etc.)."""


# ---------------------------------------------------------------------------
# WorkflowContext — the shared data bus between nodes
# ---------------------------------------------------------------------------

class WorkflowContext:
    """Thread-safe shared context passed between workflow nodes.

    Analogous to Wayflow's Global Context Object.  Any node can read the
    output of any previously executed node via ``get(node_id)``.

    Access pattern (mirrors Wayflow ``{{nodes.node_id.output}}``)::

        ctx = WorkflowContext(run_id="run-1", initial={"incident_id": "INC-42"})
        ctx.set("orchestrator", {"root_cause": "DB timeout"})
        ...
        prev = ctx.get("orchestrator")   # {"root_cause": "DB timeout"}
    """

    def __init__(
        self,
        run_id: str = "",
        initial: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.run_id = run_id
        self._data: Dict[str, Any] = dict(initial or {})
        self._outputs: Dict[str, Any] = {}
        self._lock = threading.Lock()

    # -- global context (input variables, shared state) ---------------------

    def get(self, key: str, default: Any = None) -> Any:
        """Read a global context variable."""
        with self._lock:
            return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """Write a global context variable."""
        with self._lock:
            self._data[key] = value

    def update(self, mapping: Dict[str, Any]) -> None:
        """Merge a dict into the global context."""
        with self._lock:
            self._data.update(mapping)

    # -- per-node outputs (analogous to {{nodes.id.output}}) ----------------

    def set_output(self, node_id: str, output: Any) -> None:
        """Store the output produced by *node_id* after execution."""
        with self._lock:
            self._outputs[node_id] = output

    def get_output(self, node_id: str, default: Any = None) -> Any:
        """Return the output produced by *node_id*, or *default*."""
        with self._lock:
            return self._outputs.get(node_id, default)

    def snapshot(self) -> Dict[str, Any]:
        """Return a point-in-time copy of the full context (for tracing)."""
        with self._lock:
            return {
                "run_id": self.run_id,
                "data": dict(self._data),
                "outputs": dict(self._outputs),
            }


# ---------------------------------------------------------------------------
# Workflow nodes and edges
# ---------------------------------------------------------------------------

@dataclass
class WorkflowNode:
    """A single node in the execution graph.

    A node maps to one agent (identified by its ID in ``agents[]``).
    The ``delegates_to`` list defines which neighbors this node can route to —
    the actual routing decision is made by the agent's ``collaboration`` engine.
    """

    id: str
    """Node ID — must match the ``id`` in ``agents[]`` for agent nodes."""

    agent_id: str
    """Agent ID this node wraps (same as ``id`` for agent nodes)."""

    dispatch: DispatchMode = DispatchMode.SEQUENTIAL
    """How the runtime dispatches to this node's children.

    - ``sequential``: execute children one by one (default).
    - ``parallel``:   fan-out all eligible children concurrently.
    - ``llm``:        the node's LLM picks which child(ren) to invoke.
    - ``supervised``: external loop — re-invoke this node after each child.
    """

    delegates_to: List[str] = field(default_factory=list)
    """IDs of agent nodes this node can delegate to."""

    config: Dict[str, Any] = field(default_factory=dict)
    """Node-specific config (timeouts, retry policy, etc.)."""


@dataclass
class WorkflowEdge:
    """A directed edge between two nodes (DETERMINISTIC flows).

    Edges define explicit routing rules — the runtime evaluates the optional
    ``condition`` expression and only traverses the edge if it is truthy.

    Condition syntax is a simple ``{{expr}}`` template evaluated against the
    WorkflowContext at runtime (Jinja2-compatible).

    Example::

        WorkflowEdge(from_node="router", to_node="escalation",
                     condition="{{nodes.fetch_db.output.status == 'critical'}}")
    """

    from_node: str
    to_node: str
    condition: Optional[str] = None
    """Optional Jinja2 condition string.  None = always traverse this edge."""

    label: str = ""
    """Human-readable label for UIs / diagrams."""


# ---------------------------------------------------------------------------
# WorkflowSpec — top-level workflow descriptor
# ---------------------------------------------------------------------------

@dataclass
class WorkflowSpec:
    """Complete workflow specification for a MAS.

    Defines:
    - The topology: which agents exist as nodes and how they can interoperate (``nodes``)
    - Explicit routing rules for deterministic flows (``edges``)
    - The shared context schema (``context_schema``)
    - The entry-point agent (``entry``)

    Routing behaviour is agent-local — declared via ``spec.collaboration`` in each
    agent manifest.  The workflow spec is topology only.

    Example::

        WorkflowSpec.from_dict({
          "entry": "sre",
          "nodes": [
            {"id": "sre",       "delegates_to": ["telemetry", "db", "comms", "verifier"]},
            {"id": "telemetry"},
            {"id": "db"},
            {"id": "comms"},
            {"id": "verifier"}
          ]
        })
    """

    flow_type: FlowType = FlowType.GRAPH
    """Internal runtime dispatch mode.  Always GRAPH; set here for plugin compatibility."""

    entry: str = ""
    """ID of the entry agent node (matches an item in nodes[])."""

    nodes: List[WorkflowNode] = field(default_factory=list)
    """All workflow nodes."""

    edges: List[WorkflowEdge] = field(default_factory=list)
    """Explicit routing edges (deterministic flows)."""

    context_schema: Dict[str, Any] = field(default_factory=dict)
    """Optional JSON-Schema describing expected initial context variables."""

    # ------------------------------------------------------------------
    # Accessors
    # ------------------------------------------------------------------

    def get_node(self, node_id: str) -> Optional[WorkflowNode]:
        """Look up a node by ID."""
        for n in self.nodes:
            if n.id == node_id:
                return n
        return None

    def entry_node(self) -> Optional[WorkflowNode]:
        """Return the entry (orchestrator) node."""
        return self.get_node(self.entry)

    def delegates_of(self, node_id: str) -> List[WorkflowNode]:
        """Return the sub-nodes a node can delegate to."""
        node = self.get_node(node_id)
        if node is None:
            return []
        return [n for n in self.nodes if n.id in node.delegates_to]

    # ------------------------------------------------------------------
    # Loader
    # ------------------------------------------------------------------

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> WorkflowSpec:
        """Parse a workflow spec from a plain dict (MAS JSON ``workflow:`` block)."""
        nodes = []
        for nd in data.get("nodes", []):
            nodes.append(WorkflowNode(
                id=nd["id"],
                agent_id=nd.get("agent", nd["id"]),
                dispatch=DispatchMode(nd.get("dispatch", "sequential")),
                delegates_to=nd.get("delegates_to", []),
                config=nd.get("config", {}),
            ))

        edges = []
        for ed in data.get("edges", []):
            edges.append(WorkflowEdge(
                from_node=ed["from"],
                to_node=ed["to"],
                condition=ed.get("condition"),
                label=ed.get("label", ""),
            ))

        return cls(
            flow_type=FlowType.GRAPH,
            entry=data.get("entry", ""),
            nodes=nodes,
            edges=edges,
            context_schema=data.get("context_schema", {}),
        )
