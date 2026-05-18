"""Workflow specification — the declarative execution graph of a MAS.

Flow types:
- DYNAMIC: the broker's LLM decides dynamically who to delegate to.
- SEQUENTIAL: a fixed DAG where every transition is explicitly defined.
- HYBRID: combines dynamic reasoning with human-in-the-loop approval nodes.
- SINGLE: one agent, no delegation — used as a control baseline in experiments.

The workflow is attached to a MASManifest and drives:
1. Which agents an orchestrator can delegate to (WorkflowNode.delegates_to).
2. Explicit edges for sequential paths (WorkflowEdge.condition).
3. Context propagation between nodes (WorkflowContext).

Relationship to Wayflow concepts
---------------------------------
| Wayflow              | Our model                                             |
|----------------------|-------------------------------------------------------|
| nodes[]              | WorkflowNode (agent / tool / human approval)          |
| edges[]              | WorkflowEdge (from → to, optional condition)          |
| {{nodes.id.output}}  | WorkflowContext.get(node_id) / .set(node_id, value)   |
| Global Context       | WorkflowContext (shared dict, threadsafe)              |
| Agent Card / tool    | DelegationContract._delegate_to_tool_spec(delegate)           |
| Sequential flow      | FlowType.SEQUENTIAL                                   |
| Dynamic flow         | FlowType.DYNAMIC                                      |
| Human-in-the-loop    | FlowType.HYBRID + NodeType.HUMAN                      |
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
    """The execution model for the workflow."""

    DYNAMIC = "dynamic"
    """The broker's LLM decides dynamically who to delegate to.
    This is the default for cognitive MAS where tasks are open-ended."""

    SEQUENTIAL = "sequential"
    """Explicit DAG — every transition is defined via WorkflowEdge.
    Used for predictable business processes (order status, approval chains)."""

    GRAPH = "graph"
    """Heterogeneous graph — each node declares its own dispatch mode
    (sequential, parallel, llm, supervised).  Subsumes all other flow types."""

    HYBRID = "hybrid"
    """Mix of dynamic reasoning and explicit human-approval nodes.
    The flow pauses at HUMAN nodes until external approval is received."""

    SINGLE = "single"
    """One agent, no delegation.  Used as a control baseline in experiments."""

    CUSTOM = "custom"
    """Lab-local workflow plugin — execution model is defined entirely by
    a Python module referenced via ``workflow.plugin`` in the MAS manifest."""

    @classmethod
    def _missing_(cls, value: object) -> "FlowType":
        """Map unrecognised workflow type strings to CUSTOM.

        This allows lab-local plugins to register any workflow name
        (e.g. ``physics_research``) without extending the enum.
        """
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

    A node maps to one of:
    - An **agent** (identified by its ID in ``agents[]``)
    - A **tool** (deterministic function, identified by tool name)
    - A **human approval gate** (HYBRID flows)

    The ``delegates_to`` list defines which sub-nodes an orchestrator can
    invoke — these become the ``delegate_to_<agent_id>`` tools injected into
    the orchestrator's tool list.
    """

    id: str
    """Node ID — must match the ``id`` in ``agents[]`` for agent nodes."""

    agent_id: str
    """Agent ID this node wraps (same as ``id`` for agent nodes; empty for tool/human nodes)."""

    role: NodeRole = NodeRole.SPECIALIST
    """Semantic role."""

    dispatch: DispatchMode = DispatchMode.SEQUENTIAL
    """How this node dispatches to its children (outgoing edges).

    - ``sequential``: execute children one by one in topological order (default).
    - ``parallel``:   fan-out all eligible children concurrently.
    - ``llm``:        the node's LLM picks which child(ren) to invoke.
    - ``supervised``: external loop — re-invoke this node after each child.

    Only used when ``flow_type == GRAPH``.  Ignored for legacy flow types
    (DYNAMIC, SEQUENTIAL, etc.) which apply a uniform strategy.
    """

    delegates_to: List[str] = field(default_factory=list)
    """IDs of agent nodes this node can delegate to.

    For BROKER nodes: list of specialist / verifier IDs.
    For SPECIALIST nodes: usually empty (leaf nodes).
    In DETERMINISTIC flows this is derived from the edges instead.
    """

    config: Dict[str, Any] = field(default_factory=dict)
    """Node-specific config (timeouts, retry policy, approval metadata, etc.)."""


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

    Attached to MASManifest.workflow.  Determines:
    - How the orchestrator decides what to do next (``flow_type``)
    - Which agents exist as nodes and how they can interoperate (``nodes``)
    - Explicit routing rules for sequential flows (``edges``)
    - The shared context schema (``context_schema``)

    Minimal dynamic example (inline in ``baseline.json``)::

        "workflow": {
          "type": "dynamic",
          "entry": "sre",
          "nodes": [
            {"id": "sre",       "agent": "sre",       "role": "broker",
             "delegates_to": ["telemetry", "db", "comms", "verifier"]},
            {"id": "telemetry", "agent": "telemetry", "role": "specialist"},
            {"id": "db",        "agent": "db",        "role": "specialist"},
            {"id": "comms",     "agent": "comms",     "role": "specialist"},
            {"id": "verifier",  "agent": "verifier",  "role": "verifier"}
          ]
        }
    """

    flow_type: FlowType = FlowType.DYNAMIC
    """Execution model."""

    entry: str = ""
    """ID of the entry / orchestrator node (matches an item in nodes[])."""

    nodes: List[WorkflowNode] = field(default_factory=list)
    """All workflow nodes."""

    edges: List[WorkflowEdge] = field(default_factory=list)
    """Explicit routing edges (SEQUENTIAL flows)."""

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
                role=NodeRole(nd.get("role", "specialist")),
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
            flow_type=FlowType(data.get("type", "dynamic")),
            entry=data.get("entry", ""),
            nodes=nodes,
            edges=edges,
            context_schema=data.get("context_schema", {}),
        )
